import mlflow
import pytest
from fastapi.testclient import TestClient

from churn.data import generate
from churn.features import FEATURES, TARGET, build_pipeline


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    df = generate(3_000, seed=5)
    pipe = build_pipeline("logreg").fit(df[FEATURES], df[TARGET])
    path = str(tmp_path_factory.mktemp("m") / "model")
    mlflow.sklearn.save_model(pipe, path)
    mp = pytest.MonkeyPatch()
    mp.setenv("LOCAL_MODEL_PATH", path)
    import app.main as main
    with TestClient(main.app) as c:
        yield c
    mp.undo()


def _payload(n=2, **override):
    rows = generate(n, seed=8)[FEATURES].to_dict("records")
    for r in rows:
        r.update(override)
    return {"instances": rows}


def test_ready_and_predict(client):
    assert client.get("/readyz").json()["status"] == "ready"
    r = client.post("/predict", json=_payload(3), headers={"X-Request-ID": "abc"})
    body = r.json()
    assert r.status_code == 200 and body["request_id"] == "abc"
    assert len(body["predictions"]) == 3
    assert 0 <= body["predictions"][0]["churn_probability"] <= 1


def test_unseen_category_is_served_not_rejected(client):
    assert client.post("/predict", json=_payload(1, internet_service="5g_home")).status_code == 200


def test_invalid_input_is_rejected(client):
    assert client.post("/predict", json=_payload(1, contract="weekly")).status_code == 422
    assert client.post("/predict", json=_payload(1, age=7)).status_code == 422


def test_metrics_exposed(client):
    client.post("/predict", json=_payload(1))
    assert "churn_predictions_total" in client.get("/metrics").text
