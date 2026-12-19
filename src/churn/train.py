"""Training entrypoint: fit, evaluate, log everything needed to reproduce, register."""

from __future__ import annotations

import os
import pickle
import time

import mlflow
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from mlflow.tracking import MlflowClient
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import train_test_split

from churn import lineage
from churn.features import FEATURES, TARGET, build_pipeline


def cost_optimal_threshold(y: np.ndarray, p: np.ndarray, fn_cost: float, fp_cost: float):
    """Pick the decision threshold by business cost, not by 0.5 or F1.
    FN = churner we missed (lost revenue); FP = retention offer given to a loyal customer."""
    grid = np.linspace(0.05, 0.95, 91)
    costs = [fn_cost * ((p < t) & (y == 1)).sum() + fp_cost * ((p >= t) & (y == 0)).sum()
             for t in grid]
    i = int(np.argmin(costs))
    return float(grid[i]), float(costs[i]) / len(y)


def latency_ms(model, X: pd.DataFrame, n: int = 200) -> tuple[float, float]:
    rows = [X.iloc[[i]] for i in range(min(n, len(X)))]
    t = []
    for r in rows:
        s = time.perf_counter()
        model.predict_proba(r)
        t.append((time.perf_counter() - s) * 1000)
    return float(np.percentile(t, 50)), float(np.percentile(t, 95))


def lineage_tags(data_uri: str, manifest: dict) -> dict[str, str]:
    tags = {
        "data.uri": data_uri,
        "data.sha256": manifest["sha256"],
        "data.rows": str(manifest["rows"]),
        "code.git_sha": lineage.code_version(),
        "image": os.getenv("IMAGE", "local"),
    }
    # Passed by the Airflow DAG so a run links back to the orchestration run that made it.
    for env, tag in [("AIRFLOW_DAG_ID", "airflow.dag_id"), ("AIRFLOW_RUN_ID", "airflow.run_id")]:
        if os.getenv(env):
            tags[tag] = os.environ[env]
    return tags


def train(data_uri: str, model_name: str = "churn-classifier", algo: str = "hgb",
          params: dict | None = None, experiment: str = "churn-training",
          register: bool = False, alias: str | None = None, fn_cost: float = 500.0,
          fp_cost: float = 50.0, seed: int = 42) -> dict:
    params = params or {}
    df = pd.read_parquet(data_uri)
    try:
        manifest = lineage.read_manifest(data_uri)
    except FileNotFoundError:
        manifest = {"sha256": lineage.dataframe_sha256(df), "rows": len(df)}

    X, y = df[FEATURES], df[TARGET].to_numpy()
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, stratify=y,
                                              random_state=seed)
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=f"{algo}-{manifest['sha256'][:8]}") as run:
        mlflow.set_tags(lineage_tags(data_uri, manifest))
        mlflow.log_input(mlflow.data.from_pandas(df, source=data_uri, targets=TARGET,
                                                 name=f"churn-{manifest['sha256'][:12]}"),
                         context="training")
        mlflow.log_params({"algo": algo, "fn_cost": fn_cost, "fp_cost": fp_cost,
                           "n_train": len(X_tr), **params})

        pipe = build_pipeline(algo, **params)
        t0 = time.perf_counter()
        pipe.fit(X_tr, y_tr)
        fit_s = time.perf_counter() - t0

        p = pipe.predict_proba(X_te)[:, 1]
        thr, cost = cost_optimal_threshold(y_te, p, fn_cost, fp_cost)
        p50, p95 = latency_ms(pipe, X_te)
        metrics = {
            "roc_auc": roc_auc_score(y_te, p),
            "pr_auc": average_precision_score(y_te, p),
            "brier": brier_score_loss(y_te, p),
            "log_loss": log_loss(y_te, p),
            "threshold": thr,
            "cost_per_customer": cost,
            "fit_seconds": fit_s,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "model_size_kb": len(pickle.dumps(pipe)) / 1024,
        }
        mlflow.log_metrics(metrics)

        info = mlflow.sklearn.log_model(
            pipe, artifact_path="model",
            signature=infer_signature(X_te.head(50), p[:50]),
            input_example=X_te.head(3),
            registered_model_name=model_name if register else None,
        )
        result = {"run_id": run.info.run_id, "metrics": metrics, "model_uri": info.model_uri,
                  "data_uri": data_uri, "data_sha256": manifest["sha256"]}

        if register:
            version = str(info.registered_model_version)
            client = MlflowClient()
            for k, v in {"threshold": f"{thr:.2f}", "data.uri": data_uri,
                         "data.sha256": manifest["sha256"], "algo": algo,
                         "code.git_sha": lineage.code_version()}.items():
                client.set_model_version_tag(model_name, version, k, v)
            if alias:
                client.set_registered_model_alias(model_name, alias, version)
            result["version"] = version
        return result
