"""
Train the review sentiment model.

How it works (in plain words):
1. Reads every .csv file in the data/training folder.
2. Finds the review-text and rating columns automatically (same rules the app uses).
3. Turns each star rating into a label:
      1-2 stars -> Negative
      3 stars   -> Neutral
      4-5 stars -> Positive
4. Splits the data: 80% for training, 20% kept aside to test the model.
5. Trains the model, prints an accuracy report, and saves it to models/.

Run from the project folder:
      python tests/train_sentiment.py
Quick test on a small sample first:
      python tests/train_sentiment.py --max-rows 5000
"""

import argparse
import glob
import json
import sys
from datetime import datetime
from pathlib import Path

import joblib
import pandas as pd
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.feature_extraction.text import TfidfVectorizer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Reuse the same column detection the app uses, so training and the app agree.
from src.analysis.column_detection import detect_columns, clean_numeric  # noqa: E402

DATA_DIR = PROJECT_ROOT / "data" / "training"
MODELS_DIR = PROJECT_ROOT / "models"


def stars_to_label(stars):
    if stars <= 2:
        return "Negative"
    if stars == 3:
        return "Neutral"
    return "Positive"


def load_one_file(path):
    """Return a small table with columns: text, label, source. Skip files that are not usable."""
    try:
        raw = pd.read_csv(path)
    except UnicodeDecodeError:
        raw = pd.read_csv(path, encoding="latin-1")

    detected = detect_columns(raw)
    text_col = detected.get("review")
    rating_col = detected.get("rating")

    if text_col is None or rating_col is None:
        print(f"  SKIPPED {path.name}: needs both a review-text column and a rating column.")
        print(f"          Found review column: {text_col}, rating column: {rating_col}")
        return None

    stars = clean_numeric(raw[rating_col])
    text = raw[text_col].astype("string").str.strip()

    table = pd.DataFrame({"text": text, "stars": stars})
    # Only keep 1-5 star ratings; other scales would need a different rule.
    table = table[table["stars"].between(1, 5)]
    table = table.dropna(subset=["text"])
    table = table[table["text"].str.len() >= 3]
    table = table[~table["text"].str.lower().isin(["nan", "none", "null", "n/a", "na"])]

    table["label"] = table["stars"].apply(stars_to_label)
    table = table[["text", "label"]].copy()
    table["source"] = path.name
    print(f"  Loaded {path.name}: {len(table):,} usable reviews "
          f"(review column '{text_col}', rating column '{rating_col}')")
    return table


def build_pipeline():
    # Same style of model as the original: word and character TF-IDF + logistic regression.
    features = FeatureUnion([
        ("word_tfidf", TfidfVectorizer(max_features=40000, min_df=2, ngram_range=(1, 3), sublinear_tf=True)),
        ("char_tfidf", TfidfVectorizer(analyzer="char_wb", max_features=20000, min_df=2, ngram_range=(3, 5), sublinear_tf=True)),
    ])
    classifier = LogisticRegression(max_iter=1000, class_weight="balanced")
    return Pipeline([("features", features), ("classifier", classifier)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-rows", type=int, default=None, help="Use only N rows (for a quick test).")
    parser.add_argument("--output-name", default="sentiment_model_v2.joblib")
    args = parser.parse_args()

    csv_files = sorted(glob.glob(str(DATA_DIR / "*.csv")))
    if not csv_files:
        print(f"No CSV files found in {DATA_DIR}. Put your training CSV files there first.")
        return

    print("Step 1: Reading training files")
    tables = [t for t in (load_one_file(Path(f)) for f in csv_files) if t is not None]
    if not tables:
        print("No usable files. Check the column names (see the guide).")
        return

    data = pd.concat(tables, ignore_index=True)
    before = len(data)
    data = data.drop_duplicates(subset=["text", "label"])
    print(f"\nTotal reviews: {before:,}. After removing duplicates: {len(data):,}.")

    if args.max_rows:
        data = data.sample(n=min(args.max_rows, len(data)), random_state=42)
        print(f"Quick-test mode: using {len(data):,} reviews.")

    print("\nLabel counts:")
    print(data["label"].value_counts().to_string())

    print("\nStep 2: Splitting into training (80%) and test (20%) data")
    x_train, x_test, y_train, y_test = train_test_split(
        data["text"], data["label"], test_size=0.2, random_state=42, stratify=data["label"]
    )

    print("\nStep 3: Training (this can take a few minutes on the full data)")
    model = build_pipeline()
    model.fit(x_train, y_train)

    print("\nStep 4: Testing on reviews the model has never seen")
    predictions = model.predict(x_test)
    accuracy = accuracy_score(y_test, predictions)
    macro_f1 = f1_score(y_test, predictions, average="macro")
    report = classification_report(y_test, predictions, digits=3)
    print(report)
    print(f"Accuracy: {accuracy:.3f}")
    print(f"Macro F1 (treats all three classes equally): {macro_f1:.3f}")

    MODELS_DIR.mkdir(exist_ok=True)
    model_path = MODELS_DIR / args.output_name
    joblib.dump(model, model_path)

    metrics = {
        "model_file": args.output_name,
        "trained_on": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "training_files": [Path(f).name for f in csv_files],
        "reviews_used": int(len(data)),
        "train_size": int(len(x_train)),
        "test_size": int(len(x_test)),
        "accuracy": round(float(accuracy), 4),
        "macro_f1": round(float(macro_f1), 4),
        "label_source": "Star rating: 1-2 Negative, 3 Neutral, 4-5 Positive",
        "python_libraries": {"scikit-learn": sklearn.__version__, "pandas": pd.__version__},
    }
    metrics_path = MODELS_DIR / args.output_name.replace(".joblib", "_metrics.json")
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print(f"\nSaved model:   {model_path}")
    print(f"Saved metrics: {metrics_path}")
    print("Done. Your old model was NOT changed.")


if __name__ == "__main__":
    main()
