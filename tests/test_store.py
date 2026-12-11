import pandas as pd
import pytest

from app.categorizer import add_categories, all_categories
from app.service import category_choices, history_result, save_statement
from app.store import Store, apply_rules, payee_key


def csv_bytes(rows):
    """rows: (dd/mm/yyyy, narration, withdrawal, deposit)"""
    lines = ["Date,Narration,Withdrawal Amt.,Deposit Amt."]
    lines += [f"{d},{n},{w},{c}" for d, n, w, c in rows]
    return "\n".join(lines).encode()


SWIGGY = "UPI-SWIGGY-swiggy@ybl-YESB0YBL-123-Payment"
RAHUL = "UPI-RAHUL SHARMA-rahul@okaxis-YESB0YBL-123-Payment"


@pytest.fixture
def store():
    return Store(":memory:")


def test_money_round_trips_exactly(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "199.99", ""), ("02/01/2026", "NEFT CR-STIPEND", "", "25000.10")]))
    df = store.load_transactions()
    assert df["amount"].tolist() == [-199.99, 25000.10]


def test_reupload_adds_nothing_and_leaves_no_upload_record(store):
    data = csv_bytes([("01/01/2026", SWIGGY, "100", ""), ("02/01/2026", SWIGGY, "150", "")])
    first = save_statement(store, "jan.csv", data)
    again = save_statement(store, "jan.csv", data)
    assert (first["rows_added"], first["rows_skipped"]) == (2, 0)
    assert (again["rows_added"], again["rows_skipped"]) == (0, 2)
    assert again["upload_id"] is None
    assert len(store.load_transactions()) == 2
    assert len(store.list_uploads()) == 1


def test_overlapping_statements_add_only_new_rows(store):
    save_statement(store, "jan.csv", csv_bytes([("01/01/2026", SWIGGY, "100", ""), ("20/01/2026", SWIGGY, "150", "")]))
    second = save_statement(store, "jan-feb.csv", csv_bytes([
        ("20/01/2026", SWIGGY, "150", ""),  # already saved
        ("05/02/2026", SWIGGY, "200", ""),
    ]))
    assert (second["rows_added"], second["rows_skipped"]) == (1, 1)
    assert len(store.load_transactions()) == 3


def test_identical_payments_on_one_day_are_both_kept(store):
    data = csv_bytes([("01/01/2026", SWIGGY, "100", ""), ("01/01/2026", SWIGGY, "100", "")])
    assert save_statement(store, "a.csv", data)["rows_added"] == 2
    assert save_statement(store, "a.csv", data)["rows_added"] == 0  # and re-upload still adds nothing


def test_delete_upload_removes_only_its_transactions(store):
    a = save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", "")]))
    save_statement(store, "b.csv", csv_bytes([("02/01/2026", SWIGGY, "200", "")]))
    assert store.delete_upload(a["upload_id"]) == 1
    assert store.load_transactions()["amount"].tolist() == [-200.0]
    with pytest.raises(LookupError):
        store.delete_upload(a["upload_id"])


def test_clear_all_removes_rules_too(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", "")]))
    store.set_category(1, "Groceries")
    store.clear_all()
    assert store.load_transactions().empty and store.list_uploads() == [] and store.get_rules() == {}


def test_category_change_applies_to_payee_and_future_uploads(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", ""), ("02/01/2026", SWIGGY, "120", "")]))
    first_id = int(store.load_transactions()["id"].iloc[0])
    result = store.set_category(first_id, "Groceries")
    assert result["updated"] == 2 and result["applied_to_payee"] is True
    save_statement(store, "b.csv", csv_bytes([("03/02/2026", SWIGGY, "90", "")]))
    df = store.load_transactions()
    assert set(df["category"]) == {"Groceries"} and len(df) == 3


def test_category_change_is_direction_specific(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", RAHUL, "300", ""), ("02/01/2026", RAHUL, "", "100")]))
    df = store.load_transactions()
    paid_id = int(df.loc[df["amount"] < 0, "id"].iloc[0])
    store.set_category(paid_id, "Rent & Housing")
    after = store.load_transactions().set_index("amount")["category"]
    assert after[-300.0] == "Rent & Housing"
    assert after[100.0] == "Received via UPI"


def test_unknown_payee_changes_only_one_row(store):
    # narrations with no readable payee name fall back to "Unknown"
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", "000111", "50", ""), ("02/01/2026", "000222", "60", "")]))
    df = store.load_transactions()
    assert set(df["merchant"]) == {"Unknown"}
    result = store.set_category(int(df["id"].iloc[0]), "Health")
    assert result["updated"] == 1 and result["applied_to_payee"] is False
    assert store.get_rules() == {}


def test_set_category_errors(store):
    with pytest.raises(LookupError):
        store.set_category(999, "Health")
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", "")]))
    with pytest.raises(ValueError):
        store.set_category(1, "   ")


def test_history_result_includes_ids_and_roast(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", "NEFT CR-STIPEND", "", "10000"), ("02/01/2026", SWIGGY, "100", "")]))
    result = history_result(store, roast=True, seed=1)
    assert all("id" in t for t in result["transactions"])
    assert result["report"]["summary"]["transactions"] == 2
    assert result["roast"]["persona"]


def test_empty_history_raises(store):
    with pytest.raises(LookupError):
        history_result(store)


def test_data_survives_a_new_store_on_the_same_file(tmp_path):
    path = tmp_path / "nested" / "s.db"
    save_statement(Store(path), "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", "")]))
    assert len(Store(path).load_transactions()) == 1


def test_balance_is_kept_when_present_and_nan_when_not(store):
    with_bal = b"Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n01/01/2026,UPI-SWIGGY-x,100,,900\n"
    save_statement(store, "a.csv", with_bal)
    save_statement(store, "b.csv", csv_bytes([("02/01/2026", SWIGGY, "50", "")]))
    bal = store.load_transactions()["balance"]
    assert bal.iloc[0] == 900.0 and pd.isna(bal.iloc[1])


def test_category_choices_include_defaults_and_custom(store):
    save_statement(store, "a.csv", csv_bytes([("01/01/2026", SWIGGY, "100", "")]))
    store.set_category(1, "Date night")
    choices = category_choices(store)
    assert set(all_categories()) <= set(choices) and "Date night" in choices


def test_apply_rules_matches_payee_and_direction():
    df = pd.DataFrame({"merchant": ["Rahul Sharma", "Rahul Sharma"], "amount": [-10.0, 10.0], "category": ["Other UPI Payments", "Received via UPI"]})
    out = apply_rules(df, {payee_key("Rahul Sharma", -10): "Rent & Housing"})
    assert out["category"].tolist() == ["Rent & Housing", "Received via UPI"]


def test_add_categories_still_pure_after_changes():
    df = pd.DataFrame({"date": pd.to_datetime(["2026-01-01"]), "description": [SWIGGY], "amount": [-10.0], "balance": [float("nan")]})
    assert add_categories(df)["category"].iloc[0] == "Food Delivery"
