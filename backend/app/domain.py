"""Shared vocabulary for the whole platform.

Every other module imports its enums from here so that the detectors, the agent,
the policy layer, the stores and the API all agree on the same strings.

GUARDRAIL: `SAFE_AUTONOMOUS_ACTIONS` is the complete list of things the agent may
do without a human. Adding a restrictive action to it is a policy change and is
blocked by the AI review guardrail (see scripts/ai_review.py, rule TG-SAFE-01).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum


class AlertType(StrEnum):
    WASH_TRADING = "WASH_TRADING"
    LEVERAGE_SPIKE = "LEVERAGE_SPIKE"
    GEO_VELOCITY = "GEO_VELOCITY"
    API_ABUSE = "API_ABUSE"
    SPOOFING = "SPOOFING"
    RAPID_FUND_MOVEMENT = "RAPID_FUND_MOVEMENT"


class Action(StrEnum):
    CLEAR_FALSE_POSITIVE = "CLEAR_FALSE_POSITIVE"
    SEND_WARNING = "SEND_WARNING"
    APPLY_RATE_LIMIT = "APPLY_RATE_LIMIT"
    REQUIRE_STEP_UP_AUTH = "REQUIRE_STEP_UP_AUTH"
    RESTRICT_ACCOUNT = "RESTRICT_ACCOUNT"
    FREEZE_ACCOUNT = "FREEZE_ACCOUNT"


# The only actions the agent may execute on its own. All of them are reversible
# and none of them blocks a customer from their funds.
SAFE_AUTONOMOUS_ACTIONS = frozenset(
    {
        Action.CLEAR_FALSE_POSITIVE,
        Action.SEND_WARNING,
        Action.APPLY_RATE_LIMIT,
        Action.REQUIRE_STEP_UP_AUTH,
        Action.FREEZE_ACCOUNT,
    }
)

# Actions that always require a named human reviewer.
HUMAN_ONLY_ACTIONS = frozenset({Action.RESTRICT_ACCOUNT, Action.FREEZE_ACCOUNT})


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}


def severity_for(score: int) -> Severity:
    """Map a 0-100 risk score to a severity band."""
    if score >= 80:
        return Severity.CRITICAL
    if score >= 60:
        return Severity.HIGH
    if score >= 30:
        return Severity.MEDIUM
    return Severity.LOW


class Route(StrEnum):
    AUTO = "auto"
    ESCALATE = "escalate"


class CaseStatus(StrEnum):
    AUTO_RESOLVED = "auto_resolved"
    PENDING_REVIEW = "pending_review"
    HUMAN_RESOLVED = "human_resolved"
    EXPIRED = "expired"


class HumanDecision(StrEnum):
    APPROVE = "approve"
    FREEZE = "freeze"
    DISMISS = "dismiss"


class EscalationReason(StrEnum):
    SEVERITY_HIGH = "SEVERITY_HIGH"
    EXPOSURE_OVER_THRESHOLD = "EXPOSURE_OVER_THRESHOLD"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    HUMAN_ONLY_ACTION = "HUMAN_ONLY_ACTION"
    RESTRICTED_JURISDICTION = "RESTRICTED_JURISDICTION"
    PRECEDENT_FREEZE = "PRECEDENT_FREEZE"
    MODEL_DISAGREEMENT = "MODEL_DISAGREEMENT"


ESCALATION_TEXT = {
    EscalationReason.SEVERITY_HIGH: "Severity is high or critical",
    EscalationReason.EXPOSURE_OVER_THRESHOLD: "Financial exposure exceeds the autonomous limit",
    EscalationReason.LOW_CONFIDENCE: "Agent confidence is below the autonomy floor",
    EscalationReason.HUMAN_ONLY_ACTION: "Recommended action needs a named human approver",
    EscalationReason.RESTRICTED_JURISDICTION: "Restricted jurisdiction involved",
    EscalationReason.PRECEDENT_FREEZE: "A human froze the account in a near-identical past case",
    EscalationReason.MODEL_DISAGREEMENT: "LLM and rule engine disagree by two or more severity bands",
}

ALERT_LABELS = {
    AlertType.WASH_TRADING: "Wash trading",
    AlertType.LEVERAGE_SPIKE: "Leverage spike",
    AlertType.GEO_VELOCITY: "Multi-jurisdiction login",
    AlertType.API_ABUSE: "API abuse",
    AlertType.SPOOFING: "Spoofing / layering",
    AlertType.RAPID_FUND_MOVEMENT: "Rapid fund movement",
}

ACTION_LABELS = {
    Action.CLEAR_FALSE_POSITIVE: "Clear as false positive",
    Action.SEND_WARNING: "Send automated warning",
    Action.APPLY_RATE_LIMIT: "Apply temporary rate limit",
    Action.REQUIRE_STEP_UP_AUTH: "Require step-up authentication",
    Action.RESTRICT_ACCOUNT: "Restrict account",
    Action.FREEZE_ACCOUNT: "Freeze account",
}

# Bus channel / queue names (Redis keys).
EVENTS_CHANNEL = "tg:events"
CONTROL_CHANNEL = "tg:control"
ALERT_QUEUE = "tg:alerts"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(ts: float | datetime | None = None) -> str:
    """ISO-8601 UTC string from an epoch float, a datetime, or 'now'."""
    if ts is None:
        dt = utcnow()
    elif isinstance(ts, datetime):
        dt = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    else:
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
