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


_UPI_LINE = re.compile(r"^\s*UPI/(P2[AM])/\d+/([^/]*)", re.I)


def _keyword_text(description: str) -> str:
    """Text the keyword rules may look at. In 'UPI/P2M/<ref>/<payee>/<handle>/<bank>' only the payee
    counts: the trailing bank or app name (Airtel Payments Bank, Paytm, ...) says nothing about the shop."""
    m = _UPI_LINE.match(description)
    return _clean(m.group(2)) if m else _clean(description)


def classify(description: str, amount: float) -> tuple[str, str]:
    """Return (category, merchant) for one transaction."""
    clean = _keyword_text(description)
    rules = _SPEND if amount < 0 else _INCOME
    for category, pattern in rules:
        match = pattern.search(clean)
        if match:
            merchant = "ATM Cash" if category == "Cash" else match.group(1).title()
            return category, merchant

    merchant = _extract_merchant(description)
    m = _UPI_LINE.match(description)
    is_upi = bool(m) or bool(re.search(r"\bUPI\b", _clean(description)))
    if amount < 0:
        if m and m.group(1).upper() == "P2M":  # paid a shop or business, not a person
            return "Other Shops (UPI)", merchant
        return ("Other UPI Payments" if is_upi else "Other"), merchant
    return ("Received via UPI" if is_upi else "Other Income"), merchant


def all_categories() -> list[str]:
    """Every category the rules can produce, for the correction dropdown."""
    spend = [c for c, _ in _SPEND_RULES] + ["Other UPI Payments", "Other Shops (UPI)", "Other"]
    income = [c for c, _ in _INCOME_RULES] + ["Received via UPI", "Other Income"]
    return spend + income


SHOP_CATEGORY = "Other Shops (UPI)"
_FALLBACK_CATEGORIES = {"Other UPI Payments", "Other Shops (UPI)", "Other", "Received via UPI", "Other Income"}


def _merge_truncated_names(merchants: list[str], categories: list[str]) -> list[str]:
    """UPI narrations cut long names, so one person shows up as 'Abhimanu' and 'Abhimanu Shital Bagal'.
    Map a name onto the longer name that begins with it, but only when exactly one such longer name exists."""
    names = {m for m, c in zip(merchants, categories) if c in _FALLBACK_CATEGORIES and m != "Unknown"}
    mapping = {}
    for short in names:
        if len(short) < 6:
            continue
        longer = [n for n in names if n != short and n.lower().startswith(short.lower())]
        if len(longer) == 1:
            mapping[short] = longer[0]
    return [mapping.get(m, m) if c in _FALLBACK_CATEGORIES else m for m, c in zip(merchants, categories)]


def _one_letter_apart(a: str, b: str) -> bool:
    """True when the names differ by exactly one inserted, dropped or changed letter, and the letter is not a digit
    ("Shop 1" and "Shop 2" are different places; "Velding" and "Vending" are the same one)."""
    a, b = a.lower(), b.lower()
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        differs, rest_equal = (a[i], b[i]), a[i + 1:] == b[i + 1:]
    elif len(a) > len(b):
        differs, rest_equal = (a[i],), a[i + 1:] == b[i:]
    else:
        differs, rest_equal = (b[i],), b[i + 1:] == a[i:]
    return rest_equal and not any(ch.isdigit() for ch in differs)


def _merge_misspelled_shops(merchants: pd.Series, categories: pd.Series) -> dict[str, str]:
    """Shop names the bank spelled two ways. Only for shops (UPI payments to businesses), never for people,
    because two people whose names differ by a letter are usually two people. The more common spelling wins."""
    shops = merchants[(categories == SHOP_CATEGORY) & (merchants != "Unknown")]
    counts = shops.value_counts()
    kept: list[str] = []
    mapping: dict[str, str] = {}
    for name in sorted(counts.index, key=lambda n: (-counts[n], n)):
        if len(name) >= 6:
            match = next((k for k in kept if _one_letter_apart(name, k)), None)
            if match:
                mapping[name] = match
                continue
        kept.append(name)
    return mapping


def merge_payee_variants(df: pd.DataFrame) -> pd.DataFrame:
    """Combine one payee that the bank wrote several ways: cut-off names ("Abhimanu" / "Abhimanu Shital Bagal")
    and misspelled shops ("Rave Velding" / "Rave Vending")."""
    out = df.copy()
    out["merchant"] = _merge_truncated_names(out["merchant"].tolist(), out["category"].tolist())
    mapping = _merge_misspelled_shops(out["merchant"], out["category"])
    if mapping:
        out["merchant"] = out["merchant"].map(lambda m: mapping.get(m, m))
    return out


def add_categories(df: pd.DataFrame) -> pd.DataFrame:
    pairs = [classify(d, a) for d, a in zip(df["description"], df["amount"])]
    out = df.copy()
    out["category"] = [p[0] for p in pairs]
    out["merchant"] = [p[1] for p in pairs]
    return merge_payee_variants(out)
