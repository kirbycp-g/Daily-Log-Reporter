output "github_pages_environment" {
  description = "Configured GitHub Pages deployment environment name."
  value       = github_repository_environment.github_pages.environment
}

output "configured_model_tiers" {
  description = "Strategic Gemini model routing tiers provisioned as Actions Variables."
  value       = {
    fast      = var.gemini_fast_model
    analysis  = var.gemini_analysis_model
    synthesis = var.gemini_synthesis_model
  }
}

output "gcp_service_account_email" {
  description = "Optional GCP service account email when enable_gcp_runtime = true."
  value       = var.enable_gcp_runtime ? google_service_account.reporter_runner[0].email : null
}

output "gcp_state_bucket" {
  description = "Optional private GCS bucket for persistent ADK session/memory state."
  value       = var.enable_gcp_runtime ? google_storage_bucket.adk_state_bucket[0].name : null
}
