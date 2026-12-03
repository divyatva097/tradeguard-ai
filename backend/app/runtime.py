"""Process wiring: which background services run in this container.

ROLE=all       everything in one process (free-tier deployment, local dev)
ROLE=api       REST + WebSocket + Slack webhook + housekeeping
ROLE=ingestor  market feed + simulator + detectors
ROLE=agent     triage agent worker

The services only talk through the bus (Redis) and the store (Postgres), so the
same code runs as one process or as three containers (see docker-compose.yml).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from app.agent.actions import AgentDeps
from app.agent.llm import LLMClient
from app.agent.review import expire_stale, resolve_case
from app.bus import make_bus
from app.config import Settings
from app.domain import ALERT_QUEUE
from app.hub import Hub
from app.store import make_store

log = logging.getLogger("tradeguard.runtime")

VERSION = "1.0.0"


class Runtime:
    def __init__(self, settings: Settings, store: Any = None, bus: Any = None) -> None:
        self.settings = settings
        self.store = store or make_store(settings)
        self.bus = bus or make_bus(settings)
        self.llm = LLMClient(settings)
        self.notifier: Any = None
        self.deps = AgentDeps(store=self.store, settings=settings, bus=self.bus, llm=self.llm)
        self.hub: Hub | None = None
        self.ingestor: Any = None
        self.agent: Any = None
        self.slack_handler: Any = None
        self.started_at = time.time()
        self.last_chaos_at = 0.0
        self.processed = 0
        self.failed = 0
        self._tasks: list[asyncio.Task] = []
        self._inflight: set[asyncio.Task] = set()

    # ---------------------------------------------------------------- roles
    def runs(self, role: str) -> bool:
        return self.settings.role in ("all", role)

    def system_info(self) -> dict:
        return {
            "version": VERSION,
            "role": self.settings.role,
            "store": getattr(self.store, "kind", "unknown"),
            "bus": getattr(self.bus, "kind", "unknown"),
            "slack": self.settings.slack_can_post,
            "slack_interactive": self.slack_handler is not None,
            "dashboard_review": self.settings.allow_dashboard_review,
            "llm": {
                "enabled": self.llm.enabled,
                "provider": self.llm.provider,
                "model": self.llm.model,
                "mode": self.llm.mode,
            },
            "policy": {
                "exposure_escalation_usd": self.settings.exposure_escalation_usd,
                "confidence_floor": self.settings.confidence_floor,
            },
            "uptime_s": round(time.time() - self.started_at),
        }

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        settings = self.settings
        if settings.role not in ("all", "api", "ingestor", "agent"):
            raise RuntimeError(f"ROLE must be all, api, ingestor or agent (got '{settings.role}')")
        if settings.role != "all" and not settings.redis_url:
            raise RuntimeError("Split roles need REDIS_URL so the services can talk to each other")
        if settings.role != "all" and not settings.database_url:
            raise RuntimeError("Split roles need DATABASE_URL so the services share one database")

        await self.store.init()
        await self.bus.start()

        if settings.slack_can_post:
            from app.slack.notifier import SlackNotifier

            self.notifier = SlackNotifier(settings)
            self.deps.notifier = self.notifier

        if self.runs("api"):
            self.hub = Hub(self.store, self.bus, self.system_info)
            self._supervise("hub", self.hub.run)
            self._supervise("janitor", self._janitor_loop)
            if settings.slack_interactive:
                from app.slack.notifier import build_slack_handler

                self.slack_handler = build_slack_handler(settings, self._resolve_from_slack)

        if self.runs("agent"):
            from app.agent.graph import TriageAgent

            self.agent = TriageAgent(self.deps)
            self._supervise("agent", self._agent_loop)

        if self.runs("ingestor"):
            from app.sim.simulator import Ingestor

            self.ingestor = Ingestor(settings, self.store, self.bus)
            self._supervise("ingestor", self.ingestor.run)

        log.info(
            "TradeGuard AI %s started: role=%s store=%s bus=%s slack=%s llm=%s",
            VERSION, settings.role, self.store.kind, self.bus.kind, settings.slack_can_post,
            f"{self.llm.provider}/{self.llm.model}" if self.llm.enabled else "off (rules only)",
        )

    async def stop(self) -> None:
        for task in self._tasks + list(self._inflight):
            task.cancel()
        await asyncio.gather(*self._tasks, *self._inflight, return_exceptions=True)
        await self.llm.aclose()
        await self.bus.close()
        await self.store.close()

    def _supervise(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        """Run a long-lived service; restart it with a short back-off if it crashes."""

        async def runner() -> None:
            while True:
                try:
                    await factory()
                    return
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("%s crashed; restarting in 3s", name)
                    await asyncio.sleep(3.0)

        self._tasks.append(asyncio.create_task(runner(), name=f"tradeguard-{name}"))

    # ----------------------------------------------------------- agent loop
    async def _agent_loop(self) -> None:
        limiter = asyncio.Semaphore(4)
        while True:
            alert = await self.bus.dequeue(ALERT_QUEUE, timeout=5.0)
            if alert is None:
                continue
            await limiter.acquire()
            task = asyncio.create_task(self._triage(alert, limiter))
            self._inflight.add(task)
            task.add_done_callback(self._inflight.discard)

    async def _triage(self, alert: dict, limiter: asyncio.Semaphore) -> None:
        try:
            await self.agent.run(alert)
            self.processed += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            self.failed += 1
            log.exception("triage failed for alert %s", alert.get("id"))
        finally:
            limiter.release()

    # --------------------------------------------------------- housekeeping
    async def _janitor_loop(self) -> None:
        last_prune = 0.0
        while True:
            await asyncio.sleep(120.0)
            try:
                await expire_stale(self.deps, self.settings.review_sla_minutes)
                if time.time() - last_prune > 3600:
                    last_prune = time.time()
                    removed = await self.store.prune(self.settings.retention_max_cases,
                                                     self.settings.retention_max_audit)
                    if removed.get("cases") or removed.get("audit"):
                        log.info("retention: pruned %s", removed)
            except Exception:
                log.exception("janitor pass failed")

    # ---------------------------------------------------------------- slack
    async def _resolve_from_slack(self, case_id: str, decision: str, actor: str, actor_name: str) -> dict:
        return await resolve_case(self.deps, case_id, decision, actor=actor, actor_name=actor_name)
