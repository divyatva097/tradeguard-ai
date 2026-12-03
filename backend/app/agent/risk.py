"""Deterministic risk scoring: the always-on baseline of the triage agent.

Every alert gets a score built from explicit, named factors, so each number in
a case can be explained to an auditor. The optional LLM assessment is merged on
top with one-directional rules (see `merge_with_llm`): the model may raise the
risk or lower the confidence, never the reverse. A hallucinated "looks fine"
therefore cannot turn an escalation into an autonomous resolution.
"""
from __future__ import annotations

from typing import Any

from app.domain import (
    SAFE_AUTONOMOUS_ACTIONS,
    SEVERITY_RANK,
    Action,
    AlertType,
    Severity,
    severity_for,
)

Assessment = dict[str, Any]


class _Factors:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, label: str, delta: float) -> None:
        self.items.append({"label": label, "delta": int(round(delta))})

    @property
    def total(self) -> int:
        return sum(item["delta"] for item in self.items)


def _add_exposure(f: _Factors, exposure: float, settings: Any, *, de_minimis: bool) -> None:
    if exposure >= settings.exposure_hard_cap_usd:
        f.add(f"Exposure ${exposure:,.0f} is above the ${settings.exposure_hard_cap_usd:,.0f} hard cap", 25)
    elif exposure >= settings.exposure_escalation_usd:
        f.add(f"Exposure ${exposure:,.0f} is above the ${settings.exposure_escalation_usd:,.0f} autonomy limit", 15)
    elif exposure >= 10_000:
        f.add(f"Material exposure of ${exposure:,.0f}", 7)
    elif de_minimis and exposure < 1_000:
        f.add(f"De minimis exposure (${exposure:,.0f})", -8)


