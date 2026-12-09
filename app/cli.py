"""Command-line entry point:  python -m app.cli sample_data/sample_statement.csv"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .service import analyze_bytes


def _inr(x: float) -> str:
    return f"₹{x:,.0f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze a bank/UPI statement (CSV or PDF).")
    parser.add_argument("path", help="Path to the statement file")
    parser.add_argument("--no-roast", action="store_true", help="Skip roast mode")
    parser.add_argument("--seed", type=int, help="Seed for reproducible roast wording")
    parser.add_argument("--json", action="store_true", help="Print the full result as JSON")
    args = parser.parse_args(argv)

    path = Path(args.path)
    try:
        result = analyze_bytes(
            path.name, path.read_bytes(),
            roast=not args.no_roast, seed=args.seed, include_transactions=False,
        )
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    report = result["report"]
    s = report["summary"]
    print(f"\n{s['period_start']} to {s['period_end']}  |  {s['transactions']} transactions")
    print(f"Spent {_inr(s['total_spent'])}   Received {_inr(s['total_received'])}   "
          f"Savings rate {s['savings_rate']}%")

    print("\nWhere the money went")
    for c in report["categories"]:
        print(f"  {c['category']:<20} {_inr(c['total']):>10}  {c['share']:>5.1f}%  ({c['count']} txns)")

    print("\nMonth by month")
    for m in report["monthly"]:
        print(f"  {m['month']}  spent {_inr(m['spent']):>9}   received {_inr(m['received']):>9}")

    if report["recurring"]:
        print("\nRecurring charges")
        for r in report["recurring"]:
            print(f"  {r['merchant']:<18} {_inr(r['typical_amount']):>7}/month  ({r['months_seen']} months)")

    p = report["prediction"]
    if p:
        print(f"\nPrediction for {p['for_month']}: {_inr(p['predicted_spend'])} "
              f"(range {_inr(p['range_low'])} to {_inr(p['range_high'])}, {p['confidence']} confidence)")

    if "roast" in result:
        roast = result["roast"]
        print(f"\nRoast mode: {roast['persona']}")
        for line in roast["lines"]:
            print(f"  - {line}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
