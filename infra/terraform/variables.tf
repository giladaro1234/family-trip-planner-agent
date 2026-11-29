variable "project_id" {
  description = "Google Cloud project ID where the Family Trip Planner Agent will be deployed."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Cloud SQL, Vertex AI, and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (staging or production)."
  type        = string
  default     = "production"
}

variable "service_name" {
  description = "Base name for Cloud Run service, IAM service account, and resources."
  type        = string
  default     = "family-trip-planner-agent"
}

variable "container_image" {
  description = "Full Artifact Registry container image URI for the ADK agent."
  type        = string
}

variable "db_tier" {
  description = "Cloud SQL PostgreSQL machine tier for persistent ADK sessions."
  type        = string
  default     = "db-f1-micro"
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud DLP API redaction in logs and memory pipelines."
  type        = bool
  default     = true
}

variable "model_armor_template" {
  description = "Optional Google Cloud Model Armor template resource name."
  type        = string
  default     = ""
}
