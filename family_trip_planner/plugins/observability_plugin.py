"""ADK BasePlugin for structured JSON observability, Intent vs. Outcome capture,
OpenTelemetry distributed tracing, and non-blocking async memory hooks.
"""

from __future__ import annotations

import time
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin
from opentelemetry.trace import Status, StatusCode

from ..observability.structured_logging import get_logger, log_intent_vs_outcome
from ..observability.tracing import get_tracer

logger = get_logger("plugins.observability")
tracer = get_tracer("family_trip_planner.plugin")


class ObservabilityAndMemoryPlugin(BasePlugin):
    """Captures Intent vs. Outcome logs and linked OpenTelemetry spans for every agent/tool."""

    def __init__(self) -> None:
        super().__init__(name="family_trip_observability_plugin")
        self._active_tool_spans: dict[str, tuple[Any, float, dict[str, Any]]] = {}
        self._active_agent_spans: dict[str, tuple[Any, float]] = {}

    @staticmethod
    def _session_id_from_context(ctx: Any) -> str:
        inv = getattr(ctx, "_invocation_context", None)
        session = getattr(inv, "session", None) if inv is not None else getattr(ctx, "session", None)
        return str(getattr(session, "id", "unknown_session"))

    @staticmethod
    def _agent_name_from_context(ctx: Any) -> str:
        name = getattr(ctx, "agent_name", None)
        if name:
            return str(name)
        inv = getattr(ctx, "_invocation_context", None)
        agent = getattr(inv, "agent", None) if inv is not None else None
        return str(getattr(agent, "name", "unknown_agent"))

    async def before_agent_callback(
        self,
        *,
        agent: Any,
        callback_context: Any,
    ) -> Any:
        agent_name = str(getattr(agent, "name", "unknown_agent"))
        session_id = self._session_id_from_context(callback_context)
        span = tracer.start_span(f"agent.run.{agent_name}")
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("session.id", session_id)
        key = f"{session_id}:{agent_name}"
        self._active_agent_spans[key] = (span, time.perf_counter())

        log_intent_vs_outcome(
            logger,
            phase="intent",
            agent_name=agent_name,
            action_name=f"invoke_agent:{agent_name}",
            session_id=session_id,
            intent={"agent": agent_name, "description": str(getattr(agent, "description", ""))[:200]},
            status="started",
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: Any,
        callback_context: Any,
    ) -> Any:
        agent_name = str(getattr(agent, "name", "unknown_agent"))
        session_id = self._session_id_from_context(callback_context)
        key = f"{session_id}:{agent_name}"
        entry = self._active_agent_spans.pop(key, None)
        latency_ms = 0.0
        if entry is not None:
            span, started = entry
            latency_ms = (time.perf_counter() - started) * 1000.0
            span.set_attribute("agent.latency_ms", round(latency_ms, 2))
            span.set_status(Status(StatusCode.OK))
            span.end()

        log_intent_vs_outcome(
            logger,
            phase="outcome",
            agent_name=agent_name,
            action_name=f"invoke_agent:{agent_name}",
            session_id=session_id,
            outcome={"completed": True},
            latency_ms=latency_ms,
            status="success",
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        tool_name = str(getattr(tool, "name", "unknown_tool"))
        agent_name = self._agent_name_from_context(tool_context)
        session_id = self._session_id_from_context(tool_context)
        call_key = str(getattr(tool_context, "function_call_id", None) or f"{session_id}:{tool_name}")

        span = tracer.start_span(f"tool.execute.{tool_name}")
        span.set_attribute("tool.name", tool_name)
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("session.id", session_id)

        intent_record = {
            "intended_tool": tool_name,
            "argument_keys": sorted(tool_args.keys()),
            "arguments": tool_args,
        }
        self._active_tool_spans[call_key] = (span, time.perf_counter(), intent_record)

        log_intent_vs_outcome(
            logger,
            phase="intent",
            agent_name=agent_name,
            action_name=tool_name,
            session_id=session_id,
            intent=intent_record,
            status="pending",
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = str(getattr(tool, "name", "unknown_tool"))
        agent_name = self._agent_name_from_context(tool_context)
        session_id = self._session_id_from_context(tool_context)
        call_key = str(getattr(tool_context, "function_call_id", None) or f"{session_id}:{tool_name}")

        entry = self._active_tool_spans.pop(call_key, None)
        latency_ms = 0.0
        intent_record: dict[str, Any] = {"intended_tool": tool_name}
        result_status = str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        is_error = result_status == "error"

        if entry is not None:
            span, started, intent_record = entry
            latency_ms = (time.perf_counter() - started) * 1000.0
            span.set_attribute("tool.latency_ms", round(latency_ms, 2))
            span.set_attribute("tool.status", result_status)
            span.set_status(Status(StatusCode.ERROR if is_error else StatusCode.OK))
            span.end()

        outcome_record: dict[str, Any] = {
            "tool_status": result_status,
            "intent_matched_outcome": not is_error,
        }
        if isinstance(result, dict):
            for metric_key in ("total_results", "total_ranked", "total_found", "error_code"):
                if metric_key in result:
                    outcome_record[metric_key] = result[metric_key]

        log_intent_vs_outcome(
            logger,
            phase="outcome",
            agent_name=agent_name,
            action_name=tool_name,
            session_id=session_id,
            intent=intent_record,
            outcome=outcome_record,
            latency_ms=latency_ms,
            status="error" if is_error else "success",
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = str(getattr(tool, "name", "unknown_tool"))
        agent_name = self._agent_name_from_context(tool_context)
        session_id = self._session_id_from_context(tool_context)
        call_key = str(getattr(tool_context, "function_call_id", None) or f"{session_id}:{tool_name}")

        entry = self._active_tool_spans.pop(call_key, None)
        latency_ms = 0.0
        intent_record: dict[str, Any] = {"intended_tool": tool_name}
        if entry is not None:
            span, started, intent_record = entry
            latency_ms = (time.perf_counter() - started) * 1000.0
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, str(error)))
            span.end()

        log_intent_vs_outcome(
            logger,
            phase="outcome",
            agent_name=agent_name,
            action_name=tool_name,
            session_id=session_id,
            intent=intent_record,
            outcome={
                "intent_matched_outcome": False,
                "exception_type": type(error).__name__,
            },
            latency_ms=latency_ms,
            status="error",
        )
        return None
