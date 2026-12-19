"""End-to-end model lifecycle against a throwaway registry:
train -> register -> evaluate -> promote -> second model -> promote -> rollback."""

import pytest
from mlflow.tracking import MlflowClient

from churn.data import generate
from churn.registry import evaluate_challenger, promote, rollback
from churn.train import train

NAME = "churn-test"


def test_full_lifecycle(tracking, snapshot, tmp_path):
    eval_uri = str(tmp_path / "eval.parquet")
    generate(3_000, seed=99).to_parquet(eval_uri)
    client = MlflowClient()

    r1 = train(snapshot["uri"], NAME, "logreg", register=True)
    run = client.get_run(r1["run_id"])
    assert run.data.tags["data.sha256"] == snapshot["sha256"]  # lineage recorded
    assert r1["metrics"]["roc_auc"] > 0.7

    d1 = evaluate_challenger(NAME, r1["version"], eval_uri)
    assert d1["passed"] and d1["champion_version"] is None  # bootstrap: no champion yet
    assert promote(NAME)["champion"] == r1["version"]

    r2 = train(snapshot["uri"], NAME, "hgb", register=True)
    d2 = evaluate_challenger(NAME, r2["version"], eval_uri)
    assert d2["champion_auc"] is not None
    if d2["passed"]:
        promote(NAME, r2["version"])
    else:
        promote(NAME, r2["version"], force=True)
    assert str(client.get_model_version_by_alias(NAME, "champion").version) == r2["version"]

    rb = rollback(NAME, reason="test")
    assert rb["champion"] == r1["version"]
    assert client.get_model_version(NAME, r2["version"]).tags["rolled_back"] == "test"
    with pytest.raises(ValueError):
        rollback(NAME)  # nothing left to roll back to


def test_promotion_requires_validation(tracking, snapshot):
    r = train(snapshot["uri"], NAME, "logreg", register=True)
    with pytest.raises(ValueError, match="not passed validation"):
        promote(NAME, r["version"])
