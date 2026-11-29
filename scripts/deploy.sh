#!/usr/bin/env bash
# Deploy the Family Trip Planner ADK Agent using either ADK CLI (`adk deploy`)
# or Terraform + Cloud Run.
#
# Usage:
#   GCP_PROJECT_ID=my-project GCP_REGION=us-central1 ./scripts/deploy.sh [cloud_run|agent_engine|terraform]

set -euo pipefail

MODE="${1:-cloud_run}"
PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID before deploying}"
REGION="${GCP_REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-family-trip-planner-agent}"

case "${MODE}" in
  cloud_run)
    echo "Deploying ${SERVICE_NAME} via Google ADK CLI (adk deploy cloud_run)..."
    adk deploy cloud_run \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --service_name="${SERVICE_NAME}" \
      --app_name="family_trip_planner" \
      --with_ui \
      family_trip_planner
    ;;

  agent_engine)
    STAGING_BUCKET="${VERTEX_STAGING_BUCKET:?Set VERTEX_STAGING_BUCKET=gs://your-bucket for Agent Engine}"
    echo "Deploying ${SERVICE_NAME} to Vertex AI Agent Engine via ADK CLI..."
    adk deploy agent_engine \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --staging_bucket="${STAGING_BUCKET}" \
      --display_name="Family Trip Planner Agent" \
      family_trip_planner
    ;;

  terraform)
    IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${SERVICE_NAME}-repo/${SERVICE_NAME}:latest"
    echo "Building and pushing container image ${IMAGE_URI}..."
    gcloud builds submit --project="${PROJECT_ID}" --tag="${IMAGE_URI}" .
    echo "Applying Terraform infrastructure..."
    cd infra/terraform
    terraform init
    terraform apply \
      -var="project_id=${PROJECT_ID}" \
      -var="region=${REGION}" \
      -var="service_name=${SERVICE_NAME}" \
      -var="container_image=${IMAGE_URI}"
    ;;

  *)
    echo "Unknown mode '${MODE}'. Choose one of: cloud_run, agent_engine, terraform" >&2
    exit 1
    ;;
esac
