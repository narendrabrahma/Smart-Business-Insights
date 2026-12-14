"""Find and validate the columns in an uploaded file. Column names differ from file to file."""
import re

import pandas as pd

FIELD_LABELS = {
    "date": "Order date", "product": "Product", "category": "Category", "quantity": "Quantity",
    "revenue": "Sales amount", "price": "Price", "order": "Order ID", "customer": "Customer",
    "region": "Region", "discount": "Discount", "cost": "Cost", "review": "Review text", "rating": "Rating",
}

# field: (names that must match exactly, names that may appear inside a longer column name)
FIELD_RULES = {
    "date": (["order_date", "purchase_date", "transaction_date", "sales_date", "invoice_date", "date",
              "datetime", "timestamp", "review_date", "review_time"], []),
    "product": (["product_name", "item_name", "product_id", "product", "item", "sku", "clothing_id",
                 "asin", "product_asin", "product_title", "item_description", "product_description",
                 "description", "stock_code", "stockcode"], ["product_name", "product_id"]),
    "category": (["product_category", "category_name", "category", "department", "department_name",
                  "class_name", "division_name"], ["category", "department", "class_name"]),
    "quantity": (["quantity_sold", "units_sold", "order_quantity", "qty", "quantity", "units"], []),
    "revenue": (["total_revenue", "sales_amount", "total_sales", "order_total", "total_amount", "line_total",
                 "total_price", "net_sales", "net_amount", "gross_sales", "gross_amount",
                 "revenue", "sales", "amount", "order_value", "subtotal"], []),
    "price": (["unit_price", "selling_price", "product_price", "price_per_unit", "price"], []),
    "order": (["order_id", "transaction_id", "invoice_id", "purchase_id",
               "invoice_no", "invoiceno", "order_no", "orderno", "invoice"], []),
    "customer": (["customer_id", "client_id", "buyer_id", "customer_name",
                  "customerid", "clientid", "buyerid", "customer_no"], []),
    "region": (["region", "location", "state", "city", "country", "area"], []),
    "discount": (["discount_amount", "discount", "discount_value"], []),
    "cost": (["unit_cost", "cost_price", "cost_per_unit", "product_cost", "purchase_price", "total_cost", "cogs", "cost"], []),
    "review": (["review_text", "review_body", "customer_review", "product_review", "review", "reviews",
                "review_content", "review_description", "text_review", "review_comment", "feedback_text",
                "feedback", "comment", "comments", "content"],
               ["review_text", "review_body", "customer_review", "product_review", "review_content",
                "review_description", "feedback_text"]),
    "rating": (["customer_rating", "product_rating", "star_rating", "rating", "ratings", "stars", "score"], []),
}

MISSING_TEXT = {"", "nan", "none", "null", "n/a", "na"}


def normalize(name):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name).strip())
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def find_column(columns, exact_names, partial_names=(), skip=()):
    normalized = {c: normalize(c) for c in columns if c not in skip}
    for name in exact_names:
        for column, value in normalized.items():
            if value == name:
                return column
    for name in partial_names:
        for column, value in normalized.items():
            if name in value:
                return column
    return None


def detect_columns(df):
    """Return {field: column name or None}. A column is never used for two fields."""
    columns = list(df.columns)
    detected, used = {}, set()
    for field, (exact, partial) in FIELD_RULES.items():
        column = find_column(columns, exact, partial, skip=used)
        detected[field] = column
        if column is not None:
            used.add(column)
    return detected


def clean_numeric(series):
    """Turn text like '₹1,200', '$5' or '(50)' into numbers. Anything unreadable becomes NaN."""
    text = series.astype("string").str.strip()
    text = text.str.replace(",", "", regex=False).str.replace(r"[₹$€£]", "", regex=True)
    text = text.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    return pd.to_numeric(text, errors="coerce")


def valid_text_column(df, column):
    if column is None or column not in df.columns:
        return False
    text = df[column].astype("string").str.strip()
    return bool((text.notna() & ~text.str.lower().isin(MISSING_TEXT)).any())


def validate_date_column(df, column):
    """Return (parsed dates, True) when the column holds real dates between 1900 and 2100."""
    if column is None or column not in df.columns:
        return None, False
    text = df[column].astype("string").str.strip()
    text = text.mask(text.str.lower().isin(MISSING_TEXT | {"######", "########", "nat", "-"}))
    parsed = pd.to_datetime(text, errors="coerce")
    if parsed.notna().sum() < 0.9 * text.notna().sum():
        parsed = pd.to_datetime(text, errors="coerce", format="mixed")
    parsed = parsed.where(parsed.dt.year.between(1900, 2100))
    return parsed, bool(parsed.notna().any())
