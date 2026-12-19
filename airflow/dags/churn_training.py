"""Continuous training: ingest -> validate -> snapshot -> train -> evaluate -> gate.

The newest partition (today) is the temporal holdout: the model trains on history and is
judged, together with the current champion, on data neither has seen.
"""

from __future__ import annotations

from datetime import datetime

from airflow import DAG
from airflow.decorators import task
from airflow.models.param import Param
from airflow.operators.empty import EmptyOperator

from churn_common import DEFAULT_ARGS, RAW, churn_pod

TODAY = RAW + "/ds={{ ds }}/customers.parquet"

with DAG(
    dag_id="churn_training",
    schedule="@daily",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["churn", "training"],
    params={
        # The state of the simulated world. Drift monitoring passes it via conf.
        "drift_profile": Param("none", enum=["none", "price_increase", "new_product",
                                             "contract_mix", "concept"]),
        "n_rows": Param(20000, type="integer", minimum=1000),
        "algo": Param("hgb", enum=["logreg", "hgb", "rf"]),
    },
) as dag:
    ingest = churn_pod("ingest", [
        "generate", "--out", TODAY, "--n", "{{ params.n_rows }}",
        "--profile", "{{ params.drift_profile }}", "--date", "{{ ds }}",
        "--seed", "{{ ds_nodash[2:] }}",
    ])

    validate = churn_pod("validate", ["validate", "--in", TODAY])

    # History only (today excluded) -> content-addressed snapshot = the data version.
    snapshot = churn_pod("snapshot", [
        "snapshot", "--in", RAW + "/ds=*/customers.parquet",
        "--exclude", "ds={{ ds }}",
        "--out-base", "gs://{{ var.value.data_bucket }}/snapshots",
    ], xcom=True)

    train = churn_pod("train", [
        "train", "--data", "{{ ti.xcom_pull(task_ids='snapshot')['uri'] }}",
        "--algo", "{{ params.algo }}", "--register",
    ], training=True, xcom=True)

    evaluate = churn_pod("evaluate", [
        "evaluate", "--version", "{{ ti.xcom_pull(task_ids='train')['version'] }}",
        "--eval-data", TODAY,
    ], xcom=True)

    @task.branch
    def gate(ti=None) -> str:
        decision = ti.xcom_pull(task_ids="evaluate")
        print(decision)
        return "challenger_ready" if decision["passed"] else "challenger_rejected"

    # In a real team these notify Slack / open a ticket for the canary rollout.
    ready = EmptyOperator(task_id="challenger_ready")
    rejected = EmptyOperator(task_id="challenger_rejected")

    ingest >> validate >> snapshot >> train >> evaluate >> gate() >> [ready, rejected]
