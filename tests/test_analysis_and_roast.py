import pandas as pd
import pytest

from app.analysis import full_report, predict_next_month, recurring
from app.categorizer import add_categories
from app.roast import OVERSPEND_LINES, build_roasts


def swiggy_amount(month, i):
    """Deterministic but realistically varied order values (150-549)."""
    return 150.0 + (month * 97 + i * 131) % 400


def make_df(extra_swiggy=2, salary=10000.0):
    rows = []
    for month in (1, 2, 3, 4):
        rows.append((f"2026-{month:02d}-01", "NEFT CR-STIPEND-ACME", salary))
        rows.append((f"2026-{month:02d}-05", "UPI-NETFLIX-netflix@icici-123-Payment", -199.0))
        for i in range(extra_swiggy):
            day = 6 + i % 20
            rows.append((f"2026-{month:02d}-{day:02d}", "UPI-SWIGGY-swiggy@ybl-123-Payment", -swiggy_amount(month, i)))
    rows.append(("2026-04-30", "UPI-RAHUL SHARMA-rahul@okaxis-123-Payment", -150.0))
    df = pd.DataFrame(rows, columns=["date", "description", "amount"])
    df["date"] = pd.to_datetime(df["date"])
    df["balance"] = float("nan")
    return add_categories(df)


def test_summary_numbers():
    report = full_report(make_df())
    s = report["summary"]
    assert s["total_received"] == 40000.0
    expected_spend = 4 * 199 + sum(swiggy_amount(m, i) for m in (1, 2, 3, 4) for i in range(2)) + 150
    assert s["total_spent"] == expected_spend
    assert s["net"] == 40000.0 - expected_spend
    assert s["period_start"] == "2026-01-01" and s["period_end"] == "2026-04-30"


def test_category_shares_sum_to_100():
    shares = [c["share"] for c in full_report(make_df())["categories"]]
    assert sum(shares) == pytest.approx(100, abs=0.5)


def test_recurring_finds_netflix_not_swiggy():
    merchants = [r["merchant"] for r in recurring(make_df())]
    assert "Netflix" in merchants
    assert "Swiggy" not in merchants


def test_recurring_ignores_sparse_payees_in_long_statements():
    rows = []
    for month in range(1, 7):
        rows.append((f"2026-{month:02d}-01", "NEFT CR-STIPEND-ACME", 20000.0))
        rows.append((f"2026-{month:02d}-05", "UPI-NETFLIX-netflix@icici-123-Payment", -199.0))
        if month <= 3:  # similar amounts, but only half the months
            rows.append((f"2026-{month:02d}-09", "UPI-APOLLO PHARMACY-apollo@okhdfc-123-Payment", -250.0))
    rows.append(("2026-06-30", "UPI-COFFEE-x@ybl-123-Payment", -50.0))
    df = pd.DataFrame(rows, columns=["date", "description", "amount"])
    df["date"] = pd.to_datetime(df["date"])
    df["balance"] = float("nan")
    merchants = [r["merchant"] for r in recurring(add_categories(df))]
    assert "Netflix" in merchants
    assert "Apollo" not in merchants


def test_prediction_shape_and_next_month():
    pred = predict_next_month(make_df())
    assert pred["for_month"] == "2026-05"
    assert pred["range_low"] <= pred["predicted_spend"] <= pred["range_high"]
    assert len(pred["months_used"]) == 4


def test_prediction_low_confidence_with_few_months():
    df = make_df()
    pred = predict_next_month(df[df["date"] < "2026-03-01"])
    assert pred["confidence"] == "low"


def test_roast_is_deterministic_with_seed():
    report = full_report(make_df())
    assert build_roasts(report, seed=1) == build_roasts(report, seed=1)


def test_roast_flags_overspending():
    report = full_report(make_df(extra_swiggy=40, salary=1000.0))
    for seed in range(10):
        roast = build_roasts(report, seed=seed)
        # one of the two strongest observations, so it is never sampled away
        assert any(line in OVERSPEND_LINES for line in roast["lines"])
        assert len(roast["lines"]) <= 5
        assert roast["persona"]


def test_roast_again_gives_different_wording():
    report = full_report(make_df())
    variants = {tuple(build_roasts(report, seed=s)["lines"]) for s in range(20)}
    assert len(variants) > 5
