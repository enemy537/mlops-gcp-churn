"""Synthetic telecom-churn data source with controllable drift.

We generate data instead of downloading a dataset so that every drift scenario in the
course is reproducible: covariate drift (feature distributions move), a new category
appearing in production (schema-compatible but unseen), and concept drift (the
relationship between features and the label changes while inputs look the same).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

CONTRACTS = ["month_to_month", "one_year", "two_year"]
INTERNET = ["dsl", "fiber", "none"]
PAYMENTS = ["pix", "credit_card", "bank_slip", "debit"]
REGIONS = ["southeast", "south", "northeast", "north", "center_west"]


@dataclass(frozen=True)
class DriftProfile:
    """Knobs that move the generating process away from the training distribution."""

    name: str = "none"
    charges_shift: float = 0.0          # BRL added to monthly charges (price increase)
    month_to_month_share: float = 0.55  # covariate drift in the contract mix
    new_internet_share: float = 0.0     # share of a category never seen in training ("5g_home")
    support_calls_rate: float = 1.2     # Poisson rate of support calls
    concept_shift: float = 0.0          # changes the effect of tenure on churn (concept drift)
    extra: dict = field(default_factory=dict)


PROFILES: dict[str, DriftProfile] = {
    "none": DriftProfile(),
    "price_increase": DriftProfile("price_increase", charges_shift=25.0, support_calls_rate=1.8),
    "new_product": DriftProfile("new_product", new_internet_share=0.25),
    "contract_mix": DriftProfile("contract_mix", month_to_month_share=0.80),
    "concept": DriftProfile("concept", concept_shift=1.5),
}


def generate(n: int = 20_000, seed: int = 42, profile: str | DriftProfile = "none",
             event_date: str = "2026-01-01") -> pd.DataFrame:
    """Return ``n`` customers with features and a binary ``churned`` label."""
    p = PROFILES[profile] if isinstance(profile, str) else profile
    rng = np.random.default_rng(seed)

    other = (1 - p.month_to_month_share) / 2
    contract = rng.choice(CONTRACTS, n, p=[p.month_to_month_share, other, other])
    base_internet = rng.choice(INTERNET, n, p=[0.35, 0.45, 0.20])
    internet = np.where(rng.random(n) < p.new_internet_share, "5g_home", base_internet)
    payment = rng.choice(PAYMENTS, n, p=[0.40, 0.30, 0.15, 0.15])
    region = rng.choice(REGIONS, n, p=[0.42, 0.15, 0.27, 0.08, 0.08])

    tenure = np.where(contract == "two_year", rng.integers(12, 73, n),
                      np.where(contract == "one_year", rng.integers(3, 61, n),
                               rng.integers(0, 37, n)))
    num_lines = rng.integers(1, 5, n)
    internet_cost = pd.Series(internet).map(
        {"dsl": 45.0, "fiber": 95.0, "none": 0.0, "5g_home": 110.0}).to_numpy()
    monthly = 30 + 20 * num_lines + internet_cost + rng.normal(0, 8, n) + p.charges_shift
    monthly = np.clip(monthly, 25, None).round(2)
    total = (monthly * np.maximum(tenure, 1) * rng.uniform(0.95, 1.05, n)).round(2)
    support_calls = rng.poisson(p.support_calls_rate, n)
    data_gb = np.clip(rng.gamma(2.0, 12.0, n) * (internet != "none"), 0, None).round(1)
    age = np.clip(rng.normal(42, 13, n), 18, 90).astype(int)

    # True churn mechanism (the model never sees this function).
    logit = (
        -1.4
        + 1.1 * (contract == "month_to_month")
        - 0.9 * (contract == "two_year")
        - (0.035 - 0.02 * p.concept_shift) * tenure
        + 0.018 * (monthly - 120)
        + 0.32 * support_calls
        + 0.45 * (internet == "fiber")
        + 0.6 * (internet == "5g_home")
        + 0.35 * (payment == "bank_slip")
        - 0.15 * (num_lines - 1)
        - 0.004 * (age - 42)
    )
    churned = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)

    return pd.DataFrame({
        "customer_id": [f"c{seed:05d}_{i:07d}" for i in range(n)],
        "event_date": pd.Timestamp(event_date),
        "tenure_months": tenure.astype(int),
        "monthly_charges": monthly,
        "total_charges": total,
        "num_lines": num_lines.astype(int),
        "support_calls": support_calls.astype(int),
        "data_usage_gb": data_gb,
        "age": age,
        "contract": contract,
        "internet_service": internet,
        "payment_method": payment,
        "region": region,
        "churned": churned,
    })
