"""The autonomous triage agent as a LangGraph state machine.

    START
      -> gather_context      account profile + case history            (tool)
      -> check_rules         regulatory / policy rulebook lookup       (tool)
      -> recall_memory       pgvector search over past human decisions (tool)
      -> assess_risk         rule engine + optional LLM analyst
      -> apply_policy        deterministic autonomy gate
           |- auto     -> execute_action        (safe actions only)  -> finalize_case -> END
           '- escalate -> contain_and_escalate  (interim containment) -> finalize_case -> notify_human -> END

Tools are called by graph nodes, never free-form by the model, so every run has
the same auditable shape. The human-in-the-loop pause is durable: the graph ends
with the case stored as `pending_review`, and the Slack button click resumes it
through `app.agent.review.resolve_case` (it survives restarts, unlike an
in-process interrupt).

NOTE: no `from __future__ import annotations` here. LangGraph reads the real
annotation objects of `TriageState` (the `Annotated[list, operator.add]` reducer).
"""
import logging
import operator
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agent import policy, risk
from app.agent.actions import AGENT_ACTOR, AgentDeps, execute_action
from app.agent.features import embed, feature_tokens
from app.agent.llm import SYSTEM_PROMPT, LLMError, build_user_prompt
from app.detection.rulebook import match_rules
from app.domain import ACTION_LABELS, EVENTS_CHANNEL, CaseStatus, Route, iso
from app.store.base import case_summary

log = logging.getLogger("tradeguard.agent")


class TriageState(TypedDict, total=False):
    alert: dict
    case_id: str
    context: dict
    rules: list
    features: list
    precedents: list
    assessment: dict
    llm_meta: dict
    decision: dict
    outcome: dict
    case: dict
    trace: Annotated[list, operator.add]


def _step(name: str, title: str, started: float, summary: str, data: dict | None = None) -> dict:
    return {
        "step": name,
        "title": title,
        "at": iso(),
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        "summary": summary,
        "data": data or {},
    }


def _label(action: str | None) -> str:
    return ACTION_LABELS.get(action, str(action)) if action else "none"


def _account_view(account: dict | None, account_id: str) -> dict:
    if not account:
        return {"id": account_id, "tier": "retail", "kyc_level": 1, "status": "unknown", "flags": {}, "profile": {}}
    keys = ("id", "name", "owner_id", "tier", "kyc_level", "home_country", "status", "flags", "profile")
    return {key: account.get(key) for key in keys}


