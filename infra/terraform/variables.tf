variable "github_owner" {
  description = "GitHub username or organization owning the Daily-Log and Daily-Log-Reporter repositories."
  type        = string
}

variable "daily_log_repo" {
  description = "Name of the private Daily-Log repository where reports and GitHub Pages are published."
  type        = string
  default     = "Daily-Log"
}

variable "reporter_repo" {
  description = "Full slug (<owner>/<repo>) of the reusable Daily-Log-Reporter engine repository."
  type        = string
}

variable "reporter_ref" {
  description = "Git ref (branch, tag, or SHA) of Daily-Log-Reporter to pin in Actions variables."
  type        = string
  default     = "main"
}

variable "gemini_fast_model" {
  description = "Fast/low-cost Gemini model tier for structured extraction and ADK context compaction."
  type        = string
  default     = "gemini-3.5-flash-lite"
}

variable "gemini_analysis_model" {
  description = "Analytical specialist Gemini model tier for pattern and missed-opportunity detection."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "gemini_synthesis_model" {
  description = "Executive reasoning Gemini model tier for synthesis and health scoring."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "require_hitl_deployment_approval" {
  description = "Require manual Human-in-the-Loop reviewer approval before deploying reports to GitHub Pages."
  type        = bool
  default     = false
}

variable "hitl_reviewer_user_ids" {
  description = "Optional list of GitHub numeric user IDs allowed to approve github-pages HITL deployments."
  type        = list(number)
  default     = []
}

variable "gemini_api_key" {
  description = "Sensitive Gemini API key passed via TF_VAR_gemini_api_key or secret manager (never commit in tfvars)."
  type        = string
  sensitive   = true
  default     = ""
}

variable "report_passphrase" {
  description = "Sensitive AES-256-GCM passphrase passed via TF_VAR_report_passphrase (never commit in tfvars)."
  type        = string
  sensitive   = true
  default     = ""
}

variable "enable_gcp_runtime" {
  description = "Optionally provision Google Cloud Run Job, Cloud Scheduler, Secret Manager, and Cloud Trace IAM."
  type        = bool
  default     = false
}

variable "gcp_project_id" {
  description = "Google Cloud project ID (required only when enable_gcp_runtime = true)."
  type        = string
  default     = ""
}

variable "gcp_region" {
  description = "Google Cloud region for Cloud Run Job and Cloud Scheduler."
  type        = string
  default     = "us-central1"
}

variable "container_image" {
  description = "Container image URI for optional Cloud Run Job execution."
  type        = string
  default     = ""
}
