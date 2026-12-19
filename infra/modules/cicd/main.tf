# GitHub Actions -> GCP without service-account keys (Workload Identity Federation).
# GitHub mints a short-lived OIDC token per job; GCP trusts it only for YOUR repository.
variable "project_id" { type = string }
variable "region" { type = string }
variable "github_repo" {
  type        = string
  description = "owner/repo, e.g. enemy537/mlops-gcp-churn"
}
variable "registry_id" { type = string }

resource "random_id" "pool" { byte_length = 2 } # deleted pools are soft-deleted for 30 days

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github-${random_id.pool.hex}"
  display_name              = "GitHub Actions"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  # Without this condition ANY GitHub repo could exchange tokens against your pool.
  attribute_condition = "assertion.repository == \"${var.github_repo}\""
  oidc { issuer_uri = "https://token.actions.githubusercontent.com" }
}

resource "google_service_account" "ci" {
  account_id   = "github-ci"
  display_name = "GitHub Actions CI/CD"
}

resource "google_service_account_iam_member" "ci_wif" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repo}"
}

resource "google_artifact_registry_repository_iam_member" "ci_push" {
  location   = var.region
  repository = var.registry_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.ci.email}"
}

resource "google_project_iam_member" "ci_gke" {
  project = var.project_id
  role    = "roles/container.developer" # deploy to the cluster, not administer it
  member  = "serviceAccount:${google_service_account.ci.email}"
}

output "wif_provider" { value = google_iam_workload_identity_pool_provider.github.name }
output "ci_service_account" { value = google_service_account.ci.email }
