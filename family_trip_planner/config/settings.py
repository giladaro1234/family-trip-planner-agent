"""Typed runtime settings for the Family Trip Planner Agent.

All sensitive credentials (API keys, database passwords) are intentionally
excluded from hardcoded defaults and loaded via ``SecretProvider`` backed by
Google Cloud Secret Manager in production or local environment variables during
development.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    """Application-wide runtime configuration."""

    model_config = ConfigDict(extra="ignore")

    app_name: str = Field(default="family_trip_planner")
    environment: Literal["local", "staging", "production"] = Field(
        default="local",
        description="Deployment environment name.",
    )

    # Google Cloud settings
    gcp_project_id: str = Field(default="", description="GCP project ID for Secret Manager, DLP, and Cloud Trace.")
    gcp_location: str = Field(default="us-central1", description="GCP region for Vertex AI and Cloud Run.")
    use_secret_manager: bool = Field(
        default=False,
        description="When True, fetch API keys and DB credentials from Google Cloud Secret Manager.",
    )
    enable_cloud_dlp: bool = Field(
        default=False,
        description="When True, use Google Cloud DLP API for PII redaction in addition to local scrubbers.",
    )
    model_armor_template: str = Field(
        default="",
        description="Optional Google Cloud Model Armor template resource path for prompt/response screening.",
    )

    # Strategic model routing tiers
    fast_model_name: str = Field(
        default="gemini-2.5-flash",
        description="Low-latency Gemini model for intake, tool orchestration, and compaction.",
    )
    reasoning_model_name: str = Field(
        default="gemini-2.5-pro",
        description="High-reasoning Gemini model for multi-criteria family trip synthesis and self-evaluation.",
    )

    # Search provider mode
    search_provider_mode: Literal["hybrid", "live", "synthetic"] = Field(
        default="hybrid",
        description=(
            "'hybrid' queries live hotel/flight APIs when keys exist and falls back to synthetic data; "
            "'synthetic' runs deterministically offline for CI and evaluation suites."
        ),
    )

    # Persistent storage
    session_db_url: str = Field(
        default="sqlite+aiosqlite:///./data/family_trip_sessions.db",
        description="Async SQLAlchemy URL for ADK DatabaseSessionService.",
    )
    memory_db_path: str = Field(
        default="./data/family_trip_memory.db",
        description="Local SQLite path for persistent cross-session family travel memory.",
    )
    vertex_agent_engine_id: str = Field(
        default="",
        description="Optional Vertex AI Agent Engine resource ID for VertexAiMemoryBankService.",
    )

    # Context compaction & caching
    compaction_interval: int = Field(
        default=4,
        ge=1,
        description="Number of invocations before ADK sliding-window event compaction runs.",
    )
    compaction_overlap_size: int = Field(
        default=1,
        ge=0,
        description="Number of overlapping invocations retained between consecutive summaries.",
    )
    compaction_token_threshold: int = Field(
        default=12000,
        ge=1000,
        description="Prompt token threshold triggering post-invocation compaction.",
    )
    compaction_event_retention_size: int = Field(
        default=6,
        ge=1,
        description="Number of most recent raw events preserved during token-triggered compaction.",
    )
    context_cache_ttl_seconds: int = Field(
        default=1800,
        ge=60,
        description="TTL in seconds for ADK ContextCacheConfig.",
    )

    # Observability
    log_level: str = Field(default="INFO")
    otel_service_name: str = Field(default="family-trip-planner-agent")
    otel_exporter: Literal["console", "otlp", "gcp_trace", "none"] = Field(default="none")
    otel_exporter_otlp_endpoint: str = Field(default="")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load runtime settings from environment variables."""
    return Settings(
        environment=os.getenv("ENVIRONMENT", "local"),  # type: ignore[arg-type]
        gcp_project_id=os.getenv("GCP_PROJECT_ID", ""),
        gcp_location=os.getenv("GCP_LOCATION", "us-central1"),
        use_secret_manager=_parse_bool(os.getenv("USE_SECRET_MANAGER"), False),
        enable_cloud_dlp=_parse_bool(os.getenv("ENABLE_CLOUD_DLP"), False),
        model_armor_template=os.getenv("MODEL_ARMOR_TEMPLATE", ""),
        fast_model_name=os.getenv("FAST_MODEL_NAME", "gemini-2.5-flash"),
        reasoning_model_name=os.getenv("REASONING_MODEL_NAME", "gemini-2.5-pro"),
        search_provider_mode=os.getenv("SEARCH_PROVIDER_MODE", "hybrid"),  # type: ignore[arg-type]
        session_db_url=os.getenv(
            "SESSION_DB_URL",
            "sqlite+aiosqlite:///./data/family_trip_sessions.db",
        ),
        memory_db_path=os.getenv("MEMORY_DB_PATH", "./data/family_trip_memory.db"),
        vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID", ""),
        compaction_interval=int(os.getenv("COMPACTION_INTERVAL", "4")),
        compaction_overlap_size=int(os.getenv("COMPACTION_OVERLAP_SIZE", "1")),
        compaction_token_threshold=int(os.getenv("COMPACTION_TOKEN_THRESHOLD", "12000")),
        compaction_event_retention_size=int(os.getenv("COMPACTION_EVENT_RETENTION_SIZE", "6")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "family-trip-planner-agent"),
        otel_exporter=os.getenv("OTEL_EXPORTER", "none"),  # type: ignore[arg-type]
        otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", ""),
    )
