"""Glue between parsing, categorization, analysis and roast. Used by both the API and the CLI."""
from __future__ import annotations

import pandas as pd

from .analysis import full_report
from .categorizer import add_categories
from .parser import parse_statement
from .roast import build_roasts


def _transactions(df: pd.DataFrame) -> list[dict]:
    records = []
    for row in df.itertuples(index=False):
        records.append({
            "date": row.date.date().isoformat(),
            "description": row.description,
            "merchant": row.merchant,
            "category": row.category,
            "amount": round(float(row.amount), 2),
            "balance": None if pd.isna(row.balance) else round(float(row.balance), 2),
        })
    return records


def analyze_bytes(
    filename: str,
    content: bytes,
    roast: bool = True,
    seed: int | None = None,
    include_transactions: bool = True,
) -> dict:
    df = add_categories(parse_statement(filename, content))
    report = full_report(df)
    result: dict = {"report": report}
    if include_transactions:
        result["transactions"] = _transactions(df)
    if roast:
        result["roast"] = build_roasts(report, seed=seed)
    return result
