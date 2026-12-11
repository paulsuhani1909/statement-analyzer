"""Spending analysis and next-month prediction over a categorized statement DataFrame."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

# Categories whose merchant is not a single payee, so "recurring" detection makes no sense.
NON_RECURRING_CATEGORIES = {"Cash", "Other UPI Payments", "Other"}


ONE_OFF_THRESHOLD = 20_000.0   # a single payment this large is "set aside" unless the payee repeats monthly
PASS_THROUGH_MIN = 1_000.0     # smaller same-amount pairs are too likely to be coincidence
PASS_THROUGH_DAYS = 7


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
    weekend = spend.loc[spend["date"].dt.day_of_week >= 5, "spend"].sum()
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


def flag_exceptional(df: pd.DataFrame) -> pd.Series:
    """Label each row 'normal', 'pass_through' or 'one_off'.

    pass_through: a payment and a receipt of the same amount within a week (you paid for
    something and a friend paid you back, or money went out and the same sum came in).
    one_off: a single payment of ONE_OFF_THRESHOLD or more, unless that payee shows up in 3+
    months (rent and similar are everyday spending).
    """
    kind = pd.Series("normal", index=df.index, dtype=object)
    credit_idx = list(df.index[df["amount"] > 0])
    used: set = set()
    for i in df.index[df["amount"] < 0]:
        amt = -df.at[i, "amount"]
        if amt < PASS_THROUGH_MIN:
            continue
        for j in credit_idx:
            if j in used or abs(df.at[j, "amount"] - amt) >= 0.01:
                continue
            if abs((df.at[j, "date"] - df.at[i, "date"]).days) <= PASS_THROUGH_DAYS:
                kind[i] = kind[j] = "pass_through"
                used.add(j)
                break
    months = df["date"].dt.to_period("M")
    for i in df.index[(df["amount"] <= -ONE_OFF_THRESHOLD) & (kind == "normal")]:
        merchant = df.at[i, "merchant"]
        repeats = merchant != "Unknown" and months[df["merchant"] == merchant].nunique() >= 3
        if not repeats:
            kind[i] = "one_off"
    return kind


def exceptional_items(df: pd.DataFrame, kind: pd.Series) -> list[dict]:
    rows = df[kind != "normal"]
    return [
        {
            "date": r["date"].date().isoformat(),
            "merchant": r["merchant"],
            "amount": _r(r["amount"]),
            "kind": kind[i],
        }
        for i, r in rows.iterrows()
    ]


def full_report(df: pd.DataFrame) -> dict:
    """Everyday numbers exclude set-aside rows (one-off large payments and pay-and-reimbursed pairs)."""
    kind = flag_exceptional(df)
    everyday = df[kind == "normal"]
    if everyday.empty:  # nothing but exceptional rows: report on everything rather than nothing
        everyday, kind = df, pd.Series("normal", index=df.index, dtype=object)
    set_aside = df[kind != "normal"]
    report = {
        "summary": summary(everyday),
        "categories": by_category(everyday),
        "monthly": monthly(everyday),
        "top_merchants": top_merchants(everyday),
        "recurring": recurring(everyday),
        "weekend_share_pct": weekend_share(everyday),
        "small_transactions": small_transactions(everyday),
        "prediction": predict_next_month(everyday),
        "set_aside": {
            "count": int(len(set_aside)),
            "spent": _r(-set_aside.loc[set_aside["amount"] < 0, "amount"].sum()),
            "received": _r(set_aside.loc[set_aside["amount"] > 0, "amount"].sum()),
            "items": exceptional_items(df, kind),
        },
    }
    # Headline totals cover everything that moved; "everyday" figures drive the charts and forecast.
    all_spent = float(-df.loc[df["amount"] < 0, "amount"].sum())
    all_received = float(df.loc[df["amount"] > 0, "amount"].sum())
    summ = report["summary"]
    summ["transactions"] = int(len(df))
    summ["everyday_spent"] = summ["total_spent"]
    summ["all_spent"] = _r(all_spent)
    summ["all_received"] = _r(all_received)
    summ["net"] = _r(all_received - all_spent)
    summ["savings_rate"] = _r((all_received - all_spent) / all_received * 100, 1) if all_received > 0 else None
    return report
