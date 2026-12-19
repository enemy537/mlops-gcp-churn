import mlflow
import pytest

from churn.data import generate


@pytest.fixture()
def tracking(tmp_path, monkeypatch):
    """Isolated MLflow with a SQL backend (the model registry needs one)."""
    uri = f"sqlite:///{tmp_path}/mlflow.db"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    yield uri


@pytest.fixture()
def snapshot(tmp_path):
    from churn.lineage import write_snapshot
    df = generate(6_000, seed=1)
    return write_snapshot(df, str(tmp_path / "snapshots"), ["test"])
