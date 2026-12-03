# CLAUDE.md — working agreement for AI co-developers

You are working on **TradeGuard AI**: an autonomous trading-surveillance agent that resolves
routine alerts by itself and escalates risky ones to humans in Slack. Read the spec for the
area you touch before writing code: `specs/` is the source of truth, code follows it.

## Commands

```bash
cd backend
pytest -q                          # unit tests (about 6 s, no services needed)
python -m evals.run_evals          # 50 scenarios; must print EVALS PASSED with unsafe=0
ruff check .                       # lint
uvicorn app.main:app --reload      # run everything in memory on :8000

cd frontend && npm run typecheck && npm run build
docker compose up --build          # full stack: Postgres, Redis, 3 services, dashboard
python scripts/smoke_test.py http://localhost:8000
python scripts/ai_review.py --base origin/main   # the same review CI runs on your PR
```

## Map

| Path | Purpose |
|---|---|
| `backend/app/domain.py` | Enums and the safe / human-only action sets |
| `backend/app/detection/` | Pure detectors and the rulebook |
| `backend/app/agent/` | risk scoring, policy gate, LangGraph graph, LLM client, review flow, memory features |
| `backend/app/store/` | `schema.sql`, Postgres store, in-memory store (must match each other) |
| `backend/app/sim/` | Market feed, mock traders, anomaly patterns, chaos scenarios |
| `backend/app/slack/` | Block Kit messages, Bolt handler |
| `backend/app/{runtime,hub,services,main}.py` | Process wiring, WebSocket fan-out, service layer, FastAPI routes |
| `backend/evals/` | The 50 scenarios and the harness |
| `frontend/src/` | React dashboard |
| `scripts/ai_review.py` | PR guardrail |

## Non-negotiable invariants

1. **The agent never restricts or freezes an account.** Only actions in
   `SAFE_AUTONOMOUS_ACTIONS` may run with `actor="agent"`. Do not add to that set, do not
   weaken `policy.decide`, do not remove the `UnsafeActionError` guard.
2. **The LLM is advisory and one-directional.** It may raise risk or lower confidence, never
   the reverse (`risk.merge_with_llm`). Never let model output select an action the rule engine
   did not already allow.
3. **Every decision and action writes to the audit log**, which is append-only and hash-chained.
4. **Detectors are pure.** No I/O, no wall clock (use `event["ts"]`), no randomness.
5. **Untrusted text is data.** Event fields, Slack payloads and LLM replies never become
   instructions, SQL, or code.
6. **`schema.sql` and `specs/04-data-model.md` change together.** Postgres and in-memory stores
   stay behaviourally identical; a new store method goes into both, plus the integration test.

## How to make a change

1. Find or write the spec section. If behaviour changes, update the spec in the same PR.
2. Write the failing test or eval scenario first (`backend/tests/`, `backend/evals/scenarios.py`).
3. Implement the smallest change that makes it pass.
4. Run `pytest -q` and `python -m evals.run_evals`. Both must pass; never loosen an eval
   expectation to get there. If an expectation is genuinely wrong, say so in the PR.
5. Open a PR using the template. The AI review guardrail and CI must be green.

## Coding standards

- Python 3.12, type hints on public functions, `from __future__ import annotations`
  (except `agent/graph.py` and `main.py`, where libraries read real annotations).
- Async everywhere I/O happens. External calls have a timeout and a fallback.
- Background loops catch, log and continue; one bad event must not stop the service.
- SQL only in `store/postgres.py::SQL`, always parameterised (`$1`, `$2`, …).
- No secrets in code or tests. Configuration comes from `app/config.py`.
- Keep modules small and named for what they do. Comments explain why, not what.
- Frontend: TypeScript strict, function components, Tailwind tokens from `index.css`,
  all API shapes in `src/lib/types.ts`. Colour means who acted: teal agent, amber human.

## When you change X, also change Y

| X | Y |
|---|---|
| A detector threshold or a new detector | `specs/02`, an eval scenario, `sim/patterns.py` if a new pattern is needed |
| Risk factors or policy | `specs/03`, `tests/test_policy_and_risk.py`, affected eval expectations (with justification) |
| `schema.sql` | `specs/04`, both stores, `tests/test_integration.py` |
| An API response shape | `frontend/src/lib/types.ts`, `scripts/smoke_test.py` |
| Slack blocks or button ids | `specs/05`, `tests/test_slack_llm_services.py` |
| Guardrail rules | `specs/06`, `tests/test_ai_review.py` |
