"""Shared test helpers. Tests are plain sync functions that drive coroutines with
asyncio.run, so no async pytest plugin is required."""
from __future__ import annotations

import asyncio
from typing import Any, Coroutine

import pytest

from app.agent.actions import AgentDeps
from app.config import Settings
from app.detection.engine import DetectionEngine
from app.store.memory import MemoryStore
from evals.scenarios import eval_accounts


def run(coro: Coroutine[Any, Any, Any]) -> Any:
    return asyncio.run(coro)


def replay(engine: DetectionEngine, timeline: list, start: float = 1_000_000.0, tag: str = "t") -> list[dict]:
    """Feed a pattern timeline through the detectors and return every alert."""
    alerts: list[dict] = []
    for index, (offset, event) in enumerate(sorted(timeline, key=lambda item: item[0])):
        alerts += engine.process(dict(event, ts=start + offset, id=f"{tag}-{index}"))
    return alerts + engine.flush(float("inf"))


@pytest.fixture
def settings() -> Settings:
    return Settings(llm_mode="off", market_feed="synthetic")


@pytest.fixture
def accounts() -> dict[str, dict]:
    return eval_accounts()


@pytest.fixture
def engine(accounts: dict, settings: Settings) -> DetectionEngine:
    return DetectionEngine(accounts, restricted_countries=settings.restricted_countries)


@pytest.fixture
def deps(accounts: dict, settings: Settings) -> AgentDeps:
    store = MemoryStore()
    run(store.upsert_accounts(list(accounts.values())))
    return AgentDeps(store=store, settings=settings)
