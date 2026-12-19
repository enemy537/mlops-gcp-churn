"""Drift monitoring -> retraining trigger, plus the bootstrap and the human promotion DAGs."""

from __future__ import annotations

from datetime import datetime

from airflow import DAG
from airflow.decorators import task
from airflow.models.param import Param
from airflow.operators.empty import EmptyOperator
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

from churn_common import DEFAULT_ARGS, MODEL_NAME, churn_pod

# --------------------------------------------------------------------------- drift monitor
with DAG(
    dag_id="churn_drift_monitor",
    schedule="0 */6 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["churn", "monitoring"],
) as drift_dag:
    # reference = the champion's own training snapshot (found through lineage tags)
    # current   = the last 6h of stable predictions, from the BigQuery log sink
    check = churn_pod("drift_check", [
        "drift", "--reference", "champion", "--model-name", MODEL_NAME,
        "--current", "bq://{{ var.value.predictions_table }}", "--hours", "6",
    ], xcom=True)

    @task.branch
    def decide(ti=None) -> str:
        r = ti.xcom_pull(task_ids="drift_check")
        print(r)
        return "trigger_retraining" if r.get("drift_detected") else "no_drift"

    retrain = TriggerDagRunOperator(
        task_id="trigger_retraining",
        trigger_dag_id="churn_training",
        conf={"drift_profile": "{{ var.value.get('world_profile', 'none') }}"},
    )
    check >> decide() >> [retrain, EmptyOperator(task_id="no_drift")]

# --------------------------------------------------------------------------- bootstrap
with DAG(
    dag_id="churn_bootstrap",
    schedule=None,
    start_date=datetime(2026, 12, 1),
    catchup=False,
    default_args=DEFAULT_ARGS,
    tags=["churn", "setup"],
    params={"days": Param(7, type="integer", minimum=1, maximum=60)},
) as bootstrap_dag:
    @task
    def history_args(params=None, ds=None) -> list[list[str]]:
        from datetime import date, timedelta

        from airflow.models import Variable
        # XCom values feeding .expand() are NOT Jinja-rendered: resolve the bucket here.
        raw = f"gs://{Variable.get('data_bucket')}/raw"
        today = date.fromisoformat(ds)
        out = []
        for i in range(1, params["days"] + 1):
            d = (today - timedelta(days=i)).isoformat()
            out.append(["generate", "--n", "20000", "--date", d, "--seed", str(1000 + i),
                        "--out", f"{raw}/ds={d}/customers.parquet"])
        return out

    # Dynamic task mapping: one pod per historical day, run in parallel.
    churn_pod("backfill_day", mapped=True).expand(arguments=history_args())

# --------------------------------------------------------------------------- promotion
with DAG(
    dag_id="churn_promote",
    schedule=None,
    start_date=datetime(2026, 12, 1),
    catchup=False,
    default_args={**DEFAULT_ARGS, "retries": 0},
    tags=["churn", "release"],
    params={
        "action": Param("promote", enum=["promote", "rollback"]),
        "version": Param("", type="string", description="empty = current challenger"),
        "reason": Param("manual", type="string"),
    },
) as promote_dag:
    churn_pod("lifecycle", [
        "{{ params.action }}", "--model-name", MODEL_NAME,
        "{{ '--version' if params.action == 'promote' and params.version else '--reason' }}",
        "{{ params.version if params.action == 'promote' and params.version else params.reason }}",
    ], xcom=True)
