"""Glue between parsing, categorization, analysis, storage and roast. Used by the API and the CLI."""
from __future__ import annotations

import pandas as pd

from .analysis import full_report
from .categorizer import add_categories, all_categories
from .parser import parse_statement
from .roast import build_roasts
from .store import Store, apply_rules


def _transactions(df: pd.DataFrame) -> list[dict]:
    records = []
    for row in df.itertuples(index=False):
        record = {
            "date": row.date.date().isoformat(),
            "description": row.description,
            "merchant": row.merchant,
            "category": row.category,
            "amount": round(float(row.amount), 2),
            "balance": None if pd.isna(row.balance) else round(float(row.balance), 2),
        }
        if getattr(row, "id", None) is not None:  # saved transactions carry an id so they can be edited
            record["id"] = int(row.id)
        records.append(record)
    return records


def _build(df: pd.DataFrame, roast: bool, seed: int | None, include_transactions: bool) -> dict:
    report = full_report(df)
    result: dict = {"report": report}
    if include_transactions:
        result["transactions"] = _transactions(df)
    if roast:
        result["roast"] = build_roasts(report, seed=seed)
    return result


def analyze_bytes(
    filename: str,
    content: bytes,
    roast: bool = True,
    seed: int | None = None,
    include_transactions: bool = True,
) -> dict:
    """Analyze one statement without storing anything."""
    df = add_categories(parse_statement(filename, content))
    return _build(df, roast, seed, include_transactions)


def save_statement(store: Store, filename: str, content: bytes) -> dict:
    """Parse a statement and add its new transactions to the saved history."""
    df = add_categories(parse_statement(filename, content))
    df = apply_rules(df, store.get_rules())
    return store.add_statement(filename, df)


def history_result(store: Store, roast: bool = True, seed: int | None = None) -> dict:
    """Analyze everything saved so far, across all statements."""
    df = store.load_transactions()
    if df.empty:
        raise LookupError("No statements saved yet. Upload one to get started.")
    return _build(df, roast, seed, include_transactions=True)


def category_choices(store: Store) -> list[str]:
    names = all_categories()
    return names + [c for c in store.custom_categories() if c not in names]
