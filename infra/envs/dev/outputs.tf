output "cluster_name" { value = module.gke.name }
output "cluster_location" { value = module.gke.location }
output "registry_url" { value = module.platform.registry_url }
output "data_bucket" { value = module.platform.data_bucket }
output "mlflow_bucket" { value = module.platform.mlflow_bucket }
output "sql_connection_name" { value = module.platform.sql_connection_name }
output "gsa_emails" { value = module.iam.gsa_emails }
output "wif_provider" { value = module.cicd.wif_provider }
output "ci_service_account" { value = module.cicd.ci_service_account }
output "predictions_table" {
  value = "${var.project_id}.${module.platform.bq_dataset}.stdout"
}
output "db_password" {
  value     = module.platform.db_password
  sensitive = true
}

# `terraform output -json k8s_env` feeds scripts/render.sh (Terraform -> Kubernetes handoff)
output "k8s_env" {
  value = {
    PROJECT_ID          = var.project_id
    REGION              = var.region
    REGISTRY            = module.platform.registry_url
    DATA_BUCKET         = module.platform.data_bucket
    MLFLOW_BUCKET       = module.platform.mlflow_bucket
    SQL_CONNECTION_NAME = module.platform.sql_connection_name
    MLFLOW_GSA          = module.iam.gsa_emails["mlflow"]
    TRAINER_GSA         = module.iam.gsa_emails["trainer"]
    SERVING_GSA         = module.iam.gsa_emails["serving"]
    PREDICTIONS_TABLE   = "${var.project_id}.${module.platform.bq_dataset}.stdout"
  }
}
