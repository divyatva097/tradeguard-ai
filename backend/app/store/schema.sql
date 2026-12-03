-- TradeGuard AI database schema (PostgreSQL 15+ with pgvector).
-- Applied idempotently at startup by app/store/postgres.py.
-- GUARDRAIL TG-SCHEMA-01: any change here must update specs/04-data-model.md in the same PR.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS accounts (
    id            TEXT PRIMARY KEY,
    owner_id      TEXT NOT NULL,
    name          TEXT NOT NULL,
    tier          TEXT NOT NULL,
    kyc_level     INTEGER NOT NULL,
    home_country  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',
    flags         JSONB NOT NULL DEFAULT '{}'::jsonb,
    profile       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cases (
    id                  TEXT PRIMARY KEY,
    alert_type          TEXT NOT NULL,
    account_id          TEXT NOT NULL,
    severity            TEXT NOT NULL,
    risk_score          INTEGER NOT NULL,
    confidence          DOUBLE PRECISION NOT NULL,
    exposure_usd        DOUBLE PRECISION NOT NULL DEFAULT 0,
    status              TEXT NOT NULL,
    route               TEXT NOT NULL,
    action              TEXT,
    recommended_action  TEXT NOT NULL,
    interim_action      TEXT,
    summary             TEXT NOT NULL,
    rationale           TEXT NOT NULL,
    escalation_reasons  JSONB NOT NULL DEFAULT '[]'::jsonb,
    learned             TEXT,
    assessment_source   TEXT NOT NULL,
    detected_at         TIMESTAMPTZ NOT NULL,
    decided_at          TIMESTAMPTZ NOT NULL,
    triage_ms           INTEGER NOT NULL,
    resolved_at         TIMESTAMPTZ,
    resolved_by         TEXT,
    human_decision      TEXT,
    note                TEXT,
    slack_channel       TEXT,
    slack_ts            TEXT,
    detail              JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS cases_detected_at_idx ON cases (detected_at DESC);
CREATE INDEX IF NOT EXISTS cases_status_idx ON cases (status);
CREATE INDEX IF NOT EXISTS cases_account_idx ON cases (account_id);

-- Append-only, hash-chained audit trail: hash = sha256(prev_hash | ts | ids | actor | event | detail).
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    ts          TIMESTAMPTZ NOT NULL,
    case_id     TEXT,
    account_id  TEXT,
    actor       TEXT NOT NULL,
    event       TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    prev_hash   TEXT,
    hash        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS audit_case_idx ON audit_log (case_id);

-- Semantic memory of human escalation decisions (pgvector, cosine distance).
CREATE TABLE IF NOT EXISTS decision_memory (
    id              BIGSERIAL PRIMARY KEY,
    case_id         TEXT NOT NULL,
    alert_type      TEXT NOT NULL,
    variant         TEXT,
    account_id      TEXT NOT NULL,
    human_decision  TEXT NOT NULL,
    action_taken    TEXT NOT NULL,
    exposure_usd    DOUBLE PRECISION NOT NULL DEFAULT 0,
    summary         TEXT NOT NULL,
    note            TEXT,
    decided_by      TEXT NOT NULL,
    features        JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding       vector(256) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS decision_memory_embedding_idx
    ON decision_memory USING hnsw (embedding vector_cosine_ops);
