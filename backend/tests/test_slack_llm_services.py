"""Slack message shape, LLM client plumbing, and the service layer behind the HTTP API."""
from __future__ import annotations

import asyncio
import json

import pytest

from app import services
from app.agent.llm import LLMClient, LLMError, build_user_prompt, extract_json
from app.bus import MemoryBus
from app.config import Settings
from app.runtime import Runtime
from app.services import ServiceError
from app.slack.blocks import escalation_blocks, resolved_blocks
from app.store.postgres import SQL, normalize_dsn
from tests.conftest import run

CASE = {
    "id": "CASE-ABC123", "alert_type": "WASH_TRADING", "account_id": "ACC-1015", "severity": "critical",
    "risk_score": 85, "confidence": 0.9, "exposure_usd": 400_000.0, "status": "pending_review",
    "recommended_action": "FREEZE_ACCOUNT", "interim_action": "APPLY_RATE_LIMIT", "triage_ms": 41,
    "summary": "8 round-trip trades between ACC-1015 and ACC-1016", "rationale": "Linked accounts, large volume.",
    "escalation_reasons": [{"code": "SEVERITY_HIGH", "text": "Severity is high or critical"}],
    "evidence": {"round_trips": 8, "wash_volume_usd": 400_000, "blob": "x" * 5_000},
    "rules": [{"id": "MAR-12", "title": "Market manipulation", "source": "EU MAR"}],
    "precedents": [{"similarity": 0.94, "human_decision": "freeze", "decided_by": "@maria"}],
    "context": {"account": {"tier": "retail", "kyc_level": 2, "home_country": "JP"}},
}


def test_escalation_message_has_the_three_decision_buttons() -> None:
    text, blocks = escalation_blocks(CASE, "https://dash.example")
    assert "CASE-ABC123" in text
    actions = next(b for b in blocks if b["type"] == "actions")
    assert [e["action_id"] for e in actions["elements"]] == ["tg_approve", "tg_freeze", "tg_dismiss"]
    assert all(e["value"] == "CASE-ABC123" for e in actions["elements"])
    assert actions["elements"][0]["text"]["text"] == "Approve: Freeze account"
    assert "confirm" in actions["elements"][1]  # freezing asks for confirmation
    for block in blocks:  # Slack hard limits
        if block["type"] == "section" and "text" in block:
            assert len(block["text"]["text"]) <= 3_000
        if block["type"] == "header":
            assert len(block["text"]["text"]) <= 150
    assert len(blocks) <= 50 and json.dumps(blocks)


def test_resolved_message_replaces_the_buttons() -> None:
    done = dict(CASE, status="human_resolved", human_decision="freeze", action="FREEZE_ACCOUNT")
    text, blocks = resolved_blocks(done, "@maria", "https://dash.example")
    assert not any(b["type"] == "actions" for b in blocks)
    assert "FREEZE" in text and "@maria" in text
    _, expired = resolved_blocks(dict(CASE, status="expired"), "system", "https://dash.example")
    assert any("Expired" in b.get("text", {}).get("text", "") for b in expired if b["type"] == "section")


def test_extract_json_tolerates_fences_and_rejects_garbage() -> None:
    assert extract_json('```json\n{"risk_score": 40, "confidence": 0.8}\n```')["risk_score"] == 40
    assert extract_json('Sure! {"a": {"b": 1}} hope that helps')["a"]["b"] == 1
    for bad in ("no json here", "[1, 2, 3]", '{"unterminated": '):
        with pytest.raises(LLMError):
            extract_json(bad)


def test_llm_provider_selection_and_budget() -> None:
    assert LLMClient(Settings()).enabled is False  # no key: rules only
    groq = LLMClient(Settings(groq_api_key="gsk_test"))
    assert (groq.provider, groq.model, groq.enabled) == ("groq", "openai/gpt-oss-120b", True)
    gemini = LLMClient(Settings(gemini_api_key="k", llm_model="gemini-3.8-flash"))
    assert (gemini.provider, gemini.model) == ("gemini", "gemini-3.8-flash")
    assert LLMClient(Settings(anthropic_api_key="k", llm_provider="anthropic")).model == "claude-haiku-5-5"
    assert LLMClient(Settings(openai_api_key="k", llm_provider="custom")).enabled is False  # needs LLM_MODEL
    assert LLMClient(Settings(groq_api_key="k", llm_mode="off")).enabled is False

    limited = LLMClient(Settings(groq_api_key="k", llm_max_per_min=2, llm_max_per_day=3))
    assert limited.take_budget() is None and limited.take_budget() is None
    assert "per-minute" in (limited.take_budget() or "")
    clear_cut = {"severity": "low", "risk_score": 20, "confidence": 0.92}
    ambiguous = {"severity": "medium", "risk_score": 45, "confidence": 0.66}
    assert limited.wants(clear_cut) is False and limited.wants(ambiguous) is True


def test_prompt_contains_evidence_and_permitted_actions() -> None:
    baseline = {"risk_score": 45, "severity": "medium", "confidence": 0.9, "factors": [],
                "allowed_auto_actions": ["SEND_WARNING"]}
    prompt = build_user_prompt({"type": "SPOOFING", "evidence": {"spoof_orders": 6}}, {"account": {"tier": "pro"}},
                               [{"id": "MAR-12", "title": "Market manipulation"}], [], baseline)
    payload = json.loads(prompt.split("\n", 1)[1])
    assert payload["alert"]["evidence"]["spoof_orders"] == 6
    assert payload["permitted_actions"] == ["SEND_WARNING", "RESTRICT_ACCOUNT", "FREEZE_ACCOUNT"]


