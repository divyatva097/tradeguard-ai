"""Persistence layer. `make_store` picks Postgres when DATABASE_URL is set."""
from __future__ import annotations

from typing import Any

from app.store.memory import MemoryStore


def make_store(settings: Any) -> Any:
    if settings.database_url:
        from app.store.postgres import PostgresStore

        return PostgresStore(settings.database_url, pool_max=settings.db_pool_max)
    return MemoryStore()


__all__ = ["MemoryStore", "make_store"]
