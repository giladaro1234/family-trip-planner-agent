resource "random_password" "db_password" {
  length           = 24
  special          = true
  override_special = "_-"
}

resource "google_sql_database_instance" "adk_sessions" {
  name                = "${var.service_name}-pg-${var.environment}"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = false

  settings {
    tier = var.db_tier

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }

    ip_configuration {
      ipv4_enabled = true
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_sql_database" "adk_sessions" {
  name     = "adk_sessions"
  instance = google_sql_database_instance.adk_sessions.name
}

resource "google_sql_user" "adk_user" {
  name     = "adk_agent"
  instance = google_sql_database_instance.adk_sessions.name
  password = random_password.db_password.result
}
