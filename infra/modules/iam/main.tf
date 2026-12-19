# Workload Identity: each Kubernetes ServiceAccount (KSA) impersonates one Google
# ServiceAccount (GSA) with only the roles that workload needs. No JSON keys anywhere.
variable "project_id" { type = string }
variable "workload_pool" { type = string } # comes from the cluster -> implicit dependency
variable "data_bucket" { type = string }
variable "mlflow_bucket" { type = string }
variable "bq_dataset" { type = string }

locals {
  workloads = {
    mlflow  = { namespace = "mlops", ksa = "mlflow" }
    trainer = { namespace = "airflow", ksa = "trainer" }
    serving = { namespace = "serving", ksa = "churn-api" }
  }
}

resource "google_service_account" "wl" {
  for_each     = local.workloads
  account_id   = "${each.key}-wi"
  display_name = "Workload Identity for ${each.value.namespace}/${each.value.ksa}"
}

resource "google_service_account_iam_member" "wi" {
  for_each           = local.workloads
  service_account_id = google_service_account.wl[each.key].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.workload_pool}[${each.value.namespace}/${each.value.ksa}]"
}

# MLflow server: owns the artifact bucket, connects to Cloud SQL through the proxy.
resource "google_storage_bucket_iam_member" "mlflow_artifacts" {
  bucket = var.mlflow_bucket
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.wl["mlflow"].email}"
}

resource "google_project_iam_member" "mlflow_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.wl["mlflow"].email}"
}

# Trainer (pipeline pods): read/write the data lake, read prediction logs in BigQuery.
resource "google_storage_bucket_iam_member" "trainer_data" {
  bucket = var.data_bucket
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.wl["trainer"].email}"
}

resource "google_bigquery_dataset_iam_member" "trainer_bq" {
  dataset_id = var.bq_dataset
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.wl["trainer"].email}"
}

resource "google_project_iam_member" "trainer_bq_jobs" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.wl["trainer"].email}"
}

# Serving: deliberately NO roles. It pulls models through MLflow's artifact proxy (HTTP),
# so a compromised API pod cannot read the data lake.

output "gsa_emails" { value = { for k, v in google_service_account.wl : k => v.email } }
