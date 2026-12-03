"""FastAPI entry point: REST API, live WebSocket, Slack webhook.

Run locally:  uvicorn app.main:app --reload --port 8000
"""
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import services
from app.config import get_settings
from app.runtime import VERSION, Runtime
from app.services import ServiceError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tradeguard.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    runtime = Runtime(get_settings())
    app.state.runtime = runtime
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


app = FastAPI(
    title="TradeGuard AI",
    version=VERSION,
    description="Autonomous 24/7 trading surveillance and compliance operations with human-in-the-loop escalation.",
    lifespan=lifespan,
)

_settings = get_settings()
_wildcard = "*" in _settings.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _wildcard else _settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ChaosRequest(BaseModel):
    scenario: str = Field(examples=["market_manipulation", "flash_crash"])


class ReviewRequest(BaseModel):
    decision: str = Field(examples=["approve", "freeze", "dismiss"])
    reviewer: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=500)


def _rt(request: Request) -> Runtime:
    return request.app.state.runtime


@app.exception_handler(ServiceError)
async def service_error_handler(_request: Request, exc: ServiceError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": exc.message})


# ------------------------------------------------------------------ health
@app.get("/")
async def root() -> dict:
    return {"service": "TradeGuard AI", "version": VERSION, "docs": "/docs", "health": "/health"}


@app.get("/health")
async def health(request: Request) -> dict:
    return await services.health(_rt(request))


# --------------------------------------------------------------------- api
@app.get("/api/system")
async def system(request: Request) -> dict:
    return await services.system(_rt(request))


@app.get("/api/stats")
async def stats(request: Request) -> dict:
    return await services.stats(_rt(request))


@app.get("/api/snapshot")
async def snapshot(request: Request) -> dict:
    return await services.snapshot(_rt(request))


@app.get("/api/cases")
async def list_cases(
    request: Request,
    status: str | None = None,
    alert_type: str | None = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return await services.list_cases(_rt(request), status=status, alert_type=alert_type, q=q,
                                     limit=limit, offset=offset)


@app.get("/api/cases/{case_id}")
async def get_case(request: Request, case_id: str) -> dict:
    return await services.get_case(_rt(request), case_id)


@app.post("/api/cases/{case_id}/review")
async def review_case(request: Request, case_id: str, body: ReviewRequest) -> dict:
    return await services.review_case(_rt(request), case_id, body.decision, body.reviewer, body.note)


@app.get("/api/audit")
async def list_audit(
    request: Request,
    q: str | None = Query(default=None, max_length=100),
    case_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return await services.list_audit(_rt(request), q=q, case_id=case_id, limit=limit, offset=offset)


@app.get("/api/audit/verify")
async def verify_audit(request: Request, limit: int = Query(default=500, ge=1, le=5000)) -> dict:
    return await services.verify_audit(_rt(request), limit)


@app.get("/api/memory")
async def list_memory(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    return await services.list_memory(_rt(request), limit)


@app.post("/api/chaos")
async def trigger_chaos(request: Request, body: ChaosRequest) -> dict:
    return await services.trigger_chaos(_rt(request), body.scenario)


# ------------------------------------------------------------------- slack
@app.post("/slack/events")
async def slack_events(request: Request):
    """Slack interactivity webhook (button clicks). Bolt verifies the request signature."""
    handler = _rt(request).slack_handler
    if handler is None:
        return JSONResponse(status_code=503, content={"error": "slack_not_configured"})
    return await handler.handle(request)


# --------------------------------------------------------------- websocket
@app.websocket("/ws")
async def live(websocket: WebSocket) -> None:
    await websocket.accept()
    hub = websocket.app.state.runtime.hub
    if hub is None:
        await websocket.close(code=1013)
        return
    client_id = None
    try:
        client_id = await hub.connect(websocket.send_text)
        while True:
            await websocket.receive_text()  # clients only send keep-alive pings
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("websocket error")
    finally:
        if client_id is not None:
            hub.disconnect(client_id)
