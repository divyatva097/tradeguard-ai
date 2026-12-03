"""Application services behind the HTTP API.

Framework-free on purpose: FastAPI routes in app/main.py are one-line adapters
around these functions, so the behaviour is unit-tested without an HTTP stack.
"""
from __future__ import annotations

import time
from typing import Any

from app.agent.review import ReviewError, resolve_case
from app.domain import CONTROL_CHANNEL, EVENTS_CHANNEL, AlertType, CaseStatus
from app.sim.simulator import CHAOS_SCENARIOS


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


async def health(rt: Any) -> dict:
    return {"status": "ok", "role": rt.settings.role, "uptime_s": round(time.time() - rt.started_at)}


async def system(rt: Any) -> dict:
    info = rt.system_info()
    info["chaos_scenarios"] = [{"id": key, "label": label} for key, label in CHAOS_SCENARIOS.items()]
    info["alert_types"] = [str(t) for t in AlertType]
    info["viewers"] = rt.hub.viewers if rt.hub else 0
    info["agent"] = {"processed": rt.processed, "failed": rt.failed}
    return info


async def stats(rt: Any) -> dict:
    return await (rt.hub.stats() if rt.hub else rt.store.stats())


async def snapshot(rt: Any) -> dict:
    if not rt.hub:
        raise ServiceError(503, "no_hub", "This process does not serve the dashboard (ROLE is not api/all)")
    return await rt.hub.polled_snapshot()


async def list_cases(
    rt: Any, *, status: str | None, alert_type: str | None, q: str | None, limit: int, offset: int
) -> dict:
    if status and status not in {str(s) for s in CaseStatus}:
        raise ServiceError(400, "bad_status", f"Unknown status '{status}'")
    return await rt.store.list_cases(status=status or None, alert_type=alert_type or None,
                                     q=(q or "").strip() or None, limit=limit, offset=offset)


async def get_case(rt: Any, case_id: str) -> dict:
    case = await rt.store.get_case(case_id)
    if not case:
        raise ServiceError(404, "not_found", f"Case {case_id} does not exist")
    audit = await rt.store.list_audit(case_id=case_id, limit=50)
    case["audit"] = list(reversed(audit["items"]))
    return case


async def list_audit(rt: Any, *, q: str | None, case_id: str | None, limit: int, offset: int) -> dict:
    return await rt.store.list_audit(q=(q or "").strip() or None, case_id=case_id or None,
                                     limit=limit, offset=offset)


async def verify_audit(rt: Any, limit: int = 500) -> dict:
    return await rt.store.verify_audit_chain(limit)


async def list_memory(rt: Any, limit: int = 50) -> dict:
    return {"items": await rt.store.list_memory(limit)}


async def trigger_chaos(rt: Any, scenario: str) -> dict:
    if scenario not in CHAOS_SCENARIOS:
        raise ServiceError(400, "bad_scenario", f"Unknown scenario. Choose one of: {', '.join(CHAOS_SCENARIOS)}")
    wait = rt.settings.chaos_cooldown_s - (time.time() - rt.last_chaos_at)
    if wait > 0:
        raise ServiceError(429, "cooldown", f"A scenario was just triggered. Try again in {int(wait) + 1}s.")
    rt.last_chaos_at = time.time()
    message = {"type": "chaos", "scenario": scenario, "label": CHAOS_SCENARIOS[scenario], "ts": time.time()}
    await rt.bus.publish(CONTROL_CHANNEL, message)  # the ingestor injects the patterns
    await rt.bus.publish(EVENTS_CHANNEL, message)  # dashboards show the banner
    await rt.store.append_audit(case_id=None, account_id=None, actor="dashboard", event="CHAOS_TRIGGERED",
                                detail={"scenario": scenario})
    return {"ok": True, "scenario": scenario, "label": CHAOS_SCENARIOS[scenario]}


async def review_case(rt: Any, case_id: str, decision: str, reviewer: str | None, note: str | None) -> dict:
    """Dashboard review queue: same code path as the Slack buttons."""
    if not rt.settings.allow_dashboard_review:
        raise ServiceError(403, "disabled", "Dashboard review is disabled; decide in Slack")
    name = (reviewer or "guest").strip()[:40] or "guest"
    try:
        await resolve_case(rt.deps, case_id, decision, actor=f"dashboard:{name}", actor_name=name,
                           note=(note or "").strip()[:500] or None)
    except ReviewError as exc:
        status = {"not_found": 404, "already_resolved": 409}.get(exc.code, 400)
        raise ServiceError(status, exc.code, exc.message) from exc
    return await get_case(rt, case_id)  # same shape as GET /api/cases/{id}, audit entries included
