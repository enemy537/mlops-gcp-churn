variable "name" { type = string }
variable "project_id" { type = string }
variable "region" { type = string }
variable "sql_tier" { type = string }

# ---------------- Artifact Registry: images, with cleanup policies (storage is billed)
resource "google_artifact_registry_repository" "docker" {
  location      = var.region
  repository_id = "mlops"
  format        = "DOCKER"

  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-10-most-recent"
    action = "KEEP"
    most_recent_versions { keep_count = 10 }
  }
  cleanup_policies {
    id     = "delete-untagged-after-7d"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "604800s"
    }
  }
}

# ---------------- GCS: data lake + MLflow artifacts
resource "google_storage_bucket" "data" {
  name                        = "${var.project_id}-churn-data"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true # course setting

  versioning { enabled = true } # an overwritten raw file is still recoverable

  lifecycle_rule { # raw extracts are read once by the snapshot step, then rarely
    condition {
      age            = 30
      matches_prefix = ["raw/"]
    }
    action {
      type          = "SetStorageClass"
      storage_class = "NEARLINE"
    }
  }
  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 14
      with_state                 = "ARCHIVED"
    }
    action { type = "Delete" }
  }
}

resource "google_storage_bucket" "mlflow" {
  name                        = "${var.project_id}-mlflow-artifacts"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
}

# ---------------- Cloud SQL (Postgres) as MLflow's backend store
resource "random_id" "sql" { byte_length = 2 } # instance names are reserved ~1 week after delete

resource "google_sql_database_instance" "mlflow" {
  name                = "${var.name}-mlflow-${random_id.sql.hex}"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = false

  settings {
    tier              = var.sql_tier
    edition           = "ENTERPRISE"
    availability_type = "ZONAL" # REGIONAL (HA) doubles the price
    disk_size         = 10
    disk_autoresize   = true

    backup_configuration {
      enabled    = true
      start_time = "05:00"
    }
    # Public IP with NO authorized networks: the only way in is the Cloud SQL Auth Proxy,
    # which authenticates with IAM and encrypts with mTLS. Private IP (PSA) is the
    # production upgrade (see module 2 exercises).
    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = "ENCRYPTED_ONLY"
    }
  }
}

resource "google_sql_database" "mlflow" {
  name     = "mlflow"
  instance = google_sql_database_instance.mlflow.name
}

resource "random_password" "mlflow_db" {
  length  = 24
  special = false
}

resource "google_sql_user" "mlflow" {
  name     = "mlflow"
  instance = google_sql_database_instance.mlflow.name
  password = random_password.mlflow_db.result
}

resource "google_secret_manager_secret" "mlflow_db" {
  secret_id = "mlflow-db-password"
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "mlflow_db" {
  secret      = google_secret_manager_secret.mlflow_db.id
  secret_data = random_password.mlflow_db.result
}

# ---------------- Monitoring: prediction logs -> BigQuery (via a Cloud Logging sink)
resource "google_bigquery_dataset" "monitoring" {
  dataset_id                      = "churn_monitoring"
  location                        = var.region
  default_partition_expiration_ms = 90 * 24 * 3600 * 1000
  delete_contents_on_destroy      = true
}

resource "google_logging_project_sink" "predictions" {
  name                   = "churn-predictions-to-bq"
  destination            = "bigquery.googleapis.com/projects/${var.project_id}/datasets/${google_bigquery_dataset.monitoring.dataset_id}"
  filter                 = <<-EOT
    resource.type="k8s_container"
    resource.labels.namespace_name="serving"
    jsonPayload.event="prediction"
  EOT
  unique_writer_identity = true
  bigquery_options { use_partitioned_tables = true }
}

resource "google_bigquery_dataset_iam_member" "sink_writer" {
  dataset_id = google_bigquery_dataset.monitoring.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_logging_project_sink.predictions.writer_identity
}

output "registry_url" { value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.docker.repository_id}" }
output "registry_id" { value = google_artifact_registry_repository.docker.repository_id }
output "data_bucket" { value = google_storage_bucket.data.name }
output "mlflow_bucket" { value = google_storage_bucket.mlflow.name }
output "sql_connection_name" { value = google_sql_database_instance.mlflow.connection_name }
output "db_password" {
  value     = random_password.mlflow_db.result
  sensitive = true
}
output "bq_dataset" { value = google_bigquery_dataset.monitoring.dataset_id }
