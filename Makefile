SHELL := /bin/bash
TF := terraform -chdir=infra/envs/dev
TAG ?= $(shell git rev-parse --short HEAD 2>/dev/null || echo dev)
REGISTRY = $(shell grep ^REGISTRY= .k8s.env | cut -d= -f2)
REGION = $(shell grep ^REGION= .k8s.env | cut -d= -f2)
R := scripts/render.sh

.PHONY: help
help:  ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-18s %s\n", $$1, $$2}'

# ---------------------------------------------------------------- module 1: local
# wheels for pyarrow/pandas/sklearn exist for 3.11-3.13; newer Pythons fall back to source builds
PYTHON ?= python3.12

venv:  ## create .venv with the package in editable mode (Python 3.12)
	@command -v $(PYTHON) >/dev/null || { echo "$(PYTHON) not found: brew install python@3.12 (or: uv python install 3.12)"; exit 1; }
	rm -rf .venv && $(PYTHON) -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -e ".[dev]"

test:  ## lint + tests
	ruff check . && pytest -q

local-up:  ## local MLflow (docker compose) at http://localhost:5050
	docker compose up -d mlflow

local-pipeline:  ## generate -> validate -> snapshot -> train -> evaluate -> promote, all local
	export MLFLOW_TRACKING_URI=http://localhost:5050; \
	for d in 2026-12-15 2026-12-16 2026-12-17 2026-12-18; do \
	  churn generate --out data/raw/ds=$$d/customers.parquet --date $$d --seed $${d: -2} >/dev/null; done; \
	churn validate --in data/raw/ds=2026-12-18/customers.parquet && \
	URI=$$(churn snapshot --in "data/raw/ds=*/customers.parquet" --exclude ds=2026-12-18 \
	        --out-base data/snapshots | python3 -c 'import json,sys;print(json.load(sys.stdin)["uri"])') && \
	V=$$(churn train --data $$URI --register | python3 -c 'import json,sys;print(json.load(sys.stdin)["version"])') && \
	churn evaluate --version $$V --eval-data data/raw/ds=2026-12-18/customers.parquet && \
	churn promote

local-api:  ## run the API against local MLflow
	docker compose up -d --build api && sleep 5 && curl -s localhost:8080/model

# ---------------------------------------------------------------- module 2: infra
tf-init:  ## terraform init with the GCS backend
	$(TF) init -backend-config="bucket=$$(gcloud config get-value project)-tfstate"

tf-plan:
	$(TF) plan -out=tfplan

tf-apply:
	$(TF) apply tfplan && REFRESH=1 $(R) /dev/null >/dev/null && echo "wrote .k8s.env"

creds:  ## kubectl credentials for the cluster
	gcloud container clusters get-credentials $$($(TF) output -raw cluster_name) \
	  --location $$($(TF) output -raw cluster_location)

# ---------------------------------------------------------------- module 3+: images & deploy
push:  ## build + push all images tagged with the git sha
	gcloud auth configure-docker $(REGION)-docker.pkg.dev --quiet
	for img in trainer serving mlflow; do \
	  docker build --platform linux/amd64 -f docker/$$img.Dockerfile \
	    --build-arg GIT_SHA=$(TAG) --build-arg IMAGE=$(REGISTRY)/$$img:$(TAG) \
	    -t $(REGISTRY)/$$img:$(TAG) . && docker push $(REGISTRY)/$$img:$(TAG); done

deploy-base:
	$(R) k8s/base/namespaces.yaml | kubectl apply -f -

deploy-mlflow:
	kubectl -n mlops get secret mlflow-db >/dev/null 2>&1 || kubectl -n mlops create secret generic mlflow-db \
	  --from-literal=password="$$(gcloud secrets versions access latest --secret=mlflow-db-password)"
	IMAGE_TAG=$(TAG) $(R) k8s/mlflow/mlflow.yaml | kubectl apply -f -
	kubectl -n mlops rollout status deploy/mlflow --timeout=300s

deploy-serving:
	IMAGE_TAG=$(TAG) $(R) k8s/serving/api.yaml k8s/serving/scaling.yaml k8s/gateway/gateway.yaml | kubectl apply -f -

mlflow-ui:  ## port-forward MLflow to localhost:5050
	kubectl -n mlops port-forward svc/mlflow 5050:5000

airflow-ui:  ## port-forward Airflow to localhost:8081
	kubectl -n airflow port-forward svc/airflow-webserver 8081:8080

gateway-ip:
	@kubectl -n serving get gateway churn-gateway -o jsonpath='{.status.addresses[0].value}'; echo

destroy:  ## tear everything down (keeps the tfstate bucket)
	-helm -n airflow uninstall airflow
	-kubectl delete -f <($(R) k8s/gateway/gateway.yaml) --ignore-not-found
	$(TF) destroy
