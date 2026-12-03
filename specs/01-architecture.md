# 01 · Architecture

```
                    Binance WebSocket (public)              mock trader simulator
                    falls back: Coinbase, synthetic          orders, logins, deposits, API usage
                               │                                        │
                               ▼                                        ▼
                        ┌────────────────────────── INGESTOR ──────────────────────────┐
                        │ price book          detection engine (6 detectors, pure code) │
                        └───────┬───────────────────────────┬───────────────────────────┘
        Redis pub/sub tg:events │                           │ Redis list tg:alerts (work queue)
                                ▼                           ▼
┌────────── API ──────────┐  live fan-out      ┌──────────────── AGENT (LangGraph) ───────────────┐
│ FastAPI REST + WebSocket│◄───────────────────│ gather_context → check_rules → recall_memory     │
│ POST /slack/events      │                    │ → assess_risk → apply_policy                     │
│ janitor (SLA, retention)│                    │    ├ auto ─────► execute_action ─► finalize_case │
└──────┬──────────▲───────┘                    │    └ escalate ─► contain ─► finalize ─► notify   │
       │          │ button click               └───────┬───────────────────────────┬──────────────┘
       ▼          │                                    │ SQL                       │ chat.postMessage
  React dashboard │                                    ▼                           ▼
                  │                        Postgres + pgvector                 Slack channel
                  └──────────────────────  cases · audit_log · decision_memory   Approve / Freeze / Dismiss
```

## Services and roles

One Docker image, four modes selected with `ROLE`:

| ROLE | Runs | Needs |
|---|---|---|
| `all` | Everything in one process. Used on the free deployment and for local dev. | nothing (falls back to in-memory store and bus) |
| `api` | FastAPI REST, WebSocket hub, Slack webhook, janitor | Postgres, Redis |
| `ingestor` | Market feed, simulator, detectors | Postgres, Redis |
| `agent` | Triage worker (LangGraph) | Postgres, Redis |

Services never call each other. They share two things only:

- **Redis**: `tg:events` (pub/sub, dashboard fan-out), `tg:control` (pub/sub: viewer presence,
  chaos commands, account status), `tg:alerts` (list used as a work queue, LPUSH/BRPOP).
- **Postgres**: accounts, cases, audit log, decision memory (pgvector).

Because of that, `docker compose` runs them as three containers while the free deployment
runs the same code as one process, with no code path differences.

## Request flows

**Alert (autonomous):** event → detector → `tg:alerts` → agent graph → safe action on the
account → case row + 3 audit rows → `tg:events` → dashboard.

**Alert (escalated):** same until `apply_policy`; then optional interim containment, case row
stored as `pending_review`, Slack message posted. The graph ends. The pause is durable: it is a
database row, not a suspended coroutine, so it survives restarts and free-tier sleeps.

**Human decision:** Slack button → `POST /slack/events` (Bolt verifies the signature) →
`review.resolve_case` → atomic `pending_review → human_resolved` update (first click wins) →
action executed → audit rows → decision embedded and stored in `decision_memory` → Slack
message updated → dashboard updated. The dashboard review queue calls the same function.

## Failure handling

| Failure | Behaviour |
|---|---|
| LLM missing, slow, rate-limited or wrong format | Fall back to the rule assessment; note it in the trace |
| The configured LLM model was retired or is not on this key | The client lists the key's models, switches to the best chat model, logs the change, and retries |
| Slack down or not configured | Case stays in the dashboard review queue; audit row `ESCALATION_QUEUED` |
| Binance unreachable / geo-blocked | Next source: Binance market-data host, Coinbase, then synthetic |
| A background loop crashes | Supervisor restarts it after 3 s; other services keep running |
| Two reviewers click at once | Conditional UPDATE: the second gets "already resolved" |
| Nobody answers an escalation | Expires after `REVIEW_SLA_MINUTES`; no action, nothing learned |
| WebSocket blocked by a proxy | Dashboard falls back to polling `GET /api/snapshot` |

## Free-tier adaptations (deliberate, documented)

- **Idle mode:** with no dashboard open, the simulator slows 8x, the market socket
  disconnects, and only routine anomalies are injected. Nothing floods Slack overnight.
- **Reviewer back-pressure:** high-risk patterns pause while `MAX_PENDING_REVIEWS` cases wait.
- **LLM budget:** per-minute and per-day caps; the LLM is consulted only where judgement matters.
- **Retention:** oldest cases and audit rows are pruned to stay inside the free database.
  In production you would archive to write-once storage instead of deleting.
