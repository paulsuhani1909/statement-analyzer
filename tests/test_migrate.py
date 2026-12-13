import sqlite3

import pandas as pd
import pytest

from app.migrate import migrate
from app.store import Store


def _df(merchant="Zomato", amount=-100.0, day="2026-06-01"):
    return pd.DataFrame({
        "date": pd.to_datetime([day]), "description": [f"UPI/P2M/1/{merchant.upper()}/UPI"],
        "merchant": [merchant], "category": ["Food Delivery"], "amount": [amount], "balance": [500.0],
    })


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "old.db"
    s = Store(path)
    alice = s.for_user(s.create_user("alice", "hash-a"))
    bob = s.for_user(s.create_user("bobby", "hash-b"))
    alice.add_statement("a1.csv", _df("Zomato"))
    alice.add_statement("a2.csv", _df("Swiggy", -80.0, "2026-06-02"))
    bob.add_statement("b1.csv", _df("Zomato"))
    alice.set_category(int(alice.load_transactions()["id"].iloc[0]), "Shopping")
    s.add_statement("local.csv", _df("Uber", -30.0, "2026-06-03"))   # the no-login local user
    return path


def test_everything_is_copied_and_stays_with_its_owner(source, tmp_path):
    target = str(tmp_path / "new.db")
    counts = migrate(source, target)
    assert counts == {"users": 2, "uploads": 4, "transactions": 4, "rules": 1}

    dest = Store(target)
    alice = dest.for_user(dest.find_user("alice")["id"])
    bob = dest.for_user(dest.find_user("bobby")["id"])
    assert len(alice.load_transactions()) == 2 and len(bob.load_transactions()) == 1
    assert [u["filename"] for u in dest.list_uploads()] == ["local.csv"]
    assert dest.find_user("alice")["password_hash"] == "hash-a"
    assert "Shopping" in alice.get_rules().values() and bob.get_rules() == {}


def test_money_and_dedupe_survive_the_copy(source, tmp_path):
    target = str(tmp_path / "new.db")
    migrate(source, target)
    dest = Store(target)
    alice = dest.for_user(dest.find_user("alice")["id"])
    assert sorted(alice.load_transactions()["amount"]) == [-100.0, -80.0]
    # saving the same statement again is still recognised as already saved
    assert alice.add_statement("a1-again.csv", _df("Zomato"))["rows_added"] == 0


def test_refuses_a_destination_that_already_has_data(source, tmp_path):
    target = str(tmp_path / "new.db")
    migrate(source, target)
    with pytest.raises(ValueError, match="already has data"):
        migrate(source, target)
    assert len(Store(target).list_uploads()) == 1  # unchanged


def test_failure_halfway_changes_nothing(source, tmp_path):
    con = sqlite3.connect(source)
    con.execute("UPDATE uploads SET user_id = 99 WHERE filename = 'b1.csv'")  # an owner with no account
    con.commit(); con.close()
    target = str(tmp_path / "new.db")
    with pytest.raises(ValueError, match="no account"):
        migrate(source, target)
    dest = Store(target)
    assert dest.find_user("alice") is None and dest.list_uploads() == []


def test_missing_source_and_empty_source(tmp_path):
    with pytest.raises(ValueError, match="Cannot find"):
        migrate(tmp_path / "nope.db", str(tmp_path / "t.db"))
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    with pytest.raises(ValueError, match="--legacy"):
        migrate(empty, str(tmp_path / "t.db"))


def test_legacy_history_from_before_accounts(tmp_path):
    path = tmp_path / "v1.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE uploads (id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, uploaded_at TEXT NOT NULL,
            rows_in_file INTEGER NOT NULL, rows_added INTEGER NOT NULL, rows_skipped INTEGER NOT NULL);
        CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT,
            upload_id INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE, dedupe_key TEXT NOT NULL UNIQUE,
            date TEXT NOT NULL, description TEXT NOT NULL, merchant TEXT NOT NULL, payee_key TEXT NOT NULL,
            category TEXT NOT NULL, amount_paise INTEGER NOT NULL, balance_paise INTEGER);
        CREATE TABLE category_rules (payee_key TEXT PRIMARY KEY, merchant TEXT NOT NULL, category TEXT NOT NULL);
        INSERT INTO uploads VALUES (1, 'old.csv', '2026-06-01T00:00:00', 1, 1, 0);
        INSERT INTO transactions VALUES (1, 1, 'k1', '2026-06-01', 'UPI/P2M/1/ZOMATO/UPI', 'Zomato', 'zomato|out',
            'Food Delivery', -10000, 50000);
        INSERT INTO category_rules VALUES ('zomato|out', 'Zomato', 'Shopping');
    """)
    con.commit(); con.close()
    Store(path)  # the new code moves these tables to legacy_*
    target = str(tmp_path / "new.db")
    with pytest.raises(ValueError, match="--legacy"):
        migrate(path, target)
    counts = migrate(path, target, legacy=True)
    assert counts == {"users": 0, "uploads": 1, "transactions": 1, "rules": 1}
    dest = Store(target)
    assert dest.load_transactions()["amount"].tolist() == [-100.0]
    assert list(dest.get_rules().values()) == ["Shopping"]
