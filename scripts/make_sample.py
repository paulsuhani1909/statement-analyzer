"""Generate a synthetic HDFC-style statement (no real data) for demos and tests.

    python scripts/make_sample.py
"""
from __future__ import annotations

import calendar
import csv
import random
from datetime import date
from pathlib import Path

rng = random.Random(42)
OUT = Path(__file__).resolve().parent.parent / "sample_data" / "sample_statement.csv"

FRIENDS = ["RAHUL SHARMA", "PRIYA SINGH", "ANKIT ROY", "NEHA GUPTA", "ARJUN DAS"]
MONTHS = [(2026, m) for m in range(6, 12)]  # Jun-Nov 2026


def upi(name: str, handle: str) -> str:
    ref = rng.randrange(10**11, 10**12)
    return f"UPI-{name}-{handle}-YESB0YBL-{ref}-Payment"


events: list[tuple[date, str, float, float]] = []  # (date, narration, debit, credit)

for year, month in MONTHS:
    last = calendar.monthrange(year, month)[1]

    def day(n: int) -> date:
        return date(year, month, min(n, last))

    def random_day() -> date:
        return day(rng.randint(1, last))

    events.append((day(1), "NEFT CR-STIPEND-ACME LABS", 0.0, 25000.0))
    events.append((day(5), upi("NETFLIX", "netflix@icici"), 199.0, 0.0))
    events.append((day(12), upi("SPOTIFY", "spotify@ybl"), 59.0, 0.0))
    events.append((day(20), upi("JIO PREPAID", "jio@paytm"), 299.0, 0.0))

    for _ in range(rng.randint(10, 14)):
        events.append((random_day(), upi("SWIGGY", "swiggy@ybl"), float(rng.randint(120, 450)), 0.0))
    for _ in range(rng.randint(3, 5)):
        events.append((random_day(), upi("ZOMATO", "zomato@hdfcbank"), float(rng.randint(150, 400)), 0.0))
    for _ in range(rng.randint(8, 12)):
        shop = rng.choice(["CHAI POINT", "CAMPUS CAFE", "TEA TIME"])
        events.append((random_day(), upi(shop, "shop@okaxis"), float(rng.randint(20, 90)), 0.0))
    for _ in range(rng.randint(6, 10)):
        ride = rng.choice(["UBER", "OLA", "RAPIDO"])
        events.append((random_day(), upi(ride, f"{ride.lower()}@axisbank"), float(rng.randint(60, 280)), 0.0))
    for _ in range(rng.randint(3, 5)):
        events.append((random_day(), upi("BLINKIT", "blinkit@icici"), float(rng.randint(80, 400)), 0.0))
    for _ in range(rng.randint(1, 3)):
        events.append((random_day(), upi("AMAZON PAY", "amazon@apl"), float(rng.randint(300, 2500)), 0.0))
    if rng.random() < 0.5:
        events.append((random_day(), upi("FLIPKART", "flipkart@axb"), float(rng.randint(400, 1800)), 0.0))
    if rng.random() < 0.4:
        events.append((random_day(), upi("BOOKMYSHOW", "bms@ybl"), float(rng.randint(250, 700)), 0.0))
    if rng.random() < 0.3:
        events.append((random_day(), upi("APOLLO PHARMACY", "apollo@okhdfc"), float(rng.randint(100, 600)), 0.0))

    for _ in range(rng.randint(8, 12)):
        friend = rng.choice(FRIENDS)
        handle = f"{friend.split()[0].lower()}@okaxis"
        events.append((random_day(), upi(friend, handle), float(rng.randint(50, 600)), 0.0))
    for _ in range(rng.randint(1, 3)):
        friend = rng.choice(FRIENDS)
        handle = f"{friend.split()[0].lower()}@okaxis"
        events.append((random_day(), upi(friend, handle), 0.0, float(rng.randint(100, 500))))

    events.append((random_day(), f"ATM WDL-CASH-{rng.randint(100000, 999999)}", float(rng.choice([1000, 1500, 2000])), 0.0))

events.sort(key=lambda e: e[0])

OUT.parent.mkdir(parents=True, exist_ok=True)
balance = 12000.0
with OUT.open("w", newline="", encoding="utf-8") as fh:
    writer = csv.writer(fh)
    writer.writerow(["Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"])
    for when, narration, debit, credit in events:
        balance += credit - debit
        stamp = when.strftime("%d/%m/%y")
        writer.writerow([
            stamp, narration, rng.randrange(10**11, 10**12), stamp,
            f"{debit:.2f}" if debit else "", f"{credit:.2f}" if credit else "", f"{balance:.2f}",
        ])

print(f"Wrote {len(events)} transactions to {OUT}")
