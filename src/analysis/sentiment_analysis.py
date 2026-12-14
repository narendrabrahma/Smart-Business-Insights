"""Review sentiment: a text model, optionally combined with the star rating."""
import re
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from pandas.api.types import is_numeric_dtype

from src.analysis.column_detection import MISSING_TEXT, clean_numeric

MODEL_DIR = Path(__file__).resolve().parents[2] / "models"
LABELS = ["Positive", "Neutral", "Negative"]

THEMES = {
    "Quality": ["quality", "material", "fabric", "durable", "stitch", "stitching"],
    "Fit and size": ["size", "fit", "fitting", "small", "large", "tight", "loose"],
    "Delivery": ["delivery", "delivered", "shipping", "arrived", "late"],
    "Price and value": ["price", "cost", "expensive", "cheap", "worth", "value"],
    "Comfort": ["comfortable", "comfort", "soft", "rough", "itchy"],
    "Appearance": ["look", "looks", "colour", "color", "design", "style"],
    "Packaging": ["packaging", "package", "box", "wrapped"],
    "Customer service": ["service", "refund", "return", "replacement", "support"],
}
THEME_PATTERNS = {
    theme: re.compile(r"\b(?:" + "|".join(re.escape(t) for t in terms) + r")\b")
    for theme, terms in THEMES.items()
}


@lru_cache(maxsize=1)
def get_model():
    """Load the saved model the first time it is needed (the newer model wins if both exist)."""
    for name in ("sentiment_model_v2.joblib", "sentiment_model.joblib"):
        if (MODEL_DIR / name).exists():
            return joblib.load(MODEL_DIR / name)
    raise FileNotFoundError("Sentiment model not found. Put sentiment_model.joblib in the models folder.")


def normalize_label(label):
    value = str(label).strip().lower()
    for prefix, name in (("pos", "Positive"), ("neg", "Negative"), ("neu", "Neutral")):
        if value.startswith(prefix):
            return name
    return str(label).title()


def _empty(index, dtype="float64"):
    return pd.Series(np.nan, index=index, dtype=dtype)


def rating_to_sentiment(ratings):
    """Read 0-1, 1-5 or 1-10 ratings. Returns (numbers, Positive/Neutral/Negative labels, score from -1 to 1)."""
    values = ratings if is_numeric_dtype(ratings) else clean_numeric(ratings)
    labels, score = _empty(values.index, "object"), _empty(values.index)
    known = values.dropna()
    if known.empty or known.min() < 0 or known.max() > 10:
        return values, labels, score

    high = known.max()
    if high <= 1:
        score, positive, negative = (values - 0.5) * 2, values >= 0.65, values <= 0.35
    elif high <= 5:
        score, positive, negative = (values - 3) / 2, values >= 4, values <= 2
    else:
        score, positive, negative = (values - 5.5) / 4.5, values >= 8, values <= 4

    ok = values.notna()
    labels[ok] = np.select([positive[ok], negative[ok]], ["Positive", "Negative"], default="Neutral")
    return values, labels, score


def analyze_reviews(data, text_column, rating_column=None):
    """Label every row that has review text. Rows without review text get no sentiment at all.

    With a usable rating, the final label combines the text prediction (60%) and the rating (40%).
    """
    out = data.reset_index(drop=True)
    texts = out[text_column].fillna("").astype(str).str.strip()
    has_text = ~texts.str.lower().isin(MISSING_TEXT)
    out = out[has_text].copy()
    texts = texts[has_text]
    if out.empty:
        return out.assign(Review_Text=[], Combined_Sentiment=[])

    model = get_model()
    probabilities = pd.DataFrame(
        model.predict_proba(texts.tolist()),
        columns=[normalize_label(c) for c in model.classes_], index=out.index,
    ).reindex(columns=LABELS, fill_value=0.0)
    text_label = probabilities.idxmax(axis=1)
    text_score = probabilities["Positive"] - probabilities["Negative"]

    if rating_column:
        ratings, rating_label, rating_score = rating_to_sentiment(out[rating_column])
    else:
        ratings, rating_label, rating_score = _empty(out.index), _empty(out.index, "object"), _empty(out.index)

    both = rating_score.notna()
    weighted = 0.6 * text_score + 0.4 * rating_score
    weighted_label = np.select([weighted >= 0.08, weighted <= -0.08], ["Positive", "Negative"], default="Neutral")
    agree = both & (text_label == rating_label)
    text_neutral = both & ~agree & (text_label == "Neutral")
    rating_neutral = both & ~agree & (rating_label == "Neutral")
    conflict = both & ~agree & ~text_neutral & ~rating_neutral

    conditions = [agree, text_neutral, rating_neutral, conflict]
    out["Review_Text"] = texts
    out["Predicted_Sentiment"] = text_label
    out["Sentiment_Confidence"] = (probabilities.max(axis=1) * 100).round(1)
    out["Rating_Clean"] = ratings
    out["Combined_Sentiment"] = np.select(
        conditions, [text_label, rating_label, text_label, weighted_label], default=text_label)
    out["Sentiment_Basis"] = np.select(
        conditions,
        ["Text and rating agree", "Rating decides (text neutral)", "Text decides (rating neutral)",
         "Text and rating differ (weighted)"],
        default="Review text")
    return out


def sentiment_counts(reviews):
    return reviews["Combined_Sentiment"].value_counts().reindex(LABELS, fill_value=0)


def theme_summary(reviews):
    """Reviews mentioning each theme, split by sentiment. Columns: Theme, Sentiment, Reviews."""
    text = reviews["Review_Text"].str.lower()
    rows = []
    for theme, pattern in THEME_PATTERNS.items():
        mentioned = text.str.contains(pattern, na=False)
        if mentioned.any():
            counts = reviews.loc[mentioned, "Combined_Sentiment"].value_counts()
            rows += [{"Theme": theme, "Sentiment": label, "Reviews": int(counts.get(label, 0))} for label in LABELS]
    return pd.DataFrame(rows, columns=["Theme", "Sentiment", "Reviews"])


def product_sentiment(reviews):
    """One row per product: sentiment counts, number of reviews, % negative and average rating."""
    rows = reviews.dropna(subset=["_product"])
    if rows.empty:
        return pd.DataFrame()
    table = pd.crosstab(rows["_product"], rows["Combined_Sentiment"]).reindex(columns=LABELS, fill_value=0)
    table["Reviews"] = table[LABELS].sum(axis=1)
    table["Negative %"] = table["Negative"] / table["Reviews"] * 100
    table["Average rating"] = rows.groupby("_product")["Rating_Clean"].mean()
    return table.rename_axis("Product").reset_index()
