terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.14" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # bucket is passed at init time:
  #   terraform init -backend-config="bucket=<project>-tfstate"
  backend "gcs" {
    prefix = "mlops/dev"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
  # Some APIs (billing budgets) need a quota project when you run with user credentials.
  user_project_override = true
  billing_project       = var.project_id
  # Every resource that supports labels gets these: they show up in billing exports.
  default_labels = {
    env        = "dev"
    managed-by = "terraform"
    course     = "mlops-gcp"
  }
}