def assess(alert: dict, context: dict, settings: Any) -> Assessment:
    """Score one alert. Pure function: same inputs, same output."""
    kind = alert.get("type")
    variant = alert.get("variant")
    ev = alert.get("evidence", {})
    account = context.get("account") or {}
    profile = account.get("profile", {})
    history = context.get("history") or {}
    exposure = float(alert.get("exposure_usd") or 0.0)
    tier = account.get("tier", "retail")

    f = _Factors()
    confidence = 0.80
    safe: list[Action] = [Action.SEND_WARNING]
    interim: Action | None = None
    human_action = Action.RESTRICT_ACCOUNT
    clearable = False

    if kind == AlertType.WASH_TRADING:
        f.add("Round-trip trades with no change in net position", 35)
        round_trips = int(ev.get("round_trips", 0))
        if ev.get("linked"):
            reason = str(ev.get("link_reason") or "linked").replace("_", " ")
            f.add(f"Counterparties are linked ({reason})", 15)
            confidence = 0.90
        else:
            f.add("No ownership or device link between the counterparties", -5)
            confidence = min(0.80, 0.60 + 0.03 * max(0, round_trips - 5))
        if round_trips >= 10:
            f.add(f"{round_trips} round trips inside the window", 18)
        elif round_trips >= 5:
            f.add(f"{round_trips} round trips inside the window", 10)
        _add_exposure(f, exposure, settings, de_minimis=True)
        if profile.get("market_maker") and profile.get("stp_enabled") and variant == "self_trade" and exposure < 5_000:
            f.add("Market-maker account with self-trade prevention on; de minimis self-match", -25)
            confidence = 0.88
            clearable = True
        safe = [Action.SEND_WARNING, Action.APPLY_RATE_LIMIT]
        interim = Action.APPLY_RATE_LIMIT

    elif kind == AlertType.LEVERAGE_SPIKE:
        over_cap = bool(ev.get("over_cap"))
        f.add("Leverage far outside the account's own baseline", 25)
        if over_cap:
            lev, cap = float(ev.get("leverage") or 0.0), float(ev.get("tier_cap") or 0.0)
            f.add(f"{lev:g}x is above the {cap:g}x cap for the {tier} tier", 25)
        ratio = float(ev.get("ratio_to_baseline") or 0.0)
        if ratio >= 5:
            f.add(f"{ratio:.1f}x the account's baseline leverage", 12)
        elif ratio >= 3:
            f.add(f"{ratio:.1f}x the account's baseline leverage", 6)
        if ev.get("market_stress"):
            f.add("Opened during a market-wide price shock", 5)
        if tier in ("pro", "institutional") and not over_cap:
            f.add("Professional tier and inside its leverage cap", -8)
        _add_exposure(f, exposure, settings, de_minimis=True)
        confidence = 0.90
        safe = [Action.SEND_WARNING, Action.APPLY_RATE_LIMIT]
        interim = Action.APPLY_RATE_LIMIT

    elif kind == AlertType.GEO_VELOCITY:
        interim = Action.REQUIRE_STEP_UP_AUTH
        if variant == "restricted_jurisdiction":
            f.add(f"Login from restricted jurisdiction {ev.get('country')}", 85)
            if ev.get("new_device"):
                f.add("Login came from a device never seen on this account", 5)
            confidence = 0.95
            safe = []
            human_action = Action.FREEZE_ACCOUNT
        elif variant == "takeover_withdrawal":
            f.add("Withdrawal right after an impossible-travel login on a new device", 65)
            if ev.get("destination_new"):
                f.add("Withdrawal goes to a destination never used before", 8)
            _add_exposure(f, exposure, settings, de_minimis=True)
            confidence = 0.85
            safe = [Action.REQUIRE_STEP_UP_AUTH]
            human_action = Action.FREEZE_ACCOUNT
        else:
            f.add("Logins from two countries faster than any flight", 30)
            if ev.get("same_device"):
                f.add("Same device fingerprint on both logins (typical of a VPN switch)", -15)
                confidence = 0.85
                clearable = True
            elif ev.get("new_device"):
                f.add("Second login came from a device never seen on this account", 20)
                confidence = 0.80
            else:
                confidence = 0.75
            if int(ev.get("countries_in_window", 0)) >= 3:
                f.add(f"{ev.get('countries_in_window')} different countries within a few hours", 10)
            safe = [Action.REQUIRE_STEP_UP_AUTH, Action.SEND_WARNING]

    elif kind == AlertType.API_ABUSE:
        f.add("API request rate above the tier limit", 20)
        ratio = float(ev.get("ratio_to_limit") or 0.0)
        if ratio >= 20:
            f.add(f"{ratio:g}x the limit: possible denial of service or leaked API key", 35)
        elif ratio >= 10:
            f.add(f"{ratio:g}x the tier limit", 20)
        elif ratio >= 3:
            f.add(f"{ratio:g}x the tier limit", 10)
        if float(ev.get("order_endpoint_share") or 0.0) >= 0.8:
            f.add("Almost all of the traffic hits order endpoints", 5)
        confidence = 0.92
        safe = [Action.APPLY_RATE_LIMIT, Action.SEND_WARNING]
        interim = Action.APPLY_RATE_LIMIT

    elif kind == AlertType.SPOOFING:
        f.add("Large orders placed and cancelled within seconds", 40)
        orders = int(ev.get("spoof_orders", 0))
        if int(ev.get("opposite_side_fills", 0)) > 0:
            f.add("Filled on the opposite side while the large orders were resting", 20)
            confidence = 0.85
        else:
            confidence = 0.74 if orders >= 6 else 0.66
        if orders >= 8:
            f.add(f"{orders} such orders inside 30 seconds", 8)
        if float(ev.get("cancel_ratio") or 0.0) >= 0.95:
            f.add("Nearly every order in the window was cancelled", 5)
        _add_exposure(f, exposure, settings, de_minimis=False)
        safe = [Action.SEND_WARNING, Action.APPLY_RATE_LIMIT]
        interim = Action.APPLY_RATE_LIMIT

    elif kind == AlertType.RAPID_FUND_MOVEMENT:
        if variant == "structuring":
            f.add("Several deposits just under the $10,000 reporting threshold", 60)
            if int(ev.get("deposits_in_band", 0)) >= 5:
                f.add(f"{ev.get('deposits_in_band')} deposits inside the band", 8)
            _add_exposure(f, exposure, settings, de_minimis=False)
            confidence = 0.82
            safe = []
        else:
            f.add("Funds deposited and withdrawn with almost no trading in between", 40)
            if ev.get("destination_new"):
                f.add("Withdrawn to a destination never used before", 12)
            if float(ev.get("traded_ratio") or 0.0) == 0.0:
                f.add("No trading at all between deposit and withdrawal", 5)
            _add_exposure(f, exposure, settings, de_minimis=False)
            confidence = 0.80
            safe = [Action.SEND_WARNING]
    else:
        f.add("Unrecognised alert type: defaulting to human review", 60)
        confidence = 0.50
        safe = []

    # ---- account context (applies to every alert type) -----------------------
    confirmed = int(history.get("human_confirmed", 0))
    if confirmed:
        f.add(f"{confirmed} earlier case(s) on this account were confirmed by a human reviewer", min(20, 8 * confirmed))
    repeats = int(history.get("same_type_1h", 0))
    if repeats >= 3:
        f.add(f"{repeats} alerts of the same type on this account in the last hour", 8)
    if int(account.get("kyc_level", 2)) <= 1:
        f.add("Account has basic KYC only", 6)
    if int(profile.get("age_days", 365)) < 7:
        f.add("Account was opened less than 7 days ago", 6)

    score = max(1, min(99, f.total))
    severity = severity_for(score)
    if clearable and score < 25:
        safe = [Action.CLEAR_FALSE_POSITIVE] + safe

    if severity == Severity.CRITICAL:
        recommended = Action.FREEZE_ACCOUNT
    elif severity == Severity.HIGH or not safe:
        recommended = human_action
    else:
        recommended = safe[0]
    allowed = safe if severity in (Severity.LOW, Severity.MEDIUM) else []

    drivers = [i["label"] for i in sorted(f.items, key=lambda i: -i["delta"]) if i["delta"] > 0][:3]
    mitigations = [i["label"] for i in f.items if i["delta"] < 0]
    rationale = (
        f"Rule engine scored this {score}/100 ({severity}) with {confidence:.0%} confidence. "
        f"Main drivers: {'; '.join(drivers) or 'none'}."
    )
    if mitigations:
        rationale += f" Mitigating: {'; '.join(mitigations)}."

    return {
        "risk_score": score,
        "severity": str(severity),
        "confidence": round(confidence, 2),
        "recommended_action": str(recommended),
        "allowed_auto_actions": [str(a) for a in allowed],
        "interim_action": str(interim) if interim in SAFE_AUTONOMOUS_ACTIONS else None,
        "human_action": str(human_action),
        "factors": f.items,
        "rationale": rationale,
        "source": "rules",
        "model_disagreement": False,
    }


