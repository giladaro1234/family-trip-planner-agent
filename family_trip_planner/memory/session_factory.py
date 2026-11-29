"""ADK persistent session service and memory bank service factories.

Connects the agent to:
- ``DatabaseSessionService`` (SQLite via ``aiosqlite`` locally or Cloud SQL
  PostgreSQL via ``asyncpg`` in GCP production), or ``VertexAiSessionService``
  when deployed to Vertex AI Agent Engine.
- ``VertexAiMemoryBankService`` when deployed to Vertex AI Agent Engine, or
  ``InMemoryMemoryService`` paired with ``PersistentFamilyMemoryStore`` locally.
"""

from __future__ import annotations

from pathlib import Path

from ..config.secrets import SecretProvider, get_secret_provider
from ..config.settings import Settings, get_settings
from ..observability.structured_logging import get_logger

logger = get_logger("memory.session_factory")


def _ensure_sqlite_parent_dir(db_url: str) -> None:
    if db_url.startswith("sqlite+aiosqlite:///"):
        raw_path = db_url.removeprefix("sqlite+aiosqlite:///")
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def build_adk_session_service(
    settings: Settings | None = None,
    secrets: SecretProvider | None = None,
):
    """Instantiate a persistent ADK session service for multi-turn state."""
    cfg = settings or get_settings()
    sec = secrets or get_secret_provider()

    if cfg.vertex_agent_engine_id and cfg.gcp_project_id:
        from google.adk.sessions import VertexAiSessionService

        logger.info(
            "Using VertexAiSessionService for managed persistent sessions",
            extra={"gcp_location": cfg.gcp_location},
        )
        return VertexAiSessionService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    db_url = sec.get_secret("session-db-url") or cfg.session_db_url
    _ensure_sqlite_parent_dir(db_url)

    from google.adk.sessions import DatabaseSessionService

    logger.info(
        "Using DatabaseSessionService for persistent session storage",
        extra={"dialect": db_url.split("://", 1)[0]},
    )
    return DatabaseSessionService(db_url=db_url)


def build_adk_memory_service(settings: Settings | None = None):
    """Instantiate an ADK memory service (Vertex AI Memory Bank in GCP, SQLite/local dev)."""
    cfg = settings or get_settings()

    if cfg.vertex_agent_engine_id and cfg.gcp_project_id:
        from google.adk.memory import VertexAiMemoryBankService

        logger.info(
            "Using VertexAiMemoryBankService for managed long-term memory",
            extra={"gcp_location": cfg.gcp_location},
        )
        return VertexAiMemoryBankService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()
