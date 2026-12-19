#!/usr/bin/env bash
# Terraform -> Kubernetes handoff. Renders manifests with values from `terraform output`.
#   scripts/render.sh k8s/serving/api.yaml | kubectl apply -f -
# Only the listed variables are substituted, so `$(DB_PASSWORD)` (a Kubernetes env
# reference) and other dollar signs are left untouched.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/.k8s.env"

if [[ ! -f "$CACHE" || "${REFRESH:-0}" == "1" ]]; then
  terraform -chdir="$ROOT/infra/envs/dev" output -json k8s_env \
    | python3 -c 'import json,sys; [print(f"{k}={v}") for k,v in json.load(sys.stdin).items()]' > "$CACHE"
fi
set -a; source "$CACHE"; set +a

export IMAGE_TAG="${IMAGE_TAG:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo latest)}"
export STABLE_WEIGHT="${STABLE_WEIGHT:-100}" CANARY_WEIGHT="${CANARY_WEIGHT:-0}"

VARS='${PROJECT_ID} ${REGION} ${REGISTRY} ${DATA_BUCKET} ${MLFLOW_BUCKET} ${SQL_CONNECTION_NAME}
${MLFLOW_GSA} ${TRAINER_GSA} ${SERVING_GSA} ${PREDICTIONS_TABLE} ${IMAGE_TAG}
${STABLE_WEIGHT} ${CANARY_WEIGHT}'

subst() {  # envsubst if present, otherwise an equivalent Python one-liner (macOS default)
  if command -v envsubst >/dev/null; then envsubst "$VARS"; else
    VARS="$VARS" python3 -c 'import os,re,sys
names=re.findall(r"\$\{(\w+)\}", os.environ["VARS"])
t=sys.stdin.read()
for n in names: t=t.replace("${"+n+"}", os.environ.get(n,""))
sys.stdout.write(t)'
  fi
}

for f in "$@"; do
  subst < "$f"
  echo "---"
done
