locals {
  name = "mlops"
  apis = [
    "compute.googleapis.com",
    "container.googleapis.com",
    "artifactregistry.googleapis.com",
    "sqladmin.googleapis.com",
    "secretmanager.googleapis.com",
    "bigquery.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "billingbudgets.googleapis.com",
  ]
}

data "google_project" "this" {}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false # disabling APIs on destroy breaks other things in the project
}

module "network" {
  source     = "../../modules/network"
  name       = local.name
  region     = var.region
  depends_on = [google_project_service.apis]
}

module "gke" {
  source                = "../../modules/gke"
  name                  = local.name
  project_id            = var.project_id
  zone                  = var.zone
  network               = module.network.network_id
  subnetwork            = module.network.subnet_id
  pods_range            = module.network.pods_range
  services_range        = module.network.services_range
  general_machine_type  = var.general_machine_type
  training_machine_type = var.training_machine_type
  authorized_networks   = var.authorized_networks
}

module "platform" {
  source     = "../../modules/platform"
  name       = local.name
  project_id = var.project_id
  region     = var.region
  sql_tier   = var.sql_tier
  depends_on = [google_project_service.apis]
}

module "iam" {
  source        = "../../modules/iam"
  project_id    = var.project_id
  workload_pool = module.gke.workload_pool
  data_bucket   = module.platform.data_bucket
  mlflow_bucket = module.platform.mlflow_bucket
  bq_dataset    = module.platform.bq_dataset
}

module "cicd" {
  source      = "../../modules/cicd"
  project_id  = var.project_id
  region      = var.region
  github_repo = var.github_repo
  registry_id = module.platform.registry_id
  depends_on  = [google_project_service.apis]
}

# Optional: e-mail alerts at 50/90/100% of the monthly budget (alerts only; it does not cap spend).
resource "google_billing_budget" "course" {
  count           = var.billing_account == "" ? 0 : 1
  billing_account = var.billing_account
  display_name    = "mlops-course-${var.project_id}"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }
  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(var.monthly_budget)
    }
  }
  dynamic "threshold_rules" {
    for_each = [0.5, 0.9, 1.0]
    content { threshold_percent = threshold_rules.value }
  }
}
