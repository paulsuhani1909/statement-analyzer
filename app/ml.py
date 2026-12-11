"""Learn from the user's own category corrections to guess categories for payees the keyword rules missed.

TF-IDF over character n-grams of the payee name + logistic regression. Character n-grams let
"Anand Tiffin Centre" resemble "Sharma Tiffin Service" even though the exact names never repeat.
scikit-learn is imported lazily, so the rest of the app runs without it.
"""
from __future__ import annotations

import pandas as pd

FALLBACK_CATEGORIES = {"Other UPI Payments", "Other Shops (UPI)", "Other"}
MIN_CORRECTIONS = 8        # distinct payees the user has corrected before we trust a model
CORRECTION_WEIGHT = 5.0    # a correction counts for more than a keyword-rule label
MIN_CONFIDENCE = 0.55
MAX_WEAK_LABELS = 500


class PayeeModel:
    def __init__(self, pipeline):
        self._pipeline = pipeline

    def predict(self, names: list[str]) -> list[tuple[str, float]]:
        if not names:
            return []
        probs = self._pipeline.predict_proba([n.lower() for n in names])
        classes = self._pipeline.classes_
        return [(str(classes[row.argmax()]), float(row.max())) for row in probs]


def train(corrections: dict[str, str], weak_labels: dict[str, str]) -> PayeeModel | None:
    """corrections / weak_labels: {payee name: category}. Returns None when there is too little to learn from."""
    if len(corrections) < MIN_CORRECTIONS:
        return None
    labelled = {**{k: v for k, v in weak_labels.items() if k not in corrections}, **corrections}
    if len(set(labelled.values())) < 2:
        return None
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
    except ImportError:
        return None

    names = list(labelled)
    weights = [CORRECTION_WEIGHT if n in corrections else 1.0 for n in names]
    pipe = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), lowercase=True),
        LogisticRegression(max_iter=1000, C=5.0),
    )
    pipe.fit([n.lower() for n in names], [labelled[n] for n in names],
             logisticregression__sample_weight=weights)
    return PayeeModel(pipe)


def apply_model(df: pd.DataFrame, model: PayeeModel | None, min_confidence: float = MIN_CONFIDENCE) -> pd.DataFrame:
    """Re-categorize uncategorised payments. Adds a `guess` column marking rows the model changed."""
    out = df.copy()
    out["guess"] = False
    if model is None or out.empty:
        return out
    mask = (out["amount"] < 0) & out["category"].isin(FALLBACK_CATEGORIES) & (out["merchant"] != "Unknown")
    names = sorted(out.loc[mask, "merchant"].unique())
    if not names:
        return out
    verdicts = {n: v for n, v in zip(names, model.predict(names))}
    for i in out.index[mask]:
        category, confidence = verdicts[out.at[i, "merchant"]]
        if confidence >= min_confidence and category not in FALLBACK_CATEGORIES:
            out.at[i, "category"] = category
            out.at[i, "guess"] = True
    return out
