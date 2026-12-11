"""Rule-based transaction categorization for Indian UPI / bank narrations."""
from __future__ import annotations

import re

import pandas as pd

# Order matters: first matching category wins.
_SPEND_RULES = [
    ("Food Delivery", ["SWIGGY", "ZOMATO", "EATSURE", "DOMINOS", "PIZZA HUT", "MCDONALDS",
                       "MCDONALD", "KFC", "BURGER KING", "FAASOS", "BEHROUZ"]),
    ("Groceries", ["BLINKIT", "ZEPTO", "BIGBASKET", "INSTAMART", "DMART", "JIOMART",
                   "GROFERS", "RELIANCE FRESH", "MORE SUPERMARKET"]),
    ("Cafe & Snacks", ["CHAI", "TEA", "CAFE", "COFFEE", "STARBUCKS", "CCD", "BLUE TOKAI",
                       "BAKERY", "CANTEEN", "JUICE"]),
    ("Subscriptions", ["NETFLIX", "SPOTIFY", "HOTSTAR", "DISNEY", "PRIME VIDEO", "AMAZON PRIME",
                       "YOUTUBE PREMIUM", "GOOGLE ONE", "ITUNES", "APPLE COM BILL", "CHATGPT",
                       "OPENAI", "GITHUB", "JIOSAAVN", "SONYLIV", "ZEE5"]),
    ("Transport", ["UBER", "OLA", "RAPIDO", "IRCTC", "REDBUS", "METRO", "FASTAG", "INDIGO",
                   "HPCL", "BPCL", "IOCL", "INDIAN OIL", "PETROL", "NAMMA YATRI"]),
    ("Shopping", ["AMAZON", "FLIPKART", "MYNTRA", "AJIO", "MEESHO", "NYKAA", "DECATHLON",
                  "LENSKART", "TATA CLIQ", "RELIANCE DIGITAL", "CROMA"]),
    ("Bills & Recharge", ["AIRTEL", "JIO", "VODAFONE IDEA", "BSNL", "RECHARGE", "ELECTRICITY",
                          "BESCOM", "TATA POWER", "BROADBAND", "FIBERNET", "WIFI", "DTH"]),
    ("Entertainment", ["BOOKMYSHOW", "PVR", "INOX", "STEAM", "PLAYSTATION", "DREAM11", "XBOX"]),
    ("Health", ["APOLLO", "PHARMEASY", "1MG", "NETMEDS", "MEDPLUS", "PHARMACY", "HOSPITAL",
                "CLINIC", "DIAGNOSTICS"]),
    ("Education", ["UDEMY", "COURSERA", "BYJU", "UNACADEMY", "COLLEGE", "TUITION", "EXAM FEE"]),
    ("Rent & Housing", ["RENT", "HOSTEL", "PG RENT", "MAINTENANCE"]),
    ("Cash", ["ATM", "CASH WDL", "CASH WITHDRAWAL", "NFS"]),
]

_INCOME_RULES = [
    ("Salary & Stipend", ["SALARY", "STIPEND", "PAYROLL"]),
    ("Refunds & Cashback", ["REFUND", "CASHBACK", "REVERSAL", "REVERSED"]),
    ("Interest", ["INTEREST", "INT PD", "INT CR"]),
]

_STOP = {
    "UPI", "DR", "CR", "IMPS", "NEFT", "RTGS", "PAYMENT", "PAY", "TO", "FROM", "TRANSFER",
    "TRF", "BY", "MOB", "P2A", "P2M", "POS", "PHONE", "PAID", "VIA",
}


def _compile(rules):
    compiled = []
    for category, keywords in rules:
        alternation = "|".join(re.escape(k) for k in sorted(keywords, key=len, reverse=True))
        compiled.append((category, re.compile(rf"\b({alternation})\b")))
    return compiled


_SPEND = _compile(_SPEND_RULES)
_INCOME = _compile(_INCOME_RULES)


def _clean(description: str) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", description.upper()).strip()


def _extract_merchant(description: str) -> str:
    """Pick the most likely payee out of a UPI-style narration."""
    for part in re.split(r"[/|@\-]", description):
        part = part.strip()
        upper = part.upper()
        if len(upper) < 3 or not re.search(r"[A-Z]{3}", upper):
            continue
        if all(word in _STOP for word in upper.split()):
            continue
        if re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", upper):  # IFSC code
            continue
        return part.title()
    return "Unknown"


def classify(description: str, amount: float) -> tuple[str, str]:
    """Return (category, merchant) for one transaction."""
    clean = _clean(description)
    rules = _SPEND if amount < 0 else _INCOME
    for category, pattern in rules:
        match = pattern.search(clean)
        if match:
            merchant = "ATM Cash" if category == "Cash" else match.group(1).title()
            return category, merchant

    merchant = _extract_merchant(description)
    is_upi = bool(re.search(r"\bUPI\b", clean))
    if amount < 0:
        return ("Other UPI Payments" if is_upi else "Other"), merchant
    return ("Received via UPI" if is_upi else "Other Income"), merchant


def all_categories() -> list[str]:
    """Every category the rules can produce, for the correction dropdown."""
    spend = [c for c, _ in _SPEND_RULES] + ["Other UPI Payments", "Other"]
    income = [c for c, _ in _INCOME_RULES] + ["Received via UPI", "Other Income"]
    return spend + income


def add_categories(df: pd.DataFrame) -> pd.DataFrame:
    pairs = [classify(d, a) for d, a in zip(df["description"], df["amount"])]
    out = df.copy()
    out["category"] = [p[0] for p in pairs]
    out["merchant"] = [p[1] for p in pairs]
    return out
