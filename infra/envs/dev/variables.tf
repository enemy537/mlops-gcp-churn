variable "project_id" { type = string }

variable "region" {
  type    = string
  default = "us-central1" # cheapest + widest spot capacity; southamerica-east1 costs ~30-50% more
}

variable "zone" {
  type    = string
  default = "us-central1-a"
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to deploy via Workload Identity Federation"
}

variable "authorized_networks" {
  type        = list(string)
  default     = []
  description = "e.g. [\"203.0.113.7/32\"] to lock the GKE API to your IP (breaks hosted GitHub runners)"
}

variable "general_machine_type" {
  type    = string
  default = "e2-standard-4"
}

variable "training_machine_type" {
  type    = string
  default = "n2-standard-8"
}

variable "sql_tier" {
  type    = string
  default = "db-f1-micro"
}

variable "billing_account" {
  type        = string
  default     = ""
  description = "Billing account ID (XXXXXX-XXXXXX-XXXXXX). Empty = no budget alert."
}

variable "monthly_budget" {
  type    = number
  default = 100
}

variable "budget_currency" {
  type        = string
  default     = "USD"
  description = "Must equal your billing account currency (BRL for most Brazilian accounts)."
}
