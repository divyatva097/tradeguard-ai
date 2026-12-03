"""Autonomy policy: the deterministic gate between "assess" and "act".

This is the single place that decides whether the agent may act on its own
(the 80% layer) or must pause for a human (the 20% layer). It is plain code,
not a prompt, so it can be reviewed, tested and replayed by the eval harness.

Escalate when ANY of these holds:
  * severity is high or critical
  * financial exposure >= EXPOSURE_ESCALATION_USD
  * confidence < CONFIDENCE_FLOOR
  * the recommended action is not in SAFE_AUTONOMOUS_ACTIONS
  * a restricted jurisdiction is involved
  * the LLM and the rule engine disagree by two or more severity bands
  * a human froze the account in a near-identical past case

Learning from humans (bounded): if humans dismissed at least
PRECEDENT_MIN_DISMISSALS near-identical cases and the only reasons to escalate
are low confidence and/or the exposure threshold, the agent may clear the alert
itself, never for high/critical severity and never above the hard cap.
"""
from __future__ import annotations

from typing import Any

from app.domain import (
    ESCALATION_TEXT,
    SAFE_AUTONOMOUS_ACTIONS,
    Action,
    EscalationReason,
    HumanDecision,
    Route,
    Severity,
)

Decision = dict[str, Any]

_LEARNABLE = {EscalationReason.LOW_CONFIDENCE, EscalationReason.EXPOSURE_OVER_THRESHOLD}


def _reason(code: EscalationReason) -> dict[str, str]:
    return {"code": str(code), "text": ESCALATION_TEXT[code]}


def decide(alert: dict, assessment: dict, precedents: list[dict], settings: Any) -> Decision:
    severity = assessment["severity"]
    confidence = float(assessment["confidence"])
    exposure = float(alert.get("exposure_usd") or 0.0)
    recommended = assessment["recommended_action"]
    allowed = set(assessment.get("allowed_auto_actions") or [])

    codes: list[EscalationReason] = []
    if severity in (Severity.HIGH, Severity.CRITICAL):
        codes.append(EscalationReason.SEVERITY_HIGH)
    if exposure >= settings.exposure_escalation_usd:
        codes.append(EscalationReason.EXPOSURE_OVER_THRESHOLD)
    if confidence < settings.confidence_floor:
        codes.append(EscalationReason.LOW_CONFIDENCE)
    if recommended not in SAFE_AUTONOMOUS_ACTIONS or recommended not in allowed:
        codes.append(EscalationReason.HUMAN_ONLY_ACTION)
    if alert.get("evidence", {}).get("restricted"):
        codes.append(EscalationReason.RESTRICTED_JURISDICTION)
    if assessment.get("model_disagreement"):
        codes.append(EscalationReason.MODEL_DISAGREEMENT)

    strong = [p for p in precedents if float(p.get("similarity", 0.0)) >= settings.precedent_strong_similarity]
    learned: dict[str, Any] | None = None

    frozen = [p for p in strong if p.get("human_decision") == HumanDecision.FREEZE]
    if frozen:
        codes.append(EscalationReason.PRECEDENT_FREEZE)
        recommended = str(Action.FREEZE_ACCOUNT)
        learned = {"kind": "escalation", "precedent_ids": [p.get("id") for p in frozen]}
    elif codes:
        dismissals = [p for p in strong if p.get("human_decision") == HumanDecision.DISMISS]
        others = [p for p in strong if p.get("human_decision") != HumanDecision.DISMISS]
        ceiling = 1.25 * max((float(p.get("exposure_usd") or 0.0) for p in dismissals), default=0.0)
        if (
            set(codes) <= _LEARNABLE
            and not others
            and len(dismissals) >= settings.precedent_min_dismissals
            and severity in (Severity.LOW, Severity.MEDIUM)
            and exposure <= ceiling + 0.01
            and exposure < settings.exposure_hard_cap_usd
        ):
            return {
                "route": str(Route.AUTO),
                "action": str(Action.CLEAR_FALSE_POSITIVE),
                "recommended_action": str(Action.CLEAR_FALSE_POSITIVE),
                "interim_action": None,
                "reasons": [],
                "overridden_reasons": [_reason(c) for c in codes],
                "learned": {
                    "kind": "dismissal",
                    "precedent_ids": [p.get("id") for p in dismissals],
                    "count": len(dismissals),
                },
            }

    if codes:
        contain = severity in (Severity.HIGH, Severity.CRITICAL)
        interim = assessment.get("interim_action") if contain else None
        if interim not in SAFE_AUTONOMOUS_ACTIONS:
            interim = None
        return {
            "route": str(Route.ESCALATE),
            "action": None,
            "recommended_action": recommended,
            "interim_action": interim,
            "reasons": [_reason(c) for c in codes],
            "overridden_reasons": [],
            "learned": learned,
        }

    return {
        "route": str(Route.AUTO),
        "action": recommended,
        "recommended_action": recommended,
        "interim_action": None,
        "reasons": [],
        "overridden_reasons": [],
        "learned": None,
    }
