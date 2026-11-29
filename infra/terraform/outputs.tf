output "cloud_run_service_url" {
  description = "HTTPS URL of the deployed Family Trip Planner ADK Agent on Cloud Run."
  value       = google_cloud_run_v2_service.agent_service.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account email assigned to the agent."
  value       = google_service_account.agent_runtime.email
}

output "cloud_sql_connection_name" {
  description = "Cloud SQL connection name for ADK DatabaseSessionService."
  value       = google_sql_database_instance.adk_sessions.connection_name
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository path."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}"
}

output "secret_manager_ids" {
  description = "Secret Manager secret IDs provisioned for runtime injection."
  value       = concat(keys(google_secret_manager_secret.api_keys), [google_secret_manager_secret.session_db_url.secret_id])
}
