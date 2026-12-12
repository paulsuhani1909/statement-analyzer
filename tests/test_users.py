import pandas as pd
import pytest

from app.store import Store


def _df(desc="UPI/P2M/1/ZOMATO/UPI", amount=-100.0):
    return pd.DataFrame({
        "date": pd.to_datetime(["2026-06-01"]), "description": [desc], "merchant": ["Zomato"],
        "category": ["Food Delivery"], "amount": [amount], "balance": [float("nan")],
    })


def test_users_are_created_and_found_case_insensitively():
    s = Store(":memory:")
    uid = s.create_user("Suhani", "hash")
    assert s.find_user("suhani")["id"] == uid
    assert s.get_user(uid)["username"] == "Suhani"
    assert s.find_user("nobody") is None


def test_duplicate_username_is_refused():
    s = Store(":memory:")
    s.create_user("sam", "h")
    with pytest.raises(ValueError, match="taken"):
        s.create_user("SAM", "h")


def test_each_user_sees_only_their_own_data():
    s = Store(":memory:")
    a, b = s.for_user(s.create_user("a", "h")), s.for_user(s.create_user("b", "h"))
    a.add_statement("a.csv", _df())
    assert len(a.load_transactions()) == 1 and a.list_uploads()[0]["filename"] == "a.csv"
    assert b.load_transactions().empty and b.list_uploads() == []


def test_same_transaction_can_be_saved_by_two_users():
    s = Store(":memory:")
    a, b = s.for_user(1), s.for_user(2)
    assert a.add_statement("x.csv", _df())["rows_added"] == 1
    assert b.add_statement("x.csv", _df())["rows_added"] == 1
    assert a.add_statement("x.csv", _df())["rows_added"] == 0


def test_user_cannot_change_or_delete_another_users_rows():
    s = Store(":memory:")
    a, b = s.for_user(1), s.for_user(2)
    a.add_statement("x.csv", _df())
    txn_id = int(a.load_transactions()["id"].iloc[0])
    upload_id = a.list_uploads()[0]["id"]
    with pytest.raises(LookupError):
        b.set_category(txn_id, "Shopping")
    with pytest.raises(LookupError):
        b.delete_upload(upload_id)
    b.clear_all()
    assert a.load_transactions()["category"].iloc[0] == "Food Delivery"
    assert len(a.load_transactions()) == 1


def test_category_rules_are_per_user():
    s = Store(":memory:")
    a, b = s.for_user(1), s.for_user(2)
    a.add_statement("x.csv", _df())
    a.set_category(int(a.load_transactions()["id"].iloc[0]), "Shopping")
    assert a.get_rules() and b.get_rules() == {}
    assert "Shopping" in a.custom_categories() and "Shopping" not in b.custom_categories()


def test_old_database_without_users_is_kept_not_deleted(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE uploads (id INTEGER PRIMARY KEY, filename TEXT);"
        "CREATE TABLE transactions (id INTEGER PRIMARY KEY, upload_id INTEGER);"
        "CREATE TABLE category_rules (payee_key TEXT PRIMARY KEY);"
        "INSERT INTO uploads VALUES (1, 'old.csv');"
    )
    con.commit(); con.close()
    s = Store(path)
    assert s.list_uploads() == []
    con = sqlite3.connect(path)
    assert con.execute("SELECT filename FROM legacy_uploads").fetchone()[0] == "old.csv"
