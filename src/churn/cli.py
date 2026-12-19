"""`churn` CLI: every pipeline step is a container command, so Airflow, CI and your laptop
run exactly the same code (`docker run trainer churn train ...`)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys

import fsspec
import pandas as pd

XCOM_PATH = "/airflow/xcom/return.json"
# stdout carries ONLY the JSON result (so `churn ... | jq` and scripts can parse it);
# everything libraries print (e.g. MLflow's "View run at ..." lines) is sent to stderr.
_RESULT_OUT = sys.stdout


def _emit(result: dict, xcom: bool) -> None:
    print(json.dumps(result, indent=2, default=str), file=_RESULT_OUT, flush=True)
    if xcom:  # KubernetesPodOperator(do_xcom_push=True) reads this file via a sidecar
        os.makedirs(os.path.dirname(XCOM_PATH), exist_ok=True)
        with open(XCOM_PATH, "w") as f:
            json.dump(result, f, default=str)


def _read_many(patterns: list[str], exclude: str | None = None
               ) -> tuple[pd.DataFrame, list[str]]:
    files: list[str] = []
    for pat in patterns:
        fs, _ = fsspec.core.url_to_fs(pat)
        proto = pat.split("://")[0] + "://" if "://" in pat else ""
        matched = sorted(fs.glob(pat)) if any(ch in pat for ch in "*?[") else [pat]
        files += [m if m.startswith(proto) else proto + m for m in matched]
    if exclude:
        files = [f for f in files if exclude not in f]
    if not files:
        raise SystemExit(f"no files matched {patterns} (exclude={exclude!r})")
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True), files


def _load_current(uri: str, hours: int) -> pd.DataFrame:
    """Production inputs come from prediction logs routed to BigQuery by a Logging sink."""
    if not uri.startswith("bq://"):
        return pd.read_parquet(uri)
    from google.cloud import bigquery  # only needed in-cluster

    table = uri.removeprefix("bq://")
    feats = ["tenure_months", "monthly_charges", "total_charges", "num_lines",
             "support_calls", "data_usage_gb", "age", "contract", "internet_service",
             "payment_method", "region"]
    cols = ",\n  ".join(f"jsonPayload.features.{c} AS {c}" for c in feats)
    sql = f"""
SELECT {cols},
  jsonPayload.score AS score
