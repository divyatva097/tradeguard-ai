# 04 · Data model

Source of truth: `backend/app/store/schema.sql` (applied idempotently at startup).
**Rule TG-SCHEMA-01: a change to `schema.sql` must update this file in the same pull request.**

Two store implementations share one interface and must behave identically:
`store/postgres.py` (production) and `store/memory.py` (tests, evals, zero-setup runs).

## accounts

| Column | Type | Notes |
|---|---|---|
| id | TEXT PK | `ACC-1001` |
| owner_id | TEXT | Accounts with the same owner are linked |
| name, tier, kyc_level, home_country | | tier: retail, pro, institutional |
| status | TEXT | active, rate_limited, restricted, frozen |
| flags | JSONB | warnings, rate_limited_until, step_up_required, withdrawals_blocked, last_case_id |
| profile | JSONB | typical_leverage, typical_notional, device_ids, market_maker, stp_enabled, age_days |
| created_at, updated_at | TIMESTAMPTZ | |

Re-seeding accounts never resets `status` or `flags` (enforcement survives restarts).

## cases

One row per triaged alert.

| Column | Type | Notes |
|---|---|---|
| id | TEXT PK | `CASE-…` |
| alert_type, account_id, severity | TEXT | |
| risk_score | INTEGER | 1–99 |
| confidence, exposure_usd | DOUBLE PRECISION | |
| status | TEXT | auto_resolved, pending_review, human_resolved, expired |
| route | TEXT | auto, escalate |
| action | TEXT NULL | Executed action; NULL while pending |
| recommended_action, interim_action | TEXT | |
| summary, rationale | TEXT | |
| escalation_reasons | JSONB | `[{code, text}]` |
| learned | TEXT NULL | dismissal, escalation |
| assessment_source | TEXT | rules, llm+rules |
| detected_at, decided_at, resolved_at | TIMESTAMPTZ | |
| triage_ms | INTEGER | Queue wait + agent run |
| resolved_by | TEXT NULL | agent, slack:U123, dashboard:name, system |
| human_decision, note | TEXT NULL | approve, freeze, dismiss |
| slack_channel, slack_ts | TEXT NULL | Message to update when the case resolves |
| detail | JSONB | evidence, context, rules, precedents, factors, features, trace, llm, variant |

Indexes: `detected_at DESC`, `status`, `account_id`.

## audit_log (append-only, hash-chained)

| Column | Type | Notes |
|---|---|---|
| id | BIGSERIAL PK | |
| ts | TIMESTAMPTZ | Set by the writer |
| case_id, account_id | TEXT NULL | |
| actor | TEXT | detector, agent, slack:U…, dashboard:…, system |
| event | TEXT | ALERT_DETECTED, RISK_ASSESSED, ACTION_EXECUTED, ESCALATED, ESCALATION_SENT, ESCALATION_QUEUED, HUMAN_DECISION, MEMORY_WRITTEN, REVIEW_EXPIRED, CHAOS_TRIGGERED |
| detail | JSONB | Canonical JSON (sorted keys, floats rounded to 6 places) |
| prev_hash, hash | TEXT | `hash = sha256(prev_hash | ts_micros | case_id | account_id | actor | event | detail)` |

Writers take `pg_advisory_xact_lock` so the chain stays linear across services.
`GET /api/audit/verify` re-hashes the recent chain; any edited row breaks it.
Rows are never updated. The only delete is retention pruning of the oldest rows
(free-tier storage); production would archive to write-once storage instead.

## decision_memory (pgvector)

| Column | Type | Notes |
|---|---|---|
| id | BIGSERIAL PK | |
| case_id, alert_type, variant, account_id | TEXT | |
| human_decision | TEXT | approve, freeze, dismiss |
| action_taken | TEXT | |
| exposure_usd | DOUBLE PRECISION | Used to bound learned dismissals |
| summary, note, decided_by | TEXT | |
| features | JSONB | The weighted tokens that were embedded |
| embedding | vector(256) | L2-normalised feature hash; HNSW index, cosine distance |
| created_at | TIMESTAMPTZ | |

Query: `ORDER BY embedding <=> $1 LIMIT k` filtered by `alert_type`;
similarity is `1 - cosine_distance`.
