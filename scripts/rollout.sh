#!/usr/bin/env bash
# Progressive delivery for the churn API.
#
# MODEL rollout (same code, new model version = MLflow alias "challenger"):
#   rollout.sh shadow-on            mirror stable traffic to the challenger, answers only logged
#   rollout.sh shadow-off
#   rollout.sh canary 10            send 10% of real traffic to the challenger
#   rollout.sh promote              challenger -> champion (stable hot-reloads), canary off
#   rollout.sh rollback             champion -> previous_champion (stable hot-reloads)
#
# CODE rollout (new image, same champion model; used by CD):
#   rollout.sh code-canary <tag> 10
#   rollout.sh code-promote <tag>
#   rollout.sh code-abort
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS=serving
R="$ROOT/scripts/render.sh"

weights() {  # weights <stable> <canary>
  STABLE_WEIGHT=$1 CANARY_WEIGHT=$2 "$R" "$ROOT/k8s/gateway/gateway.yaml" | kubectl apply -f -
  echo "route weights: stable=$1 canary=$2"
}

churn_job() {  # run the `churn` CLI in-cluster against MLflow (same image as the pipeline)
  set -a; source "$ROOT/.k8s.env"; set +a
  local tag="${IMAGE_TAG:-$(git -C "$ROOT" rev-parse --short HEAD)}"
  kubectl -n airflow run "churn-$1-$(date +%s)" --rm -i --restart=Never \
    --image="$REGISTRY/trainer:$tag" \
    --overrides='{"spec":{"serviceAccountName":"trainer"}}' \
    --env="MLFLOW_TRACKING_URI=http://mlflow.mlops.svc.cluster.local:5000" -- "$@"
}

case "${1:-}" in
  shadow-on)
    kubectl -n $NS scale deploy/churn-api-shadow --replicas=1
    kubectl -n $NS rollout status deploy/churn-api-shadow --timeout=180s
    kubectl -n $NS set env deploy/churn-api-stable \
      SHADOW_URL=http://churn-api-shadow.serving.svc.cluster.local:8080/predict
    kubectl -n $NS rollout status deploy/churn-api-stable ;;
  shadow-off)
    kubectl -n $NS set env deploy/churn-api-stable SHADOW_URL=""
    kubectl -n $NS scale deploy/churn-api-shadow --replicas=0 ;;
  canary)
    pct="${2:-10}"
    kubectl -n $NS set env deploy/churn-api-canary MODEL_ALIAS=challenger
    kubectl -n $NS scale deploy/churn-api-canary --replicas=1
    # readiness = model loaded; if the challenger alias does not exist this times out
    kubectl -n $NS rollout status deploy/churn-api-canary --timeout=180s
    weights $((100 - pct)) "$pct" ;;
  promote)
    churn_job promote
    weights 100 0
    kubectl -n $NS scale deploy/churn-api-canary --replicas=0
    echo "stable pods pick up the new champion within RELOAD_INTERVAL_S" ;;
  rollback)
    churn_job rollback --reason "${2:-manual}"
    weights 100 0
    kubectl -n $NS scale deploy/churn-api-canary --replicas=0 ;;
  code-canary)
    tag="$2"; pct="${3:-10}"; set -a; source "$ROOT/.k8s.env"; set +a
    kubectl -n $NS set image deploy/churn-api-canary api="$REGISTRY/serving:$tag"
    kubectl -n $NS set env deploy/churn-api-canary MODEL_ALIAS=champion
    kubectl -n $NS scale deploy/churn-api-canary --replicas=1
    kubectl -n $NS rollout status deploy/churn-api-canary --timeout=300s
    weights $((100 - pct)) "$pct" ;;
  code-promote)
    tag="$2"; set -a; source "$ROOT/.k8s.env"; set +a
    kubectl -n $NS set image deploy/churn-api-stable api="$REGISTRY/serving:$tag"
    kubectl -n $NS set image deploy/churn-api-shadow api="$REGISTRY/serving:$tag"
    kubectl -n $NS rollout status deploy/churn-api-stable --timeout=600s
    weights 100 0
    kubectl -n $NS scale deploy/churn-api-canary --replicas=0 ;;
  code-abort)
    weights 100 0
    kubectl -n $NS scale deploy/churn-api-canary --replicas=0 ;;
  status)
    kubectl -n $NS get deploy -l app=churn-api -o wide
    kubectl -n $NS get httproute churn-api -o jsonpath='{range .spec.rules[1].backendRefs[*]}{.name}={.weight}{"\n"}{end}' ;;
  *) sed -n '2,15p' "$0"; exit 1 ;;
esac
