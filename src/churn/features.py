"""Feature contract shared by training and serving (one source of truth avoids skew)."""

from __future__ import annotations

from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from lightgbm import LGBMClassifier

NUMERIC = ["tenure_months", "monthly_charges", "total_charges", "num_lines",
           "support_calls", "data_usage_gb", "age"]
CATEGORICAL = ["contract", "internet_service", "payment_method", "region"]
FEATURES = NUMERIC + CATEGORICAL
TARGET = "churned"


def build_pipeline(algo: str = "hgb", **params) -> Pipeline:
    """Preprocessing + estimator in ONE sklearn Pipeline, so the artifact we register
    is exactly what serving executes (no re-implemented transforms in the API)."""
    pre = ColumnTransformer([
        ("num", StandardScaler(), NUMERIC),
        # handle_unknown="ignore": an unseen category (e.g. a new product) becomes all-zeros
        # instead of crashing the API. Drift monitoring is what tells us it happened.
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL),
    ])
    if algo == "logreg":
        est = LogisticRegression(max_iter=1000, C=params.get("C", 1.0))
    elif algo == "rf":
        est = RandomForestClassifier(n_estimators=params.get("n_estimators", 300),
                                     max_depth=params.get("max_depth"), n_jobs=-1,
                                     random_state=42)
    elif algo == "hgb":
        est = HistGradientBoostingClassifier(
            learning_rate=params.get("learning_rate", 0.08),
            max_iter=params.get("max_iter", 300),
            max_leaf_nodes=params.get("max_leaf_nodes", 31),
            early_stopping=True, random_state=42)
    elif algo == "lgb":
        est = LGBMClassifier(
            n_estimators=500,
            learning_rate=0.05,
            num_leaves=31,
            random_state=42,
            verbose=-1
        )
    else:
        raise ValueError(f"unknown algo {algo!r}")
    return Pipeline([("pre", pre), ("model", est)])
