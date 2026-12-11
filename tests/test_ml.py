import pandas as pd
import pytest

pytest.importorskip("sklearn")

from app import ml
from app.service import history_result
from app.store import Store

FOOD = ["Sharma Tiffin Service", "Hotel Rajdhani", "Pune Dosa Corner", "Tasty Bites Cafe",
        "Shree Misal House", "Gokul Dhaba", "Sai Snacks Centre", "Annapurna Mess"]
TRANSPORT = ["Pune Cab Services", "City Auto Rickshaw", "Metro Card Recharge Point", "Highway Fuel Station"]


def _corrections():
    return {**{n.lower(): "Food" for n in FOOD}, **{n.lower(): "Transport" for n in TRANSPORT}}


def test_too_few_corrections_means_no_model():
    assert ml.train({"hotel a": "Food", "cab b": "Transport"}, {}) is None


def test_one_category_only_means_no_model():
    assert ml.train({f"shop {i}": "Food" for i in range(10)}, {}) is None


def test_model_generalises_to_similar_names():
    model = ml.train(_corrections(), {})
    assert model is not None
    (cat, conf), = model.predict(["Anand Tiffin Centre"])
    assert cat == "Food" and conf >= ml.MIN_CONFIDENCE
    (cat, _), = model.predict(["Kothrud Cab Services"])
    assert cat == "Transport"


def test_apply_model_only_touches_uncategorised_spending():
    model = ml.train(_corrections(), {})
    df = pd.DataFrame({
        "merchant": ["Anand Tiffin Centre", "Anand Tiffin Centre", "Swiggy", "Unknown"],
        "amount": [-100.0, 100.0, -50.0, -10.0],
        "category": ["Other Shops (UPI)", "Received via UPI", "Food Delivery", "Other"],
    })
    out = ml.apply_model(df, model)
    assert list(out["category"]) == ["Food", "Received via UPI", "Food Delivery", "Other"]
    assert list(out["guess"]) == [True, False, False, False]


def test_no_model_leaves_everything_alone():
    df = pd.DataFrame({"merchant": ["X"], "amount": [-1.0], "category": ["Other"]})
    out = ml.apply_model(df, None)
    assert out["category"].tolist() == ["Other"] and not out["guess"].any()


def test_history_marks_guesses_after_enough_corrections():
    store = Store(":memory:")
    names = FOOD + TRANSPORT + ["Anand Tiffin Centre"]
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-06-01"] * len(names)),
        "description": [f"UPI/P2M/{i}/{n.upper()}/UPI/HDFC" for i, n in enumerate(names)],
        "merchant": names,
        "category": ["Other Shops (UPI)"] * len(names),
        "amount": [-100.0 - i for i in range(len(names))],
        "balance": [float("nan")] * len(names),
    })
    store.add_statement("s.csv", df)
    before = history_result(store, roast=False)
    assert not any(t.get("guess") for t in before["transactions"])
    for t in before["transactions"]:
        if t["merchant"] in FOOD:
            store.set_category(t["id"], "Food")
        elif t["merchant"] in TRANSPORT:
            store.set_category(t["id"], "Transport")
    after = history_result(store, roast=False)
    guessed = [t for t in after["transactions"] if t.get("guess")]
    assert [t["merchant"] for t in guessed] == ["Anand Tiffin Centre"]
    assert guessed[0]["category"] == "Food"