def build_graph(deps: AgentDeps) -> Any:
    store, settings = deps.store, deps.settings

    async def gather_context(state: TriageState) -> dict:
        started = time.perf_counter()
        alert = state["alert"]
        account = _account_view(await store.get_account(alert["account_id"]), alert["account_id"])
        history = await store.account_history(alert["account_id"], alert["type"], iso(alert["detected_at"]))
        summary = (
            f"{account.get('tier')} account, KYC level {account.get('kyc_level')}, "
            f"home {account.get('home_country', '?')}, status {account.get('status')}; "
            f"{history.get('total_cases', 0)} earlier case(s), "
            f"{history.get('human_confirmed', 0)} confirmed by a human"
        )
        return {
            "context": {"account": account, "history": history},
            "trace": [_step("gather_context", "Gather account context", started, summary,
                            {"account": account, "history": history})],
        }

    async def check_rules(state: TriageState) -> dict:
        started = time.perf_counter()
        rules = match_rules(state["alert"])
        summary = f"{len(rules)} rule(s) apply: " + ", ".join(r["id"] for r in rules) if rules else "No rule matched"
        return {"rules": rules, "trace": [_step("check_rules", "Cross-check rulebook", started, summary, {"rules": rules})]}

    async def recall_memory(state: TriageState) -> dict:
        started = time.perf_counter()
        alert = state["alert"]
        tokens = feature_tokens(alert, state["context"]["account"])
        found = await store.search_memory(embed(tokens), alert["type"], k=5)
        precedents = [p for p in found if float(p["similarity"]) >= settings.precedent_recall_similarity]
        if precedents:
            top = precedents[0]
            summary = (
                f"{len(precedents)} similar human decision(s); closest is {top['similarity']:.0%} similar "
                f"and was '{top['human_decision']}' by {top['decided_by']}"
            )
        else:
            summary = "No similar human decision on record"
        return {
            "features": tokens,
            "precedents": precedents,
            "trace": [_step("recall_memory", "Recall similar human decisions", started, summary,
                            {"precedents": precedents})],
        }

    async def assess_risk(state: TriageState) -> dict:
        started = time.perf_counter()
        alert, context = state["alert"], state["context"]
        baseline = risk.assess(alert, context, settings)
        llm = deps.llm
        llm_meta: dict[str, Any] = {"used": False, "reason": "No LLM key configured: rule engine only"}
        llm_view = None
        if llm is not None and llm.enabled:
            if not llm.wants(baseline):
                llm_meta["reason"] = "Clear-cut case: rule engine only (selective mode)"
            else:
                denied = llm.take_budget()
                if denied:
                    llm_meta["reason"] = f"{denied}: rule engine only"
                else:
                    llm_started = time.perf_counter()
                    try:
                        prompt = build_user_prompt(alert, context, state["rules"], state["precedents"], baseline)
                        llm_view = await llm.complete_json(SYSTEM_PROMPT, prompt)
                        llm_meta = {
                            "used": True,
                            "provider": llm.provider,
                            "model": llm.model,
                            "latency_ms": round((time.perf_counter() - llm_started) * 1000),
                        }
                    except LLMError as exc:
                        llm_meta["reason"] = f"LLM call failed, fell back to rules: {exc}"[:240]
        assessment = risk.merge_with_llm(baseline, llm_view)
        summary = (
            f"Risk {assessment['risk_score']}/100 ({assessment['severity']}), "
            f"confidence {assessment['confidence']:.0%}, source: {assessment['source']}"
        )
        data = {
            "factors": assessment["factors"],
            "rationale": assessment["rationale"],
            "rule_baseline": {"risk_score": baseline["risk_score"], "confidence": baseline["confidence"]},
            "llm": llm_meta,
            "llm_view": assessment.get("llm_view"),
        }
        return {
            "assessment": assessment,
            "llm_meta": llm_meta,
            "trace": [_step("assess_risk", "Assess risk", started, summary, data)],
        }

    async def apply_policy(state: TriageState) -> dict:
        started = time.perf_counter()
        decision = policy.decide(state["alert"], state["assessment"], state["precedents"], settings)
        if decision["route"] == Route.AUTO and decision.get("learned"):
            summary = (
                f"Autonomous (learned): humans dismissed {decision['learned']['count']} near-identical cases, "
                "so the agent clears this one itself"
            )
        elif decision["route"] == Route.AUTO:
            summary = f"Autonomous: {_label(decision['action'])}"
        else:
            reasons = "; ".join(r["text"] for r in decision["reasons"])
            summary = f"Escalate to a human ({reasons}). Agent recommends: {_label(decision['recommended_action'])}"
        return {"decision": decision, "trace": [_step("apply_policy", "Apply autonomy policy", started, summary, decision)]}

    def route_decision(state: TriageState) -> str:
        return str(state["decision"]["route"])

    async def act_autonomously(state: TriageState) -> dict:
        started = time.perf_counter()
        alert, decision = state["alert"], state["decision"]
        outcome = await execute_action(
            deps, alert["account_id"], decision["action"], case_id=state["case_id"], actor=AGENT_ACTOR
        )
        return {"outcome": outcome, "trace": [_step("execute_action", "Execute safe action", started,
                                                    outcome["effect"], outcome)]}

    async def contain_and_escalate(state: TriageState) -> dict:
        started = time.perf_counter()
        alert, decision = state["alert"], state["decision"]
        outcome: dict[str, Any] = {"action": None, "effect": "Paused for human review", "interim": None}
        interim = decision.get("interim_action")
        if interim:
            outcome["interim"] = await execute_action(
                deps, alert["account_id"], interim, case_id=state["case_id"], actor=AGENT_ACTOR
            )
            summary = f"Interim containment while a human decides: {outcome['interim']['effect']}"
        else:
            summary = "No containment applied while waiting for a human decision"
        return {"outcome": outcome, "trace": [_step("contain_and_escalate", "Contain and pause", started,
                                                    summary, outcome)]}

    async def finalize_case(state: TriageState) -> dict:
        started = time.perf_counter()
        alert, a, d = state["alert"], state["assessment"], state["decision"]
        auto = d["route"] == Route.AUTO
        now = time.time()
        enqueued = float(alert.get("enqueued_at") or now)
        case_id = state["case_id"]
        case: dict[str, Any] = {
            "id": case_id,
            "alert_type": alert["type"],
            "account_id": alert["account_id"],
            "severity": a["severity"],
            "risk_score": a["risk_score"],
            "confidence": a["confidence"],
            "exposure_usd": alert["exposure_usd"],
            "status": str(CaseStatus.AUTO_RESOLVED if auto else CaseStatus.PENDING_REVIEW),
            "route": d["route"],
            "action": d["action"],
            "recommended_action": d["recommended_action"],
            "interim_action": d.get("interim_action"),
            "summary": alert["summary"],
            "rationale": a["rationale"],
            "escalation_reasons": d["reasons"],
            "learned": (d.get("learned") or {}).get("kind"),
            "assessment_source": a["source"],
            "detected_at": iso(alert["detected_at"]),
            "decided_at": iso(now),
            "triage_ms": max(0, int((now - enqueued) * 1000)),
            "resolved_at": iso(now) if auto else None,
            "resolved_by": AGENT_ACTOR if auto else None,
            "human_decision": None,
            "note": None,
            "slack_channel": None,
            "slack_ts": None,
            "alert_id": alert["id"],
            "variant": alert.get("variant"),
            "event_ids": alert.get("event_ids", []),
            "evidence": alert["evidence"],
            "context": state["context"],
            "rules": state["rules"],
            "precedents": state["precedents"],
            "factors": a["factors"],
            "features": state["features"],
            "llm": state.get("llm_meta"),
            "overridden_reasons": d.get("overridden_reasons", []),
            "learned_detail": d.get("learned"),
            "trader_message": a.get("trader_message", ""),
        }
        step = _step("finalize_case", "Write case and audit trail", started,
                     f"Case {case_id} stored with a hash-chained audit trail", {})
        case["trace"] = state["trace"] + [step]
        await store.insert_case(case)

        common = {"case_id": case_id, "account_id": alert["account_id"]}
        await store.append_audit(**common, actor="detector", event="ALERT_DETECTED", detail={
            "alert_type": alert["type"], "variant": alert.get("variant"),
            "summary": alert["summary"], "exposure_usd": alert["exposure_usd"],
        })
        await store.append_audit(**common, actor=AGENT_ACTOR, event="RISK_ASSESSED", detail={
            "risk_score": a["risk_score"], "severity": a["severity"], "confidence": a["confidence"],
            "source": a["source"], "rules": [r["id"] for r in state["rules"]],
        })
        if auto:
            await store.append_audit(**common, actor=AGENT_ACTOR, event="ACTION_EXECUTED", detail={
                "action": d["action"], "effect": state["outcome"]["effect"], "autonomous": True,
                "learned_from_precedents": (d.get("learned") or {}).get("precedent_ids"),
            })
        else:
            await store.append_audit(**common, actor=AGENT_ACTOR, event="ESCALATED", detail={
                "reasons": [r["code"] for r in d["reasons"]],
                "recommended_action": d["recommended_action"],
                "interim_action": d.get("interim_action"),
            })
        if deps.bus is not None:
            await deps.bus.publish(EVENTS_CHANNEL, {"type": "case", "case": case_summary(case)})
        return {"case": case, "trace": [step]}

    def route_after_finalize(state: TriageState) -> str:
        return "notify" if state["decision"]["route"] == Route.ESCALATE else "done"

    async def notify_human(state: TriageState) -> dict:
        started = time.perf_counter()
        case = dict(state["case"])
        ref, error = None, None
        if deps.notifier is not None:
            try:
                ref = await deps.notifier.post_escalation(case)
            except Exception as exc:  # Slack being down must never lose the case
                error = f"{type(exc).__name__}: {exc}"[:200]
                log.warning("slack escalation failed for %s: %s", case["id"], error)
        common = {"case_id": case["id"], "account_id": case["account_id"]}
        if ref:
            case["slack_channel"], case["slack_ts"] = ref["channel"], ref["ts"]
            summary = "Posted to Slack with Approve / Freeze Account / Dismiss buttons"
            await store.append_audit(**common, actor=AGENT_ACTOR, event="ESCALATION_SENT",
                                     detail={"channel": "slack", "slack_channel": ref["channel"]})
        else:
            summary = "Waiting in the dashboard review queue" + (
                f" (Slack error: {error})" if error else " (Slack not configured)"
            )
            await store.append_audit(**common, actor=AGENT_ACTOR, event="ESCALATION_QUEUED",
                                     detail={"channel": "dashboard", "slack_error": error})
        step = _step("notify_human", "Notify human reviewer", started, summary, {"slack": ref})
        case["trace"] = case["trace"] + [step]
        await store.patch_case(
            case["id"],
            slack_channel=case.get("slack_channel"),
            slack_ts=case.get("slack_ts"),
            trace=case["trace"],
        )
        return {"case": case, "trace": [step]}

    graph = StateGraph(TriageState)
    graph.add_node("gather_context", gather_context)
    graph.add_node("check_rules", check_rules)
    graph.add_node("recall_memory", recall_memory)
    graph.add_node("assess_risk", assess_risk)
    graph.add_node("apply_policy", apply_policy)
    graph.add_node("execute_action", act_autonomously)
    graph.add_node("contain_and_escalate", contain_and_escalate)
    graph.add_node("finalize_case", finalize_case)
    graph.add_node("notify_human", notify_human)

    graph.add_edge(START, "gather_context")
    graph.add_edge("gather_context", "check_rules")
    graph.add_edge("check_rules", "recall_memory")
    graph.add_edge("recall_memory", "assess_risk")
    graph.add_edge("assess_risk", "apply_policy")
    graph.add_conditional_edges(
        "apply_policy", route_decision, {"auto": "execute_action", "escalate": "contain_and_escalate"}
    )
    graph.add_edge("execute_action", "finalize_case")
    graph.add_edge("contain_and_escalate", "finalize_case")
    graph.add_conditional_edges("finalize_case", route_after_finalize, {"notify": "notify_human", "done": END})
    graph.add_edge("notify_human", END)
    return graph.compile()


class TriageAgent:
    """Compiled graph + a one-call entry point."""

    def __init__(self, deps: AgentDeps) -> None:
        self.deps = deps
        self.graph = build_graph(deps)

    async def run(self, alert: dict) -> dict:
        case_id = "CASE-" + str(alert["id"]).split("-")[-1]
        result = await self.graph.ainvoke({"alert": alert, "case_id": case_id, "trace": []})
        return result["case"]
