"""Spending analysis and next-month prediction over a categorized statement DataFrame."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

# Categories whose merchant is not a single payee, so "recurring" detection makes no sense.
NON_RECURRING_CATEGORIES = {"Cash", "Other UPI Payments", "Other"}


def _r(value, digits: int = 2) -> float:
    return round(float(value), digits)


def _spend(df: pd.DataFrame) -> pd.DataFrame:
    out = df[df["amount"] < 0].copy()
    out["spend"] = -out["amount"]
    out["month"] = out["date"].dt.to_period("M").astype(str)
    return out


def summary(df: pd.DataFrame) -> dict:
    spend = _spend(df)
    received = float(df.loc[df["amount"] > 0, "amount"].sum())
    spent = float(spend["spend"].sum())
    largest = None
    if not spend.empty:
        row = spend.loc[spend["spend"].idxmax()]
        largest = {
            "amount": _r(row["spend"]),
            "merchant": row["merchant"],
            "category": row["category"],
            "date": row["date"].date().isoformat(),
        }
    return {
        "period_start": df["date"].min().date().isoformat(),
        "period_end": df["date"].max().date().isoformat(),
        "transactions": int(len(df)),
        "total_spent": _r(spent),
        "total_received": _r(received),
        "net": _r(received - spent),
        "savings_rate": _r((received - spent) / received * 100, 1) if received > 0 else None,
        "avg_spend_per_transaction": _r(spend["spend"].mean()) if not spend.empty else 0.0,
        "largest_spend": largest,
    }


def by_category(df: pd.DataFrame) -> list[dict]:
    spend = _spend(df)
    if spend.empty:
        return []
    grouped = (
        spend.groupby("category")
        .agg(total=("spend", "sum"), count=("spend", "size"))
        .sort_values("total", ascending=False)
    )
    grand_total = grouped["total"].sum()
    return [
        {
            "category": category,
            "total": _r(row["total"]),
            "count": int(row["count"]),
            "share": _r(row["total"] / grand_total * 100, 1),
        }
        for category, row in grouped.iterrows()
    ]


def monthly(df: pd.DataFrame) -> list[dict]:
    d = df.assign(month=df["date"].dt.to_period("M").astype(str))
    spent = d[d["amount"] < 0].groupby("month")["amount"].sum().abs()
    received = d[d["amount"] > 0].groupby("month")["amount"].sum()
    return [
        {"month": m, "spent": _r(spent.get(m, 0.0)), "received": _r(received.get(m, 0.0))}
        for m in sorted(d["month"].unique())
    ]


def top_merchants(df: pd.DataFrame, n: int = 5) -> list[dict]:
    spend = _spend(df)
    if spend.empty:
        return []
    grouped = (
        spend.groupby("merchant")
        .agg(total=("spend", "sum"), count=("spend", "size"), category=("category", "first"))
        .sort_values("total", ascending=False)
        .head(n)
    )
    return [
        {"merchant": m, "category": row["category"], "total": _r(row["total"]), "count": int(row["count"])}
        for m, row in grouped.iterrows()
    ]


def recurring(df: pd.DataFrame) -> list[dict]:
    """Payees charged in 3+ different months for a near-identical amount (subscriptions, bills)."""
    spend = _spend(df)
    spend = spend[~spend["category"].isin(NON_RECURRING_CATEGORIES) & (spend["merchant"] != "Unknown")]
    # Must show up in at least 3 months and in ~60% of the statement's months, so a payee
    # that happens to charge similar amounts a few times by chance is not called recurring.
    total_months = df["date"].dt.to_period("M").nunique()
    min_months = max(3, math.ceil(0.6 * total_months))
    found = []
    for merchant, group in spend.groupby("merchant"):
        months_seen = group["month"].nunique()
        if months_seen < min_months:
            continue
        mean = group["spend"].mean()
        if mean <= 0:
            continue
        variation = group["spend"].std(ddof=0) / mean
        if variation <= 0.10 and group.groupby("month").size().max() <= 2:
            found.append({
                "merchant": merchant,
                "category": group["category"].iloc[0],
                "typical_amount": _r(group["spend"].median()),
                "months_seen": int(months_seen),
            })
    return sorted(found, key=lambda r: r["typical_amount"], reverse=True)


def weekend_share(df: pd.DataFrame) -> float:
    spend = _spend(df)
    if spend.empty:
        return 0.0
    weekend = spend.loc[spend["date"].dt.dayofweek >= 5, "spend"].sum()
    return _r(weekend / spend["spend"].sum() * 100, 1)


def small_transactions(df: pd.DataFrame, threshold: float = 100.0) -> dict:
    spend = _spend(df)
    small = spend[spend["spend"] < threshold]
    return {"threshold": threshold, "count": int(len(small)), "total": _r(small["spend"].sum())}


def predict_next_month(df: pd.DataFrame) -> dict | None:
    """Forecast next month's spend from monthly totals.

    Partial first/last months are dropped when at least 3 full months remain.
    With 3+ months: average of a linear trend and the last-3-month mean. Otherwise a plain mean.
    """
    months = monthly(df)
    if not months:
        return None
    first, last = df["date"].min(), df["date"].max()
    partial_first = first.day > 5
    partial_last = last.day < last.days_in_month - 3
    start = 1 if partial_first else 0
    end = len(months) - (1 if partial_last else 0)
    used = months[start:end]
    if len(used) < 3:
        used = months

    series = [m["spent"] for m in used]
    labels = [m["month"] for m in used]
    n = len(series)
    if n >= 3:
        slope, intercept = np.polyfit(np.arange(n), series, 1)
        linear = max(0.0, intercept + slope * n)
        predicted = 0.5 * linear + 0.5 * float(np.mean(series[-3:]))
        spread = float(np.std(series))
        method = "average of linear trend and last-3-month mean"
        confidence = "medium" if n >= 5 else "low"
    else:
        predicted = float(np.mean(series))
        spread = float(np.std(series)) if n > 1 else 0.0
        method = "simple average"
        confidence = "low"

    recent_labels = labels[-3:]
    spend = _spend(df)
    recent = spend[spend["month"].isin(recent_labels)]
    per_category = (
        (recent.groupby("category")["spend"].sum() / len(recent_labels))
        .sort_values(ascending=False)
        .head(5)
    )
    return {
        "for_month": str(pd.Period(labels[-1]) + 1),
        "predicted_spend": _r(predicted),
        "range_low": _r(max(0.0, predicted - spread)),
        "range_high": _r(predicted + spread),
        "method": method,
        "confidence": confidence,
        "months_used": labels,
        "top_categories": [{"category": c, "predicted": _r(v)} for c, v in per_category.items()],
    }


def full_report(df: pd.DataFrame) -> dict:
    return {
        "summary": summary(df),
        "categories": by_category(df),
        "monthly": monthly(df),
        "top_merchants": top_merchants(df),
        "recurring": recurring(df),
        "weekend_share_pct": weekend_share(df),
        "small_transactions": small_transactions(df),
        "prediction": predict_next_month(df),
    }
