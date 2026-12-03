"""In-memory store.

Used by unit tests, by the eval harness, and as a zero-infrastructure fallback
when DATABASE_URL is not set (handy for a first local run). It mirrors the
Postgres store method-for-method, including the hash-chained audit log and the
cosine-similarity memory search.
"""
from __future__ import annotations

import copy
from datetime import timedelta
from typing import Any

from app.agent.features import cosine
from app.domain import CaseStatus, Route, iso, parse_iso, utcnow
from app.store.base import _clean, audit_hash, case_summary, percentile, verify_chain


class MemoryStore:
    kind = "memory"

    def __init__(self) -> None:
        self._accounts: dict[str, dict] = {}
        self._cases: dict[str, dict] = {}
        self._audit: list[dict] = []
        self._memory: list[dict] = []
        self._audit_seq = 0
        self._memory_seq = 0

    async def init(self) -> None:
        return None

    async def close(self) -> None:
        return None

    # ------------------------------------------------------------ accounts
    async def upsert_accounts(self, accounts: list[dict]) -> None:
        for account in accounts:
            existing = self._accounts.get(account["id"])
            record = copy.deepcopy(account)
            if existing:  # keep enforcement state across re-seeding
                record["status"] = existing.get("status", "active")
                record["flags"] = existing.get("flags", {})
            record.setdefault("status", "active")
            record.setdefault("flags", {})
            self._accounts[record["id"]] = record

    async def get_account(self, account_id: str) -> dict | None:
        account = self._accounts.get(account_id)
        return copy.deepcopy(account) if account else None

    async def list_accounts(self) -> list[dict]:
        return [copy.deepcopy(a) for a in sorted(self._accounts.values(), key=lambda a: a["id"])]

    async def update_account(self, account_id: str, status: str, flags: dict) -> dict | None:
        account = self._accounts.get(account_id)
        if not account:
            return None
        account["status"] = status
        account["flags"] = copy.deepcopy(flags)
        account["updated_at"] = iso()
        return copy.deepcopy(account)

    async def account_history(self, account_id: str, alert_type: str, as_of: str) -> dict:
        now = parse_iso(as_of)
        mine = [c for c in self._cases.values() if c["account_id"] == account_id and parse_iso(c["detected_at"]) <= now]
        return {
            "total_cases": len(mine),
            "cases_24h": sum(1 for c in mine if parse_iso(c["detected_at"]) > now - timedelta(hours=24)),
            "same_type_1h": sum(
                1
                for c in mine
                if c["alert_type"] == alert_type and parse_iso(c["detected_at"]) > now - timedelta(hours=1)
            ),
            "human_confirmed": sum(1 for c in mine if c.get("human_decision") in ("approve", "freeze")),
            "human_dismissed": sum(1 for c in mine if c.get("human_decision") == "dismiss"),
        }

    # --------------------------------------------------------------- cases
    async def insert_case(self, case: dict) -> None:
        self._cases.setdefault(case["id"], copy.deepcopy(case))

    async def get_case(self, case_id: str) -> dict | None:
        case = self._cases.get(case_id)
        return copy.deepcopy(case) if case else None

    async def list_cases(
        self,
        *,
        status: str | None = None,
        alert_type: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        rows = sorted(self._cases.values(), key=lambda c: c["detected_at"], reverse=True)
        if status:
            rows = [c for c in rows if c["status"] == status]
        if alert_type:
            rows = [c for c in rows if c["alert_type"] == alert_type]
        if q:
            needle = q.lower()
            rows = [
                c
                for c in rows
                if any(
                    needle in str(c.get(k) or "").lower()
                    for k in ("id", "account_id", "summary", "alert_type", "action", "severity")
                )
            ]
        return {"total": len(rows), "items": [case_summary(c) for c in rows[offset : offset + limit]]}

    async def resolve_case(
        self, case_id: str, *, action: str, human_decision: str, resolved_by: str, note: str | None, resolved_at: str
    ) -> dict | None:
        case = self._cases.get(case_id)
        if not case or case["status"] != CaseStatus.PENDING_REVIEW:
            return None
        case.update(
            status=str(CaseStatus.HUMAN_RESOLVED),
            action=action,
            human_decision=human_decision,
            resolved_by=resolved_by,
            note=note,
            resolved_at=resolved_at,
        )
        return copy.deepcopy(case)

    async def expire_cases(self, decided_before: str, resolved_at: str) -> list[dict]:
        cutoff = parse_iso(decided_before)
        expired = []
        for case in self._cases.values():
            if case["status"] == CaseStatus.PENDING_REVIEW and parse_iso(case["decided_at"]) < cutoff:
                case.update(status=str(CaseStatus.EXPIRED), resolved_at=resolved_at, resolved_by="system")
                expired.append(copy.deepcopy(case))
        return expired

    async def patch_case(
        self,
        case_id: str,
        *,
        slack_channel: str | None = None,
        slack_ts: str | None = None,
        trace: list | None = None,
    ) -> None:
        case = self._cases.get(case_id)
        if not case:
            return
        if slack_channel is not None:
            case["slack_channel"] = slack_channel
        if slack_ts is not None:
            case["slack_ts"] = slack_ts
        if trace is not None:
            case["trace"] = copy.deepcopy(trace)

    async def count_pending(self) -> int:
        return sum(1 for c in self._cases.values() if c["status"] == CaseStatus.PENDING_REVIEW)

    # --------------------------------------------------------------- audit
    async def append_audit(
        self, *, case_id: str | None, account_id: str | None, actor: str, event: str, detail: dict
    ) -> dict:
        ts = utcnow()
        prev_hash = self._audit[-1]["hash"] if self._audit else None
        cleaned = _clean(detail)
        self._audit_seq += 1
        row = {
            "id": self._audit_seq,
            "ts": ts,
            "case_id": case_id,
            "account_id": account_id,
            "actor": actor,
            "event": event,
            "detail": cleaned,
            "prev_hash": prev_hash,
            "hash": audit_hash(prev_hash, ts, case_id, account_id, actor, event, cleaned),
        }
        self._audit.append(row)
        return {**row, "ts": iso(ts)}

    async def list_audit(
        self, *, case_id: str | None = None, q: str | None = None, limit: int = 100, offset: int = 0
    ) -> dict:
        rows = list(reversed(self._audit))
        if case_id:
            rows = [r for r in rows if r["case_id"] == case_id]
        if q:
            needle = q.lower()
            rows = [
                r
                for r in rows
                if needle in f"{r['event']} {r['actor']} {r['case_id']} {r['account_id']} {r['detail']}".lower()
            ]
        return {"total": len(rows), "items": [{**r, "ts": iso(r["ts"])} for r in rows[offset : offset + limit]]}

    async def verify_audit_chain(self, limit: int = 500) -> dict:
        return verify_chain(self._audit[-limit:])

    # -------------------------------------------------------------- memory
    async def add_memory(self, memory: dict) -> dict:
        self._memory_seq += 1
        record = copy.deepcopy(memory)
        record["id"] = self._memory_seq
        record.setdefault("created_at", iso())
        self._memory.append(record)
        return {k: v for k, v in record.items() if k != "embedding"}

    async def search_memory(self, embedding: list[float], alert_type: str, k: int = 5) -> list[dict]:
        scored = []
        for record in self._memory:
            if record["alert_type"] != alert_type:
                continue
            item = {key: value for key, value in record.items() if key not in ("embedding", "features")}
            item["similarity"] = round(cosine(embedding, record["embedding"]), 4)
            scored.append(item)
        scored.sort(key=lambda item: item["similarity"], reverse=True)
        return scored[:k]

    async def list_memory(self, limit: int = 50) -> list[dict]:
        rows = sorted(self._memory, key=lambda r: r["id"], reverse=True)[:limit]
        return [{k: v for k, v in r.items() if k not in ("embedding", "features")} for r in rows]

    # --------------------------------------------------------------- stats
    async def stats(self) -> dict:
        cases = list(self._cases.values())
        total = len(cases)
        auto = sum(1 for c in cases if c["status"] == CaseStatus.AUTO_RESOLVED)
        recent = sorted(cases, key=lambda c: c["detected_at"], reverse=True)[:500]
        latencies = [float(c["triage_ms"]) for c in recent]
        human = [c for c in cases if c["status"] == CaseStatus.HUMAN_RESOLVED and c.get("resolved_at")]
        response = [
            (parse_iso(c["resolved_at"]) - parse_iso(c["decided_at"])).total_seconds() for c in human
        ]
        by_type: dict[str, dict[str, Any]] = {}
        for c in cases:
            row = by_type.setdefault(c["alert_type"], {"alert_type": c["alert_type"], "total": 0, "auto": 0, "escalated": 0})
            row["total"] += 1
            row["auto" if c["route"] == Route.AUTO else "escalated"] += 1
        now = utcnow().replace(second=0, microsecond=0)
        buckets: dict[str, dict[str, Any]] = {}
        for c in cases:
            minute = parse_iso(c["detected_at"]).replace(second=0, microsecond=0)
            if minute <= now - timedelta(minutes=30):
                continue
            row = buckets.setdefault(iso(minute), {"t": iso(minute), "auto": 0, "escalated": 0})
            row["auto" if c["route"] == Route.AUTO else "escalated"] += 1
        return {
            "total": total,
            "auto_resolved": auto,
            "pending_review": sum(1 for c in cases if c["status"] == CaseStatus.PENDING_REVIEW),
            "human_resolved": len(human),
            "expired": sum(1 for c in cases if c["status"] == CaseStatus.EXPIRED),
            "learned_auto": sum(1 for c in cases if c.get("learned") == "dismissal"),
            "llm_assessed": sum(1 for c in cases if c.get("assessment_source") != "rules"),
            "auto_rate": round(auto / total, 4) if total else 0.0,
            "triage_ms": {
                "p50": round(percentile(latencies, 0.5), 1),
                "p95": round(percentile(latencies, 0.95), 1),
                "avg": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            },
            "human_response_s": {
                "avg": round(sum(response) / len(response), 1) if response else 0.0,
                "count": len(response),
            },
            "by_type": sorted(by_type.values(), key=lambda r: r["total"], reverse=True),
            "timeline": [buckets[key] for key in sorted(buckets)],
            "memory_count": len(self._memory),
        }

    # --------------------------------------------------------------- prune
    async def prune(self, max_cases: int, max_audit: int) -> dict:
        ordered = sorted(self._cases.values(), key=lambda c: c["detected_at"], reverse=True)
        removed = 0
        for case in ordered[max_cases:]:
            if case["status"] != CaseStatus.PENDING_REVIEW:
                del self._cases[case["id"]]
                removed += 1
        audit_removed = max(0, len(self._audit) - max_audit)
        if audit_removed:
            self._audit = self._audit[audit_removed:]
        return {"cases": removed, "audit": audit_removed}