def test_database_url_normalisation() -> None:
    dsn, kwargs = normalize_dsn("postgres://user:p%40ss@db.example.com:5432/app?sslmode=require&channel_binding=require")
    assert dsn == "postgresql://user:p%40ss@db.example.com:5432/app" and kwargs == {"ssl": "require"}
    dsn, kwargs = normalize_dsn("postgresql+asyncpg://tg:tg@postgres:5432/tradeguard")
    assert dsn == "postgresql://tg:tg@postgres:5432/tradeguard" and kwargs == {}


def test_every_sql_statement_is_parameterised() -> None:
    for name, statement in SQL.items():
        assert "%s" not in statement and "{" not in statement.replace("'{trace}'", ""), name


def test_memory_bus_pubsub_and_queue() -> None:
    async def scenario() -> None:
        bus = MemoryBus()
        received: list[dict] = []

        async def listen() -> None:
            async for message in bus.subscribe("chan"):
                received.append(message)
                if len(received) == 2:
                    return

        task = asyncio.create_task(listen())
        await asyncio.sleep(0.01)
        await bus.publish("chan", {"n": 1})
        await bus.publish("chan", {"n": 2})
        await asyncio.wait_for(task, 1)
        assert received == [{"n": 1}, {"n": 2}]
        await bus.enqueue("q", {"job": 1})
        assert await bus.dequeue("q", timeout=0.1) == {"job": 1}
        assert await bus.dequeue("q", timeout=0.05) is None

    run(scenario())


def test_split_roles_require_shared_infrastructure() -> None:
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        run(Runtime(Settings(role="agent")).start())
    with pytest.raises(RuntimeError, match="ROLE"):
        run(Runtime(Settings(role="nonsense")).start())


def test_full_system_in_one_process() -> None:
    """Boot every service in memory, press the chaos button, review a case like a human would."""
    settings = Settings(market_feed="synthetic", sim_event_interval_ms=10, idle_mode=False, chaos_cooldown_s=30)

    async def scenario() -> None:
        runtime = Runtime(settings)
        await runtime.start()
        try:
            await asyncio.sleep(0.3)  # let the background services subscribe to the bus
            frames: list[dict] = []

            async def send(text: str) -> None:
                frames.append(json.loads(text))

            client = await runtime.hub.connect(send)
            assert frames[0]["type"] == "snapshot" and frames[0]["system"]["store"] == "memory"

            fired = await services.trigger_chaos(runtime, "market_manipulation")
            assert fired["ok"] is True
            with pytest.raises(ServiceError) as cooldown:
                await services.trigger_chaos(runtime, "flash_crash")
            assert cooldown.value.status == 429
            with pytest.raises(ServiceError) as unknown:
                await services.trigger_chaos(runtime, "meteor_strike")
            assert unknown.value.status == 400

            for _ in range(120):  # wait for the agent to work through the burst
                await asyncio.sleep(0.1)
                stats = await runtime.store.stats()
                if stats["total"] >= 5 and stats["pending_review"] >= 2:
                    break
            stats = await services.stats(runtime)
            assert stats["total"] >= 5 and stats["auto_resolved"] >= 2 and stats["pending_review"] >= 2
            assert runtime.failed == 0

            pending = await services.list_cases(runtime, status="pending_review", alert_type=None, q=None,
                                                limit=10, offset=0)
            target = pending["items"][0]
            detail = await services.get_case(runtime, target["id"])
            assert detail["trace"] and detail["audit"] and detail["evidence"]
            reviewed = await services.review_case(runtime, target["id"], "freeze", "recruiter", "demo")
            assert reviewed["status"] == "human_resolved" and reviewed["resolved_by"] == "dashboard:recruiter"
            assert {"HUMAN_DECISION", "MEMORY_WRITTEN"} <= {row["event"] for row in reviewed["audit"]}
            with pytest.raises(ServiceError) as twice:
                await services.review_case(runtime, target["id"], "dismiss", "someone-else", None)
            assert twice.value.status == 409

            searched = await services.list_cases(runtime, status=None, alert_type=None, q=target["account_id"],
                                                 limit=50, offset=0)
            assert any(item["id"] == target["id"] for item in searched["items"])
            assert (await services.verify_audit(runtime))["valid"] is True
            assert len((await services.list_memory(runtime))["items"]) == 1
            audit = await services.list_audit(runtime, q="CHAOS_TRIGGERED", case_id=None, limit=10, offset=0)
            assert audit["total"] == 1

            snapshot = await services.snapshot(runtime)
            assert snapshot["cases"] and snapshot["prices"] and snapshot["feed"]["source"] == "synthetic"
            info = await services.system(runtime)
            assert info["viewers"] >= 1 and info["llm"]["enabled"] is False

            await asyncio.sleep(0.6)
            kinds = {frame["type"] for frame in frames}
            assert {"snapshot", "batch", "case", "chaos"} <= kinds
            runtime.hub.disconnect(client)
        finally:
            await runtime.stop()

    run(scenario())
