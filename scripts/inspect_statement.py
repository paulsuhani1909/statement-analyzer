"""Check how the parser reads YOUR statement, without printing any transaction text.

    python scripts/inspect_statement.py path/to/statement.csv

The output (column names, counts, a balance check) is safe to share when asking for parser help.
Add --show-unknown to also list payees the categorizer could not place; that prints names from
your statement, so do not paste that part anywhere.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.categorizer import add_categories  # noqa: E402
from app.parser import balance_check, parse_statement  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--password", help="password for a protected PDF (not stored or printed)")
    ap.add_argument("--show-unknown", action="store_true", help="list uncategorised payee names (private)")
    args = ap.parse_args()

    path = Path(args.path)
    try:
        df = parse_statement(path.name, path.read_bytes(), args.password)
    except (OSError, ValueError) as exc:
        print(f"FAILED to read the statement: {exc}")
        print("Share this message, plus the header row of your file (column names only).")
        return 1

    df = add_categories(df)
    credits = int((df["amount"] > 0).sum())
    debits = int((df["amount"] < 0).sum())
    print(f"File type:       .{path.suffix.lstrip('.').lower()}")
    print(f"Transactions:    {len(df)}  ({debits} debits, {credits} credits)")
    print(f"Date range:      {df['date'].min().date()} to {df['date'].max().date()}")
    print(f"Has balance:     {'yes' if df['balance'].notna().any() else 'no'}")

    check = balance_check(df)
    if check is None:
        print("Balance check:   skipped (no balance column)")
    else:
        matched, total = check
        pct = matched / total * 100
        verdict = "good" if pct >= 95 else "PROBLEM: debit/credit signs or row order may be wrong"
        print(f"Balance check:   {matched}/{total} rows reconcile ({pct:.0f}%) - {verdict}")

    cats = Counter(df.loc[df["amount"] < 0, "category"])
    total = sum(cats.values()) or 1
    print("\nSpending by category (payment counts):")
    for cat, n in cats.most_common():
        print(f"  {cat:<22} {n:>4}  {n / total * 100:>4.0f}%")
    uncategorised = cats.get("Other", 0) + cats.get("Other UPI Payments", 0) + cats.get("Other Shops (UPI)", 0)
    print(f"\nUncategorised: {uncategorised / total * 100:.0f}% of payments "
          "(payments to people land in 'Other UPI Payments', unrecognised shops in 'Other Shops (UPI)').")

    if args.show_unknown:
        unknown = Counter(df.loc[(df["amount"] < 0) & (df["category"] == "Other"), "merchant"])
        print("\nPayees with no category (PRIVATE, do not paste):")
        for name, n in unknown.most_common(15):
            print(f"  {n:>3}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
