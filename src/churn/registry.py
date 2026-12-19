"""Model lifecycle on top of MLflow aliases.

    challenger          -> newest validated candidate (served by canary + shadow)
    champion            -> what the stable deployment serves
    previous_champion   -> the rollback target

Serving resolves `models:/<name>@<alias>` and polls for changes, so promotion and rollback
are a metadata write (seconds), not a redeploy (minutes). That is the key design choice.
"""

from __future__ import annotations

import datetime as dt

import mlflow
import pandas as pd
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient
from sklearn.metrics import roc_auc_score

from churn.features import FEATURES, TARGET

CHAMPION, CHALLENGER, PREVIOUS = "champion", "challenger", "previous_champion"


def _alias_version(client: MlflowClient, name: str, alias: str) -> str | None:
    try:
        return str(client.get_model_version_by_alias(name, alias).version)
    except MlflowException:
        return None


def evaluate_challenger(model_name: str, version: str, eval_uri: str,
                        min_auc: float = 0.70, tolerance: float = 0.005) -> dict:
    """Champion/challenger on the SAME fresh, unseen data (a temporal holdout)."""
    client = MlflowClient()
    df = pd.read_parquet(eval_uri)
    X, y = df[FEATURES], df[TARGET]
    chall = mlflow.sklearn.load_model(f"models:/{model_name}/{version}")
    chall_auc = roc_auc_score(y, chall.predict_proba(X)[:, 1])

    champ_version = _alias_version(client, model_name, CHAMPION)
    champ_auc = None
    if champ_version:
        champ = mlflow.sklearn.load_model(f"models:/{model_name}@{CHAMPION}")
        champ_auc = roc_auc_score(y, champ.predict_proba(X)[:, 1])

    passed = chall_auc >= min_auc and (champ_auc is None or chall_auc >= champ_auc - tolerance)
    decision = {
        "model_name": model_name, "version": version, "champion_version": champ_version,
        "challenger_auc": round(float(chall_auc), 4),
        "champion_auc": None if champ_auc is None else round(float(champ_auc), 4),
        "passed": bool(passed), "eval_uri": eval_uri,
    }
    client.set_model_version_tag(model_name, version, "validation_status",
                                 "passed" if passed else "failed")
    client.set_model_version_tag(model_name, version, "eval.auc", str(decision["challenger_auc"]))
    if passed:
        client.set_registered_model_alias(model_name, CHALLENGER, version)
    return decision


def promote(model_name: str, version: str | None = None, force: bool = False) -> dict:
    client = MlflowClient()
    version = version or _alias_version(client, model_name, CHALLENGER)
    if version is None:
        raise ValueError("no version given and no challenger alias set")
    mv = client.get_model_version(model_name, version)
    if mv.tags.get("validation_status") != "passed" and not force:
        raise ValueError(f"version {version} has not passed validation (use --force)")
    current = _alias_version(client, model_name, CHAMPION)
    if current == version:
        return {"champion": version, "changed": False}
    if current:
        client.set_registered_model_alias(model_name, PREVIOUS, current)
    client.set_registered_model_alias(model_name, CHAMPION, version)
    if _alias_version(client, model_name, CHALLENGER) == version:
        client.delete_registered_model_alias(model_name, CHALLENGER)
    client.set_model_version_tag(model_name, version, "promoted_at",
                                 dt.datetime.now(dt.UTC).isoformat())
    return {"champion": version, "previous_champion": current, "changed": True}


def rollback(model_name: str, reason: str = "manual") -> dict:
    client = MlflowClient()
    prev = _alias_version(client, model_name, PREVIOUS)
    bad = _alias_version(client, model_name, CHAMPION)
    if prev is None:
        raise ValueError("no previous_champion alias: nothing to roll back to")
    client.set_registered_model_alias(model_name, CHAMPION, prev)
    client.delete_registered_model_alias(model_name, PREVIOUS)
    if bad:
        client.set_model_version_tag(model_name, bad, "rolled_back", reason)
    return {"champion": prev, "rolled_back_from": bad}
