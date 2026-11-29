"""Secure secret retrieval backed by Google Cloud Secret Manager.

Enforces zero hardcoded credentials across the repository. In production
(``USE_SECRET_MANAGER=true`` and ``GCP_PROJECT_ID`` configured), secrets are
fetched from Google Cloud Secret Manager and cached in memory. In local
development or CI, environment variables are read safely without ever logging
secret values.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Protocol

from .settings import Settings, get_settings

logger = logging.getLogger(__name__)

# Canonical mapping between logical secret IDs in Secret Manager and env var names.
SECRET_ENV_MAP: dict[str, str] = {
    "gemini-api-key": "GOOGLE_API_KEY",
    "serpapi-api-key": "SERPAPI_API_KEY",
    "amadeus-client-id": "AMADEUS_CLIENT_ID",
    "amadeus-client-secret": "AMADEUS_CLIENT_SECRET",
    "session-db-url": "SESSION_DB_URL",
}


class SecretBackend(Protocol):
    """Protocol for secret storage backends."""

    def access_secret(self, secret_id: str, version: str = "latest") -> str | None:
        """Return secret value or None if unavailable."""
        ...


class GoogleSecretManagerBackend:
    """Google Cloud Secret Manager backend."""

    def __init__(self, project_id: str) -> None:
        self._project_id = project_id
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google.cloud import secretmanager  # type: ignore[import-untyped]

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def access_secret(self, secret_id: str, version: str = "latest") -> str | None:
        """Fetch a secret payload from Google Cloud Secret Manager."""
        if not self._project_id:
            return None
        resource_name = f"projects/{self._project_id}/secrets/{secret_id}/versions/{version}"
        try:
            client = self._get_client()
            response = client.access_secret_version(request={"name": resource_name})
            return response.payload.data.decode("utf-8").strip()
        except Exception as exc:  # noqa: BLE001
            # Never log secret contents; log only secret identifier and error type.
            logger.warning(
                "Secret Manager lookup failed; falling back to environment",
                extra={"secret_id": secret_id, "error_type": type(exc).__name__},
            )
            return None


class SecretProvider:
    """Unified secret provider with Secret Manager primary and env var fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        backend: SecretBackend | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._cache: dict[str, str | None] = {}
        if backend is not None:
            self._backend: SecretBackend | None = backend
        elif self._settings.use_secret_manager and self._settings.gcp_project_id:
            self._backend = GoogleSecretManagerBackend(self._settings.gcp_project_id)
        else:
            self._backend = None

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Resolve a secret by Secret Manager ID or environment variable name.

        Args:
            secret_id: Secret Manager secret name (e.g. ``serpapi-api-key``).
            env_var: Optional override for the fallback environment variable.
            required: If True, raise ``RuntimeError`` when the secret cannot be found.

        Returns:
            The secret string if found, otherwise ``None``.
        """
        if secret_id in self._cache:
            value = self._cache[secret_id]
        else:
            value = None
            if self._backend is not None:
                value = self._backend.access_secret(secret_id)
            if not value:
                target_env = env_var or SECRET_ENV_MAP.get(secret_id) or secret_id.upper().replace("-", "_")
                raw = os.getenv(target_env, "").strip()
                # Reject obvious template placeholders from .env.example
                if raw and not raw.startswith("your-"):
                    value = raw
            self._cache[secret_id] = value

        if required and not value:
            raise RuntimeError(
                f"Required secret '{secret_id}' is not configured. "
                "Provision it in Google Cloud Secret Manager or export the corresponding environment variable."
            )
        return value

    def clear_cache(self) -> None:
        """Clear cached secret values (useful in tests or secret rotation)."""
        self._cache.clear()


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretProvider:
    """Return the singleton SecretProvider instance."""
    return SecretProvider()
