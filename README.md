# mlops-gcp-churn

Companion repo for the course **MLOps on GCP: a hands-on course**. A telecom churn model
(pandas + scikit-learn) taken from a notebook-shaped script to a production-shaped system on GCP:

| Concern | Implementation |
|---|---|
| Infrastructure | Terraform: VPC + NAT, private GKE (spot, scale-to-zero training pool), Artifact Registry, GCS, Cloud SQL, Secret Manager, BigQuery, Logging sink, Workload Identity, GitHub WIF, budget |
| Tracking + registry | MLflow on GKE (Cloud SQL backend, GCS artifacts via proxy), aliases `champion` / `challenger` / `previous_champion` |
| Orchestration | Airflow on GKE (KubernetesExecutor, KubernetesPodOperator, git-sync) |
| Serving | FastAPI, hot-reloads the model by alias, Prometheus metrics, JSON prediction logs |
| Releases | GKE Gateway weighted canary, in-app shadow mirroring, alias promotion / rollback |
| Monitoring | Prediction logs -> BigQuery; PSI/KS drift DAG -> retraining trigger |
| Lineage | content-addressed snapshots + MLflow tags + `mlflow.log_input` |
| CI/CD | GitHub Actions: lint/test/tf validate/build on PR; build -> canary -> approval -> promote on main |

```
src/churn/        ML package + `churn` CLI (every pipeline step)
serving/app/      FastAPI service
docker/           trainer / serving / mlflow images
infra/            Terraform (bootstrap + envs/dev + modules)
k8s/              manifests (rendered with scripts/render.sh)
airflow/          Helm values + DAGs
scripts/          render, rollout (canary/shadow/promote/rollback), traffic simulator, benchmark
tests/            unit + lifecycle + API tests
```

Quick start (local, no cloud): `make venv && make test`, then follow Module 1 in the course.
Tested with Python 3.12/3.13, MLflow 2.22, scikit-learn 1.6.1.
