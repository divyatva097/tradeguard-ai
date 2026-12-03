"""PostgreSQL + pgvector store (asyncpg, plain SQL).

All SQL lives in the `SQL` dict below so it can be reviewed in one place and
checked by tests (tests/test_sql_statements.py prepares every statement against
a real Postgres in CI). JSONB values are passed as text and cast in SQL, and the
embedding is passed in pgvector's text format, so no custom codecs are needed
and the store works through connection poolers (Supabase, PgBouncer).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from app.agent.features import vector_literal
from app.domain import iso, parse_iso, utcnow
from app.store.base import CASE_DETAIL_FIELDS, CASE_FIELDS, audit_hash, canonical, verify_chain

log = logging.getLogger("tradeguard.store")

_CASE_COLS = ", ".join(CASE_FIELDS)
_ACCOUNT_COLS = "id, owner_id, name, tier, kyc_level, home_country, status, flags, profile, created_at, updated_at"
_AUDIT_COLS = "id, ts, case_id, account_id, actor, event, detail, prev_hash, hash"
_MEMORY_COLS = (
    "id, case_id, alert_type, variant, account_id, human_decision, action_taken, "
    "exposure_usd, summary, note, decided_by, created_at"
)
_CASE_TS = ("detected_at", "decided_at", "resolved_at")
_CASE_JSON = ("escalation_reasons", "detail")


def _insert_case_sql() -> str:
    columns = CASE_FIELDS + ["detail"]
    placeholders = [f"${i}::jsonb" if col in _CASE_JSON else f"${i}" for i, col in enumerate(columns, 1)]
    return (
        f"INSERT INTO cases ({', '.join(columns)}) VALUES ({', '.join(placeholders)}) "
        "ON CONFLICT (id) DO NOTHING"
    )


SQL: dict[str, str] = {
    "upsert_account": """
        INSERT INTO accounts (id, owner_id, name, tier, kyc_level, home_country, status, flags, profile)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9::jsonb)
        ON CONFLICT (id) DO UPDATE SET
            owner_id = EXCLUDED.owner_id, name = EXCLUDED.name, tier = EXCLUDED.tier,
            kyc_level = EXCLUDED.kyc_level, home_country = EXCLUDED.home_country,
            profile = EXCLUDED.profile, updated_at = now()
    """,
    "get_account": f"SELECT {_ACCOUNT_COLS} FROM accounts WHERE id = $1",
    "list_accounts": f"SELECT {_ACCOUNT_COLS} FROM accounts ORDER BY id",
    "update_account": f"""
        UPDATE accounts SET status = $2, flags = $3::jsonb, updated_at = now()
        WHERE id = $1 RETURNING {_ACCOUNT_COLS}
    """,
    "account_history": """
        SELECT count(*) AS total_cases,
               count(*) FILTER (WHERE detected_at > $3::timestamptz - interval '24 hours') AS cases_24h,
               count(*) FILTER (WHERE alert_type = $2
                                AND detected_at > $3::timestamptz - interval '1 hour') AS same_type_1h,
               count(*) FILTER (WHERE human_decision IN ('approve', 'freeze')) AS human_confirmed,
               count(*) FILTER (WHERE human_decision = 'dismiss') AS human_dismissed
        FROM cases
        WHERE account_id = $1 AND detected_at <= $3::timestamptz
    """,
    "insert_case": _insert_case_sql(),
    "get_case": f"SELECT {_CASE_COLS}, detail FROM cases WHERE id = $1",
    "list_cases": f"""
        SELECT {_CASE_COLS}, detail->>'variant' AS variant, count(*) OVER() AS _total
        FROM cases
        WHERE ($1::text IS NULL OR status = $1::text)
          AND ($2::text IS NULL OR alert_type = $2::text)
          AND ($3::text IS NULL OR id ILIKE $3::text OR account_id ILIKE $3::text OR summary ILIKE $3::text
               OR alert_type ILIKE $3::text OR coalesce(action, '') ILIKE $3::text OR severity ILIKE $3::text)
        ORDER BY detected_at DESC
        LIMIT $4 OFFSET $5
    """,
    "resolve_case": f"""
        UPDATE cases
        SET status = 'human_resolved', action = $2, human_decision = $3, resolved_by = $4, note = $5, resolved_at = $6
        WHERE id = $1 AND status = 'pending_review'
        RETURNING {_CASE_COLS}, detail
    """,
    "expire_cases": f"""
        UPDATE cases
        SET status = 'expired', resolved_at = $2, resolved_by = 'system'
        WHERE status = 'pending_review' AND decided_at < $1
        RETURNING {_CASE_COLS}, detail
    """,
    "patch_case": """
        UPDATE cases
        SET slack_channel = coalesce($2::text, slack_channel),
            slack_ts = coalesce($3::text, slack_ts),
            detail = CASE WHEN $4::text IS NULL THEN detail
                          ELSE jsonb_set(detail, '{trace}', $4::text::jsonb) END
        WHERE id = $1
    """,
    "count_pending": "SELECT count(*) FROM cases WHERE status = 'pending_review'",
    "audit_lock": "SELECT pg_advisory_xact_lock(7241001)",
    "audit_last_hash": "SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1",
    "audit_insert": """
        INSERT INTO audit_log (ts, case_id, account_id, actor, event, detail, prev_hash, hash)
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8)
        RETURNING id
    """,
    "list_audit": f"""
        SELECT {_AUDIT_COLS}, count(*) OVER() AS _total
        FROM audit_log
        WHERE ($1::text IS NULL OR case_id = $1::text)
          AND ($2::text IS NULL OR event ILIKE $2::text OR actor ILIKE $2::text
               OR coalesce(case_id, '') ILIKE $2::text OR coalesce(account_id, '') ILIKE $2::text
               OR detail::text ILIKE $2::text)
        ORDER BY id DESC
        LIMIT $3 OFFSET $4
    """,
    "audit_tail": f"""
        SELECT {_AUDIT_COLS} FROM (SELECT * FROM audit_log ORDER BY id DESC LIMIT $1) recent ORDER BY id ASC
    """,
    "add_memory": """
        INSERT INTO decision_memory (case_id, alert_type, variant, account_id, human_decision, action_taken,
                                     exposure_usd, summary, note, decided_by, features, embedding, created_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12::text::vector, $13)
        RETURNING id
    """,
    "search_memory": f"""
        SELECT {_MEMORY_COLS}, 1 - (embedding <=> $1::text::vector) AS similarity
        FROM decision_memory
        WHERE alert_type = $2
        ORDER BY embedding <=> $1::text::vector
        LIMIT $3
    """,
    "list_memory": f"SELECT {_MEMORY_COLS} FROM decision_memory ORDER BY id DESC LIMIT $1",
    "stats_totals": """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE status = 'auto_resolved') AS auto_resolved,
               count(*) FILTER (WHERE status = 'pending_review') AS pending_review,
               count(*) FILTER (WHERE status = 'human_resolved') AS human_resolved,
               count(*) FILTER (WHERE status = 'expired') AS expired,
               count(*) FILTER (WHERE learned = 'dismissal') AS learned_auto,
               count(*) FILTER (WHERE assessment_source <> 'rules') AS llm_assessed
        FROM cases
    """,
    "stats_latency": """
        SELECT coalesce(percentile_cont(0.5) WITHIN GROUP (ORDER BY triage_ms), 0)::float8 AS p50,
               coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY triage_ms), 0)::float8 AS p95,
               coalesce(avg(triage_ms), 0)::float8 AS avg
        FROM (SELECT triage_ms FROM cases ORDER BY detected_at DESC LIMIT 500) recent
    """,
    "stats_human": """
        SELECT coalesce(avg(extract(epoch FROM (resolved_at - decided_at))), 0)::float8 AS avg, count(*) AS count
        FROM cases
        WHERE status = 'human_resolved' AND resolved_at IS NOT NULL
    """,
    "stats_by_type": """
        SELECT alert_type, count(*) AS total,
               count(*) FILTER (WHERE route = 'auto') AS auto,
               count(*) FILTER (WHERE route = 'escalate') AS escalated
        FROM cases GROUP BY alert_type ORDER BY total DESC
    """,
    "stats_timeline": """
        SELECT date_trunc('minute', detected_at) AS t,
               count(*) FILTER (WHERE route = 'auto') AS auto,
               count(*) FILTER (WHERE route = 'escalate') AS escalated
        FROM cases
        WHERE detected_at > date_trunc('minute', now()) - interval '30 minutes'
        GROUP BY 1 ORDER BY 1
    """,
    "stats_memory": "SELECT count(*) FROM decision_memory",
    "prune_cases": """
        DELETE FROM cases
        WHERE status <> 'pending_review'
          AND id IN (SELECT id FROM cases ORDER BY detected_at DESC OFFSET $1)
    """,
    "prune_audit": """
        DELETE FROM audit_log
        WHERE id < (SELECT coalesce(min(id), 0) FROM (SELECT id FROM audit_log ORDER BY id DESC LIMIT $1) keep)
    """,
}


def normalize_dsn(url: str) -> tuple[str, dict[str, Any]]:
    """Accept postgres://, postgresql:// and postgresql+asyncpg:// URLs from any host.

    asyncpg forwards unknown query parameters to the server as settings, which breaks
    with provider-specific extras (channel_binding, pgbouncer, ...). We keep only sslmode.
    """
    parts = urlsplit(url.strip())
    query = dict(parse_qsl(parts.query))
    kwargs: dict[str, Any] = {}
    sslmode = (query.get("sslmode") or query.get("ssl") or "").lower()
    if sslmode in ("true", "1"):
        sslmode = "require"
    if sslmode in ("disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
        kwargs["ssl"] = sslmode
    return urlunsplit(("postgresql", parts.netloc, parts.path, "", "")), kwargs


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _account(row: Any) -> dict:
    data = dict(row)
    data["flags"] = _loads(data.get("flags"), {})
    data["profile"] = _loads(data.get("profile"), {})
    for key in ("created_at", "updated_at"):
        if data.get(key) is not None:
            data[key] = iso(data[key])
    return data


def _case(row: Any) -> dict:
    data = dict(row)
    data.pop("_total", None)
    for key in _CASE_TS:
        if data.get(key) is not None:
            data[key] = iso(data[key])
    data["escalation_reasons"] = _loads(data.get("escalation_reasons"), [])
    if "detail" in data:
        data.update(_loads(data.pop("detail"), {}))
    return data


def _audit(row: Any, *, keep_datetime: bool = False) -> dict:
    data = dict(row)
    data.pop("_total", None)
    data["detail"] = _loads(data.get("detail"), {})
    if not keep_datetime:
        data["ts"] = iso(data["ts"])
    return data


def _memory(row: Any) -> dict:
    data = dict(row)
    if data.get("created_at") is not None:
        data["created_at"] = iso(data["created_at"])
    if data.get("similarity") is not None:
        data["similarity"] = round(float(data["similarity"]), 4)
    return data


class PostgresStore:
    kind = "postgres"

    def __init__(self, database_url: str, pool_max: int = 4) -> None:
        self._dsn, self._connect_kwargs = normalize_dsn(database_url)
        self._pool_max = pool_max
        self._pool: Any = None

    async def init(self) -> None:
        import asyncpg  # imported lazily so the core runs without it

        self._pool = await asyncpg.create_pool(
            dsn=self._dsn,
            min_size=1,
            max_size=self._pool_max,
            statement_cache_size=0,  # required behind transaction-mode poolers
            max_inactive_connection_lifetime=60,  # recycle idle connections before a pooler drops them
            command_timeout=30,
            **self._connect_kwargs,
        )
        schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                # Serialise schema creation when several services start at once.
                await conn.execute("SELECT pg_advisory_xact_lock(7241000)")
                try:
                    await conn.execute(schema)
                except Exception as exc:
                    raise RuntimeError(
                        "Could not apply the database schema. If the error mentions 'vector', enable the "
                        f"pgvector extension for this database first. Original error: {exc}"
                    ) from exc
        log.info("postgres store ready")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    # ------------------------------------------------------------ accounts
    async def upsert_accounts(self, accounts: list[dict]) -> None:
        rows = [
            (
                a["id"], a["owner_id"], a["name"], a["tier"], int(a["kyc_level"]), a["home_country"],
                a.get("status", "active"), json.dumps(a.get("flags", {})), json.dumps(a.get("profile", {})),
            )
            for a in accounts
        ]
        async with self._pool.acquire() as conn:
            await conn.executemany(SQL["upsert_account"], rows)

    async def get_account(self, account_id: str) -> dict | None:
        row = await self._pool.fetchrow(SQL["get_account"], account_id)
        return _account(row) if row else None

    async def list_accounts(self) -> list[dict]:
        return [_account(r) for r in await self._pool.fetch(SQL["list_accounts"])]

    async def update_account(self, account_id: str, status: str, flags: dict) -> dict | None:
        row = await self._pool.fetchrow(SQL["update_account"], account_id, str(status), json.dumps(flags))
        return _account(row) if row else None

    async def account_history(self, account_id: str, alert_type: str, as_of: str) -> dict:
        row = await self._pool.fetchrow(SQL["account_history"], account_id, str(alert_type), parse_iso(as_of))
        return {key: int(value) for key, value in dict(row).items()}

    # --------------------------------------------------------------- cases
    async def insert_case(self, case: dict) -> None:
        args: list[Any] = []
        for col in CASE_FIELDS:
            value = case.get(col)
            if col in _CASE_TS:
                value = parse_iso(value) if value else None
            elif col == "escalation_reasons":
                value = json.dumps(value or [])
            elif col in ("risk_score", "triage_ms"):
                value = int(value or 0)
            elif col in ("confidence", "exposure_usd"):
                value = float(value or 0.0)
            elif value is not None:
                value = str(value)
            args.append(value)
        detail = {key: case.get(key) for key in CASE_DETAIL_FIELDS}
        args.append(json.dumps(detail, default=str))
        await self._pool.execute(SQL["insert_case"], *args)

    async def get_case(self, case_id: str) -> dict | None:
        row = await self._pool.fetchrow(SQL["get_case"], case_id)
        return _case(row) if row else None

    async def list_cases(
        self,
        *,
        status: str | None = None,
        alert_type: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        pattern = f"%{q}%" if q else None
        rows = await self._pool.fetch(SQL["list_cases"], status, alert_type, pattern, int(limit), int(offset))
        total = int(rows[0]["_total"]) if rows else 0
        return {"total": total, "items": [_case(r) for r in rows]}

    async def resolve_case(
        self, case_id: str, *, action: str, human_decision: str, resolved_by: str, note: str | None, resolved_at: str
    ) -> dict | None:
        row = await self._pool.fetchrow(
            SQL["resolve_case"], case_id, str(action), str(human_decision), resolved_by, note, parse_iso(resolved_at)
        )
        return _case(row) if row else None

    async def expire_cases(self, decided_before: str, resolved_at: str) -> list[dict]:
        rows = await self._pool.fetch(SQL["expire_cases"], parse_iso(decided_before), parse_iso(resolved_at))
        return [_case(r) for r in rows]

    async def patch_case(
        self,
        case_id: str,
        *,
        slack_channel: str | None = None,
        slack_ts: str | None = None,
        trace: list | None = None,
    ) -> None:
        trace_json = json.dumps(trace, default=str) if trace is not None else None
        await self._pool.execute(SQL["patch_case"], case_id, slack_channel, slack_ts, trace_json)

    async def count_pending(self) -> int:
        return int(await self._pool.fetchval(SQL["count_pending"]))

    # --------------------------------------------------------------- audit
    async def append_audit(
        self, *, case_id: str | None, account_id: str | None, actor: str, event: str, detail: dict
    ) -> dict:
        ts = utcnow()
        detail_text = canonical(detail)
        cleaned = json.loads(detail_text)
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(SQL["audit_lock"])  # one writer at a time keeps the chain linear
                prev_hash = await conn.fetchval(SQL["audit_last_hash"])
                digest = audit_hash(prev_hash, ts, case_id, account_id, actor, event, cleaned)
                row_id = await conn.fetchval(
                    SQL["audit_insert"], ts, case_id, account_id, actor, event, detail_text, prev_hash, digest
                )
        return {
            "id": row_id, "ts": iso(ts), "case_id": case_id, "account_id": account_id, "actor": actor,
            "event": event, "detail": cleaned, "prev_hash": prev_hash, "hash": digest,
        }

    async def list_audit(
        self, *, case_id: str | None = None, q: str | None = None, limit: int = 100, offset: int = 0
    ) -> dict:
        pattern = f"%{q}%" if q else None
        rows = await self._pool.fetch(SQL["list_audit"], case_id, pattern, int(limit), int(offset))
        total = int(rows[0]["_total"]) if rows else 0
        return {"total": total, "items": [_audit(r) for r in rows]}

    async def verify_audit_chain(self, limit: int = 500) -> dict:
        rows = await self._pool.fetch(SQL["audit_tail"], int(limit))
        return verify_chain([_audit(r, keep_datetime=True) for r in rows])

    # -------------------------------------------------------------- memory
    async def add_memory(self, memory: dict) -> dict:
        created = parse_iso(memory["created_at"]) if memory.get("created_at") else utcnow()
        memory_id = await self._pool.fetchval(
            SQL["add_memory"],
            memory["case_id"], str(memory["alert_type"]), memory.get("variant"), memory["account_id"],
            str(memory["human_decision"]), str(memory["action_taken"]), float(memory.get("exposure_usd") or 0.0),
            memory["summary"], memory.get("note"), memory["decided_by"],
            json.dumps(memory.get("features", [])), vector_literal(memory["embedding"]), created,
        )
        out = {k: v for k, v in memory.items() if k != "embedding"}
        out["id"] = memory_id
        out["created_at"] = iso(created)
        return out

    async def search_memory(self, embedding: list[float], alert_type: str, k: int = 5) -> list[dict]:
        rows = await self._pool.fetch(SQL["search_memory"], vector_literal(embedding), str(alert_type), int(k))
        return [_memory(r) for r in rows]

    async def list_memory(self, limit: int = 50) -> list[dict]:
        return [_memory(r) for r in await self._pool.fetch(SQL["list_memory"], int(limit))]

    # --------------------------------------------------------------- stats
    async def stats(self) -> dict:
        async with self._pool.acquire() as conn:
            totals = dict(await conn.fetchrow(SQL["stats_totals"]))
            latency = dict(await conn.fetchrow(SQL["stats_latency"]))
            human = dict(await conn.fetchrow(SQL["stats_human"]))
            by_type = [dict(r) for r in await conn.fetch(SQL["stats_by_type"])]
            timeline = [dict(r) for r in await conn.fetch(SQL["stats_timeline"])]
            memory_count = await conn.fetchval(SQL["stats_memory"])
        total = int(totals["total"])
        auto = int(totals["auto_resolved"])
        return {
            **{key: int(value) for key, value in totals.items()},
            "auto_rate": round(auto / total, 4) if total else 0.0,
            "triage_ms": {key: round(float(value), 1) for key, value in latency.items()},
            "human_response_s": {"avg": round(float(human["avg"]), 1), "count": int(human["count"])},
            "by_type": [{**row, "total": int(row["total"]), "auto": int(row["auto"]),
                         "escalated": int(row["escalated"])} for row in by_type],
            "timeline": [{"t": iso(row["t"]), "auto": int(row["auto"]), "escalated": int(row["escalated"])}
                         for row in timeline],
            "memory_count": int(memory_count),
        }

    # --------------------------------------------------------------- prune
    async def prune(self, max_cases: int, max_audit: int) -> dict:
        cases = await self._pool.execute(SQL["prune_cases"], int(max_cases))
        audit = await self._pool.execute(SQL["prune_audit"], int(max_audit))
        return {"cases": int(cases.split()[-1]), "audit": int(audit.split()[-1])}
