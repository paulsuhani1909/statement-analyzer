"""Copy saved history from a SQLite file into another database (usually PostgreSQL).

The copy is all or nothing, and it refuses to run if the destination already has data, so running it
twice cannot create duplicates. Accounts keep their passwords; row ids are re-numbered by the destination.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .store import LOCAL_USER, Store

TABLES = ("users", "uploads", "transactions", "category_rules")


def _columns(src: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in src.execute(f"PRAGMA table_info({table})")]


def migrate(source: str | Path, target: str, legacy: bool = False) -> dict[str, int]:
    """Copy `source` (a SQLite file) into `target` (a postgresql:// URL or another SQLite file).

    legacy=True reads the legacy_* tables that older databases were moved to when accounts were added;
    all of that history becomes the single local user's."""
    if not Path(source).exists():
        raise ValueError(f"Cannot find the source database: {source}")
    prefix = "legacy_" if legacy else ""
    src = sqlite3.connect(str(source))
    src.row_factory = sqlite3.Row
    try:
        have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if f"{prefix}uploads" not in have or f"{prefix}transactions" not in have:
            hint = "" if legacy else " If this database is from before accounts existed, try --legacy."
            raise ValueError(f"No saved statements found in {source}.{hint}")

        if src.execute(f"SELECT COUNT(*) FROM {prefix}uploads").fetchone()[0] == 0:
            older = "legacy_uploads" in have and src.execute("SELECT COUNT(*) FROM legacy_uploads").fetchone()[0] > 0
            hint = " Older history is stored separately, so add --legacy to copy it." if older and not legacy else ""
            raise ValueError(f"No saved statements found in {source}.{hint}")

        dest = Store(target)
        counts = {"users": 0, "uploads": 0, "transactions": 0, "rules": 0}
        with dest._conn() as conn:
            for table in TABLES:
                if conn.execute(f"SELECT 1 AS x FROM {table} LIMIT 1").fetchone():
                    raise ValueError(
                        "The destination database already has data, so nothing was copied. "
                        "Point --to at an empty database to avoid duplicates."
                    )

            user_map = {LOCAL_USER: LOCAL_USER}
            if not legacy and "users" in have:
                for u in src.execute("SELECT id, username, password_hash, created_at FROM users ORDER BY id"):
                    new_id = conn.execute(
                        "INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?) RETURNING id",
                        (u["username"], u["password_hash"], u["created_at"]),
                    ).fetchone()["id"]
                    user_map[u["id"]] = new_id
                    counts["users"] += 1

            def owner(row: sqlite3.Row, has_user: bool) -> int:
                old = row["user_id"] if has_user else LOCAL_USER
                if old not in user_map:
                    raise ValueError(f"Found saved data for user {old}, who has no account. Nothing was copied.")
                return user_map[old]

            up_user = "user_id" in _columns(src, f"{prefix}uploads")
            upload_map: dict[int, int] = {}
            for up in src.execute(f"SELECT * FROM {prefix}uploads ORDER BY id"):
                upload_map[up["id"]] = conn.execute(
                    "INSERT INTO uploads (user_id, filename, uploaded_at, rows_in_file, rows_added, rows_skipped) "
                    "VALUES (?,?,?,?,?,?) RETURNING id",
                    (owner(up, up_user), up["filename"], up["uploaded_at"], up["rows_in_file"],
                     up["rows_added"], up["rows_skipped"]),
                ).fetchone()["id"]
                counts["uploads"] += 1

            tx_user = "user_id" in _columns(src, f"{prefix}transactions")
            for t in src.execute(f"SELECT * FROM {prefix}transactions ORDER BY id"):
                counts["transactions"] += conn.execute(
                    "INSERT INTO transactions (user_id, upload_id, dedupe_key, date, description, merchant, "
                    "payee_key, category, amount_paise, balance_paise) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT (user_id, dedupe_key) DO NOTHING",
                    (owner(t, tx_user), upload_map[t["upload_id"]], t["dedupe_key"], t["date"], t["description"],
                     t["merchant"], t["payee_key"], t["category"], t["amount_paise"], t["balance_paise"]),
                ).rowcount

            if f"{prefix}category_rules" in have:
                rule_user = "user_id" in _columns(src, f"{prefix}category_rules")
                for r in src.execute(f"SELECT * FROM {prefix}category_rules"):
                    counts["rules"] += conn.execute(
                        "INSERT INTO category_rules (user_id, payee_key, merchant, category) VALUES (?,?,?,?) "
                        "ON CONFLICT (user_id, payee_key) DO NOTHING",
                        (owner(r, rule_user), r["payee_key"], r["merchant"], r["category"]),
                    ).rowcount
        return counts
    finally:
        src.close()
