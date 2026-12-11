"""Parse bank/UPI statement files (CSV, Excel, PDF) into a normalized DataFrame.

Output columns:
    date         datetime64
    description  str
    amount       float   (negative = money out, positive = money in)
    balance      float   (NaN when the statement has no balance column)
"""
from __future__ import annotations

import csv
import io
import re

import numpy as np
import pandas as pd

DATE_ALIASES = {
    "date", "txn date", "txn dt", "transaction date", "value date", "value dt",
    "tran date", "posting date",
}
DESC_ALIASES = {
    "description", "narration", "particulars", "remarks", "narrative",
    "transaction remarks", "details", "transaction details", "transaction particulars",
}
DEBIT_ALIASES = {
    "debit", "debit amount", "withdrawal", "withdrawals", "withdrawal amt.",
    "withdrawal amount", "dr", "dr amount", "money out",
}
CREDIT_ALIASES = {
    "credit", "credit amount", "deposit", "deposits", "deposit amt.",
    "deposit amount", "cr", "cr amount", "money in",
}
AMOUNT_ALIASES = {"amount", "txn amount", "transaction amount"}
TYPE_ALIASES = {"type", "dr/cr", "cr/dr", "transaction type"}
BALANCE_ALIASES = {"balance", "closing balance", "running balance", "bal"}

_DEBIT_TAGS = {"dr", "dr.", "debit", "d", "withdrawal"}
_CREDIT_TAGS = {"cr", "cr.", "credit", "c", "deposit"}

# "Date" is listed before "Value Date" in most statements; prefer the first match.
_DATE_PREFERENCE = ["date", "txn date", "transaction date", "tran date", "posting date"]

_DELIMITERS = [",", ";", "\t", "|"]
_HEADER_SCAN_LINES = 60  # banks often put account details above the header


def _norm(name) -> str:
    """Normalize a header cell: 'Withdrawal Amount (INR )' -> 'withdrawal amount'."""
    text = str(name).replace("\n", " ").strip().strip("\"'").strip()
    text = re.sub(r"\([^)]*\)", " ", text)  # drop "(Dr)", "(INR )", "(Rs.)"
    return re.sub(r"\s+", " ", text).strip().lower()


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
    """Parse '₹1,200.00', '(500)', '1,200.00 Dr' and '75.50Cr'. A Dr suffix means negative, Cr positive."""
    s = series.astype(str).str.strip()
    suffix = s.str.extract(r"(?i)(?<=[\d\s.])(dr|cr)\.?\s*$")[0].str.lower()
    s = s.str.replace(r"(?i)(?<=[\d\s.])(dr|cr)\.?\s*$", "", regex=True)
    s = s.str.replace(r"(?i)rs\.?|inr|₹|,|\s", "", regex=True)
    s = s.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    s = s.where(~s.str.lower().isin(["", "nan", "none", "-"]))
    nums = pd.to_numeric(s, errors="coerce")
    nums = nums.where(suffix != "dr", -nums.abs())
    nums = nums.where(suffix != "cr", nums.abs())
    return nums


def _parse_dates(series: pd.Series) -> pd.Series:
    """Indian statements are day-first (31/12/26), but ISO strings (2026-10-07) must stay year-first."""
    if pd.api.types.is_datetime64_any_dtype(series):  # Excel cells that are already dates
        return pd.to_datetime(series, errors="coerce")
    s = series.astype(str).str.strip()
    is_iso = s.str.match(r"^\d{4}-\d{2}-\d{2}")
    iso = pd.to_datetime(s, errors="coerce", format="ISO8601")
    try:
        day_first = pd.to_datetime(s, dayfirst=True, errors="coerce", format="mixed")
    except (TypeError, ValueError):
        day_first = pd.to_datetime(s, dayfirst=True, errors="coerce")
    return iso.where(is_iso, day_first)


