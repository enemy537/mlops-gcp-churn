"""Churn prediction API.

One image, three roles selected by env vars:
  ROLE=stable  MODEL_ALIAS=champion    -> takes most traffic, optionally mirrors to SHADOW_URL
  ROLE=canary  MODEL_ALIAS=challenger  -> takes a small weighted slice of real traffic
  ROLE=shadow  MODEL_ALIAS=challenger  -> gets mirrored copies; its answers are only logged

The model is resolved from the MLflow registry by alias and re-resolved every
RELOAD_INTERVAL_S seconds, so promotion/rollback = moving an alias.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import time
import uuid
from typing import Literal

import httpx
import pandas as pd
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

MODEL_NAME = os.getenv("MODEL_NAME", "churn-classifier")
MODEL_ALIAS = os.getenv("MODEL_ALIAS", "champion")
ROLE = os.getenv("ROLE", "stable")
SHADOW_URL = os.getenv("SHADOW_URL", "")
RELOAD_INTERVAL_S = int(os.getenv("RELOAD_INTERVAL_S", "60"))
DEFAULT_THRESHOLD = float(os.getenv("DEFAULT_THRESHOLD", "0.5"))

# --- structured logs: one JSON object per line -> Cloud Logging jsonPayload -> BigQuery sink
log = logging.getLogger("churn-api")
log.setLevel(logging.INFO)
_h = logging.StreamHandler(sys.stdout)
_h.setFormatter(logging.Formatter("%(message)s"))
log.addHandler(_h)
log.propagate = False


def jlog(event: str, **fields) -> None:
    log.info(json.dumps({"event": event, "severity": "INFO", "role": ROLE,
                         "model_name": MODEL_NAME, **fields}, default=str))


# --- metrics (scraped by Google Managed Prometheus through a PodMonitoring resource)
PRED = Counter("churn_predictions_total", "Predictions served", ["role", "model_version", "label"])
LAT = Histogram("churn_predict_latency_seconds", "Model latency", ["role"],
                buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1))
SCORE = Histogram("churn_score", "Predicted churn probability", ["role"],
                  buckets=[i / 10 for i in range(1, 10)])
VERSION = Gauge("churn_model_version", "Loaded registry version", ["role", "alias"])
RELOADS = Counter("churn_model_reloads_total", "Hot reloads", ["role"])


class Customer(BaseModel):
    tenure_months: int = Field(ge=0, le=120)
    monthly_charges: float = Field(ge=0)
    total_charges: float = Field(ge=0)
    num_lines: int = Field(ge=1, le=10)
    support_calls: int = Field(ge=0)
    data_usage_gb: float = Field(ge=0)
    age: int = Field(ge=18, le=110)
    contract: Literal["month_to_month", "one_year", "two_year"]
    # str, not Literal: an unseen product must not 4xx; it is a drift signal, not a bad request
    internet_service: str
    payment_method: str
    region: str


class PredictRequest(BaseModel):
    instances: list[Customer] = Field(min_length=1, max_length=1000)


class ModelHolder:
    def __init__(self) -> None:
        self.model = None
        self.version: str | None = None
        self.threshold = DEFAULT_THRESHOLD

    def resolve_version(self) -> tuple[str, float]:
        from mlflow.tracking import MlflowClient
        mv = MlflowClient().get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
        return str(mv.version), float(mv.tags.get("threshold", DEFAULT_THRESHOLD))

    def load(self) -> bool:
        """Load if the alias points somewhere new. Returns True when the model changed."""
        local_path = os.getenv("LOCAL_MODEL_PATH")  # tests / offline dev, bypasses registry
        if local_path:
            if self.model is None:
                import mlflow.sklearn
                self.model, self.version = mlflow.sklearn.load_model(local_path), "local"
                return True
            return False
        version, thr = self.resolve_version()
        if version == self.version:
            return False
        import mlflow.sklearn
        new_model = mlflow.sklearn.load_model(f"models:/{MODEL_NAME}/{version}")
        # swap only after the new model is fully loaded: in-flight requests keep the old one
        old = self.version
        self.model, self.version, self.threshold = new_model, version, thr
        VERSION.labels(ROLE, MODEL_ALIAS).set(float(version))
        jlog("model_loaded", alias=MODEL_ALIAS, model_version=version, previous_version=old)
        return True


holder = ModelHolder()


async def _refresh_loop() -> None:
    while True:
        await asyncio.sleep(RELOAD_INTERVAL_S)
        try:
            if await asyncio.to_thread(holder.load):
                RELOADS.labels(ROLE).inc()
        except Exception as exc:  # keep serving the current model if the registry blips
            jlog("model_reload_failed", error=str(exc))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=2.0)
    try:
        await asyncio.to_thread(holder.load)
    except Exception as exc:  # stay alive; /readyz keeps the pod out of the Service
        jlog("model_load_failed", error=str(exc))
    task = asyncio.create_task(_refresh_loop())
    yield
    task.cancel()
    await app.state.http.aclose()


app = FastAPI(title="churn-api", version="1.0.0", lifespan=lifespan)


async def _mirror(client: httpx.AsyncClient, body: dict, request_id: str) -> None:
    try:
        await client.post(SHADOW_URL, json=body, headers={"X-Request-ID": request_id,
                                                           "X-Shadow": "1"})
    except Exception as exc:  # shadow failures must never affect the user
        jlog("shadow_error", request_id=request_id, error=str(exc))


@app.get("/")
def root() -> dict:  # load-balancer health check target
    return {"service": "churn-api", "role": ROLE}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "alive"}


@app.get("/readyz")
def readyz() -> dict:
    if holder.model is None:
        raise HTTPException(503, "model not loaded")
    return {"status": "ready", "model_version": holder.version}


@app.get("/model")
def model_info() -> dict:
    return {"name": MODEL_NAME, "alias": MODEL_ALIAS, "version": holder.version,
            "threshold": holder.threshold, "role": ROLE}


@app.post("/admin/reload")
async def reload() -> dict:
    changed = await asyncio.to_thread(holder.load)
    return {"changed": changed, "version": holder.version}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/predict")
async def predict(req: PredictRequest, request: Request) -> dict:
    if holder.model is None:
        raise HTTPException(503, "model not loaded")
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    model, version, thr = holder.model, holder.version, holder.threshold  # consistent snapshot
    rows = [c.model_dump() for c in req.instances]
    X = pd.DataFrame(rows)

    t0 = time.perf_counter()
    scores = model.predict_proba(X)[:, 1]
    dt = time.perf_counter() - t0
    LAT.labels(ROLE).observe(dt)

    preds = []
    for i, (row, s) in enumerate(zip(rows, scores, strict=True)):
        label = int(s >= thr)
        SCORE.labels(ROLE).observe(float(s))
        PRED.labels(ROLE, str(version), str(label)).inc()
        jlog("prediction", request_id=request_id, item=i, model_version=version,
             score=round(float(s), 5), label=label, threshold=thr, features=row,
             latency_ms=round(dt * 1000, 3))
        preds.append({"churn_probability": round(float(s), 5), "churn": label})

    if SHADOW_URL and ROLE == "stable" and not request.headers.get("X-Shadow"):
        asyncio.create_task(_mirror(request.app.state.http, req.model_dump(), request_id))

    return {"request_id": request_id, "model_version": version, "role": ROLE,
            "predictions": preds}
