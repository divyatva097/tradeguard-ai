"""Helpers shared by the Postgres store and the in-memory store."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Scalar columns of the `cases` table (also the shape of a case in list views).
CASE_FIELDS = [
    "id", "alert_type", "account_id", "severity", "risk_score", "confidence", "exposure_usd",
    "status", "route", "action", "recommended_action", "interim_action", "summary", "rationale",
    "escalation_reasons", "learned", "assessment_source", "detected_at", "decided_at", "triage_ms",
    "resolved_at", "resolved_by", "human_decision", "note", "slack_channel", "slack_ts",
]

# Everything else about a case lives in one JSONB `detail` column.
CASE_DETAIL_FIELDS = [
    "alert_id", "variant", "event_ids", "evidence", "context", "rules", "precedents", "factors",
    "features", "trace", "llm", "overridden_reasons", "learned_detail", "trader_message",
]


def case_summary(case: dict) -> dict:
    """Light projection used in lists and live events (no trace / evidence)."""
    out = {key: case.get(key) for key in CASE_FIELDS}
    out["variant"] = case.get("variant")
    return out


def _clean(value: Any) -> Any:
    """Normalise a value so it hashes identically before and after a JSONB round trip."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        rounded = round(value, 6)
        return int(rounded) if rounded == int(rounded) else rounded
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(v) for v in value]
    return str(value)


def canonical(value: Any) -> str:
    return json.dumps(_clean(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def audit_hash(
    prev_hash: str | None,
    ts: datetime,
    case_id: str | None,
    account_id: str | None,
    actor: str,
    event: str,
    detail: Any,
) -> str:
    """SHA-256 link of the tamper-evident audit chain."""
    micros = (ts.astimezone(timezone.utc) - _EPOCH) // timedelta(microseconds=1)
    payload = "|".join(
        [prev_hash or "GENESIS", str(micros), case_id or "", account_id or "", actor, event, canonical(detail)]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_chain(rows: list[dict]) -> dict:
    """Check hash links over rows ordered by id ascending. Each row needs a datetime `ts`."""
    broken_at = None
    for index, row in enumerate(rows):
        expected = audit_hash(
            row.get("prev_hash"), row["ts"], row.get("case_id"), row.get("account_id"),
            row["actor"], row["event"], row.get("detail") or {},
        )
        linked = index == 0 or row.get("prev_hash") == rows[index - 1].get("hash")
        if expected != row.get("hash") or not linked:
            broken_at = row.get("id")
            break
    return {
        "checked": len(rows),
        "valid": broken_at is None,
        "broken_at": broken_at,
        "first_id": rows[0].get("id") if rows else None,
        "last_id": rows[-1].get("id") if rows else None,
    }


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (same definition as Postgres percentile_cont)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[int(position)])
    return float(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower))
