"""Runtime configuration, read once from environment variables.

No third-party settings library on purpose: the core (detectors, policy, evals)
must import with nothing but the standard library installed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from functools import lru_cache

try:  # optional: load backend/.env when running locally
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - dotenv is optional
    pass


def _str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _opt(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, "").strip() or default
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # --- process ---------------------------------------------------------
    role: str = "all"  # all | api | ingestor | agent
    database_url: str | None = None
    redis_url: str | None = None
    db_pool_max: int = 4
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    dashboard_url: str = "http://localhost:5173"

    # --- market feed -----------------------------------------------------
    market_feed: str = "auto"  # auto | binance | coinbase | synthetic
    symbols: list[str] = field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])

    # --- simulator -------------------------------------------------------
    sim_enabled: bool = True
    sim_accounts: int = 60
    sim_event_interval_ms: int = 350
    sim_anomaly_min_s: float = 12.0
    sim_anomaly_max_s: float = 26.0
    idle_mode: bool = True
    idle_after_s: int = 120
    idle_anomaly_min_s: float = 150.0
    idle_anomaly_max_s: float = 300.0
    idle_escalations: bool = False
    max_pending_reviews: int = 8
    review_sla_minutes: int = 120
    chaos_cooldown_s: int = 20

    # --- autonomy policy -------------------------------------------------
    exposure_escalation_usd: float = 50_000.0
    exposure_hard_cap_usd: float = 250_000.0
    confidence_floor: float = 0.70
    restricted_countries: list[str] = field(default_factory=lambda: ["IR", "KP", "CU"])
    precedent_recall_similarity: float = 0.75
    precedent_strong_similarity: float = 0.90
    precedent_min_dismissals: int = 2

    # --- LLM (optional; rules engine is always on) -----------------------
    llm_provider: str = "auto"  # auto | groq | gemini | anthropic | custom | none
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_mode: str = "selective"  # off | selective | always
    llm_max_per_min: int = 3
    llm_max_per_day: int = 100
    llm_timeout_s: float = 12.0
    groq_api_key: str | None = None
    gemini_api_key: str | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    # --- Slack -----------------------------------------------------------
    slack_bot_token: str | None = None
    slack_signing_secret: str | None = None
    slack_channel_id: str | None = None
    allow_dashboard_review: bool = True

    # --- housekeeping ----------------------------------------------------
    retention_max_cases: int = 5000
    retention_max_audit: int = 30000

    @property
    def slack_can_post(self) -> bool:
        return bool(self.slack_bot_token and self.slack_channel_id)

    @property
    def slack_interactive(self) -> bool:
        return bool(self.slack_bot_token and self.slack_signing_secret)

    def with_overrides(self, **changes: object) -> "Settings":
        return replace(self, **changes)


def load_settings() -> Settings:
    return Settings(
        role=_str("ROLE", "all").lower(),
        database_url=_opt("DATABASE_URL"),
        redis_url=_opt("REDIS_URL"),
        db_pool_max=_int("DB_POOL_MAX", 4),
        cors_origins=_list("CORS_ORIGINS", "*"),
        dashboard_url=_str("DASHBOARD_URL", "http://localhost:5173").rstrip("/"),
        market_feed=_str("MARKET_FEED", "auto").lower(),
        symbols=[s.upper() for s in _list("SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT")],
        sim_enabled=_bool("SIM_ENABLED", True),
        sim_accounts=_int("SIM_ACCOUNTS", 60),
        sim_event_interval_ms=_int("SIM_EVENT_INTERVAL_MS", 350),
        sim_anomaly_min_s=_float("SIM_ANOMALY_MIN_S", 12.0),
        sim_anomaly_max_s=_float("SIM_ANOMALY_MAX_S", 26.0),
        idle_mode=_bool("IDLE_MODE", True),
        idle_after_s=_int("IDLE_AFTER_S", 120),
        idle_anomaly_min_s=_float("IDLE_ANOMALY_MIN_S", 150.0),
        idle_anomaly_max_s=_float("IDLE_ANOMALY_MAX_S", 300.0),
        idle_escalations=_bool("IDLE_ESCALATIONS", False),
        max_pending_reviews=_int("MAX_PENDING_REVIEWS", 8),
        review_sla_minutes=_int("REVIEW_SLA_MINUTES", 120),
        chaos_cooldown_s=_int("CHAOS_COOLDOWN_S", 20),
        exposure_escalation_usd=_float("EXPOSURE_ESCALATION_USD", 50_000.0),
        exposure_hard_cap_usd=_float("EXPOSURE_HARD_CAP_USD", 250_000.0),
        confidence_floor=_float("CONFIDENCE_FLOOR", 0.70),
        restricted_countries=[c.upper() for c in _list("RESTRICTED_COUNTRIES", "IR,KP,CU")],
        precedent_recall_similarity=_float("PRECEDENT_RECALL_SIMILARITY", 0.75),
        precedent_strong_similarity=_float("PRECEDENT_STRONG_SIMILARITY", 0.90),
        precedent_min_dismissals=_int("PRECEDENT_MIN_DISMISSALS", 2),
        llm_provider=_str("LLM_PROVIDER", "auto").lower(),
        llm_model=_opt("LLM_MODEL"),
        llm_base_url=_opt("LLM_BASE_URL"),
        llm_mode=_str("LLM_MODE", "selective").lower(),
        llm_max_per_min=_int("LLM_MAX_PER_MIN", 3),
        llm_max_per_day=_int("LLM_MAX_PER_DAY", 100),
        llm_timeout_s=_float("LLM_TIMEOUT_S", 12.0),
        groq_api_key=_opt("GROQ_API_KEY"),
        gemini_api_key=_opt("GEMINI_API_KEY"),
        anthropic_api_key=_opt("ANTHROPIC_API_KEY"),
        openai_api_key=_opt("OPENAI_API_KEY"),
        slack_bot_token=_opt("SLACK_BOT_TOKEN"),
        slack_signing_secret=_opt("SLACK_SIGNING_SECRET"),
        slack_channel_id=_opt("SLACK_CHANNEL_ID"),
        allow_dashboard_review=_bool("ALLOW_DASHBOARD_REVIEW", True),
        retention_max_cases=_int("RETENTION_MAX_CASES", 5000),
        retention_max_audit=_int("RETENTION_MAX_AUDIT", 30000),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
