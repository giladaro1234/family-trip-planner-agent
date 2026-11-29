# Secret containers provisioned in Google Cloud Secret Manager.
# Populate secret versions out-of-band via `gcloud secrets versions add` —
# NEVER commit secret payloads to Terraform state or source control.

locals {
  managed_secrets = toset([
    "gemini-api-key",
    "serpapi-api-key",
    "amadeus-client-id",
    "amadeus-client-secret",
  ])
}

resource "google_secret_manager_secret" "api_keys" {
  for_each  = local.managed_secrets
  secret_id = each.value

  labels = {
    app         = var.service_name
    environment = var.environment
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "session-db-url"

  labels = {
    app         = var.service_name
    environment = var.environment
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_version" "session_db_url_initial" {
  secret = google_secret_manager_secret.session_db_url.id
  secret_data = (
    "postgresql+asyncpg://${google_sql_user.adk_user.name}:${random_password.db_password.result}"
    "@/${google_sql_database.adk_sessions.name}"
    "?host=/cloudsql/${google_sql_database_instance.adk_sessions.connection_name}"
  )
}
