"""Tests for Category 4 (Observability/Tracing/PII) + Strategic Model Routing + Secret Management."""

from __future__ import annotations

import io
import json

from family_trip_planner.config.model_router import ModelRouter, ModelTier, TaskComplexity
from family_trip_planner.config.secrets import SecretProvider
from family_trip_planner.observability.pii_redactor import PIIRedactor
from family_trip_planner.observability.structured_logging import (
    configure_structured_logging,
    log_intent_vs_outcome,
)
from family_trip_planner.observability.tracing import configure_tracing, get_tracer


def test_structured_json_logging_intent_vs_outcome_and_pii_redaction() -> None:
    configure_tracing(force=True)
    buffer = io.StringIO()
    logger = configure_structured_logging(stream=buffer)
    tracer = get_tracer("test_tracer")

    with tracer.start_as_current_span("test.trip_turn"):
        log_intent_vs_outcome(
            logger,
            phase="intent",
            agent_name="family_trip_coordinator",
            action_name="search_regional_family_hotels",
            session_id="sess-99",
            intent={"region": "Galilee", "email": "secret@example.com"},
            status="pending",
        )
        log_intent_vs_outcome(
            logger,
            phase="outcome",
            agent_name="family_trip_coordinator",
            action_name="search_regional_family_hotels",
            session_id="sess-99",
            outcome={"total_results": 8, "intent_matched_outcome": True},
            latency_ms=42.5,
            status="success",
        )

    lines = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
    assert len(lines) == 2

    intent_log, outcome_log = lines
    assert intent_log["metadata"]["event_type"] == "agent_intent"
    assert intent_log["metadata"]["intent"]["email"] == "[REDACTED_SENSITIVE_FIELD]"
    assert "trace_id" in intent_log and len(intent_log["trace_id"]) == 32
    assert "span_id" in intent_log and len(intent_log["span_id"]) == 16

    assert outcome_log["metadata"]["event_type"] == "agent_outcome"
    assert outcome_log["metadata"]["outcome"]["intent_matched_outcome"] is True
    assert outcome_log["trace_id"] == intent_log["trace_id"]


def test_pii_redactor_scrubs_all_sensitive_patterns() -> None:
    redactor = PIIRedactor()
    sample = (
        "Email alice@family.org, phone +972-50-123-4567, "
        "card 4111-1111-1111-1111, ssn 123-45-6789, passport IL987654."
    )
    res = redactor.redact_text(sample)
    assert res.findings_count >= 5
    assert "alice@family.org" not in res.redacted_text
    assert "4111-1111-1111-1111" not in res.redacted_text
    assert "123-45-6789" not in res.redacted_text
    assert "IL987654" not in res.redacted_text


def test_strategic_model_routing_flash_vs_pro() -> None:
    router = ModelRouter()

    intake = router.select_model(TaskComplexity.INTAKE_AND_ROUTING)
    assert intake.tier == ModelTier.FAST
    assert "flash" in intake.model_name

    abroad = router.select_model(TaskComplexity.ABROAD_PACKAGE_SYNTHESIS)
    assert abroad.tier == ModelTier.REASONING
    assert "pro" in abroad.model_name

    dynamic_abroad = router.select_for_trip_scope(is_abroad=True, num_kids=2)
    assert dynamic_abroad.tier == ModelTier.REASONING


def test_secret_provider_uses_backend_first_then_env_and_rejects_placeholders(monkeypatch) -> None:
    class _FakeSecretManager:
        def access_secret(self, secret_id: str, version: str = "latest") -> str | None:
            return "sm-secret-value" if secret_id == "serpapi-api-key" else None

    provider = SecretProvider(backend=_FakeSecretManager())
    assert provider.get_secret("serpapi-api-key") == "sm-secret-value"

    monkeypatch.setenv("GOOGLE_API_KEY", "your-gemini-api-key-here")
    assert provider.get_secret("gemini-api-key") is None

    provider.clear_cache()
    monkeypatch.setenv("GOOGLE_API_KEY", "real-dev-key-12345")
    assert provider.get_secret("gemini-api-key") == "real-dev-key-12345"