def column_map(columns) -> dict:
    """Which of the statement's columns were recognized as what. Used by the inspect script."""
    return {
        "date": _find_date(columns),
        "description": _find(columns, DESC_ALIASES),
        "debit": _find(columns, DEBIT_ALIASES),
        "credit": _find(columns, CREDIT_ALIASES),
        "amount": _find(columns, AMOUNT_ALIASES),
        "type": _find(columns, TYPE_ALIASES),
        "balance": _find(columns, BALANCE_ALIASES),
    }


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Turn a raw statement table (any common Indian bank layout) into the standard schema."""
    cols = list(raw.columns)
    m = column_map(cols)
    date_c, desc_c = m["date"], m["description"]
    if date_c is None or desc_c is None:
        raise ValueError("Could not find date and description/narration columns.")
    debit_c, credit_c, amount_c = m["debit"], m["credit"], m["amount"]
    type_c, balance_c = m["type"], m["balance"]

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
    # Some banks list the newest transaction first. Reverse before the stable sort so that
    # same-day transactions stay in the order they actually happened.
    if len(out) > 1 and out["date"].iloc[0] > out["date"].iloc[-1]:
        out = out.iloc[::-1]
    out = out.sort_values("date", kind="stable").reset_index(drop=True)
    if out.empty:
        raise ValueError("No valid transactions found in the statement.")
    return out


def balance_check(df: pd.DataFrame) -> tuple[int, int] | None:
    """How many rows satisfy balance[i] - balance[i-1] == amount[i]. None without a balance column.

    A high match rate proves the debit/credit signs and the row order were read correctly.
    """
    if df["balance"].isna().all() or len(df) < 2:
        return None
    step = df["balance"].diff().iloc[1:]
    matched = int(((step - df["amount"].iloc[1:]).abs() < 0.01).sum())
    return matched, int(len(step))


def _detect_delimiter(lines: list[str]) -> tuple[str, int]:
    for i, line in enumerate(lines[:_HEADER_SCAN_LINES]):
        for delim in _DELIMITERS:
            if delim not in line:
                continue
            cells = next(csv.reader([line], delimiter=delim), [])
            if _is_header(cells):
                return delim, i
    raise ValueError("Could not find a header row with date and description/narration columns.")


def parse_csv(content: bytes) -> pd.DataFrame:
    text = content.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    delim, header_idx = _detect_delimiter(lines)
    raw = pd.read_csv(
        io.StringIO("\n".join(lines[header_idx:])),
        sep=delim,
        dtype=str,
        skipinitialspace=True,
        on_bad_lines="skip",
    )
    return normalize(raw)


def parse_excel(content: bytes) -> pd.DataFrame:
    """Excel statements (.xlsx, .xls): find the header row on the first sheet that has one."""
    try:
        sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None, dtype=object)
    except ImportError as exc:
        raise ValueError(
            "Reading Excel files needs an extra package. Run: pip install openpyxl xlrd"
        ) from exc
    except Exception as exc:  # corrupt or password-protected workbook
        raise ValueError("Could not open this Excel file. Is it password-protected or corrupted?") from exc

    for frame in sheets.values():
        for i in range(min(len(frame), _HEADER_SCAN_LINES)):
            row = ["" if pd.isna(c) else str(c) for c in frame.iloc[i]]
            if _is_header(row):
                width = len(row)
                header = [c if c.strip() else f"col{j}" for j, c in enumerate(row)]
                body = frame.iloc[i + 1:, :width].copy()
                body.columns = header
                return normalize(body)
    raise ValueError("Could not find a header row with date and description/narration columns.")


# ---- PDF -------------------------------------------------------------------------------------

_MONEY = r"-?\d[\d,]*\.\d{2}(?:\s?(?:Dr|Cr)\.?)?(?![\w.])"
_MONEY_RE = re.compile(_MONEY, re.I)
_DATE_PAT = (r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}[ -][A-Za-z]{3,9}[ -,]*\d{2,4}|\d{4}-\d{2}-\d{2}")
_LINE_DATE_RE = re.compile(rf"^\s*({_DATE_PAT})\b")
_TRAIL_DATE_RE = re.compile(rf"\s+(?:{_DATE_PAT})\s*$")
_TRAIL_REF_RE = re.compile(r"\s+\d{8,}\s*$")
_OPENING_RE = re.compile(rf"opening\s+balance\D{{0,20}}({_MONEY})", re.I)
_SKIP_LINE_RE = re.compile(
    r"page\s+\d|statement\s+(of|period|date)|generated|total|closing balance|opening balance|"
    r"narration|particulars|withdrawal|deposit|balance|date\b|ifsc|branch|customer|account",
    re.I,
)
_CREDIT_WORDS = re.compile(r"\b(salary|stipend|interest|refund|cashback|reversal|deposit|credit)\b", re.I)


def _money_value(token: str) -> tuple[float, str | None]:
    tag = re.search(r"(dr|cr)\.?\s*$", token, re.I)
    num = float(re.sub(r"(?i)(dr|cr)\.?\s*$", "", token).replace(",", "").strip())
    return abs(num), (tag.group(1).lower() if tag else None)


def _rows_from_lines(lines: list[str]) -> pd.DataFrame:
    """Read statements printed as plain text lines: date, narration, amount, balance."""
    opening = None
    for ln in lines:
        m = _OPENING_RE.search(ln)
        if m:
            opening = _money_value(m.group(1))[0]
            break

    rows: list[dict] = []
    for ln in lines:
        m = _LINE_DATE_RE.match(ln)
        tokens = list(_MONEY_RE.finditer(ln))
        if m and tokens:
            bal_tok = tokens[-1] if len(tokens) >= 2 else None
            amt_tok = tokens[-2] if len(tokens) >= 2 else tokens[-1]
            desc = ln[m.end():amt_tok.start()].strip()
            desc = _TRAIL_REF_RE.sub("", _TRAIL_DATE_RE.sub("", desc)).strip()
            amount, amt_tag = _money_value(amt_tok.group(0))
            rows.append({
                "Date": m.group(1), "Narration": desc, "amt": amount, "tag": amt_tag,
                "bal": _money_value(bal_tok.group(0))[0] if bal_tok else None,
            })
        elif rows and not m and not tokens and len(ln.strip()) < 80 and not _SKIP_LINE_RE.search(ln):
            rows[-1]["Narration"] = (rows[-1]["Narration"] + " " + ln.strip()).strip()
    if not rows:
        raise ValueError("no transaction lines found")

    dates = pd.to_datetime([r["Date"] for r in rows], dayfirst=True, errors="coerce", format="mixed")
    if len(rows) > 1 and dates[0] > dates[-1]:  # newest first: walk oldest to newest
        rows.reverse()

    prev = opening
    for r in rows:
        sign = None
        if prev is not None and r["bal"] is not None:
            delta = r["bal"] - prev
            if abs(abs(delta) - r["amt"]) < 0.01:
                sign = 1 if delta > 0 else -1
        if sign is None:
            if r["tag"]:
                sign = 1 if r["tag"] == "cr" else -1
            else:
                sign = 1 if _CREDIT_WORDS.search(r["Narration"]) else -1
        r["Amount"] = sign * r["amt"]
        prev = r["bal"] if r["bal"] is not None else prev
    df = pd.DataFrame(rows)
    df["Balance"] = df["bal"]
    return df[["Date", "Narration", "Amount", "Balance"]]


def _rows_from_tables(tables) -> pd.DataFrame:
    rows: list[list[str]] = []
    for table in tables:
        for row in table:
            rows.append([("" if c is None else str(c).replace("\n", " ")) for c in row])
    header_idx = next((i for i, r in enumerate(rows) if _is_header(r)), None)
    if header_idx is None:
        raise ValueError("no header row in the PDF tables")
    header = rows[header_idx]
    width = len(header)
    body = [r[:width] + [""] * (width - len(r)) for r in rows[header_idx + 1:] if not _is_header(r)]
    return pd.DataFrame(body, columns=header)


def _score(df: pd.DataFrame) -> float:
    check = balance_check(df)
    if check is None:
        return 0.7  # cannot be verified, but better than something that fails the check
    return check[0] / check[1] if check[1] else 0.7


def parse_pdf(content: bytes, password: str | None = None) -> pd.DataFrame:
    """Parse a text-based PDF statement. Tries several layouts and keeps the one whose
    running balance adds up (see balance_check). Scanned (image-only) PDFs are not supported."""
    import pdfplumber  # imported lazily so CSV-only use does not need it

    try:
        pdf = pdfplumber.open(io.BytesIO(content), password=password)
    except Exception as exc:  # pdfminer raises several unrelated types here
        if "password" in repr(exc).lower():
            hint = "The password you gave is wrong." if password else "Remove the password and try again."
            raise ValueError(f"This PDF is password protected. {hint}") from None
        raise ValueError("Could not open this PDF. Try downloading it again, or use CSV/Excel.") from None

    with pdf:
        pages = list(pdf.pages)
        texts = [(p.extract_text() or "") for p in pages]
        if not any(t.strip() for t in texts):
            raise ValueError("This PDF has no readable text (it looks like a scan). "
                             "Download the CSV/Excel version from net banking instead.")

        attempts = [
            ("ruled tables", lambda: _rows_from_tables(t for p in pages for t in p.extract_tables())),
            ("text tables", lambda: _rows_from_tables(
                t for p in pages for t in p.extract_tables(
                    {"vertical_strategy": "text", "horizontal_strategy": "text"}))),
            ("text lines", lambda: _rows_from_lines([ln for t in texts for ln in t.splitlines()])),
        ]
        best: tuple[float, pd.DataFrame] | None = None
        for _name, build in attempts:
            try:
                df = normalize(build())
            except (ValueError, KeyError):
                continue
            score = _score(df)
            if best is None or score > best[0]:
                best = (score, df)
            if score >= 0.9:
                break

    if best is None:
        raise ValueError("Could not find transactions in this PDF. Try the CSV/Excel download instead.")
    if best[0] < 0.5:
        raise ValueError("Read this PDF, but the balances do not add up, so the amounts may be wrong. "
                         "Try the CSV/Excel download instead.")
    return best[1]


def parse_statement(filename: str, content: bytes, password: str | None = None) -> pd.DataFrame:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "csv":
        return parse_csv(content)
    if ext in ("xlsx", "xls"):
        return parse_excel(content)
    if ext == "pdf":
        return parse_pdf(content, password)
    raise ValueError(f"Unsupported file type '.{ext}'. Upload a .csv, .xlsx or .pdf statement.")