def merge_with_llm(rules: Assessment, llm: dict | None) -> Assessment:
    """Fold the LLM's opinion into the rule baseline, conservatively.

    * risk_score  = max(rules, llm)   -> the model can only raise risk
    * confidence  = min(rules, llm)   -> the model can only lower confidence
    * action      = the model's pick only if the rule engine already allows it
    """
    if not llm:
        return rules
    merged = dict(rules)
    try:
        llm_score = max(0, min(100, int(round(float(llm.get("risk_score", rules["risk_score"]))))))
        llm_conf = max(0.0, min(1.0, float(llm.get("confidence", rules["confidence"]))))
    except (TypeError, ValueError):
        return rules

    score = max(int(rules["risk_score"]), llm_score)
    confidence = round(min(float(rules["confidence"]), llm_conf), 2)
    severity = severity_for(score)
    factors = list(rules["factors"])
    if score > rules["risk_score"]:
        factors.append({"label": "LLM analyst raised the risk estimate", "delta": score - int(rules["risk_score"])})

    proposed = str(llm.get("recommended_action") or "")
    if severity in (Severity.HIGH, Severity.CRITICAL):
        allowed: list[str] = []
        recommended = str(Action.FREEZE_ACCOUNT) if severity == Severity.CRITICAL else rules["human_action"]
        if proposed == Action.FREEZE_ACCOUNT:
            recommended = str(Action.FREEZE_ACCOUNT)
    else:
        allowed = list(rules["allowed_auto_actions"])
        recommended = proposed if proposed in allowed else rules["recommended_action"]

    rule_rank = SEVERITY_RANK[Severity(rules["severity"])]
    llm_rank = SEVERITY_RANK[severity_for(llm_score)]
    rationale = str(llm.get("rationale") or "").strip()[:900] or rules["rationale"]

    merged.update(
        risk_score=score,
        severity=str(severity),
        confidence=confidence,
        recommended_action=recommended,
        allowed_auto_actions=allowed,
        factors=factors,
        rationale=rationale,
        source="llm+rules",
        model_disagreement=abs(llm_rank - rule_rank) >= 2,
        llm_view={"risk_score": llm_score, "confidence": round(llm_conf, 2), "recommended_action": proposed},
        trader_message=str(llm.get("trader_message") or "").strip()[:300],
    )
    return merged
