"""Shared pod factory: every pipeline step runs the `churn` CLI in the trainer image."""

from __future__ import annotations

from datetime import timedelta

from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from kubernetes.client import models as k8s

MODEL_NAME = "churn-classifier"
RAW = "gs://{{ var.value.data_bucket }}/raw"

DEFAULT_ARGS = {"owner": "ml-platform", "retries": 1, "retry_delay": timedelta(minutes=2)}

SMALL = k8s.V1ResourceRequirements(requests={"cpu": "250m", "memory": "1Gi"},
                                   limits={"memory": "2Gi"})
LARGE = k8s.V1ResourceRequirements(requests={"cpu": "3", "memory": "8Gi"},
                                   limits={"memory": "16Gi"})
TRAINING_TOLERATION = [k8s.V1Toleration(key="workload", operator="Equal", value="training",
                                        effect="NoSchedule")]


def churn_pod(task_id: str, arguments: list[str] | None = None, *, training: bool = False,
              xcom: bool = False, mapped: bool = False, **kwargs):
    """training=True -> big requests + toleration for the scale-from-zero training pool.
    mapped=True     -> returns KubernetesPodOperator.partial(...) for .expand(arguments=...)."""
    if arguments is not None:
        kwargs["arguments"] = (["--xcom"] if xcom else []) + arguments
    factory = KubernetesPodOperator.partial if mapped else KubernetesPodOperator
    return factory(
        task_id=task_id,
        name=f"churn-{task_id.replace('_', '-')}",
        namespace="airflow",
        image="{{ var.value.trainer_image }}",
        service_account_name="trainer",  # Workload Identity -> trainer GSA
        env_vars={
            "MLFLOW_TRACKING_URI": "{{ var.value.mlflow_uri }}",
            "AIRFLOW_DAG_ID": "{{ dag.dag_id }}",
            "AIRFLOW_RUN_ID": "{{ run_id }}",
        },
        container_resources=LARGE if training else SMALL,
        node_selector={"pool": "training" if training else "general"},
        tolerations=TRAINING_TOLERATION if training else None,
        do_xcom_push=xcom,
        get_logs=True,
        on_finish_action="delete_pod",
        startup_timeout_seconds=900,  # a node may need to scale up from zero first
        **kwargs,
    )
