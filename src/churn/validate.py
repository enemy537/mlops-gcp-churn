"""Data contract checks. Deliberately dependency-free so you see what tools like
Great Expectations / pandera / TFDV automate. Swap it for one of those as an exercise."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from churn.features import CATEGORICAL, NUMERIC, TARGET

# column -> (min, max) for numerics; allowed set for categoricals.
NUMERIC_RANGES = {
    "tenure_months": (0, 120), "monthly_charges": (0, 1000), "total_charges": (0, 100_000),
    "num_lines": (1, 10), "support_calls": (0, 50), "data_usage_gb": (0, 2000), "age": (18, 110),
}
ALLOWED = {
    "contract": {"month_to_month", "one_year", "two_year"},
    "internet_service": {"dsl", "fiber", "none"},
    "payment_method": {"pix", "credit_card", "bank_slip", "debit"},
    "region": {"southeast", "south", "northeast", "north", "center_west"},
}


class DataValidationError(Exception):
    pass


@dataclass
class Check:
    name: str
    passed: bool
    severity: str  # "error" blocks the pipeline, "warn" is logged
    detail: str = ""


def validate(df: pd.DataFrame, min_rows: int = 1_000, require_label: bool = True,
             unknown_category_tolerance: float = 0.01) -> list[Check]:
    checks: list[Check] = []
    cols = NUMERIC + CATEGORICAL + ([TARGET] if require_label else [])
    missing = [c for c in cols if c not in df.columns]
    checks.append(Check("schema.columns_present", not missing, "error", f"missing={missing}"))
    if missing:
        return checks

    checks.append(Check("volume.min_rows", len(df) >= min_rows, "error", f"rows={len(df)}"))
    nulls = df[cols].isna().mean()
    bad_nulls = nulls[nulls > 0].to_dict()
    checks.append(Check("completeness.no_nulls", not bad_nulls, "error", f"{bad_nulls}"))

    for col, (lo, hi) in NUMERIC_RANGES.items():
        out = ((df[col] < lo) | (df[col] > hi)).mean()
        checks.append(Check(f"range.{col}", out == 0, "error", f"out_of_range={out:.4f}"))

    for col, allowed in ALLOWED.items():
        unseen = ~df[col].isin(allowed)
        share = float(unseen.mean())
        # A new category is not a broken pipeline, it is a business change: warn up to a
        # tolerance, then fail so a human looks at it before we train on it.
        sev = "error" if share > unknown_category_tolerance else "warn"
        values = sorted(df.loc[unseen, col].unique().tolist())[:5]
        checks.append(Check(f"domain.{col}", share == 0, sev, f"unseen={values} share={share:.3f}"))

    if require_label:
        rate = float(df[TARGET].mean())
        checks.append(Check("label.rate_plausible", 0.02 <= rate <= 0.6, "error",
                            f"churn_rate={rate:.3f}"))
    dup = float(df["customer_id"].duplicated().mean()) if "customer_id" in df else 0.0
    checks.append(Check("uniqueness.customer_id", dup == 0, "error", f"dup_share={dup:.4f}"))
    return checks


def assert_valid(df: pd.DataFrame, **kw) -> list[Check]:
    checks = validate(df, **kw)
    errors = [c for c in checks if not c.passed and c.severity == "error"]
    if errors:
        msg = "; ".join(f"{c.name}: {c.detail}" for c in errors)
        raise DataValidationError(msg)
    return checks
