"""Storage for saved statements, with de-duplication and category corrections.

Two backends share this code. SQLite is the default: one file, data/statements.db (override with the
STATEMENTS_DB environment variable, or pass ":memory:" in tests). PostgreSQL is used when STATEMENTS_DB or
DATABASE_URL is a postgresql:// URL (install psycopg first; see the README).

Money is stored as integer paise so sums are exact.

Tables
    users            accounts, used when the app runs with REQUIRE_LOGIN=1
    uploads          one row per statement file that added something
    transactions     every saved transaction; (user_id, dedupe_key) stops the same row being saved twice
    category_rules   "this payee is always category X", created when you correct a category

Every data row belongs to a user. A Store is bound to one user (LOCAL_USER, 0, when login is off), and
store.for_user(id) gives another view of the same database, so one person can never read another's rows.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "statements.db"


def _is_postgres(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))

LOCAL_USER = 0  # the single user when login is switched off

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT    NOT NULL,
    created_at     TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    filename      TEXT    NOT NULL,
    uploaded_at   TEXT    NOT NULL,
    rows_in_file  INTEGER NOT NULL,
    rows_added    INTEGER NOT NULL,
    rows_skipped  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    upload_id      INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    dedupe_key     TEXT    NOT NULL,
    date           TEXT    NOT NULL,
    description    TEXT    NOT NULL,
    merchant       TEXT    NOT NULL,
    payee_key      TEXT    NOT NULL,
    category       TEXT    NOT NULL,
    amount_paise   INTEGER NOT NULL,
    balance_paise  INTEGER,
    UNIQUE (user_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_txn_user  ON transactions(user_id, date);
CREATE INDEX IF NOT EXISTS idx_txn_payee ON transactions(payee_key);
CREATE INDEX IF NOT EXISTS idx_txn_upload ON transactions(upload_id);
CREATE TABLE IF NOT EXISTS category_rules (
    user_id    INTEGER NOT NULL,
    payee_key  TEXT    NOT NULL,
    merchant   TEXT    NOT NULL,
    category   TEXT    NOT NULL,
    PRIMARY KEY (user_id, payee_key)
);
"""

SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS users (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username       TEXT NOT NULL,
    password_hash  TEXT NOT NULL,
    created_at     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_name ON users (lower(username));
CREATE TABLE IF NOT EXISTS uploads (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id       BIGINT NOT NULL,
    filename      TEXT   NOT NULL,
    uploaded_at   TEXT   NOT NULL,
    rows_in_file  INTEGER NOT NULL,
    rows_added    INTEGER NOT NULL,
    rows_skipped  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id        BIGINT NOT NULL,
    upload_id      BIGINT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    dedupe_key     TEXT   NOT NULL,
    date           TEXT   NOT NULL,
    description    TEXT   NOT NULL,
    merchant       TEXT   NOT NULL,
    payee_key      TEXT   NOT NULL,
    category       TEXT   NOT NULL,
    amount_paise   BIGINT NOT NULL,
    balance_paise  BIGINT,
    UNIQUE (user_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_txn_user   ON transactions(user_id, date);
CREATE INDEX IF NOT EXISTS idx_txn_payee  ON transactions(payee_key);
CREATE INDEX IF NOT EXISTS idx_txn_upload ON transactions(upload_id);
CREATE TABLE IF NOT EXISTS category_rules (
    user_id    BIGINT NOT NULL,
    payee_key  TEXT   NOT NULL,
    merchant   TEXT   NOT NULL,
    category   TEXT   NOT NULL,
    PRIMARY KEY (user_id, payee_key)
);
"""


class _PgConn:
    """Makes a psycopg connection look like the sqlite3 one the Store was written against:
    `?` placeholders become `%s`, rows come back as dicts."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql: str, params=()):
        return self.raw.execute(sql.replace("?", "%s"), params)


def _paise(value: float) -> int:
    return int(round(float(value) * 100))


def payee_key(merchant: str, amount: float) -> str:
    """Rules are per payee and per direction, so fixing what you paid Rahul does not touch what Rahul paid you."""
    return f"{merchant.strip().lower()}|{'in' if amount > 0 else 'out'}"


def _dedupe_keys(df: pd.DataFrame) -> list[str]:
    """One key per row. Identical rows inside one file get an occurrence number, so two genuine
    payments of the same amount on the same day are both kept, and re-uploading the file adds nothing."""
    seen: dict[str, int] = {}
    keys = []
    for row in df.itertuples(index=False):
        balance = "" if pd.isna(row.balance) else str(_paise(row.balance))
        base = f"{row.date.date().isoformat()}|{row.description}|{_paise(row.amount)}|{balance}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        keys.append(hashlib.sha1(f"{base}|{n}".encode()).hexdigest())
    return keys


def apply_rules(df: pd.DataFrame, rules: dict[str, str]) -> pd.DataFrame:
    """Override the keyword-based category with the user's saved corrections."""
    if not rules or df.empty:
        return df
    out = df.copy()
    keys = [payee_key(m, a) for m, a in zip(out["merchant"], out["amount"])]
    out["category"] = [rules.get(k, c) for k, c in zip(keys, out["category"])]
    return out


def _unique_violation_errors(postgres: bool) -> tuple:
    errors: tuple = (sqlite3.IntegrityError,)
    if postgres:
        from psycopg import errors as pg_errors

        errors += (pg_errors.UniqueViolation,)
    return errors


def _upgrade_old_database(conn: sqlite3.Connection) -> None:
    """Databases made before users existed have no user_id column. Keep their tables under a legacy_ name
    (nothing is deleted) and let the new schema start fresh."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(uploads)")]
    if cols and "user_id" not in cols:
        for table in ("transactions", "uploads", "category_rules"):
            conn.execute(f"ALTER TABLE {table} RENAME TO legacy_{table}")


class Store:
    def __init__(self, path: str | os.PathLike | None = None, user_id: int = LOCAL_USER):
        self.path = str(path or os.environ.get("STATEMENTS_DB") or os.environ.get("DATABASE_URL") or DEFAULT_DB)
        self.user_id = user_id
        self.postgres = _is_postgres(self.path)
        self._shared: sqlite3.Connection | None = None
        if self.postgres:
            pass
        elif self.path == ":memory:":
            self._shared = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            if self.postgres:
                for statement in SCHEMA_PG.split(";\n"):
                    if statement.strip():
                        conn.execute(statement)
            else:
                _upgrade_old_database(conn)
                conn.executescript(SCHEMA)

    def for_user(self, user_id: int) -> "Store":
        """The same database, seen as another user. Shares the connection, so in-memory stores work too."""
        view = object.__new__(Store)
        view.path, view.user_id, view._shared, view.postgres = self.path, int(user_id), self._shared, self.postgres
        return view

    # ---- users ------------------------------------------------------------------------------

    def create_user(self, username: str, password_hash: str) -> int:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._conn() as conn:
            try:
                return int(conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?) RETURNING id",
                    (username, password_hash, now),
                ).fetchone()["id"])
            except _unique_violation_errors(self.postgres):
                raise ValueError("That username is taken.") from None

    def find_user(self, username: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT id, username, password_hash FROM users WHERE lower(username)=lower(?)", (username,)).fetchone()
        return dict(row) if row else None

    def get_user(self, user_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT id, username FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    @contextmanager
    def _conn(self):
        if self.postgres:
            import psycopg  # imported here so SQLite-only installs do not need it
            from psycopg.rows import dict_row

            raw = psycopg.connect(self.path, row_factory=dict_row)
            try:
                yield _PgConn(raw)
                raw.commit()
            except Exception:
                raw.rollback()
                raise
            finally:
                raw.close()
            return
        conn = self._shared or sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            if self._shared is None:
                conn.close()

    # ---- writing ----------------------------------------------------------------------------

    def add_statement(self, filename: str, df: pd.DataFrame) -> dict:
        """Save new rows from a categorized statement. Rows already saved are skipped.

        If nothing new was added, no upload record is kept and upload_id is None.
        """
        keys = _dedupe_keys(df)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._conn() as conn:
            upload_id = conn.execute(
                "INSERT INTO uploads (user_id, filename, uploaded_at, rows_in_file, rows_added, rows_skipped) "
                "VALUES (?, ?, ?, ?, 0, 0) RETURNING id",
                (self.user_id, filename, now, len(df)),
            ).fetchone()["id"]
            added = 0
            for key, row in zip(keys, df.itertuples(index=False)):
                cur = conn.execute(
                    "INSERT INTO transactions (user_id, upload_id, dedupe_key, date, description, "
                    "merchant, payee_key, category, amount_paise, balance_paise) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT (user_id, dedupe_key) DO NOTHING",
                    (
                        self.user_id, upload_id, key, row.date.date().isoformat(), row.description, row.merchant,
                        payee_key(row.merchant, row.amount), row.category, _paise(row.amount),
                        None if pd.isna(row.balance) else _paise(row.balance),
                    ),
                )
                added += cur.rowcount
            skipped = len(df) - added
            if added:
                conn.execute("UPDATE uploads SET rows_added=?, rows_skipped=? WHERE id=? AND user_id=?",
                             (added, skipped, upload_id, self.user_id))
            else:
                conn.execute("DELETE FROM uploads WHERE id=? AND user_id=?", (upload_id, self.user_id))
                upload_id = None
        return {
            "upload_id": upload_id, "filename": filename, "rows_in_file": len(df),
            "rows_added": added, "rows_skipped": skipped,
        }

    def set_category(self, txn_id: int, category: str, apply_to_payee: bool = True) -> dict:
        """Correct a category. By default it applies to every payment to the same payee, and to future uploads."""
        category = category.strip()
        if not category:
            raise ValueError("Category cannot be empty.")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT merchant, payee_key FROM transactions WHERE id=? AND user_id=?", (txn_id, self.user_id)).fetchone()
            if row is None:
                raise LookupError("Transaction not found.")
            merchant, key = row["merchant"], row["payee_key"]
            # "Unknown" is not one payee, so never fan a correction out across it.
            applied = apply_to_payee and merchant.strip().lower() != "unknown"
            if applied:
                n = conn.execute("UPDATE transactions SET category=? WHERE payee_key=? AND user_id=?",
                                 (category, key, self.user_id)).rowcount
                conn.execute(
                    "INSERT INTO category_rules (user_id, payee_key, merchant, category) VALUES (?,?,?,?) "
                    "ON CONFLICT(user_id, payee_key) DO UPDATE SET merchant=excluded.merchant, category=excluded.category",
                    (self.user_id, key, merchant, category),
                )
            else:
                n = conn.execute("UPDATE transactions SET category=? WHERE id=? AND user_id=?",
                                 (category, txn_id, self.user_id)).rowcount
        return {"updated": n, "payee": merchant, "category": category, "applied_to_payee": applied}

    def delete_upload(self, upload_id: int) -> int:
        """Remove a statement and the transactions it added. Returns how many transactions went."""
        with self._conn() as conn:
            if conn.execute("SELECT 1 FROM uploads WHERE id=? AND user_id=?", (upload_id, self.user_id)).fetchone() is None:
                raise LookupError("Upload not found.")
            n = conn.execute("SELECT COUNT(*) AS n FROM transactions WHERE upload_id=? AND user_id=?",
                             (upload_id, self.user_id)).fetchone()["n"]
            conn.execute("DELETE FROM uploads WHERE id=? AND user_id=?", (upload_id, self.user_id))
        return int(n)

    def clear_all(self) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM transactions WHERE user_id=?", (self.user_id,))
            conn.execute("DELETE FROM uploads WHERE user_id=?", (self.user_id,))
            conn.execute("DELETE FROM category_rules WHERE user_id=?", (self.user_id,))

    # ---- reading ----------------------------------------------------------------------------

    def load_transactions(self) -> pd.DataFrame:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, date, description, merchant, category, amount_paise, balance_paise "
                "FROM transactions WHERE user_id=? ORDER BY date, id",
                (self.user_id,),
            ).fetchall()
        df = pd.DataFrame(
            [(r["id"], r["date"], r["description"], r["merchant"], r["category"],
              r["amount_paise"], r["balance_paise"]) for r in rows],
            columns=["id", "date", "description", "merchant", "category", "amount_paise", "balance_paise"],
        )
        df["date"] = pd.to_datetime(df["date"])
        df["amount"] = df.pop("amount_paise").astype(float) / 100
        df["balance"] = df.pop("balance_paise").astype(float) / 100
        return df

    def list_uploads(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT u.id, u.filename, u.uploaded_at, u.rows_in_file, u.rows_added, u.rows_skipped, "
                "(SELECT COUNT(*) FROM transactions t WHERE t.upload_id = u.id) AS transactions "
                "FROM uploads u WHERE u.user_id=? ORDER BY u.id DESC",
                (self.user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_rules(self) -> dict[str, str]:
        with self._conn() as conn:
            return {r["payee_key"]: r["category"] for r in conn.execute(
                "SELECT payee_key, category FROM category_rules WHERE user_id=?", (self.user_id,))}

    def custom_categories(self) -> list[str]:
        with self._conn() as conn:
            return [r["category"] for r in conn.execute(
                "SELECT DISTINCT category FROM transactions WHERE user_id=? ORDER BY category", (self.user_id,))]
