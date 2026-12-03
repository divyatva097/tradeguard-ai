"""Event bus: Redis pub/sub + a Redis list as the alert work queue.

  * publish/subscribe  -> live fan-out (dashboard events, control messages)
  * enqueue/dequeue    -> durable-ish work queue between detectors and the agent

`MemoryBus` implements the same interface with asyncio primitives. It is used in
tests/evals and when REDIS_URL is not set (single-process mode only).
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import Any, AsyncIterator

log = logging.getLogger("tradeguard.bus")

_MAX_QUEUE = 2000
_MAX_SUBSCRIBER_BACKLOG = 500


class MemoryBus:
    kind = "memory"

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._queues: dict[str, asyncio.Queue] = {}

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def publish(self, channel: str, message: dict) -> None:
        for queue in list(self._subscribers.get(channel, ())):
            if queue.full():  # slow consumer: drop the oldest message, never block publishers
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(message)

    async def subscribe(self, channel: str) -> AsyncIterator[dict]:
        queue: asyncio.Queue = asyncio.Queue(maxsize=_MAX_SUBSCRIBER_BACKLOG)
        self._subscribers[channel].add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers[channel].discard(queue)

    def _queue(self, name: str) -> asyncio.Queue:
        if name not in self._queues:
            self._queues[name] = asyncio.Queue(maxsize=_MAX_QUEUE)
        return self._queues[name]

    async def enqueue(self, name: str, item: dict) -> None:
        queue = self._queue(name)
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(item)

    async def dequeue(self, name: str, timeout: float = 5.0) -> dict | None:
        try:
            return await asyncio.wait_for(self._queue(name).get(), timeout)
        except asyncio.TimeoutError:
            return None


class RedisBus:
    kind = "redis"

    def __init__(self, url: str) -> None:
        self._url = url
        self._redis: Any = None

    async def start(self) -> None:
        import redis.asyncio as aioredis  # imported lazily so the core runs without it

        self._redis = aioredis.from_url(self._url, decode_responses=True, health_check_interval=30)
        await self._redis.ping()
        log.info("redis bus ready")

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()

    async def publish(self, channel: str, message: dict) -> None:
        await self._redis.publish(channel, json.dumps(message, default=str))

    async def subscribe(self, channel: str) -> AsyncIterator[dict]:
        while True:  # reconnect loop: pub/sub connections drop on free tiers
            pubsub = self._redis.pubsub()
            try:
                await pubsub.subscribe(channel)
                while True:
                    # A timed read (instead of listen()) lets the client run health checks,
                    # so a silently dropped connection is noticed and re-established.
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=5.0)
                    if message is not None and message.get("type") == "message":
                        yield json.loads(message["data"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("redis subscription to %s dropped (%s); reconnecting", channel, exc)
                await asyncio.sleep(1.0)
            finally:
                try:
                    await pubsub.aclose()
                except Exception:
                    pass

    async def enqueue(self, name: str, item: dict) -> None:
        await self._redis.lpush(name, json.dumps(item, default=str))
        await self._redis.ltrim(name, 0, _MAX_QUEUE - 1)

    async def dequeue(self, name: str, timeout: float = 5.0) -> dict | None:
        try:
            result = await self._redis.brpop([name], timeout=max(1, int(timeout)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("redis dequeue failed (%s); retrying", exc)
            await asyncio.sleep(1.0)
            return None
        if not result:
            return None
        return json.loads(result[1])


def make_bus(settings: Any) -> Any:
    if settings.redis_url:
        return RedisBus(settings.redis_url)
    return MemoryBus()
