"""Glue between parsing, categorization, analysis, storage and roast. Used by the API and the CLI."""
from __future__ import annotations

import pandas as pd

from .analysis import full_report
from .categorizer import add_categories, all_categories
from .parser import parse_statement
from .roast import build_roasts
from . import ml
from .categorizer import merge_payee_variants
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
        if getattr(row, "guess", False):
            record["guess"] = True  # category was predicted from the user's earlier corrections
        if getattr(row, "id", None) is not None:  # saved transactions carry an id so they can be edited
            record["id"] = int(row.id)
        records.append(record)
    return records


def _drop_excluded(df: pd.DataFrame, exclude: list[str] | None) -> pd.DataFrame:
    """Remove every transaction with a payee the user excluded (matched case-insensitively)."""
    names = {e.strip().lower() for e in (exclude or []) if e and e.strip()}
    if not names:
        return df
    kept = df[~df["merchant"].str.lower().isin(names)]
    if kept.empty:
        raise ValueError("Everything in this statement is excluded. Restore a payee to see results.")
    return kept.reset_index(drop=True)


def _build(df: pd.DataFrame, roast: bool, seed: int | None, include_transactions: bool,
           exclude: list[str] | None = None) -> dict:
    df = _drop_excluded(df, exclude)
    report = full_report(df)
    result: dict = {"report": report, "excluded": sorted({e.strip() for e in (exclude or []) if e and e.strip()})}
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
    exclude: list[str] | None = None,
    password: str | None = None,
) -> dict:
    """Analyze one statement without storing anything. `exclude` lists payee names to leave out;
    `password` opens a protected PDF and is never stored."""
    df = add_categories(parse_statement(filename, content, password))
    return _build(df, roast, seed, include_transactions, exclude)


def save_statement(store: Store, filename: str, content: bytes, password: str | None = None) -> dict:
    """Parse a statement and add its new transactions to the saved history."""
    df = add_categories(parse_statement(filename, content, password))
    df = apply_rules(df, store.get_rules())
    return store.add_statement(filename, df)


def history_result(store: Store, roast: bool = True, seed: int | None = None,
                   exclude: list[str] | None = None) -> dict:
    """Analyze everything saved so far, across all statements."""
    df = store.load_transactions()
    if df.empty:
        raise LookupError("No statements saved yet. Upload one to get started.")
    df = merge_payee_variants(df)  # one payee spelled several ways across saved statements
    df = ml.apply_model(df, _payee_model(store, df))
    return _build(df, roast, seed, include_transactions=True, exclude=exclude)


def category_choices(store: Store) -> list[str]:
    names = all_categories()
    return names + [c for c in store.custom_categories() if c not in names]


def _payee_model(store: Store, df: pd.DataFrame) -> ml.PayeeModel | None:
    """Train on this person's corrections (strong labels) and on payees the keyword rules already placed."""
    corrections = {}
    for key, category in store.get_rules().items():
        name, _, direction = key.rpartition("|")
        if direction == "out":
            corrections[name] = category
    spend = df[(df["amount"] < 0) & ~df["category"].isin(ml.FALLBACK_CATEGORIES) & (df["merchant"] != "Unknown")]
    weak = {m.lower(): c for m, c in spend.drop_duplicates("merchant")[["merchant", "category"]].values[: ml.MAX_WEAK_LABELS]}
    return ml.train(corrections, weak)
