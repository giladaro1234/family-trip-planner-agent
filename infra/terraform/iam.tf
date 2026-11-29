resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "Family Trip Planner ADK Agent Runtime Service Account"
  description  = "Least-privilege identity for Cloud Run agent execution, Secret Manager, Cloud SQL, Vertex AI, DLP, and Cloud Trace."

  depends_on = [google_project_service.enabled_apis]
}

locals {
  runtime_iam_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_iam_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}
