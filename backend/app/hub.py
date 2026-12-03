"""Dashboard fan-out: bus events -> connected WebSocket clients.

Also keeps short ring buffers so a new client (or the REST polling fallback at
GET /api/snapshot) immediately sees recent activity, and tells the rest of the
system how many people are watching (idle mode depends on it).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable

from app.domain import CONTROL_CHANNEL, EVENTS_CHANNEL

log = logging.getLogger("tradeguard.hub")

SendFn = Callable[[str], Awaitable[None]]


class Hub:
    def __init__(self, store: Any, bus: Any, system_info: Callable[[], dict]) -> None:
        self.store = store
        self.bus = bus
        self.system_info = system_info
        self._clients: dict[int, SendFn] = {}
        self._next_id = 0
        self._last_poll = 0.0
        self.activity: deque[dict] = deque(maxlen=60)
        self.market: deque[dict] = deque(maxlen=40)
        self.prices: dict[str, float] = {}
        self.price_history: dict[str, deque] = {}
        self.feed: dict[str, Any] = {"source": "starting", "connected": False, "live": False}
        self.mode = "live"
        self.shock: list[str] = []
        self.last_chaos: dict | None = None
        self._stats_cache: tuple[float, dict] | None = None

    # ------------------------------------------------------------- viewers
    @property
    def viewers(self) -> int:
        polling = 1 if time.time() - self._last_poll < 15 else 0
        return len(self._clients) + polling

    async def announce_presence(self) -> None:
        await self.bus.publish(CONTROL_CHANNEL, {"type": "presence", "viewers": self.viewers})

    async def connect(self, send: SendFn) -> int:
        self._next_id += 1
        client_id = self._next_id
        self._clients[client_id] = send
        await self.announce_presence()
        try:
            await send(json.dumps(await self.snapshot(), default=str))
        except Exception:
            self._clients.pop(client_id, None)
            raise
        return client_id

    def disconnect(self, client_id: int) -> None:
        self._clients.pop(client_id, None)

    # ------------------------------------------------------------ snapshot
    async def stats(self, max_age: float = 2.0) -> dict:
        now = time.time()
        if self._stats_cache and now - self._stats_cache[0] < max_age:
            return self._stats_cache[1]
        stats = await self.store.stats()
        self._stats_cache = (now, stats)
        return stats

    async def snapshot(self) -> dict:
        cases = await self.store.list_cases(limit=60)
        return {
            "type": "snapshot",
            "ts": time.time(),
            "activity": list(self.activity),
            "market": list(self.market),
            "prices": self.prices,
            "price_history": {symbol: list(points) for symbol, points in self.price_history.items()},
            "feed": self.feed,
            "mode": self.mode,
            "shock": self.shock,
            "cases": cases["items"],
            "stats": await self.stats(),
            "system": self.system_info(),
            "chaos": self.last_chaos,
        }

    async def polled_snapshot(self) -> dict:
        """REST fallback for networks that block WebSockets. Counts as a viewer."""
        first = time.time() - self._last_poll >= 15
        self._last_poll = time.time()
        if first:
            await self.announce_presence()
        return await self.snapshot()

    # --------------------------------------------------------------- loops
    async def run(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self._consume())
            group.create_task(self._stats_loop())
            group.create_task(self._presence_loop())

    async def _consume(self) -> None:
        async for message in self.bus.subscribe(EVENTS_CHANNEL):
            kind = message.get("type")
            if kind == "batch":
                self.activity.extend(message.get("activity", []))
                self.market.extend(message.get("market", []))
                self.prices = message.get("prices", self.prices)
                self.feed = message.get("feed", self.feed)
                self.mode = message.get("mode", self.mode)
                self.shock = message.get("shock", [])
                stamp = message.get("ts", time.time())
                for symbol, price in self.prices.items():
                    self.price_history.setdefault(symbol, deque(maxlen=150)).append([stamp, price])
            elif kind == "chaos":
                self.last_chaos = message
            elif kind == "case":
                self._stats_cache = None
            await self.broadcast(message)

    async def _stats_loop(self) -> None:
        while True:
            await asyncio.sleep(3.0)
            if not self._clients:
                continue
            try:
                await self.broadcast({"type": "stats", "stats": await self.stats(), "system": self.system_info()})
            except Exception:
                log.exception("stats push failed")

    async def _presence_loop(self) -> None:
        while True:
            try:
                await self.announce_presence()
            except Exception:
                log.exception("presence announcement failed")
            await asyncio.sleep(10.0)

    async def broadcast(self, message: dict) -> None:
        if not self._clients:
            return
        payload = json.dumps(message, default=str)

        async def push(client_id: int, send: SendFn) -> None:
            try:
                await asyncio.wait_for(send(payload), timeout=3.0)
            except Exception:
                self._clients.pop(client_id, None)

        await asyncio.gather(*(push(cid, send) for cid, send in list(self._clients.items())))
