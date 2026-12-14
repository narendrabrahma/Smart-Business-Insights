"""Prepare an uploaded sales file and calculate the numbers shown in the app."""
import numpy as np
import pandas as pd

from src.analysis.column_detection import (
    clean_numeric, detect_columns, normalize, valid_text_column, validate_date_column,
)

TEXT_FIELDS = ("product", "category", "region", "customer", "order", "review")
NUMBER_FIELDS = ("quantity", "price", "revenue", "rating", "discount", "cost")
MEASURE_COLUMNS = {"sales": "_revenue", "units": "_quantity"}


def _numbers(df, column):
    """Cleaned numbers for a column, or None when it has no readable values."""
    if column is None:
        return None
    values = clean_numeric(df[column])
    return values if values.notna().any() else None


def prepare_sales_data(data):
    """Return (table with helper columns, detected columns, usable fields, notes about sales values)."""
    df = data.loc[:, ~data.columns.duplicated()].copy()
    detected = detect_columns(df)
    valid = {}

    dates, valid["date"] = validate_date_column(df, detected["date"])
    df["_date"] = dates if valid["date"] else pd.NaT

    for field in TEXT_FIELDS:
        column = detected[field]
        valid[field] = valid_text_column(df, column)
        df[f"_{field}"] = df[column].astype("string").str.strip() if valid[field] else pd.NA

    for field in NUMBER_FIELDS:
        values = _numbers(df, detected[field])
        valid[field] = values is not None
        df[f"_{field}"] = values if values is not None else np.nan

    # Sales value: use the sales column, else price x quantity, else (unconfirmed) price alone.
    if valid["revenue"]:
        source = "uploaded"
    elif valid["price"] and valid["quantity"]:
        df["_revenue"] = df["_price"] * df["_quantity"]
        source = "calculated"
    elif valid["price"]:
        df["_revenue"] = df["_price"]
        source = "price_only"
    else:
        source = "none"

    meta = {"revenue_source": source, "has_sales_value": source != "none", "has_profit": False, "cost_basis": None}

    # Profit is only worked out when the file has a cost column and a trustworthy sales value. Never guessed.
    if valid["cost"] and source in ("uploaded", "calculated"):
        name = normalize(detected["cost"])
        is_total = name.startswith("total") or name == "cogs"
        if valid["quantity"] and not is_total:
            df["_cost_total"], meta["cost_basis"] = df["_cost"] * df["_quantity"], "per unit"
        else:
            df["_cost_total"], meta["cost_basis"] = df["_cost"], "per row"
        df["_profit"] = df["_revenue"] - df["_cost_total"]
        meta["has_profit"] = bool(df["_profit"].notna().any())
    return df, detected, valid, meta


def measure_keys(valid, meta):
    keys = []
    if meta["has_sales_value"]:
        keys.append("sales")
    if valid["quantity"]:
        keys.append("units")
    return keys or ["records"]


def measure_label(key, meta):
    if key == "sales":
        return "Price total" if meta["revenue_source"] == "price_only" else "Sales"
    return {"units": "Units sold", "records": "Records"}[key]


def has_sales_data(df, valid, meta):
    return meta["has_sales_value"] or valid["quantity"] or valid["order"] or valid["product"]


def compute_kpis(df, valid, meta):
    """Headline numbers. Each item: label, value, kind ('amount' or 'count') and an optional note."""
    kpis = []
    if meta["has_sales_value"]:
        kpis.append({"label": measure_label("sales", meta), "value": df["_revenue"].sum(), "kind": "amount",
                     "note": {"calculated": "Price × quantity",
                              "price_only": "Not confirmed sales"}.get(meta["revenue_source"])})
        if valid["order"]:
            with_order = df.dropna(subset=["_order", "_revenue"])
            orders = with_order["_order"].nunique()
            if orders:
                kpis.append({"label": "Average order value", "value": with_order["_revenue"].sum() / orders,
                             "kind": "amount", "note": "Total sales ÷ orders"})
        else:
            kpis.append({"label": "Average per record", "value": df["_revenue"].mean(), "kind": "amount",
                         "note": "No order ID found"})
        if meta.get("has_profit"):
            rows = df.dropna(subset=["_profit", "_revenue"])
            profit = rows["_profit"].sum()
            kpis.append({"label": "Profit", "value": profit, "kind": "amount", "note": "Sales minus cost"})
    if valid["quantity"]:
        kpis.append({"label": "Units sold", "value": df["_quantity"].sum(), "kind": "count"})
    if valid["order"]:
        kpis.append({"label": "Orders", "value": df["_order"].dropna().nunique(), "kind": "count"})
    if valid["customer"]:
        kpis.append({"label": "Customers", "value": df["_customer"].dropna().nunique(), "kind": "count"})
    kpis.append({"label": "Records", "value": len(df), "kind": "count"})
    return kpis


def discount_summary(df, valid):
    if not valid["discount"]:
        return None
    values = df["_discount"].dropna()
    return {"average": values.mean(), "total": values.sum()}


