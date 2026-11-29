"""OpenTelemetry distributed tracing setup for end-to-end request correlation.

Links every user query -> coordinator span -> parallel hotel/flight tool spans
-> ranking/synthesis span -> async memory consolidation span, exporting traces
to Google Cloud Trace, OTLP, or console depending on configuration.
"""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)

from ..config.settings import Settings, get_settings

_CONFIGURED = False


def configure_tracing(settings: Settings | None = None, *, force: bool = False) -> TracerProvider:
    """Initialize and register the OpenTelemetry TracerProvider."""
    global _CONFIGURED
    cfg = settings or get_settings()

    if _CONFIGURED and not force:
        current = trace.get_tracer_provider()
        if isinstance(current, TracerProvider):
            return current

    resource = Resource.create(
        {
            "service.name": cfg.otel_service_name,
            "deployment.environment": cfg.environment,
        }
    )
    provider = TracerProvider(resource=resource)

    exporter_kind = cfg.otel_exporter
    if exporter_kind == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif exporter_kind == "otlp" and cfg.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=cfg.otel_exporter_otlp_endpoint))
        )
    elif exporter_kind == "gcp_trace" and cfg.gcp_project_id:
        try:
            from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
                CloudTraceSpanExporter,
            )

            provider.add_span_processor(
                BatchSpanProcessor(CloudTraceSpanExporter(project_id=cfg.gcp_project_id))
            )
        except ImportError:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    _CONFIGURED = True
    return provider


def get_tracer(name: str = "family_trip_planner") -> trace.Tracer:
    """Return an OpenTelemetry tracer scoped to the given component name."""
    return trace.get_tracer(name)


def get_current_trace_context() -> tuple[str | None, str | None]:
    """Return the active ``(trace_id_hex, span_id_hex)`` for log correlation."""
    span = trace.get_current_span()
    if span is None:
        return None, None
    ctx = span.get_span_context()
    if not ctx or not ctx.is_valid:
        return None, None
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
