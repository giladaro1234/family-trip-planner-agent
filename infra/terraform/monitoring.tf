# Log-based metric tracking policy guardrail blocks emitted by SafetyAndPolicyGuardrailPlugin
resource "google_logging_metric" "guardrail_blocks" {
  name        = "family_trip_planner_guardrail_blocks"
  description = "Counts incoming prompts or tool invocations blocked by SafetyAndPolicyGuardrailPlugin."
  filter      = "resource.type=\"cloud_run_revision\" AND jsonPayload.logger=\"family_trip_planner.plugins.guardrails\" AND jsonPayload.severity=\"WARNING\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.enabled_apis]
}

# Alert policy when agent tool execution errors spike
resource "google_monitoring_alert_policy" "agent_error_rate" {
  display_name = "Family Trip Planner - Elevated Agent Tool Error Rate"
  combiner     = "OR"

  conditions {
    display_name = "Cloud Run 5xx Error Rate > 5%"

    condition_threshold {
      filter          = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${var.service_name}\" AND metric.type=\"run.googleapis.com/request_count\" AND metric.labels.response_code_class=\"5xx\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 5

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  depends_on = [google_project_service.enabled_apis]
}
