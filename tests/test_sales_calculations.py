"""Checks for the sales and sentiment calculations. Run:  python -m pytest tests   (or: python tests/test_sales_calculations.py)"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.analysis import sentiment_analysis as sentiment  # noqa: E402
from src.analysis.column_detection import clean_numeric, detect_columns  # noqa: E402
from src.analysis.pipeline import run_analysis  # noqa: E402
from src.analysis.sales_analysis import group_measure, time_series  # noqa: E402


class FakeModel:
    """Stands in for the saved model: 'good' is positive, 'bad' is negative, anything else neutral."""
    classes_ = np.array(["Negative", "Neutral", "Positive"])

    def predict_proba(self, texts):
        return np.array([[0.05, 0.05, 0.9] if "good" in t else [0.9, 0.05, 0.05] if "bad" in t
                         else [0.1, 0.8, 0.1] for t in texts])


def _orders():
    return pd.DataFrame({
        "Order ID": ["a", "a", "b", "c"], "Order Date": ["2024-01-05", "2024-01-20", "2024-03-01", "2024-03-09"],
        "Product": ["X", "Y", "X", "Z"], "Quantity": [1, 2, 3, 1], "Price": [100, 200, 50, 10],
    })


def test_average_order_value_is_total_sales_divided_by_orders():
    a = run_analysis(_orders(), "t.csv")
    sales = {k["label"]: k["value"] for k in a.kpis}
    assert sales["Sales"] == 100 + 400 + 150 + 10
    assert sales["Average order value"] == 660 / 3      # 3 orders, not 4 rows
    assert sales["Orders"] == 3


def test_price_only_is_flagged_as_not_confirmed_sales():
    a = run_analysis(_orders()[["Product", "Price"]], "t.csv")
    assert a.meta["revenue_source"] == "price_only"
    assert a.kpis[0]["label"] == "Price total"


def test_refunds_never_push_a_share_above_100_percent():
    df = pd.DataFrame({"Product": ["A", "A", "B"], "Sales": [100, -30, 50]})
    shares = group_measure(run_analysis(df, "t.csv").df, "_product", "sales")["Share"]
    assert shares.max() <= 100 and shares.min() >= 0


def test_months_without_sales_count_as_zero():
    series = time_series(run_analysis(_orders(), "t.csv").df, "sales", "Month")
    assert series["Value"].tolist() == [500, 0, 160]


def test_numbers_are_cleaned():
    cleaned = clean_numeric(pd.Series(["₹1,200", "(50)", "N/A", "$5"]))
    assert cleaned.iloc[0] == 1200 and cleaned.iloc[1] == -50 and pd.isna(cleaned.iloc[2]) and cleaned.iloc[3] == 5


def test_one_column_is_never_used_for_two_fields():
    found = detect_columns(pd.DataFrame(columns=["Date", "Review Date", "Sales"]))
    assert found["date"] == "Date" and found["revenue"] == "Sales"


def test_rating_scales():
    for ratings, expected in ((["0", "5"], ["Negative", "Positive"]), ([1, 10], ["Negative", "Positive"]),
                              ([0.1, 0.9], ["Negative", "Positive"])):
        _, labels, _ = sentiment.rating_to_sentiment(pd.Series(ratings))
        assert labels.tolist() == expected


def test_no_review_text_means_no_sentiment():
    df = _orders().assign(Rating=[5, 1, 4, 2])          # ratings but no review text
    a = run_analysis(df, "t.csv")
    assert a.reviews is None and a.review_error is None
    assert run_analysis(_orders(), "t.csv").reviews is None


def test_rows_without_review_text_get_no_sentiment():
    sentiment.get_model = lambda: FakeModel()
    df = pd.DataFrame({"Review": ["good one", "", "bad one", "fine", None], "Rating": [5, 5, 1, 4, 2]})
    reviews = run_analysis(df, "t.csv").reviews
    assert len(reviews) == 3                             # the two rows without text are left out
    assert reviews["Combined_Sentiment"].tolist() == ["Positive", "Negative", "Positive"]
    assert reviews["Sentiment_Basis"].tolist()[2] == "Rating decides (text neutral)"


# ---------- Phase 2: profit ----------
def _with_cost(cost_name="Unit Cost"):
    return pd.DataFrame({"Product": ["A", "A", "B"], "Quantity": [2, 1, 4], "Price": [100, 100, 50], cost_name: [60, 60, 45]})


def test_profit_uses_unit_cost_times_quantity():
    a = run_analysis(_with_cost(), "t.csv")
    kpi = {k["label"]: k["value"] for k in a.kpis}
    assert kpi["Sales"] == 200 + 100 + 200
    assert kpi["Profit"] == (200 - 120) + (100 - 60) + (200 - 180)       # 140
    assert "Profit margin" not in kpi


def test_total_cost_column_is_not_multiplied_by_quantity():
    a = run_analysis(_with_cost("Total Cost"), "t.csv")
    assert a.meta["cost_basis"] == "per row"
    assert {k["label"]: k["value"] for k in a.kpis}["Profit"] == 500 - (60 + 60 + 45)


def test_no_cost_column_means_no_profit_at_all():
    a = run_analysis(_with_cost().drop(columns="Unit Cost"), "t.csv")
    assert not a.meta["has_profit"] and "Profit" not in [k["label"] for k in a.kpis]


def test_loss_making_products_are_flagged():
    from src.analysis.profit import loss_making, profit_by
    df = pd.DataFrame({"Product": ["A", "B"], "Quantity": [2, 2], "Price": [100, 40], "Unit Cost": [60, 55]})
    a = run_analysis(df, "t.csv")
    table = profit_by(a.df, "_product")
    assert loss_making(table)["Name"].tolist() == ["B"]                   # B cost (110) exceeds sales (80)


# ---------- Recommendations and filters ----------
def test_filters_recalculate_everything():
    from src.analysis.pipeline import filter_analysis
    df = pd.DataFrame({"Product": ["A", "B", "C"], "Category": ["Toys", "Toys", "Food"], "Sales": [10, 20, 100]})
    a = filter_analysis(run_analysis(df, "t.csv"), categories=["Toys"])
    assert {k["label"]: k["value"] for k in a.kpis}["Sales"] == 30 and len(a.df) == 2


def test_camelcase_sales_headers_are_detected():
    from src.analysis.column_detection import detect_columns
    df = pd.DataFrame({
        "OrderDate": ["2024-01-05", "2024-02-10"],
        "Region": ["East", "North"],
        "Product": ["Laptop", "Desk"],
        "Quantity": [2, 3],
        "UnitPrice": [500.0, 200.0],
        "TotalPrice": [900.0, 600.0],
        "OrderID": ["ORD1", "ORD2"],
        "CustomerName": ["Cust 1", "Cust 2"],
    })
    det = detect_columns(df)
    assert det["date"] == "OrderDate"
    assert det["price"] == "UnitPrice"
    assert det["revenue"] == "TotalPrice"
    assert det["order"] == "OrderID"
    assert det["customer"] == "CustomerName"
    a = run_analysis(df, "camel.csv")
    assert a.has_sales_data and a.meta["revenue_source"] == "uploaded"
    assert {k["label"]: k["value"] for k in a.kpis}["Sales"] == 1500.0


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("passed", test.__name__)
    print(f"{len(tests)} tests passed")
