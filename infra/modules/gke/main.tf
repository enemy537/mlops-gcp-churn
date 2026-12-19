variable "name" { type = string }
variable "project_id" { type = string }
variable "zone" { type = string }
variable "network" { type = string }
variable "subnetwork" { type = string }
variable "pods_range" { type = string }
variable "services_range" { type = string }
variable "general_machine_type" { type = string }
variable "training_machine_type" { type = string }
variable "authorized_networks" {
  type        = list(string)
  description = "CIDRs allowed to reach the control plane. Empty = any IP (IAM still required)."
}

# Nodes run as a minimal service account, never the Compute default SA (which has Editor).
resource "google_service_account" "nodes" {
  account_id   = "${var.name}-gke-nodes"
  display_name = "GKE node pools"
}

resource "google_project_iam_member" "nodes" {
  for_each = toset([
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/monitoring.viewer",
    "roles/stackdriver.resourceMetadata.writer",
    "roles/artifactregistry.reader",
    "roles/autoscaling.metricsWriter",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_container_cluster" "this" {
  name     = var.name
  location = var.zone # zonal: the free-tier credit covers one zonal cluster's management fee

  network         = var.network
  subnetwork      = var.subnetwork
  networking_mode = "VPC_NATIVE"
  ip_allocation_policy {
    cluster_secondary_range_name  = var.pods_range
    services_secondary_range_name = var.services_range
  }

  # Node pools are managed separately so they can change without recreating the cluster.
  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = false # course setting; true in production

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
    master_ipv4_cidr_block  = "172.16.0.0/28"
  }

  dynamic "master_authorized_networks_config" {
    for_each = length(var.authorized_networks) > 0 ? [1] : []
    content {
      dynamic "cidr_blocks" {
        for_each = var.authorized_networks
        content {
          cidr_block   = cidr_blocks.value
          display_name = "admin-${cidr_blocks.key}"
        }
      }
    }
  }

  workload_identity_config { workload_pool = "${var.project_id}.svc.id.goog" }
  release_channel { channel = "REGULAR" }
  gateway_api_config { channel = "CHANNEL_STANDARD" } # Gateway API CRDs + GKE gateway classes
  vertical_pod_autoscaling { enabled = true }         # VPA recommendations for right-sizing
  cost_management_config { enabled = true }           # per-namespace cost allocation in billing

  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus { enabled = true }
  }
  logging_config { enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"] }

  maintenance_policy {
    daily_maintenance_window { start_time = "06:00" }
  }
}

locals {
  node_defaults = {
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"] # IAM decides, not scopes
  }
}

# Always-on pool for platform services (MLflow, Airflow, API). Spot = ~60-90% cheaper,
# can be preempted with 30s notice: fine for a course, use on-demand for stateful prod pieces.
resource "google_container_node_pool" "general" {
  name     = "general"
  cluster  = google_container_cluster.this.id
  location = var.zone

  autoscaling {
    min_node_count = 1
    max_node_count = 3
  }
  management {
    auto_repair  = true
    auto_upgrade = true
  }
  node_config {
    machine_type    = var.general_machine_type
    spot            = true
    disk_type       = "pd-balanced"
    disk_size_gb    = 50
    service_account = local.node_defaults.service_account
    oauth_scopes    = local.node_defaults.oauth_scopes
    labels          = { pool = "general" }
    workload_metadata_config { mode = "GKE_METADATA" } # required for Workload Identity
    shielded_instance_config { enable_secure_boot = true }
  }
}

# Training pool scales from ZERO: you pay only while a training pod is running.
# The taint keeps everything else off it; training pods carry the matching toleration.
resource "google_container_node_pool" "training" {
  name     = "training"
  cluster  = google_container_cluster.this.id
  location = var.zone

  autoscaling {
    min_node_count = 0
    max_node_count = 2
  }
  management {
    auto_repair  = true
    auto_upgrade = true
  }
  node_config {
    machine_type    = var.training_machine_type
    spot            = true
    disk_type       = "pd-balanced"
    disk_size_gb    = 50
    service_account = local.node_defaults.service_account
    oauth_scopes    = local.node_defaults.oauth_scopes
    labels          = { pool = "training" }
    taint {
      key    = "workload"
      value  = "training"
      effect = "NO_SCHEDULE"
    }
    workload_metadata_config { mode = "GKE_METADATA" }
    shielded_instance_config { enable_secure_boot = true }
  }
}

output "name" { value = google_container_cluster.this.name }
output "location" { value = google_container_cluster.this.location }
output "workload_pool" {
  # Read from the cluster so anything using it implicitly waits for the cluster to exist.
  value = google_container_cluster.this.workload_identity_config[0].workload_pool
}
