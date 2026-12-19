"""Module 11 benchmark: data format/dtype costs and model accuracy-vs-cost trade-offs.
Run: python scripts/benchmark.py  (numbers depend on your CPU)."""

import json
import os
import pickle
import tempfile
import time

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

from churn.data import PROFILES, generate
from churn.drift import drift_report
from churn.features import FEATURES, TARGET, build_pipeline

out = {}

# --- data: dtypes and file formats
df = generate(200_000, seed=3)
mem_default = df.memory_usage(deep=True).sum() / 2**20
opt = df.copy()
for c in ["contract", "internet_service", "payment_method", "region"]:
    opt[c] = opt[c].astype("category")
for c in ["tenure_months", "num_lines", "support_calls", "age", "churned"]:
    opt[c] = pd.to_numeric(opt[c], downcast="integer")
for c in ["monthly_charges", "total_charges", "data_usage_gb"]:
    opt[c] = opt[c].astype("float32")
mem_opt = opt.memory_usage(deep=True).sum() / 2**20
with tempfile.TemporaryDirectory() as d:
    csv, pq = os.path.join(d, "x.csv"), os.path.join(d, "x.parquet")
    df.to_csv(csv, index=False)
    opt.to_parquet(pq, index=False)
    t = time.perf_counter(); pd.read_csv(csv); t_csv = time.perf_counter() - t
    t = time.perf_counter(); pd.read_parquet(pq); t_pq = time.perf_counter() - t
    t = time.perf_counter(); pd.read_parquet(pq, columns=FEATURES[:4]); t_pq_cols = time.perf_counter() - t
    out["data"] = {
        "rows": len(df), "mem_default_mb": round(mem_default, 1), "mem_optimized_mb": round(mem_opt, 1),
        "csv_mb": round(os.path.getsize(csv) / 2**20, 1), "parquet_mb": round(os.path.getsize(pq) / 2**20, 1),
        "read_csv_s": round(t_csv, 3), "read_parquet_s": round(t_pq, 3),
        "read_parquet_4cols_s": round(t_pq_cols, 3),
    }

# --- models: accuracy vs training cost vs serving cost vs size
d = generate(60_000, seed=4)
X_tr, X_te, y_tr, y_te = train_test_split(d[FEATURES], d[TARGET], test_size=0.2,
                                          stratify=d[TARGET], random_state=0)
models = {}
for algo in ["logreg", "hgb", "rf"]:
    pipe = build_pipeline(algo)
    t = time.perf_counter(); pipe.fit(X_tr, y_tr); fit = time.perf_counter() - t
    auc = roc_auc_score(y_te, pipe.predict_proba(X_te)[:, 1])
    lat = []
    for i in range(300):
        s = time.perf_counter(); pipe.predict_proba(X_te.iloc[[i]]); lat.append(time.perf_counter() - s)
    t = time.perf_counter(); pipe.predict_proba(X_te.iloc[:1000]); batch = time.perf_counter() - t
    models[algo] = {"roc_auc": round(auc, 4), "fit_s": round(fit, 2),
                    "p50_ms_single": round(np.percentile(lat, 50) * 1000, 2),
                    "ms_per_row_batch1000": round(batch, 4),
                    "size_kb": round(len(pickle.dumps(pipe)) / 1024)}
out["models"] = models

# --- drift: PSI of the most-moved feature for each scenario
ref = generate(20_000, seed=10)
drift = {}
for name in PROFILES:
    rep = drift_report(ref, generate(20_000, seed=11, profile=name))
    drift[name] = {"top_feature": rep.iloc[0].feature, "psi": round(float(rep.iloc[0].psi), 3)}
out["drift"] = drift

# --- concept drift: inputs look the same, performance drops
champ = build_pipeline("hgb").fit(ref[FEATURES], ref[TARGET])
for name in ["none", "concept"]:
    cur = generate(20_000, seed=12, profile=name)
    out.setdefault("concept", {})[name] = round(
        roc_auc_score(cur[TARGET], champ.predict_proba(cur[FEATURES])[:, 1]), 4)
print(json.dumps(out, indent=2))
