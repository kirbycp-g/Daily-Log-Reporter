# ---------------------------------------------------------------------------
# 1. GitHub Repository Configuration & HITL Environment for Daily-Log
# ---------------------------------------------------------------------------

resource "github_repository_environment" "github_pages" {
  repository  = var.daily_log_repo
  environment = "github-pages"

  dynamic "reviewers" {
    for_each = var.require_hitl_deployment_approval && length(var.hitl_reviewer_user_ids) > 0 ? [1] : []
    content {
      users = var.hitl_reviewer_user_ids
    }
  }
}

resource "github_actions_variable" "reporter_repo" {
  repository    = var.daily_log_repo
  variable_name = "DAILY_LOG_REPORTER_REPO"
  value         = var.reporter_repo
}

resource "github_actions_variable" "reporter_ref" {
  repository    = var.daily_log_repo
  variable_name = "DAILY_LOG_REPORTER_REF"
  value         = var.reporter_ref
}

resource "github_actions_variable" "gemini_fast_model" {
  repository    = var.daily_log_repo
  variable_name = "GEMINI_FAST_MODEL"
  value         = var.gemini_fast_model
}

resource "github_actions_variable" "gemini_analysis_model" {
  repository    = var.daily_log_repo
  variable_name = "GEMINI_ANALYSIS_MODEL"
  value         = var.gemini_analysis_model
}

resource "github_actions_variable" "gemini_synthesis_model" {
  repository    = var.daily_log_repo
  variable_name = "GEMINI_SYNTHESIS_MODEL"
  value         = var.gemini_synthesis_model
}

resource "github_actions_secret" "gemini_api_key" {
  count           = var.gemini_api_key != "" ? 1 : 0
  repository      = var.daily_log_repo
  secret_name     = "GEMINI_API_KEY"
  plaintext_value = var.gemini_api_key
}

resource "github_actions_secret" "report_passphrase" {
  count           = var.report_passphrase != "" ? 1 : 0
  repository      = var.daily_log_repo
  secret_name     = "REPORT_PASSPHRASE"
  plaintext_value = var.report_passphrase
}

# ---------------------------------------------------------------------------
# 2. Optional Google Cloud Runtime, Secret Manager & Cloud Trace Observability
# ---------------------------------------------------------------------------

resource "google_service_account" "reporter_runner" {
  count        = var.enable_gcp_runtime ? 1 : 0
  project      = var.gcp_project_id
  account_id   = "daily-log-reporter-sa"
  display_name = "Daily-Log Reporter Google ADK Runner"
}

resource "google_project_iam_member" "cloud_trace_agent" {
  count   = var.enable_gcp_runtime ? 1 : 0
  project = var.gcp_project_id
  role    = "roles/cloudtrace.agent"
  member  = "serviceAccount:${google_service_account.reporter_runner[0].email}"
}

resource "google_project_iam_member" "log_writer" {
  count   = var.enable_gcp_runtime ? 1 : 0
  project = var.gcp_project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.reporter_runner[0].email}"
}

resource "google_secret_manager_secret" "gemini_api_key" {
  count     = var.enable_gcp_runtime ? 1 : 0
  project   = var.gcp_project_id
  secret_id = "daily-log-reporter-gemini-api-key"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "report_passphrase" {
  count     = var.enable_gcp_runtime ? 1 : 0
  project   = var.gcp_project_id
  secret_id = "daily-log-reporter-passphrase"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "gemini_secret_accessor" {
  count     = var.enable_gcp_runtime ? 1 : 0
  project   = var.gcp_project_id
  secret_id = google_secret_manager_secret.gemini_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.reporter_runner[0].email}"
}

resource "google_secret_manager_secret_iam_member" "passphrase_secret_accessor" {
  count     = var.enable_gcp_runtime ? 1 : 0
  project   = var.gcp_project_id
  secret_id = google_secret_manager_secret.report_passphrase[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.reporter_runner[0].email}"
}

resource "google_storage_bucket" "adk_state_bucket" {
  count                       = var.enable_gcp_runtime ? 1 : 0
  project                     = var.gcp_project_id
  name                        = "${var.gcp_project_id}-daily-log-reporter-state"
  location                    = var.gcp_region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  versioning {
    enabled = true
  }
}

resource "google_cloud_run_v2_job" "reporter_job" {
  count    = var.enable_gcp_runtime && var.container_image != "" ? 1 : 0
  project  = var.gcp_project_id
  name     = "daily-log-reporter-job"
  location = var.gcp_region

  template {
    template {
      service_account = google_service_account.reporter_runner[0].email
      max_retries     = 1

      containers {
        image = var.container_image

        env {
          name  = "GEMINI_FAST_MODEL"
          value = var.gemini_fast_model
        }
        env {
          name  = "GEMINI_ANALYSIS_MODEL"
          value = var.gemini_analysis_model
        }
        env {
          name  = "GEMINI_SYNTHESIS_MODEL"
          value = var.gemini_synthesis_model
        }
        env {
          name = "GEMINI_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.gemini_api_key[0].secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "REPORT_PASSPHRASE"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.report_passphrase[0].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
}

resource "google_cloud_scheduler_job" "weekly_trigger" {
  count     = var.enable_gcp_runtime && var.container_image != "" ? 1 : 0
  project   = var.gcp_project_id
  region    = var.gcp_region
  name      = "daily-log-reporter-weekly"
  schedule  = "0 23 * * 0"
  time_zone = "UTC"

  http_target {
    http_method = "POST"
    uri         = "https://${var.gcp_region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.gcp_project_id}/jobs/${google_cloud_run_v2_job.reporter_job[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.reporter_runner[0].email
    }
  }
}
