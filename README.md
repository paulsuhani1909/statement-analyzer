# Statement Analyzer

![tests](https://github.com/paulsuhani1909/statement-analyzer/actions/workflows/tests.yml/badge.svg)

Upload a bank / UPI statement (CSV, Excel or text-based PDF) and get:

- categorized spending (Food Delivery, Shopping, Transport, Subscriptions, ...)
- monthly totals and savings rate
- recurring charges (subscriptions, recharges)
- a next-month spend forecast with a range
- **roast mode**: playful commentary generated from your numbers

Everything is rule-based and runs locally. By default a statement is processed in memory and never stored. If you tick "Save to my history", its transactions go into a local SQLite file (`data/statements.db`, git-ignored), so several months build up into one view and you can fix a payee's category once for all payments. Duplicates are skipped when statements overlap.

**Accounts and privacy:** by default there is no login and the app is meant for your own computer. To share one server between people, start it with login switched on:

```bash
REQUIRE_LOGIN=1 JWT_SECRET="a-long-random-string" uvicorn app.main:app
```

Each account then has its own saved history that no other account can read or change. Passwords are hashed with scrypt, login returns a signed token (JWT) that expires after 12 hours, and repeated wrong passwords are slowed down. Set `ALLOW_REGISTRATION=0` to stop new sign-ups once your accounts exist. Without `JWT_SECRET` the app creates a random one in `data/.jwt_secret` (git-ignored). Put the app behind HTTPS if you host it, because a login over plain HTTP can be read on the network.

![Statement Analyzer results page, run on the made-up sample statement](docs/screenshot.png)

_Screenshot uses the made-up sample statement in `sample_data/`._

## Handy features

- **Set aside:** very large one-off payments (fees, a laptop) and payments that someone paid back within a week are shown separately, so they do not distort your everyday spending or the forecast.
- **Exclude a payee:** click Exclude next to a payee to leave them out of every number (useful for a shared account). Restore brings them back.
- **Protected PDFs:** if a PDF needs a password, the page asks for it. It is used only to open the file and is never stored.
- **CSV download:** save the categorized transactions to open in Excel or Sheets.
- **Learns from your corrections:** once you have fixed about 8 payees in saved history, a small model (TF-IDF over the payee name + logistic regression) guesses categories for similar payees, marked "guess". Fix a guess and it becomes your own rule.
- **One payee, one name:** a payee the bank wrote several ways is combined: cut-off names ("Abhimanu" and "Abhimanu Shital Bagal") and shops spelled two ways ("Rave Velding" and "Rave Vending"). Two people with similar names are never merged by spelling alone.
- **People vs shops:** UPI payments to individuals are kept apart from payments to shops and services.

## How it works

```
statement (CSV / Excel / PDF)
  -> parser.py       find the header row, read columns, fix Dr/Cr signs, order by date
  -> categorizer.py  pick the payee, match keyword rules -> category
  -> analysis.py     set aside one-offs, totals, monthly, recurring, forecast
  -> roast.py        turn the numbers into short commentary
  -> JSON  ->  web page (inline SVG charts) or CLI
```

Design decisions worth knowing:

- **Proving the parse is right.** Banks lay statements out differently, so the parser checks itself: each row's balance must equal the previous balance plus its amount. For PDFs it tries three ways of reading the page and keeps the one that reconciles best.
- **Money is exact.** Saved transactions store integer paise, not floats, and de-duplicate on a hash so overlapping statements do not double count.
- **Keywords match the payee only.** In a UPI line the trailing bank name (for example "Airtel Payments Bank") is ignored, otherwise every payment through that bank looks like a phone recharge.
- **Honest totals.** The headline counts everything that left the account. Charts and the forecast use everyday spending, with large one-offs and paid-back items shown separately.
- **Plain Python, no build step.** FastAPI serves one HTML file. SQLite (standard library) keeps the optional history, or PostgreSQL if you set a database URL. The tests run in seconds.

## Run it

```bash
pip install -r requirements.txt

# 1. CLI (needs only pandas, numpy, pdfplumber)
python scripts/make_sample.py                      # synthetic demo statement, no real data
python -m app.cli sample_data/sample_statement.csv --seed 7

# 2. Web app + API
uvicorn app.main:app --reload                      # UI at http://127.0.0.1:8000, API docs at /docs
curl -F file=@sample_data/sample_statement.csv "http://127.0.0.1:8000/analyze?roast=true"

# 3. Tests
pytest
```

## Using your own statement

Download a CSV or Excel statement from your bank's net banking and upload it. The parser copes with the usual variations:
header rows buried under account details, `Withdrawal (Dr)` / `Balance (INR )` style headers, amounts like `1,200.00 Dr`,
comma / semicolon / tab separators, and statements listed newest-first.

To check how your file was read without printing any transactions:

```bash
python scripts/inspect_statement.py path/to/your_statement.csv
```

It prints the column layout it found, counts, and a **balance check**: every row's balance should equal the previous
balance plus its amount. A high match rate means debits and credits were read the right way round.
Keep real statements out of git: `private/` and `*.pdf` are already in `.gitignore`.

## Layout

```
app/parser.py       CSV/Excel/PDF -> normalized DataFrame (date, description, amount, balance)
app/categorizer.py  keyword rules with word-boundary matching -> (category, merchant)
app/analysis.py     summary, categories, monthly, recurring, forecast
app/roast.py        rule-driven roast lines + spender persona
app/service.py      analyze_bytes(): parse -> categorize -> analyze -> roast
app/cli.py          terminal output
app/main.py         FastAPI: GET / (UI), GET /sample, POST /analyze, GET /health
app/static/index.html  the web UI: one file, no build step, charts are inline SVG
```

## How the forecast works

Monthly spend totals (partial first/last months dropped when 3+ full months remain). With 3+ months it averages a linear trend with the last-3-month mean; otherwise a plain mean. The response includes a range (one standard deviation) and a confidence label. It is a simple baseline, not a financial model.

## PostgreSQL (optional)

Saved history uses SQLite by default, which needs nothing. To use PostgreSQL instead (the same code runs on both):

```bash
pip install -r requirements-postgres.txt
docker compose up -d                      # starts a local Postgres on port 5433, reachable from this computer only
STATEMENTS_DB=postgresql://statements:statements@localhost:5433/statements uvicorn app.main:app --reload
```

`DATABASE_URL` works too, which is what most hosting services provide. Tables are created on first start. Existing SQLite history is not copied across. To run the tests on Postgres:

```bash
TEST_POSTGRES_URL=postgresql://statements:statements@localhost:5433/statements pytest
```

The tests wipe that database's `public` schema first, so point them at a throwaway database. GitHub Actions runs the suite on both SQLite and Postgres.

### Moving existing history into Postgres

If you already saved statements in SQLite, copy them across once (the Postgres database must be empty):

```bash
python scripts/migrate_to_postgres.py --to postgresql://statements:statements@localhost:5433/statements
```

If it says "No saved statements found" and mentions `--legacy`, your history was saved before accounts existed. Add `--legacy` to the command. The copy is all or nothing, never changes the SQLite file, and refuses to run twice.

## Known limitations

- PDFs must contain real text (not a scan). The parser tries ruled tables, unruled tables and plain text lines, and keeps the reading whose running balance adds up. Password-protected PDFs are supported: the web page asks for the password, and the inspect script takes `--password`. If a PDF has no opening balance, the direction of its first row is guessed from keywords. Layouts vary by bank; CSV and Excel are the most reliable inputs.
- Money received from friends counts as income, which inflates the savings rate.
- Categorization is keyword-based; unknown merchants fall into "Other UPI Payments" / "Other".
- The tests cover parsing, categorizing, analysis, roast, saved history, login and the HTTP routes themselves (`tests/test_routes.py`, using FastAPI's TestClient).
- Names that the bank misspells differently ("Velding" and "Vending") stay as two payees. Fix them with the category dropdown in saved history.

## Ideas for later

1. A demo mode for hosting: sample statement only, uploads and saving switched off.

## License

MIT, see [LICENSE](LICENSE).
