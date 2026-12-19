"""Drift statistics. PSI for every feature (numeric via reference-quantile bins,
categorical via category shares) plus a two-sample KS test for numerics.

PSI rule of thumb: < 0.1 stable, 0.1-0.25 moderate, > 0.25 significant.
KS p-values become meaningless at large n (everything is "significant"), which is why
production systems alert on an effect size like PSI and use tests only as a secondary signal.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from churn.features import CATEGORICAL, NUMERIC

EPS = 1e-4


def psi_numeric(ref: pd.Series, cur: pd.Series, bins: int = 10) -> float:
    edges = np.unique(np.quantile(ref.dropna(), np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(ref.dropna(), edges)[0] / max(len(ref.dropna()), 1)
    c = np.histogram(cur.dropna(), edges)[0] / max(len(cur.dropna()), 1)
    r, c = np.clip(r, EPS, None), np.clip(c, EPS, None)
    return float(np.sum((c - r) * np.log(c / r)))


def psi_categorical(ref: pd.Series, cur: pd.Series) -> float:
    cats = sorted(set(ref.dropna()) | set(cur.dropna()))
    r = ref.value_counts(normalize=True).reindex(cats, fill_value=0).to_numpy()
    c = cur.value_counts(normalize=True).reindex(cats, fill_value=0).to_numpy()
    r, c = np.clip(r, EPS, None), np.clip(c, EPS, None)
    return float(np.sum((c - r) * np.log(c / r)))


def status(psi: float, warn: float = 0.1, alert: float = 0.25) -> str:
    return "drift" if psi >= alert else "warn" if psi >= warn else "ok"


def drift_report(reference: pd.DataFrame, current: pd.DataFrame,
                 score_col: str | None = None) -> pd.DataFrame:
    rows = []
    for col in NUMERIC:
        p = psi_numeric(reference[col], current[col])
        ks = stats.ks_2samp(reference[col], current[col])
        rows.append({"feature": col, "type": "numeric", "psi": p,
                     "ks_stat": float(ks.statistic), "ks_pvalue": float(ks.pvalue)})
    for col in CATEGORICAL:
        p = psi_categorical(reference[col].astype(str), current[col].astype(str))
        unseen = sorted(set(current[col].unique()) - set(reference[col].unique()))
        rows.append({"feature": col, "type": "categorical", "psi": p,
                     "unseen_categories": ",".join(map(str, unseen))})
    if score_col and score_col in reference and score_col in current:
        # Prediction drift: cheap, label-free, often the first signal you get.
        rows.append({"feature": score_col, "type": "prediction",
                     "psi": psi_numeric(reference[score_col], current[score_col])})
    out = pd.DataFrame(rows)
    out["status"] = out["psi"].map(status)
    return out.sort_values("psi", ascending=False).reset_index(drop=True)
