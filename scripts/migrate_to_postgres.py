"""Copy your saved history from the SQLite file into PostgreSQL (one time).

    python scripts/migrate_to_postgres.py --to postgresql://statements:statements@localhost:5433/statements

Options:
    --from PATH   the SQLite file (default: data/statements.db)
    --legacy      read history saved before accounts existed (stored in legacy_* tables)
    --to URL      destination; defaults to the STATEMENTS_DB or DATABASE_URL environment variable

The destination must be empty. Nothing is changed in the SQLite file.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.migrate import migrate  # noqa: E402
from app.store import DEFAULT_DB  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", default=str(DEFAULT_DB))
    ap.add_argument("--to", dest="target", default=os.environ.get("STATEMENTS_DB") or os.environ.get("DATABASE_URL"))
    ap.add_argument("--legacy", action="store_true")
    args = ap.parse_args()
    if not args.target:
        print("Say where to copy to, for example: --to postgresql://user:password@localhost:5433/dbname")
        return 2
    try:
        counts = migrate(args.source, args.target, legacy=args.legacy)
    except ValueError as exc:
        print(f"Not copied: {exc}")
        return 1
    except Exception as exc:  # connection problems, missing driver, ...
        print(f"Could not copy: {exc}")
        return 1
    print("Copied {transactions} transactions from {uploads} statements, {users} accounts and {rules} category rules.".format(**counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
