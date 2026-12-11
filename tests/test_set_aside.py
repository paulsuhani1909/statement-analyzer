import pandas as pd

from app.analysis import flag_exceptional, full_report
from app.categorizer import add_categories


def _df(rows):
    df = pd.DataFrame(rows, columns=["date", "description", "amount"])
    df["date"] = pd.to_datetime(df["date"])
    df["balance"] = float("nan")
    return add_categories(df)


def test_reimbursed_payment_is_pass_through():
    df = _df([("2026-06-20", "UPI/P2M/1/INDIGO AIRLINE/UPI", -34203.0),
              ("2026-06-21", "UPI/P2A/2/ISHAN GH/BKID/UPI", 34203.0)])
    assert list(flag_exceptional(df)) == ["pass_through", "pass_through"]


def test_large_single_payment_is_one_off():
    df = _df([("2026-06-24", "NBSM/1/SYMBIOSIS(EASEBUZZ)/", -160000.0),
              ("2026-06-25", "UPI/P2M/3/ZOMATO/UPI", -250.0)])
    assert list(flag_exceptional(df)) == ["one_off", "normal"]


def test_monthly_large_payment_stays_everyday():
    rows = [(f"2026-{m:02d}-05", "UPI/P2M/9/NOBROKER RENT/UPI", -25000.0) for m in (6, 7, 8, 9)]
    assert set(flag_exceptional(_df(rows))) == {"normal"}


def test_small_same_amount_pairs_are_not_matched():
    df = _df([("2026-06-20", "UPI/P2M/1/CHAI/UPI", -200.0), ("2026-06-20", "UPI/P2A/2/FRIEND/UPI", 200.0)])
    assert set(flag_exceptional(df)) == {"normal"}


def test_report_excludes_set_aside_from_totals_and_lists_it():
    df = _df([("2026-06-24", "NBSM/1/SYMBIOSIS(EASEBUZZ)/", -160000.0),
              ("2026-06-25", "UPI/P2M/3/ZOMATO/UPI", -250.0)])
    r = full_report(df)
    assert r["summary"]["total_spent"] == 250.0
    assert r["set_aside"]["spent"] == 160000.0 and r["set_aside"]["count"] == 1
    assert r["summary"]["transactions"] == 2


def test_excluded_payee_is_left_out_of_every_number():
    from app.service import _build
    df = _df([("2026-06-25", "UPI/P2M/3/ZOMATO/UPI", -250.0),
              ("2026-06-26", "UPI/P2A/4/RAVI SHANKAR JHA /UPI/HDFC", -5000.0)])
    r = _build(df, roast=False, seed=None, include_transactions=True, exclude=["ravi shankar jha"])
    assert r["report"]["summary"]["total_spent"] == 250.0
    assert [t["merchant"] for t in r["transactions"]] == ["Zomato"]
    assert r["excluded"] == ["ravi shankar jha"]


def test_excluding_everything_is_a_clear_error():
    import pytest
    from app.service import _build
    df = _df([("2026-06-25", "UPI/P2M/3/ZOMATO/UPI", -250.0)])
    with pytest.raises(ValueError, match="excluded"):
        _build(df, roast=False, seed=None, include_transactions=True, exclude=["Zomato"])
