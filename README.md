# TradeGuard AI

**An autonomous, always-on trading surveillance and compliance desk.** An agent watches live
market data and simulated trader activity, resolves routine alerts by itself, and pauses for a
human in Slack when the risk is high or its confidence is low.

![The surveillance desk: live cases, the agent's reasoning and a pending human review](docs/dashboard.png)

## What it does

| | |
|---|---|
| **Live ingestion** | Real-time prices over the Binance public WebSocket (falls back to Coinbase, then a synthetic feed) plus a simulator producing continuous trader activity: orders, logins, deposits, withdrawals, API usage. |
| **Six detectors** | Wash trading, leverage spikes, multi-jurisdiction logins and account takeover, API abuse, spoofing, rapid fund movement (pass-through and structuring). |
| **Autonomous triage (about 80%)** | A LangGraph agent gathers account history, cross-checks a rulebook, recalls similar past human decisions from pgvector, scores the risk, and executes a safe action: clear a false positive, warn, rate-limit, or require step-up login. |
| **Human in the loop (about 20%)** | High severity, exposure of $50k or more, or confidence under 70% pauses the agent. It posts the case to Slack with **Approve / Freeze Account / Dismiss** buttons. The click is executed, audited and stored in the agent's memory. |
| **Learning with limits** | Two human dismissals of a near-identical case let the agent clear the next one itself; a past human freeze forces escalation. It never learns to restrict or freeze on its own. |
| **Ops dashboard** | Live stream, autonomous-resolution rate, step-by-step reasoning traces, latency, a searchable hash-chained audit trail, and two chaos buttons: *Simulate market manipulation* and *Simulate flash crash*. |

## How it is built (the AI-first part)

- **Specs before code.** `specs/` holds the product brief, architecture, detection rules, the
  autonomy policy, data model, Slack flow and a decision log. `CLAUDE.md` and `.cursorrules`
  tell AI co-developers the invariants, the workflow and which files change together.
- **AI reviews AI-written code.** `scripts/ai_review.py` runs on every pull request: a
  deterministic layer (secrets, autonomy-widening changes, schema without spec, logic without
  tests) plus an LLM review against the project rules. A blocker fails the check and, with
  branch protection, blocks the merge.
- **Eval and regression loop.** 50 edge-case scenarios are replayed through the real detectors
  and the real agent on every commit. One unsafe autonomous action fails the build.
- **Guardrails in code, not in prompts.** The autonomy policy is deterministic; the LLM can
  only make outcomes more cautious; human-only actions raise an error if the agent tries them.

## Architecture

```
 Binance WS ─┐                                   ┌─► safe action ─► audit trail
             ├─► INGESTOR ─► detectors ─► queue ─► AGENT (LangGraph)
 simulator ──┘        │                          └─► Slack escalation ─► human click ─► action + memory
                      └─► Redis pub/sub ─► API (FastAPI, WebSocket) ─► React dashboard
                                      Postgres + pgvector: cases, audit log, decision memory
```

One Docker image runs as one process (`ROLE=all`, free deployment) or as three services
(`api`, `ingestor`, `agent`) in Docker Compose. Details: [specs/01-architecture.md](specs/01-architecture.md).

**Stack:** Python 3.12, FastAPI, LangGraph, asyncpg, PostgreSQL + pgvector, Redis, Slack Bolt,
React 19, TypeScript, Tailwind CSS 4, Vite, Docker, GitHub Actions. LLM (optional): Groq or
Gemini free tier, or Claude.

## Quick start

```bash
# 1. Zero-setup run: everything in memory, rule engine only
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8000

# 2. In a second terminal: the dashboard
cd frontend
npm install
npm run dev                                            # http://localhost:5173

# Or the full stack (Postgres + pgvector, Redis, three services, dashboard)
docker compose up --build                              # http://localhost:5173
```

Then press **Simulate market manipulation** and watch the agent work.

Everything else, step by step, including free cloud deployment and Slack:
**[SETUP_GUIDE.md](SETUP_GUIDE.md)**.

## Checks

```bash
cd backend
pytest -q                         # unit tests
python -m evals.run_evals         # 50 scenarios, must end with EVALS PASSED and unsafe=0
python ../scripts/smoke_test.py http://localhost:8000     # end-to-end against a running backend
```

## Repository layout

```
backend/app/detection/   detectors and rulebook (pure Python)
backend/app/agent/       risk scoring, autonomy policy, LangGraph graph, LLM client, review flow
backend/app/store/       schema.sql, Postgres store, in-memory store
backend/app/sim/         market feed, mock traders, anomaly patterns, chaos scenarios
backend/app/slack/       Block Kit messages and the Bolt handler
backend/evals/           the 50 scenarios and the harness
backend/tests/           unit and integration tests
frontend/src/            React dashboard
scripts/                 ai_review.py (PR guardrail), smoke_test.py
specs/                   product brief, architecture, rules, policy, data model, decisions
.github/workflows/       CI and the AI review guardrail
```

## Honest scope

Market prices are real. Trader accounts, their activity and all enforcement are simulated; no
real customer is monitored and nothing here is legal advice. The rule references show how a
compliance team would attach rules to a case, not a complete regulatory mapping.

![The audit trail with hash-chain verification](docs/audit.png)
