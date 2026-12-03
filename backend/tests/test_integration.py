"""Integration tests against real infrastructure. Skipped unless these are set:

    TEST_DATABASE_URL=postgresql://tg:tg@localhost:5432/tradeguard   (must have pgvector)
    TEST_REDIS_URL=redis://localhost:6379/0

CI runs them with service containers (see .github/workflows/ci.yml). They prove that
the Postgres store behaves exactly like the in-memory store the evals use.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid

import pytest

from app.agent.actions import AgentDeps
from app.agent.features import embed
from app.agent.graph import TriageAgent
from app.agent.review import resolve_case
from app.config import Settings
from app.detection.engine import DetectionEngine
from app.domain import CaseStatus
from app.sim import patterns as P
from evals.scenarios import eval_accounts
from tests.conftest import replay, run

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
REDIS_URL = os.environ.get("TEST_REDIS_URL")
pytestmark = pytest.mark.integration


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")
def test_postgres_store_full_lifecycle() -> None:
    from app.store.postgres import PostgresStore

    suffix = uuid.uuid4().hex[:6].upper()
    accounts = {f"{key}-{suffix}": dict(value, id=f"{key}-{suffix}", owner_id=f"{value['owner_id']}-{suffix}")
                for key, value in eval_accounts().items()}
    m1, m2, r1 = f"M1-{suffix}", f"M2-{suffix}", f"R1-{suffix}"

    async def scenario() -> None:
        store = PostgresStore(DATABASE_URL, pool_max=3)
        await store.init()
        await store.init()  # idempotent
        try:
            settings = Settings(llm_mode="off")
            await store.upsert_accounts(list(accounts.values()))
            assert (await store.get_account(r1))["profile"]["device_ids"] == ["dev-r1", "dev-r1b"]
            assert any(a["id"] == r1 for a in await store.list_accounts())

            deps = AgentDeps(store=store, settings=settings)
            agent = TriageAgent(deps)
            engine = DetectionEngine(accounts, restricted_countries=settings.restricted_countries)

            async def triage(timeline: list, start: float) -> dict:
                (alert,) = replay(engine, timeline, start=start)
                alert["enqueued_at"] = time.time()
                return await agent.run(alert)

            auto = await triage(P.api_burst(r1, total_requests=300), time.time() - 9_000)
            assert auto["status"] == CaseStatus.AUTO_RESOLVED
            stored = await store.get_case(auto["id"])
            assert stored["trace"][0]["step"] == "gather_context" and stored["evidence"]["ratio_to_limit"] == 3.0
            assert stored["detected_at"] == auto["detected_at"] and stored["variant"] == "rate_limit_breach"
            assert (await store.get_account(r1))["status"] == "rate_limited"

            collusion = P.wash_trades(m1, m2, "BTCUSDT", 95_000.0, round_trips=6, notional_per_leg=5_000)
            first = await triage(collusion, time.time() - 8_000)
            assert first["status"] == CaseStatus.PENDING_REVIEW
            assert (await store.get_case(first["id"]))["trace"][-1]["step"] == "notify_human"
            pending_before = await store.count_pending()
            assert pending_before >= 1

            resolved = await resolve_case(deps, first["id"], "dismiss", actor="slack:U1", actor_name="@it")
            assert resolved["status"] == CaseStatus.HUMAN_RESOLVED and resolved["trace"][-1]["step"] == "learn"
            assert await store.resolve_case(first["id"], action="FREEZE_ACCOUNT", human_decision="freeze",
                                            resolved_by="x", note=None, resolved_at=resolved["resolved_at"]) is None

            # pgvector recall: the identical pattern comes back with similarity ~1.0
            hits = await store.search_memory(embed(resolved["features"]), "WASH_TRADING", k=3)
            assert hits and hits[0]["similarity"] > 0.99 and hits[0]["human_decision"] == "dismiss"
            assert await store.search_memory(embed(resolved["features"]), "SPOOFING", k=3) == []

            second = await triage(collusion, time.time() - 6_000)
            await resolve_case(deps, second["id"], "dismiss", actor="slack:U1", actor_name="@it")
            third = await triage(collusion, time.time() - 4_000)
            assert third["status"] == CaseStatus.AUTO_RESOLVED and third["learned"] == "dismissal"

            listed = await store.list_cases(q=m1, limit=10)
            assert listed["total"] == 3 and {c["id"] for c in listed["items"]} == {first["id"], second["id"], third["id"]}
            assert (await store.list_cases(status="auto_resolved", alert_type="API_ABUSE", q=r1))["total"] == 1
            history = await store.account_history(m1, "WASH_TRADING", third["decided_at"])
            assert history["human_dismissed"] == 2 and history["total_cases"] == 3

            audit = await store.list_audit(case_id=first["id"])
            assert {"ALERT_DETECTED", "ESCALATED", "HUMAN_DECISION", "MEMORY_WRITTEN"} <= {r["event"] for r in audit["items"]}
            assert (await store.list_audit(q="MEMORY_WRITTEN", limit=5))["total"] >= 2
            assert (await store.verify_audit_chain(200))["valid"] is True

            stats = await store.stats()
            assert stats["total"] >= 4 and 0 < stats["auto_rate"] <= 1 and stats["memory_count"] >= 2
            assert stats["triage_ms"]["p95"] >= stats["triage_ms"]["p50"] >= 0
            assert any(row["alert_type"] == "WASH_TRADING" for row in stats["by_type"])
            assert len(await store.list_memory(5)) >= 2

            stale = await triage(P.structuring(f"R2-{suffix}", count=3), time.time() - 2_000)
            expired = await store.expire_cases(resolved["resolved_at"], resolved["resolved_at"])
            assert stale["id"] not in {c["id"] for c in expired}  # decided after the cut-off
            pruned = await store.prune(100_000, 100_000)
            assert pruned == {"cases": 0, "audit": 0}
        finally:
            await store.close()

    run(scenario())


@pytest.mark.skipif(not REDIS_URL, reason="TEST_REDIS_URL not set")
def test_redis_bus_pubsub_and_queue() -> None:
    from app.bus import RedisBus

    channel, queue = f"tg:test:{uuid.uuid4().hex[:6]}", f"tg:testq:{uuid.uuid4().hex[:6]}"

    async def scenario() -> None:
        bus = RedisBus(REDIS_URL)
        await bus.start()
        try:
            received: list[dict] = []

            async def listen() -> None:
                async for message in bus.subscribe(channel):
                    received.append(message)
                    if len(received) == 2:
                        return

            task = asyncio.create_task(listen())
            await asyncio.sleep(0.5)
            await bus.publish(channel, {"n": 1})
            await bus.publish(channel, {"n": 2, "nested": {"ok": True}})
            await asyncio.wait_for(task, 5)
            assert received == [{"n": 1}, {"n": 2, "nested": {"ok": True}}]

            await bus.enqueue(queue, {"job": 1})
            await bus.enqueue(queue, {"job": 2})
            assert await bus.dequeue(queue, timeout=2) == {"job": 1}  # FIFO
            assert await bus.dequeue(queue, timeout=2) == {"job": 2}
            assert await bus.dequeue(queue, timeout=1) is None
        finally:
            await bus.close()

    run(scenario())
