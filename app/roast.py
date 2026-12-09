"""Roast mode: playful, rule-based commentary driven by the analysis report.

No LLM involved, so it is free, fast and deterministic when a seed is given.
Each rule has several wordings, and lower-ranked rules are sampled, so "Roast again" reads differently.
"""
from __future__ import annotations

import random

_PERSONAS = {
    "Food Delivery": "The Delivery Loyalist",
    "Shopping": "The Cart Collector",
    "Transport": "The Commuter-in-Chief",
    "Cafe & Snacks": "The Chai Philosopher",
    "Subscriptions": "The Streaming Landlord's Favourite Tenant",
    "Other UPI Payments": "The Group's Unofficial Treasurer",
    "Groceries": "The Quick-Commerce Pioneer",
}

# Wordings for the highest-priority rule, exposed so tests can check it is always present.
OVERSPEND_LINES = (
    "You spent more than you received. That is not a budget, that is a plot twist.",
    "Spending beat income this period. The balance is running on hope.",
    "Money out was higher than money in. Bold strategy.",
)


def _inr(amount: float) -> str:
    return f"₹{amount:,.0f}"


def build_roasts(report: dict, seed: int | None = None, max_lines: int = 5) -> dict:
    rng = random.Random(seed)
    summary = report["summary"]
    cats = {c["category"]: c for c in report["categories"]}
    candidates: list[tuple[float, str]] = []

    def add(score: float, *variants: str) -> None:
        candidates.append((score, rng.choice(variants)))

    food = cats.get("Food Delivery")
    if food and food["share"] >= 15:
        add(
            food["share"] * 2,
            f"{food['share']:.0f}% of your spending ({_inr(food['total'])}) went to food delivery "
            f"across {food['count']} orders. Your kitchen has filed a missing-person report.",
            f"{food['count']} delivery orders. The riders know your address better than your relatives do.",
            f"{_inr(food['total'])} on food delivery. At this point the delivery fee is a subscription.",
            f"Food delivery is {food['share']:.0f}% of your money. Your stove is mostly decorative.",
        )

    cafe = cats.get("Cafe & Snacks")
    if cafe and cafe["total"] >= 300:
        add(
            cafe["share"] * 1.5 + 10,
            f"{_inr(cafe['total'])} on chai and snacks over {cafe['count']} visits. Not a habit, a lifestyle.",
            f"{cafe['count']} chai and snack stops. The tapri owner has your order memorised.",
            f"{_inr(cafe['total'])} on small bites and chai. Individually harmless, collectively a line item.",
        )

    shopping = cats.get("Shopping")
    if shopping and shopping["share"] >= 15:
        add(
            shopping["share"] * 1.5,
            f"{shopping['share']:.0f}% of your money went to online shopping. Your cart has seen things.",
            f"{_inr(shopping['total'])} on shopping apps. The delivery guy waves at you now.",
            f"{shopping['count']} shopping orders. Add to cart is clearly your love language.",
        )

    other_upi = cats.get("Other UPI Payments")
    if other_upi and other_upi["share"] >= 20:
        add(
            other_upi["share"] * 1.2,
            f"{other_upi['share']:.0f}% of your spending is uncategorised UPI payments to friends and shops. "
            "Either you are the group's treasurer or its sponsor.",
            f"{other_upi['count']} UPI payments to individuals. You are running a small bank with no interest.",
            f"{other_upi['share']:.0f}% of your money left as UPI payments to people. Splitting bills is a team sport and you keep paying.",
        )

    subs = [r for r in report["recurring"] if r["category"] == "Subscriptions"]
    sub_total = sum(r["typical_amount"] for r in subs)
    if sub_total >= 100:
        names = ", ".join(r["merchant"] for r in subs[:3])
        add(
            35,
            f"{_inr(sub_total)} every month on subscriptions ({names}). You pay rent on apps you open twice a month.",
            f"{_inr(sub_total)} a month on {names}. Cancel one and call it a lifestyle upgrade.",
            f"Subscriptions cost you {_inr(sub_total)} a month ({names}). The free trial ended a long time ago.",
        )

    small = report["small_transactions"]
    if small["count"] >= 20:
        add(
            min(60, small["count"] * 0.8),
            f"{small['count']} payments under {_inr(small['threshold'])}. UPI made spending feel free. "
            "Your statement disagrees.",
            f"{small['count']} payments under {_inr(small['threshold'])}, adding up to {_inr(small['total'])}. Small change adds up.",
            f"Tiny payments, tiny regrets: {small['count']} under {_inr(small['threshold'])}, {_inr(small['total'])} in total.",
        )

    weekend = report["weekend_share_pct"]
    if weekend >= 40:
        add(
            weekend,
            f"{weekend:.0f}% of your spending happens on weekends. Weekdays are just loading screens.",
            f"Your wallet works weekends: {weekend:.0f}% of all spending happens then.",
            f"{weekend:.0f}% of your money is spent on weekends. Monday you inherits the bill.",
        )

    rate = summary["savings_rate"]
    if rate is not None:
        if rate < 0:
            add(95, *OVERSPEND_LINES)
        elif rate < 10:
            add(
                70,
                f"Savings rate: {rate:.0f}%. Technically positive, spiritually zero.",
                f"You kept {rate:.0f}% of what came in. The rest left via UPI with great enthusiasm.",
                f"Savings rate {rate:.0f}%. Your future self is sending a polite email.",
            )
        elif rate >= 30:
            add(
                40,
                f"Savings rate: {rate:.0f}%. Suspiciously responsible. Are you okay?",
                f"You kept {rate:.0f}% of what came in. Financially responsible, socially suspicious.",
                f"Saving {rate:.0f}% of what comes in. Does anyone else in your friend group know about this?",
            )

    largest = summary["largest_spend"]
    if largest:
        add(
            30,
            f"Your single biggest payment was {_inr(largest['amount'])} to {largest['merchant']}. Bold choice.",
            f"The big one: {_inr(largest['amount'])} to {largest['merchant']}. Worth it? Only your statement knows.",
            f"Your largest payment was {_inr(largest['amount'])} to {largest['merchant']}. Hope it arrived.",
        )

    # The two strongest observations always appear; the rest are sampled so rerolls differ.
    candidates.sort(key=lambda item: item[0], reverse=True)
    guaranteed = candidates[:2]
    pool = candidates[2:max_lines + 3]
    extra = rng.sample(pool, min(max(max_lines - len(guaranteed), 0), len(pool)))
    chosen = sorted(guaranteed + extra, key=lambda item: item[0], reverse=True)
    lines = [text for _, text in chosen]

    top = report["categories"][0] if report["categories"] else None
    if top:
        persona = _PERSONAS.get(top["category"], "The Balanced Spender (boring, but we respect it)")
    else:
        persona = "The Mystery"
    return {
        "persona": persona,
        "top_category": top["category"] if top else None,
        "lines": lines,
    }
