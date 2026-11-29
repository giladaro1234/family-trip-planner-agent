"""Active PII redaction pipeline for logs and persistent memory storage.

Scrubs sensitive personal data (emails, phone numbers, credit card numbers,
passport/ID numbers, SSNs, and explicit sensitive dictionary keys) BEFORE any
payload is written to structured logs or persisted to SQLite / Vertex AI Memory
Bank. Optionally delegates to Google Cloud DLP (Sensitive Data Protection API)
when ``ENABLE_CLOUD_DLP=true`` and ``GCP_PROJECT_ID`` is configured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..config.settings import Settings, get_settings

# Ordered regex patterns for deterministic local PII scrubbing.
_PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "PASSPORT_NUMBER",
        re.compile(r"\b(?:passport(?:\s*(?:no|num|number|#|:))?\s*[:#]?\s*)([A-Z0-9]{6,10})\b", re.IGNORECASE),
        "passport [REDACTED_PASSPORT]",
    ),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)"),
        "[REDACTED_PHONE]",
    ),
]

_SENSITIVE_KEYS = frozenset(
    {
        "email",
        "phone",
        "phone_number",
        "passport",
        "passport_number",
        "credit_card",
        "card_number",
        "cvv",
        "ssn",
        "home_address",
        "street_address",
        "api_key",
        "password",
        "secret",
        "token",
        "authorization",
    }
)


@dataclass(frozen=True)
class RedactionResult:
    """Result returned by ``PIIRedactor.redact_text``."""

    redacted_text: str
    findings_count: int
    finding_types: tuple[str, ...]
    used_cloud_dlp: bool = False


class PIIRedactor:
    """Dual-layer PII redactor supporting Google Cloud DLP + local regex scrubbing."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = None

    def _redact_with_cloud_dlp(self, text: str) -> str | None:
        """Optionally redact text via Google Cloud DLP deidentify_content API."""
        if not (self._settings.enable_cloud_dlp and self._settings.gcp_project_id):
            return None
        try:
            if self._dlp_client is None:
                from google.cloud import dlp_v2  # type: ignore[import-untyped]

                self._dlp_client = dlp_v2.DlpServiceClient()
            parent = f"projects/{self._settings.gcp_project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "PASSPORT"},
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                    {"name": "STREET_ADDRESS"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {"primitive_transformation": {"replace_with_info_type_config": {}}}
                    ]
                }
            }
            response = self._dlp_client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return response.item.value
        except Exception:  # noqa: BLE001
            # Gracefully fall back to local deterministic scrubber so PII never leaks.
            return None

    def redact_text(self, text: str) -> RedactionResult:
        """Scrub PII from a free-form string."""
        if not text:
            return RedactionResult(redacted_text=text, findings_count=0, finding_types=())

        used_dlp = False
        working = text
        dlp_result = self._redact_with_cloud_dlp(working)
        if dlp_result is not None:
            used_dlp = True
            working = dlp_result

        finding_types: list[str] = []
        findings_count = 0
        for label, pattern, replacement in _PII_PATTERNS:
            matches = pattern.findall(working)
            if matches:
                findings_count += len(matches)
                finding_types.append(label)
                working = pattern.sub(replacement, working)

        return RedactionResult(
            redacted_text=working,
            findings_count=findings_count,
            finding_types=tuple(dict.fromkeys(finding_types)),
            used_cloud_dlp=used_dlp,
        )

    def redact_data(self, payload: Any) -> Any:
        """Recursively scrub PII from strings, lists, tuples, and dictionaries."""
        if isinstance(payload, str):
            return self.redact_text(payload).redacted_text
        if isinstance(payload, dict):
            sanitized: dict[str, Any] = {}
            for key, value in payload.items():
                key_lower = str(key).lower()
                if key_lower in _SENSITIVE_KEYS:
                    sanitized[key] = "[REDACTED_SENSITIVE_FIELD]"
                else:
                    sanitized[key] = self.redact_data(value)
            return sanitized
        if isinstance(payload, list):
            return [self.redact_data(item) for item in payload]
        if isinstance(payload, tuple):
            return tuple(self.redact_data(item) for item in payload)
        return payload


_DEFAULT_REDACTOR: PIIRedactor | None = None


def get_pii_redactor() -> PIIRedactor:
    """Return the process-wide PIIRedactor singleton."""
    global _DEFAULT_REDACTOR
    if _DEFAULT_REDACTOR is None:
        _DEFAULT_REDACTOR = PIIRedactor()
    return _DEFAULT_REDACTOR