def group_measure(df, by, measure, limit=None, ascending=False):
    """Total of a measure for each value of `by`. Returns Name, Value and Share (% of all groups)."""
    part = df.dropna(subset=[by])
    if measure == "records":
        totals = part.groupby(by).size()
    else:
        column = MEASURE_COLUMNS[measure]
        totals = part.dropna(subset=[column]).groupby(by)[column].sum()
    grand_total = totals.clip(lower=0).sum()   # refunds (negative totals) must not push a share above 100%
    totals = totals.sort_values(ascending=ascending)
    if limit:
        totals = totals.head(limit)
    result = totals.rename("Value").rename_axis("Name").reset_index()
    result["Share"] = result["Value"].clip(lower=0) / grand_total * 100 if grand_total else 0.0
    return result


def time_series(df, measure, frequency="Month"):
    """Measure per Month, Week or Day. Periods with no sales count as zero."""
    rule = {"Month": "MS", "Week": "W", "Day": "D"}[frequency]
    part = df.dropna(subset=["_date"]).set_index("_date")
    if measure == "records":
        series = part.resample(rule).size()
    else:
        column = MEASURE_COLUMNS[measure]
        series = part[column].dropna().resample(rule).sum()
    return series.rename("Value").rename_axis("Period").reset_index()


# ---------- Period comparison and small trend lines for the headline cards ----------
def period_windows(df):
    """First half against the next half of the active date span. Returns None when under 14 days."""
    dates = df["_date"].dropna()
    if dates.empty:
        return None
    start, end = dates.min().normalize(), dates.max().normalize()
    span = (end - start).days + 1
    if span < 14:
        return None
    half = span // 2
    prev_end = start + pd.Timedelta(days=half - 1)
    cur_start = prev_end + pd.Timedelta(days=1)
    cur_days = max(1, (end - cur_start).days + 1)
    return {
        "cur": (cur_start, end),
        "prev": (start, prev_end),
        "days": cur_days,
        "label": "first vs next half",
        "text": f"{start:%d %b %Y}–{prev_end:%d %b %Y} vs {cur_start:%d %b %Y}–{end:%d %b %Y}",
    }


def build_comparison_window(df, mode: str = "first_half", prev_bounds=None, cur_bounds=None):
    """Build a period comparison window for First-vs-Next half or Manual date ranges."""
    dates = df["_date"].dropna() if "_date" in df else pd.Series(dtype="datetime64[ns]")
    if dates.empty:
        return None
    start, end = dates.min().normalize(), dates.max().normalize()
    span = (end - start).days + 1

    if mode == "manual" and prev_bounds and cur_bounds:
        p0, p1 = pd.Timestamp(prev_bounds[0]).normalize(), pd.Timestamp(prev_bounds[1]).normalize()
        c0, c1 = pd.Timestamp(cur_bounds[0]).normalize(), pd.Timestamp(cur_bounds[1]).normalize()
        if p0 > p1 or c0 > c1:
            return None
        return {
            "cur": (c0, c1),
            "prev": (p0, p1),
            "days": max(1, (c1 - c0).days + 1),
            "label": "custom period",
            "text": f"{p0:%d %b %Y}–{p1:%d %b %Y} vs {c0:%d %b %Y}–{c1:%d %b %Y}",
        }

    if span < 2:
        return None

    # Default (first_half): split active span cleanly into baseline first half vs next half
    half = span // 2
    prev_end = start + pd.Timedelta(days=max(0, half - 1))
    cur_start = prev_end + pd.Timedelta(days=1)
    return {
        "cur": (cur_start, end),
        "prev": (start, prev_end),
        "days": max(1, (end - cur_start).days + 1),
        "label": "first vs next half",
        "text": f"{start:%d %b %Y}–{prev_end:%d %b %Y} vs {cur_start:%d %b %Y}–{end:%d %b %Y}",
    }


def slice_period(df, bounds):
    start, end = bounds
    return df[(df["_date"] >= start) & (df["_date"] < end + pd.Timedelta(days=1))]


def kpi_deltas(df, valid, meta):
    """{KPI label: % change} between the latest period and the one before it. Empty when not comparable."""
    win = period_windows(df) if valid["date"] else None
    if not win:
        return {}
    now = {k["label"]: k["value"] for k in compute_kpis(slice_period(df, win["cur"]), valid, meta)}
    before = {k["label"]: k["value"] for k in compute_kpis(slice_period(df, win["prev"]), valid, meta)}
    deltas = {}
    for label, value in now.items():
        old = before.get(label)
        if label != "Records" and old not in (None, 0) and not pd.isna(old) and not pd.isna(value):
            deltas[label] = (value - old) / abs(old) * 100
    return deltas


def kpi_trend(df, label, valid):
    """Monthly values behind a headline card, for its small trend line (None when not available)."""
    if not valid["date"]:
        return None
    part = df.dropna(subset=["_date"]).set_index("_date")
    if label in ("Sales", "Price total"):
        series = part["_revenue"].dropna().resample("MS").sum()
    elif label == "Profit" and "_profit" in part:
        series = part["_profit"].dropna().resample("MS").sum()
    elif label == "Units sold":
        series = part["_quantity"].dropna().resample("MS").sum()
    elif label == "Orders":
        series = part["_order"].dropna().groupby(pd.Grouper(freq="MS")).nunique()
    elif label == "Records":
        series = part.resample("MS").size()
    else:
        return None
    return series.tolist() if len(series) >= 3 else None
