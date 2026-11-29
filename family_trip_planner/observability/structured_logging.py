"""Structured JSON logging compatible with Google Cloud Logging.

Every log record is emitted as a single-line JSON document containing:
- ``severity``, ``timestamp``, ``logger``, ``message``
- ``trace_id`` and ``span_id`` correlated with active OpenTelemetry spans
- PII-redacted structured ``metadata`` fields (including explicit ``intent`` vs.
  ``outcome`` capture fields for AgentOps auditing)
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from ..config.settings import Settings, get_settings
from .pii_redactor import PIIRedactor, get_pii_redactor
from .tracing import get_current_trace_context

_RESERVED_RECORD_KEYS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


class StructuredJsonFormatter(logging.Formatter):
    """Formats Python LogRecords as PII-redacted Cloud Logging JSON objects."""

    def __init__(self, redactor: PIIRedactor | None = None, gcp_project_id: str = "") -> None:
        super().__init__()
        self._redactor = redactor or get_pii_redactor()
        self._gcp_project_id = gcp_project_id

    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = get_current_trace_context()
        raw_message = record.getMessage()
        redacted_msg = self._redactor.redact_text(raw_message).redacted_text

        extra_fields: dict[str, Any] = {}
        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_KEYS and not key.startswith("_"):
                extra_fields[key] = self._redactor.redact_data(value)

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": redacted_msg,
        }
        if trace_id:
            payload["trace_id"] = trace_id
            if self._gcp_project_id:
                payload["logging.googleapis.com/trace"] = (
                    f"projects/{self._gcp_project_id}/traces/{trace_id}"
                )
        if span_id:
            payload["span_id"] = span_id
            payload["logging.googleapis.com/spanId"] = span_id
        if extra_fields:
            payload["metadata"] = extra_fields
        if record.exc_info:
            payload["exception"] = self._redactor.redact_text(
                self.formatException(record.exc_info)
            ).redacted_text

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_structured_logging(
    settings: Settings | None = None,
    *,
    stream: Any = None,
) -> logging.Logger:
    """Attach the structured JSON formatter to the root application logger."""
    cfg = settings or get_settings()
    app_logger = logging.getLogger("family_trip_planner")
    app_logger.setLevel(getattr(logging, cfg.log_level.upper(), logging.INFO))
    app_logger.handlers.clear()

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(
        StructuredJsonFormatter(
            redactor=get_pii_redactor(),
            gcp_project_id=cfg.gcp_project_id,
        )
    )
    app_logger.addHandler(handler)
    app_logger.propagate = False
    return app_logger


def get_logger(name: str) -> logging.Logger:
    """Return a structured logger scoped under ``family_trip_planner``."""
    if not name.startswith("family_trip_planner"):
        name = f"family_trip_planner.{name}"
    return logging.getLogger(name)


def log_intent_vs_outcome(
    logger: logging.Logger,
    *,
    phase: str,
    agent_name: str,
    action_name: str,
    session_id: str | None = None,
    intent: dict[str, Any] | None = None,
    outcome: dict[str, Any] | None = None,
    latency_ms: float | None = None,
    status: str = "pending",
) -> None:
    """Emit a standardized structured audit event comparing agent intent vs. outcome."""
    record_extra: dict[str, Any] = {
        "event_type": f"agent_{phase}",
        "agent_name": agent_name,
        "action_name": action_name,
        "session_id": session_id or "unknown",
        "status": status,
    }
    if intent is not None:
        record_extra["intent"] = intent
    if outcome is not None:
        record_extra["outcome"] = outcome
    if latency_ms is not None:
        record_extra["latency_ms"] = round(latency_ms, 2)

    level = logging.ERROR if status == "error" else logging.INFO
    logger.log(
        level,
        "Agent %s [%s] %s -> status=%s",
        phase,
        agent_name,
        action_name,
        status,
        extra=record_extra,
    )
