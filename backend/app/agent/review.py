"""Human-in-the-loop: apply a reviewer's decision and learn from it.

This is the second half of the escalation loop. A Slack button click (or the
dashboard review queue) lands here. The decision is executed, written to the
audit trail, and stored in pgvector memory so the next similar alert is handled
with that precedent in hand.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from app.agent.actions import AgentDeps, execute_action
from app.agent.features import embed
from app.domain import (
    ACTION_LABELS,
    EVENTS_CHANNEL,
    Action,
    CaseStatus,
    HumanDecision,
    iso,
    parse_iso,
    utcnow,
)
from app.store.base import case_summary

log = logging.getLogger("tradeguard.review")


class ReviewError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _trace_step(name: str, title: str, summary: str, data: dict[str, Any]) -> dict:
    return {"step": name, "title": title, "at": iso(), "duration_ms": 0, "summary": summary, "data": data}


async def resolve_case(
    deps: AgentDeps,
    case_id: str,
    decision: str,
    *,
    actor: str,
    actor_name: str | None = None,
    note: str | None = None,
) -> dict:
    """Execute a human decision on a pending case. Idempotent: the first click wins."""
    try:
        choice = HumanDecision(str(decision).lower())
    except ValueError as exc:
        raise ReviewError("invalid_decision", f"Unknown decision '{decision}'") from exc

    case = await deps.store.get_case(case_id)
    if not case:
        raise ReviewError("not_found", f"Case {case_id} does not exist")
    if case["status"] != CaseStatus.PENDING_REVIEW:
        raise ReviewError(
            "already_resolved",
            f"Case {case_id} is already {case['status'].replace('_', ' ')}"
            + (f" (by {case['resolved_by']})" if case.get("resolved_by") else ""),
        )

    if choice == HumanDecision.APPROVE:
        action = Action(case["recommended_action"])
    elif choice == HumanDecision.FREEZE:
        action = Action.FREEZE_ACCOUNT
    else:
        action = Action.CLEAR_FALSE_POSITIVE

    reviewer = actor_name or actor
    resolved_at = iso()
    updated = await deps.store.resolve_case(
        case_id, action=str(action), human_decision=str(choice), resolved_by=actor,
        note=note, resolved_at=resolved_at,
    )
    if updated is None:  # lost the race against another reviewer
        raise ReviewError("already_resolved", f"Case {case_id} was resolved by someone else a moment ago")

    outcome = await execute_action(deps, case["account_id"], action, case_id=case_id, actor=actor)
    response_s = round((parse_iso(resolved_at) - parse_iso(case["decided_at"])).total_seconds(), 1)

    common = {"case_id": case_id, "account_id": case["account_id"]}
    await deps.store.append_audit(**common, actor=actor, event="HUMAN_DECISION", detail={
        "decision": str(choice), "action": str(action), "reviewer": reviewer,
        "note": note, "response_seconds": response_s,
    })
    await deps.store.append_audit(**common, actor=actor, event="ACTION_EXECUTED", detail={
        "action": str(action), "effect": outcome["effect"], "autonomous": False,
    })

    memory = await deps.store.add_memory({
        "case_id": case_id,
        "alert_type": case["alert_type"],
        "variant": case.get("variant"),
        "account_id": case["account_id"],
        "human_decision": str(choice),
        "action_taken": str(action),
        "exposure_usd": float(case.get("exposure_usd") or 0.0),
        "summary": case["summary"],
        "note": note,
        "decided_by": reviewer,
        "features": case.get("features") or [],
        "embedding": embed(case.get("features") or []),
        "created_at": resolved_at,
    })
    await deps.store.append_audit(**common, actor="agent", event="MEMORY_WRITTEN", detail={
        "memory_id": memory.get("id"), "human_decision": str(choice),
    })

    trace = list(case.get("trace") or []) + [
        _trace_step(
            "human_review", "Human decision",
            f"{reviewer} chose {str(choice).upper()} after {response_s:.0f}s: {ACTION_LABELS[action]}. {outcome['effect']}",
            {"decision": str(choice), "action": str(action), "reviewer": reviewer, "note": note},
        ),
        _trace_step(
            "learn", "Write decision to agent memory",
            "Decision embedded and stored in pgvector; similar future alerts will recall it",
            {"memory_id": memory.get("id")},
        ),
    ]
    await deps.store.patch_case(case_id, trace=trace)
    final = await deps.store.get_case(case_id) or updated

    if deps.bus is not None:
        await deps.bus.publish(EVENTS_CHANNEL, {"type": "case", "case": case_summary(final)})
    if deps.notifier is not None:
        try:
            await deps.notifier.mark_resolved(final, reviewer)
        except Exception as exc:  # the decision is already applied; a Slack hiccup must not undo it
            log.warning("could not update Slack message for %s: %s", case_id, exc)
    return final


async def expire_stale(deps: AgentDeps, sla_minutes: int) -> list[dict]:
    """Close escalations nobody answered within the review SLA (keeps a public demo tidy).

    No enforcement action is taken and nothing is written to memory: an expired case is
    not a human decision.
    """
    started = time.perf_counter()
    cutoff = utcnow() - timedelta(minutes=sla_minutes)
    expired = await deps.store.expire_cases(iso(cutoff), iso())
    for case in expired:
        await deps.store.append_audit(
            case_id=case["id"], account_id=case["account_id"], actor="system", event="REVIEW_EXPIRED",
            detail={"sla_minutes": sla_minutes, "status": str(CaseStatus.EXPIRED)},
        )
        if deps.bus is not None:
            await deps.bus.publish(EVENTS_CHANNEL, {"type": "case", "case": case_summary(case)})
        if deps.notifier is not None:
            try:
                await deps.notifier.mark_resolved(case, "system")
            except Exception as exc:
                log.warning("could not update Slack message for %s: %s", case["id"], exc)
    if expired:
        log.info("expired %d stale review(s) in %.0f ms", len(expired), (time.perf_counter() - started) * 1000)
    return expired
