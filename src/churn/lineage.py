"""Data versioning + lineage without extra infrastructure.

A *snapshot* is an immutable, content-addressed training set:
    gs://<bucket>/snapshots/sha=<first 16 hex of sha256>/data.parquet
    gs://<bucket>/snapshots/sha=<...>/manifest.json   (sources, rows, schema, code version)
Same content -> same path, so re-running a pipeline is idempotent, and any model can be
traced back to the exact bytes it was trained on (MLflow tags + mlflow.log_input).
DVC / lakeFS / Delta time-travel solve the same problem at larger scale.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os

import fsspec
import pandas as pd


def dataframe_sha256(df: pd.DataFrame) -> str:
    """Order-sensitive content hash (row hashes + column names + dtypes)."""
    h = hashlib.sha256()
    h.update(",".join(f"{c}:{t}" for c, t in df.dtypes.astype(str).items()).encode())
    h.update(pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes())
    return h.hexdigest()


def code_version() -> str:
    # Injected at build time (docker build --build-arg GIT_SHA=...) or by CI.
    return os.getenv("GIT_SHA", "dev")


def write_snapshot(df: pd.DataFrame, base_uri: str, sources: list[str]) -> dict:
    df = df.sort_values("customer_id").reset_index(drop=True)  # canonical order
    sha = dataframe_sha256(df)
    prefix = f"{base_uri.rstrip('/')}/sha={sha[:16]}"
    data_uri = f"{prefix}/data.parquet"
    manifest = {
        "uri": data_uri,
        "sha256": sha,
        "rows": int(len(df)),
        "columns": {c: str(t) for c, t in df.dtypes.items()},
        "sources": sources,
        "code_version": code_version(),
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    fs, _ = fsspec.core.url_to_fs(prefix)
    if fs.exists(f"{prefix}/manifest.json"):  # idempotent: same content already stored
        with fsspec.open(f"{prefix}/manifest.json") as f:
            return json.load(f)
    fs.makedirs(prefix, exist_ok=True)
    df.to_parquet(data_uri, index=False)
    with fsspec.open(f"{prefix}/manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def read_manifest(data_uri: str) -> dict:
    """Manifest next to a snapshot. Raises FileNotFoundError for files that are not snapshots."""
    parent = data_uri.rsplit("/", 1)[0] if "/" in data_uri else "."
    try:
        with fsspec.open(f"{parent}/manifest.json") as f:
            return json.load(f)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise FileNotFoundError(f"no manifest.json next to {data_uri}") from exc
