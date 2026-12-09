"""Parse bank/UPI statement files (CSV, PDF) into a normalized DataFrame.

Output columns:
    date         datetime64
    description  str
    amount       float   (negative = money out, positive = money in)
    balance      float   (NaN when the statement has no balance column)
"""
from __future__ import annotations

import io
import re

import numpy as np
import pandas as pd

DATE_ALIASES = {
    "date", "txn date", "transaction date", "value date", "value dt",
    "tran date", "posting date",
}
DESC_ALIASES = {
    "description", "narration", "particulars", "remarks",
    "transaction remarks", "details", "transaction details",
}
DEBIT_ALIASES = {
    "debit", "debit amount", "withdrawal", "withdrawals", "withdrawal amt.",
    "withdrawal amount", "dr", "dr amount",
}
CREDIT_ALIASES = {
    "credit", "credit amount", "deposit", "deposits", "deposit amt.",
    "deposit amount", "cr", "cr amount",
}
AMOUNT_ALIASES = {"amount", "txn amount", "transaction amount"}
TYPE_ALIASES = {"type", "dr/cr", "cr/dr", "transaction type"}
BALANCE_ALIASES = {"balance", "closing balance", "running balance", "bal"}

_DEBIT_TAGS = {"dr", "dr.", "debit", "d", "withdrawal"}
_CREDIT_TAGS = {"cr", "cr.", "credit", "c", "deposit"}

# "Date" is listed before "Value Date" in most statements; prefer the first match.
_DATE_PREFERENCE = ["date", "txn date", "transaction date", "tran date", "posting date"]


def _norm(name) -> str:
    text = str(name).replace("\n", " ").strip().strip("\"'").strip()
    return re.sub(r"\s+", " ", text).lower()


def _find(columns, aliases):
    for col in columns:
        if _norm(col) in aliases:
            return col
    return None


def _find_date(columns):
    by_norm = {_norm(c): c for c in columns}
    for name in _DATE_PREFERENCE:
        if name in by_norm:
            return by_norm[name]
    return _find(columns, DATE_ALIASES)


def _is_header(cells) -> bool:
    normed = {_norm(c) for c in cells if c is not None}
    return bool(normed & DATE_ALIASES) and bool(normed & DESC_ALIASES)


def _to_number(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip()
    s = s.str.replace(r"(?i)rs\.?|inr|₹|,|\s", "", regex=True)
    s = s.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    s = s.where(~s.str.lower().isin(["", "nan", "none", "-"]))
    return pd.to_numeric(s, errors="coerce")


def _parse_dates(series: pd.Series) -> pd.Series:
    """Indian statements are day-first (31/12/26), but ISO strings (2026-10-07) must stay year-first."""
    s = series.astype(str).str.strip()
    is_iso = s.str.match(r"^\d{4}-\d{2}-\d{2}")
    iso = pd.to_datetime(s, errors="coerce", format="ISO8601")
    try:
        day_first = pd.to_datetime(s, dayfirst=True, errors="coerce", format="mixed")
    except (TypeError, ValueError):
        day_first = pd.to_datetime(s, dayfirst=True, errors="coerce")
    return iso.where(is_iso, day_first)


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Turn a raw statement table (any common Indian bank layout) into the standard schema."""
    cols = list(raw.columns)
    date_c = _find_date(cols)
    desc_c = _find(cols, DESC_ALIASES)
    if date_c is None or desc_c is None:
        raise ValueError("Could not find date and description/narration columns.")

    debit_c = _find(cols, DEBIT_ALIASES)
    credit_c = _find(cols, CREDIT_ALIASES)
    amount_c = _find(cols, AMOUNT_ALIASES)
    type_c = _find(cols, TYPE_ALIASES)
    balance_c = _find(cols, BALANCE_ALIASES)

    out = pd.DataFrame(index=raw.index)
    out["date"] = _parse_dates(raw[date_c])
    out["description"] = (
        raw[desc_c].astype(str).str.replace(r"\s+", " ", regex=True).str.strip()
    )

    if debit_c is not None or credit_c is not None:
        zeros = pd.Series(0.0, index=raw.index)
        debit = _to_number(raw[debit_c]).fillna(0).abs() if debit_c is not None else zeros
        credit = _to_number(raw[credit_c]).fillna(0).abs() if credit_c is not None else zeros
        out["amount"] = credit - debit
    elif amount_c is not None:
        amount = _to_number(raw[amount_c])
        if type_c is not None:
            tag = raw[type_c].astype(str).str.strip().str.lower()
            is_debit = tag.isin(_DEBIT_TAGS)
            is_credit = tag.isin(_CREDIT_TAGS)
            amount = amount.where(~is_debit, -amount.abs())
            amount = amount.where(~is_credit, amount.abs())
        out["amount"] = amount
    else:
        raise ValueError("Could not find debit/credit or amount columns.")

    out["balance"] = _to_number(raw[balance_c]) if balance_c is not None else np.nan

    out = out.dropna(subset=["date", "amount"])
    out = out[out["amount"] != 0]
    out = out.sort_values("date", kind="stable").reset_index(drop=True)
    if out.empty:
        raise ValueError("No valid transactions found in the statement.")
    return out


def parse_csv(content: bytes) -> pd.DataFrame:
    text = content.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    header_idx = None
    for i, line in enumerate(lines[:40]):  # banks often put account info above the header
        if _is_header(line.split(",")):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find a header row with date and description/narration columns.")
    raw = pd.read_csv(
        io.StringIO("\n".join(lines[header_idx:])),
        dtype=str,
        skipinitialspace=True,
        on_bad_lines="skip",
    )
    return normalize(raw)


def parse_pdf(content: bytes) -> pd.DataFrame:
    """Best-effort PDF parsing for statements that contain real tables (not scans)."""
    import pdfplumber  # imported lazily so CSV-only use does not need it

    rows: list[list[str]] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for row in table:
                    rows.append([("" if c is None else str(c).replace("\n", " ")) for c in row])
    if not rows:
        raise ValueError("No tables found in the PDF (scanned statements are not supported yet).")

    header_idx = next((i for i, r in enumerate(rows) if _is_header(r)), None)
    if header_idx is None:
        raise ValueError("Could not find a header row in the PDF tables.")
    header = rows[header_idx]
    width = len(header)
    body = [r[:width] + [""] * (width - len(r)) for r in rows[header_idx + 1:] if not _is_header(r)]
    return normalize(pd.DataFrame(body, columns=header))


def parse_statement(filename: str, content: bytes) -> pd.DataFrame:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "csv":
        return parse_csv(content)
    if ext == "pdf":
        return parse_pdf(content)
    raise ValueError(f"Unsupported file type '.{ext}'. Upload a .csv or .pdf statement.")
