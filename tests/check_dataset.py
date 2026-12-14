"""
Check ONE CSV file before training.
Usage:  python tests/check_dataset.py path/to/file.csv
It tells you which columns it will use and how many reviews are usable.
"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd  # noqa: E402
from src.analysis.column_detection import detect_columns, clean_numeric  # noqa: E402

if len(sys.argv) < 2:
    print("Usage: python tests/check_dataset.py path/to/file.csv")
    sys.exit(1)

path = Path(sys.argv[1])
df = pd.read_csv(path, encoding_errors="replace")
print(f"File: {path.name}  ({len(df):,} rows)")
print("Columns:", ", ".join(map(str, df.columns)))

detected = detect_columns(df)
text_col, rating_col = detected.get("review"), detected.get("rating")
print(f"\nReview text column: {text_col or 'NOT FOUND'}")
print(f"Rating column:      {rating_col or 'NOT FOUND'}")

if text_col and rating_col:
    stars = clean_numeric(df[rating_col])
    usable = df[stars.between(1, 5) & df[text_col].notna()]
    print(f"Usable reviews (1-5 stars with text): {len(usable):,}")
    print("Star counts:", stars.value_counts().sort_index().to_dict())
    print("\nThis file CAN be used for training.")
else:
    print("\nThis file CANNOT be used for training yet.")
    print("Rename the review column to 'review_text' and the rating column to 'rating'.")