FROM `{table}`
WHERE timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {int(hours)} HOUR)
  AND jsonPayload.role = 'stable'"""
    return bigquery.Client().query(sql).to_dataframe()


def main(argv: list[str] | None = None) -> None:
    global _RESULT_OUT
    _RESULT_OUT = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        _main(argv)


def _main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="churn")
    ap.add_argument("--xcom", action="store_true", help="also write the result for Airflow")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="simulate an upstream daily extract")
    g.add_argument("--out", required=True)
    g.add_argument("--n", type=int, default=20_000)
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--profile", default="none")
    g.add_argument("--date", default="2026-01-01")

    v = sub.add_parser("validate")
    v.add_argument("--in", dest="inp", required=True)
    v.add_argument("--no-label", action="store_true")

    s = sub.add_parser("snapshot", help="build an immutable, content-addressed training set")
    s.add_argument("--in", dest="inp", nargs="+", required=True)
    s.add_argument("--out-base", required=True)
    s.add_argument("--exclude", default=None, help="drop matched files containing this string")

    t = sub.add_parser("train")
    t.add_argument("--data", required=True)
    t.add_argument("--algo", default="lgb", choices=["logreg", "rf", "hgb", "lgb"])
    t.add_argument("--params", default="{}", help="JSON dict of hyperparameters")
    t.add_argument("--model-name", default="churn-classifier")
    t.add_argument("--experiment", default="churn-training")
    t.add_argument("--register", action="store_true")
    t.add_argument("--alias", default=None)

    e = sub.add_parser("evaluate", help="champion vs challenger on fresh data")
    e.add_argument("--model-name", default="churn-classifier")
    e.add_argument("--version", required=True)
    e.add_argument("--eval-data", required=True)
    e.add_argument("--min-auc", type=float, default=0.70)

    pr = sub.add_parser("promote")
    pr.add_argument("--model-name", default="churn-classifier")
    pr.add_argument("--version", default=None)
    pr.add_argument("--force", action="store_true")
    pr.add_argument("--reason", default="", help="accepted for symmetry with rollback")

    rb = sub.add_parser("rollback")
    rb.add_argument("--model-name", default="churn-classifier")
    rb.add_argument("--reason", default="manual")

    d = sub.add_parser("drift")
    d.add_argument("--reference", required=True,
                   help="parquet URI, or 'champion' to use the champion's training snapshot")
    d.add_argument("--current", required=True, help="parquet URI or bq://project.dataset.table")
    d.add_argument("--hours", type=int, default=24)
    d.add_argument("--model-name", default="churn-classifier")
    d.add_argument("--alert-psi", type=float, default=0.25)

    a = ap.parse_args(argv)

    if a.cmd == "generate":
        from churn.data import generate
        df = generate(a.n, a.seed, a.profile, a.date)
        fs, path = fsspec.core.url_to_fs(a.out)
        fs.makedirs(path.rsplit("/", 1)[0], exist_ok=True)  # no-op on GCS (no real dirs)
        df.to_parquet(a.out, index=False)
        _emit({"out": a.out, "rows": len(df), "churn_rate": round(df.churned.mean(), 4)}, a.xcom)

    elif a.cmd == "validate":
        from churn.validate import DataValidationError, validate
        df = pd.read_parquet(a.inp)
        checks = validate(df, require_label=not a.no_label)
        errors = [c for c in checks if not c.passed and c.severity == "error"]
        for c in checks:
            mark = "PASS" if c.passed else c.severity.upper()
            print(f"[{mark:5}] {c.name:32} {c.detail}")
        if errors:
            raise DataValidationError(f"{len(errors)} blocking check(s) failed")
        _emit({"input": a.inp, "warnings": sum(not c.passed for c in checks)}, a.xcom)

    elif a.cmd == "snapshot":
        from churn.lineage import write_snapshot
        df, files = _read_many(a.inp, a.exclude)
        _emit(write_snapshot(df, a.out_base, files), a.xcom)

    elif a.cmd == "train":
        from churn.train import train
        r = train(a.data, a.model_name, a.algo, json.loads(a.params), a.experiment,
                  a.register, a.alias)
        _emit(r, a.xcom)

    elif a.cmd == "evaluate":
        from churn.registry import evaluate_challenger
        r = evaluate_challenger(a.model_name, a.version, a.eval_data, a.min_auc)
        _emit(r, a.xcom)

    elif a.cmd == "promote":
        from churn.registry import promote
        _emit(promote(a.model_name, a.version, a.force), a.xcom)

    elif a.cmd == "rollback":
        from churn.registry import rollback
        _emit(rollback(a.model_name, a.reason), a.xcom)

    elif a.cmd == "drift":
        import mlflow
        from mlflow.tracking import MlflowClient

        from churn.drift import drift_report
        ref_uri = a.reference
        if ref_uri == "champion":  # lineage in action: the model tells us its training data
            mv = MlflowClient().get_model_version_by_alias(a.model_name, "champion")
            ref_uri = mv.tags["data.uri"]
        ref = pd.read_parquet(ref_uri)
        cur = _load_current(a.current, a.hours)
        if len(cur) < 200:
            _emit({"drift_detected": False, "reason": f"too few rows ({len(cur)})"}, a.xcom)
            return
        rep = drift_report(ref, cur)
        print(rep.to_string(index=False))
        drifted = rep.loc[rep.psi >= a.alert_psi, "feature"].tolist()
        mlflow.set_experiment("churn-monitoring")
        with mlflow.start_run(run_name="drift-check"):
            mlflow.set_tags({"reference": ref_uri, "current": a.current})
            mlflow.log_metrics({f"psi.{r.feature}": r.psi for r in rep.itertuples()})
            mlflow.log_metric("rows_current", len(cur))
            mlflow.log_table(rep, "drift_report.json")
        _emit({"drift_detected": bool(drifted), "drifted_features": drifted,
               "max_psi": round(float(rep.psi.max()), 4), "rows": len(cur)}, a.xcom)


if __name__ == "__main__":
    sys.exit(main())
