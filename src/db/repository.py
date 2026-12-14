"""Local SQLite repository for Smart E-Commerce Insights.

Rules every function here follows:
  * It only ever touches the SIGNED-IN account's business (see src/db/context.py). Passing someone else's
    import_id simply finds nothing.
  * Every value goes into the SQL as a ? parameter, never pasted into the text.
  * Deleting is two steps. delete_import() moves a dataset to the Recycle bin (restore_import() brings it back).
    purge_import(), empty_recycle_bin(), clear_all_business_data() and replacing data on restore all need the
    account PIN, which is checked here, so no screen can forget to ask for it.
"""
import hashlib
import json
import math
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

from src.analysis.sentiment_analysis import THEME_PATTERNS
from src.db.auth import InvalidPin, verify_pin
from src.db.config import DBConfig
from src.db.connection import db_cursor, get_connection
from src.db.context import NotSignedIn, get_current_user_id

BATCH_SIZE = 10_000
_BAD_TEXT = {"nan", "none", "null", "<na>", "nat", "n/a", "na"}
RECOMMENDATION_STATUSES = ("Pending", "In Progress", "Implemented", "Dismissed")
PRIORITY_ORDER_SQL = "CASE r.priority WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END"


# ---------- Serialization & value-cleaning helpers ----------

def compute_bytes_hash(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def compute_dataframe_hash(df: pd.DataFrame) -> str:
    """Deterministic SHA-256 hash when raw file bytes are unavailable (e.g. sample dataset)."""
    payload = df.to_csv(index=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        if pd.isna(value):
            return None
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        num = float(value)
        return None if (math.isnan(num) or math.isinf(num)) else num
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, np.bool_):
        return bool(value)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _to_json_str(payload: Any) -> str:
    if isinstance(payload, dict):
        cleaned = {str(k): _clean_json_value(v) for k, v in payload.items()}
    elif isinstance(payload, list):
        cleaned = [
            _clean_json_value(v) if not isinstance(v, dict) else {str(k): _clean_json_value(val) for k, val in v.items()}
            for v in payload
        ]
    else:
        cleaned = _clean_json_value(payload)
    return json.dumps(cleaned, ensure_ascii=False, allow_nan=False, default=str)


def _to_sql_decimal(value: Any, decimals: int = 4) -> float | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return round(num, decimals)


def _to_sql_str(value: Any, max_len: int | None = None) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "<na>", "nat", "n/a", "na"}:
        return None
    return text[:max_len] if max_len else text


def _to_sql_date(value: Any) -> str | None:
    """Dates are stored as ISO text (YYYY-MM-DD), which SQLite sorts and compares correctly."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return None


def _parse_json_field(raw: Any, default: Any = None):
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return default
    return default if parsed is None else parsed


def _extract_themes(review_text: str) -> list[str]:
    lower = review_text.lower()
    return [theme for theme, pattern in THEME_PATTERNS.items() if pattern.search(lower)]


def _fast_str_col(df: pd.DataFrame, col_name: str, max_len: int | None, n: int) -> list[str | None]:
    if col_name not in df.columns:
        return [None] * n
    s = df[col_name]
    vals = s.tolist()
    isna = s.isna().tolist()
    out: list[str | None] = [None] * n
    for i in range(n):
        if isna[i]:
            continue
        v = vals[i]
        if v is None:
            continue
        text = str(v).strip()
        if not text or text.lower() in _BAD_TEXT:
            continue
        out[i] = text[:max_len] if max_len else text
    return out


def _fast_dec_col(df: pd.DataFrame, col_name: str, decimals: int, n: int) -> list[float | None]:
    if col_name not in df.columns:
        return [None] * n
    arr = pd.to_numeric(df[col_name], errors="coerce").to_numpy(dtype=np.float64, copy=False)
    isfinite = math.isfinite
    return [round(float(x), decimals) if isfinite(x) else None for x in arr.tolist()]


def _fast_date_col(df: pd.DataFrame, col_name: str, n: int) -> list[str | None]:
    if col_name not in df.columns:
        return [None] * n
    s = df[col_name]
    if pd.api.types.is_datetime64_any_dtype(s):
        mask = s.notna().tolist()
        strs = s.dt.strftime("%Y-%m-%d").tolist()
        return [strs[i] if mask[i] else None for i in range(n)]
    return [_to_sql_date(v) for v in s.tolist()]


def _fast_raw_json_list(df: pd.DataFrame, present: list[str], n: int) -> list[str]:
    if not present:
        return ["{}"] * n
    sub = df[present]
    out: list[str] = []
    chunk = 25_000
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        part = sub.iloc[start:end]
        try:
            lines = part.to_json(orient="records", date_format="iso", lines=True).splitlines()
            if len(lines) == (end - start):
                out.extend(lines)
                continue
        except Exception:
            pass
        out.extend(_to_json_str(r) for r in part.to_dict(orient="records"))
    return out


def _classify_dataset_type(analysis) -> str:
    has_sales = bool(analysis.has_sales_data)
    has_reviews = bool(analysis.reviews is not None and not analysis.reviews.empty)
    if has_sales and has_reviews:
        return "combined"
    if has_sales:
        return "sales"
    if has_reviews or analysis.valid.get("review"):
        return "reviews"
    return "other"


# ---------- Who owns what ----------

def _user_id() -> int:
    uid = get_current_user_id()
    if uid is None:
        raise NotSignedIn("Sign in to use your saved data.")
    return uid


def _business_id(cur) -> int:
    """The signed-in account's business. Read-only: raises when the account has no business row."""
    uid = _user_id()
    cur.execute("SELECT business_id FROM business_profile WHERE user_id = ?", (uid,))
    row = cur.fetchone()
    if not row:
        raise NotSignedIn("This account has no business profile. Sign out and sign in again.")
    return row["business_id"]


def _ensure_business(cur) -> int:
    """Like _business_id but creates a default profile when missing (caller must commit)."""
    uid = _user_id()
    cur.execute("SELECT business_id FROM business_profile WHERE user_id = ?", (uid,))
    row = cur.fetchone()
    if row:
        return row["business_id"]
    cur.execute(
        "INSERT INTO business_profile (user_id, business_name, business_type, currency) VALUES (?, ?, ?, ?)",
        (uid, "My Store", "Retail / E-Commerce", "₹"),
    )
    return cur.lastrowid


def _require_pin(pin: str | None) -> None:
    """Re-check the PIN of the signed-in account before anything destructive."""
    if not pin:
        raise InvalidPin("Enter your PIN to confirm.")
    verify_pin(_user_id(), pin)


def log_activity(cur, business_id: int, category: str, summary: str, details: dict | None = None) -> None:
    """Append an entry to the workspace activity audit log."""
    cur.execute(
        "INSERT INTO activity_history (business_id, category, summary, details_json, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (business_id, str(category)[:40], str(summary)[:500], _to_json_str(details) if details is not None else None, _now_text()),
    )


def get_manual_ledger_import_id(cur, business_id: int) -> int:
    """Ensure and return the single hidden anchor import row used by manually entered ledger records."""
    row = cur.execute(
        "SELECT import_id FROM data_imports WHERE business_id = ? AND import_status = 'manual_ledger' LIMIT 1",
        (business_id,),
    ).fetchone()
    if row:
        return int(row["import_id"])
    cur.execute(
        """
        INSERT INTO data_imports (
            business_id, file_name, file_type, dataset_type, uploaded_at,
            total_rows, imported_rows, failed_rows, import_status, file_hash,
            source_columns_json, detected_columns_json, meta_json
        )
        VALUES (?, '__manual_ledger__', 'manual', 'combined', ?, 0, 0, 0, 'manual_ledger', ?, ?, ?, ?)
        """,
        (
            business_id,
            _now_text(),
            f"manual_ledger_{business_id}",
            _to_json_str(["Order Date", "Order ID", "Product", "Category", "Quantity", "Unit Price", "Discount", "Sales", "Customer ID", "Payment Method", "Notes"]),
            _to_json_str({}),
            _to_json_str({"is_manual_ledger": True}),
        ),
    )
    return int(cur.lastrowid)


def _owned_import(cur, import_id: int, deleted: bool | None = False) -> dict | None:
    """The import row when it belongs to the signed-in business. deleted: False=active, True=bin, None=either."""
    bid = _business_id(cur)
    sql = "SELECT * FROM data_imports WHERE import_id = ? AND business_id = ?"
    if deleted is False:
        sql += " AND deleted_at IS NULL"
    elif deleted is True:
        sql += " AND deleted_at IS NOT NULL"
    cur.execute(sql, (import_id, bid))
    return cur.fetchone()


# ---------- Business Profile ----------

_PROFILE_COLS = "business_id, business_name, business_type, currency, location, created_at, updated_at"


def get_active_business_profile(config: DBConfig | None = None) -> dict | None:
    if get_current_user_id() is None:
        return None
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        cur.execute(f"SELECT {_PROFILE_COLS} FROM business_profile WHERE business_id = ?", (bid,))
        return cur.fetchone()


def save_business_profile(
    business_name: str,
    business_type: str,
    currency: str,
    location: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    name = (business_name or "").strip() or "My Store"
    btype = (business_type or "").strip() or "Retail / E-Commerce"
    curr = (currency or "").strip() or "₹"
    loc = _to_sql_str(location, max_len=255)

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        cur.execute(
            "UPDATE business_profile SET business_name = ?, business_type = ?, currency = ?, location = ?, "
            "updated_at = ? WHERE business_id = ?",
            (name[:255], btype[:120], curr[:16], loc, _now_text(), bid),
        )
        cur.execute(f"SELECT {_PROFILE_COLS} FROM business_profile WHERE business_id = ?", (bid,))
        return cur.fetchone()


# ---------- Imports & Persistence ----------

def find_import_by_hash(file_hash: str, config: DBConfig | None = None) -> dict | None:
    """An active (not deleted) import of exactly this file, if the account already has one."""
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            """
            SELECT import_id, business_id, file_name, file_type, dataset_type, uploaded_at,
                   total_rows, imported_rows, failed_rows, import_status, file_hash,
                   period_start, period_end
            FROM data_imports
            WHERE business_id = ? AND file_hash = ? AND deleted_at IS NULL
              AND import_status IN ('completed', 'partial')
            ORDER BY uploaded_at DESC, import_id DESC
            LIMIT 1
            """,
            (bid, file_hash),
        )
        return cur.fetchone()


_LIST_IMPORTS_SQL = """
    SELECT
        di.import_id, di.business_id, di.file_name, di.file_type, di.dataset_type,
        di.uploaded_at, di.deleted_at, di.total_rows, di.imported_rows, di.failed_rows,
        di.import_status, di.error_message, di.file_hash, di.period_start, di.period_end,
        di.meta_json,
        sn.summary_stats_json,
        (SELECT COUNT(*) FROM recommendations rc WHERE rc.import_id = di.import_id) AS recommendation_count,
        (SELECT COUNT(*) FROM recommendations rc WHERE rc.import_id = di.import_id AND rc.status = 'Implemented') AS implemented_count
    FROM data_imports di
    LEFT JOIN analysis_snapshots sn
        ON sn.snapshot_id = (
            SELECT MAX(s2.snapshot_id) FROM analysis_snapshots s2 WHERE s2.import_id = di.import_id
        )
    WHERE di.business_id = ? AND di.deleted_at IS {deleted} AND di.import_status != 'manual_ledger'
    ORDER BY {order}
"""


def _list(deleted: bool, config) -> list[dict]:
    sql = _LIST_IMPORTS_SQL.format(
        deleted="NOT NULL" if deleted else "NULL",
        order="di.deleted_at DESC, di.import_id DESC" if deleted else "di.uploaded_at DESC, di.import_id DESC",
    )
    with db_cursor(config=config) as (_, cur):
        cur.execute(sql, (_business_id(cur),))
        rows = cur.fetchall()
        missing_ids = []
        for r in rows:
            stats = _parse_json_field(r.pop("summary_stats_json", None), {})
            if isinstance(stats, dict) and "sales_row_count" in stats:
                r["sales_row_count"] = int(stats.get("sales_row_count") or 0)
                r["total_revenue"] = float(stats.get("total_revenue") or 0.0)
                r["total_profit"] = float(stats.get("total_profit") or 0.0)
                r["review_row_count"] = int(stats.get("review_row_count") or 0)
            else:
                missing_ids.append(r["import_id"])
            r["meta_json"] = _parse_json_field(r.get("meta_json"), {})

        # Fallback only for rows lacking snapshot rollup fields (never scans full tables on normal imports).
        if missing_ids:
            marks = ", ".join(["?"] * len(missing_ids))
            cur.execute(
                f"SELECT import_id, COUNT(*) AS sales_count, COALESCE(SUM(revenue), 0) AS total_revenue, "
                f"COALESCE(SUM(profit), 0) AS total_profit FROM sales_records WHERE import_id IN ({marks}) GROUP BY import_id",
                missing_ids,
            )
            sr_map = {item["import_id"]: item for item in cur.fetchall()}
            cur.execute(
                f"SELECT import_id, COUNT(*) AS review_count FROM customer_reviews WHERE import_id IN ({marks}) GROUP BY import_id",
                missing_ids,
            )
            cr_map = {item["import_id"]: item for item in cur.fetchall()}
            for r in rows:
                if r["import_id"] in missing_ids:
                    sr = sr_map.get(r["import_id"], {})
                    cr = cr_map.get(r["import_id"], {})
                    r["sales_row_count"] = int(sr.get("sales_count") or 0)
                    r["total_revenue"] = float(sr.get("total_revenue") or 0.0)
                    r["total_profit"] = float(sr.get("total_profit") or 0.0)
                    r["review_row_count"] = int(cr.get("review_count") or 0)
    return rows


def list_imports(config: DBConfig | None = None) -> list[dict]:
    """Active datasets of the signed-in account, newest first."""
    return _list(False, config)


def list_deleted_imports(config: DBConfig | None = None) -> list[dict]:
    """Datasets in the Recycle bin, most recently deleted first."""
    return _list(True, config)


def get_import(import_id: int, config: DBConfig | None = None) -> dict | None:
    with db_cursor(config=config) as (_, cur):
        row = _owned_import(cur, import_id)
        if row:
            row["source_columns_json"] = _parse_json_field(row.get("source_columns_json"), [])
            row["detected_columns_json"] = _parse_json_field(row.get("detected_columns_json"), {})
            row["meta_json"] = _parse_json_field(row.get("meta_json"), {})
        return row


def delete_import(import_id: int, pin: str, config: DBConfig | None = None) -> bool:
    """Move a dataset to the Recycle bin. Needs the PIN. Everything stays recoverable."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            "UPDATE data_imports SET deleted_at = ? WHERE import_id = ? AND business_id = ? AND deleted_at IS NULL",
            (_now_text(), import_id, bid),
        )
        return cur.rowcount > 0


def restore_import(import_id: int, config: DBConfig | None = None) -> bool:
    """Bring a dataset back from the Recycle bin. Safe, so it needs no PIN."""
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            "UPDATE data_imports SET deleted_at = NULL WHERE import_id = ? AND business_id = ? AND deleted_at IS NOT NULL",
            (import_id, bid),
        )
        return cur.rowcount > 0


def purge_import(import_id: int, pin: str, config: DBConfig | None = None) -> bool:
    """Delete one dataset from the Recycle bin FOR GOOD (rows, reviews, recommendations). Needs the PIN."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            "DELETE FROM data_imports WHERE import_id = ? AND business_id = ? AND deleted_at IS NOT NULL",
            (import_id, bid),
        )
        return cur.rowcount > 0


def empty_recycle_bin(pin: str, config: DBConfig | None = None) -> int:
    """Permanently delete everything in the Recycle bin. Needs the PIN. Returns how many datasets went."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute("DELETE FROM data_imports WHERE business_id = ? AND deleted_at IS NOT NULL", (bid,))
        return int(cur.rowcount)


def save_import_and_analysis(
    raw_df: pd.DataFrame,
    analysis,
    file_type: str,
    file_hash: str,
    config: DBConfig | None = None,
) -> int:
    """Persist an uploaded file's metadata, normalized sales rows, reviews, snapshot and recommendations.

    Everything is written in ONE transaction: either the whole dataset is saved or nothing is.
    """
    conn = get_connection(config)
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -64000")
    cur = conn.cursor()
    try:
        business_id = _ensure_business(cur)

        dataset_type = _classify_dataset_type(analysis)
        total_rows = int(len(raw_df))

        period_start, period_end = None, None
        if analysis.valid.get("date") and "_date" in analysis.df:
            valid_dates = analysis.df["_date"].dropna()
            if not valid_dates.empty:
                period_start = _to_sql_date(valid_dates.min())
                period_end = _to_sql_date(valid_dates.max())

        cur.execute(
            """
            INSERT INTO data_imports (
                business_id, file_name, file_type, dataset_type, uploaded_at,
                total_rows, imported_rows, failed_rows, import_status,
                file_hash, source_columns_json, detected_columns_json, meta_json,
                period_start, period_end
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, 'pending', ?, ?, ?, ?, ?, ?)
            """,
            (
                business_id,
                str(analysis.filename)[:255],
                str(file_type).lower().lstrip(".")[:20],
                dataset_type,
                _now_text(),
                total_rows,
                file_hash[:64],
                _to_json_str(list(analysis.source_columns)),
                _to_json_str(analysis.detected),
                _to_json_str(analysis.meta),
                period_start,
                period_end,
            ),
        )
        import_id = cur.lastrowid

        source_cols = list(analysis.source_columns)
        df = analysis.df.reset_index(drop=True)
        n = len(df)
        has_reviews = analysis.reviews is not None and not analysis.reviews.empty

        row_to_record_id: dict[int, int] = {}
        store_sales = dataset_type in ("sales", "combined", "other")
        imported_count = 0

        if store_sales and n:
            present = [c for c in source_cols if c in df.columns]
            cost_col = "_cost_total" if "_cost_total" in df.columns else "_cost"
            dates = _fast_date_col(df, "_date", n)
            orders = _fast_str_col(df, "_order", 128, n)
            customers = _fast_str_col(df, "_customer", 128, n)
            products = _fast_str_col(df, "_product", 255, n)
            categories = _fast_str_col(df, "_category", 255, n)
            regions = _fast_str_col(df, "_region", 255, n)
            quantities = _fast_dec_col(df, "_quantity", 4, n)
            prices = _fast_dec_col(df, "_price", 4, n)
            revenues = _fast_dec_col(df, "_revenue", 4, n)
            costs = _fast_dec_col(df, cost_col, 4, n)
            profits = _fast_dec_col(df, "_profit", 4, n)
            discounts = _fast_dec_col(df, "_discount", 4, n)
            raw_jsons = _fast_raw_json_list(df, present, n)

            insert_sales_sql = """
                INSERT INTO sales_records (
                    import_id, business_id, source_row_number, transaction_date, order_id, customer_id,
                    product_name, category, region, quantity, unit_price, revenue,
                    cost, profit, discount, source_type, record_status, external_key, raw_data_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', 'active', ?, ?)
            """
            for start in range(0, n, BATCH_SIZE):
                end = min(start + BATCH_SIZE, n)
                batch = [
                    (
                        import_id, business_id, i + 1, dates[i], orders[i], customers[i], products[i], categories[i], regions[i],
                        quantities[i], prices[i], revenues[i], costs[i], profits[i], discounts[i],
                        f"{orders[i]}|{products[i]}|{dates[i] or ''}" if (orders[i] and products[i]) else None,
                        raw_jsons[i],
                    )
                    for i in range(start, end)
                ]
                cur.executemany(insert_sales_sql, batch)

            if has_reviews:
                cur.execute("SELECT source_row_number, record_id FROM sales_records WHERE import_id = ?", (import_id,))
                row_to_record_id = {r["source_row_number"]: r["record_id"] for r in cur.fetchall()}
            imported_count = n

        if has_reviews:
            rev_df = analysis.reviews
            review_rows = []
            for orig_idx, r in rev_df.iterrows():
                row_num = int(orig_idx) + 1
                review_text = _to_sql_str(r.get("Review_Text"))
                if not review_text:
                    continue
                raw_payload = {col: r[col] for col in source_cols if col in rev_df.columns}
                review_rows.append(
                    (
                        import_id,
                        business_id,
                        row_to_record_id.get(row_num),
                        row_num,
                        _to_sql_date(r.get("_date")) if "_date" in rev_df.columns else None,
                        _to_sql_str(r.get("_product"), 255) if "_product" in rev_df.columns else None,
                        _to_sql_str(r.get("_category"), 255) if "_category" in rev_df.columns else None,
                        _to_sql_str(r.get("_region"), 255) if "_region" in rev_df.columns else None,
                        _to_sql_decimal(r.get("Rating_Clean"), decimals=2),
                        review_text,
                        _to_sql_str(r.get("Predicted_Sentiment"), 20) or "Neutral",
                        _to_sql_decimal(r.get("Sentiment_Confidence"), decimals=2),
                        _to_sql_str(r.get("Combined_Sentiment"), 20) or "Neutral",
                        _to_sql_str(r.get("Sentiment_Basis"), 64),
                        _to_json_str(_extract_themes(review_text)),
                        _to_json_str(raw_payload),
                    )
                )

            insert_reviews_sql = """
                INSERT INTO customer_reviews (
                    import_id, business_id, record_id, source_row_number, review_date,
                    product_name, category, region, rating, review_text,
                    predicted_sentiment, sentiment_confidence, combined_sentiment,
                    sentiment_basis, themes_json, raw_data_json, source_type, record_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', 'active')
            """
            for start in range(0, len(review_rows), BATCH_SIZE):
                cur.executemany(insert_reviews_sql, review_rows[start : start + BATCH_SIZE])

            if not store_sales:
                imported_count = len(review_rows)

        total_rev = float(df["_revenue"].sum()) if (store_sales and "_revenue" in df.columns) else 0.0
        total_prof = float(df["_profit"].sum()) if (store_sales and "_profit" in df.columns) else 0.0
        if math.isnan(total_rev) or math.isinf(total_rev):
            total_rev = 0.0
        if math.isnan(total_prof) or math.isinf(total_prof):
            total_prof = 0.0
        summary_stats = {
            "row_count": int(n),
            "column_count": int(len(source_cols)),
            "has_sales_data": bool(analysis.has_sales_data),
            "has_reviews": bool(has_reviews),
            "review_count": int(len(analysis.reviews)) if has_reviews else 0,
            "sales_row_count": int(imported_count if store_sales else 0),
            "total_revenue": total_rev,
            "total_profit": total_prof,
            "review_row_count": int(len(analysis.reviews)) if has_reviews else 0,
        }
        cur.execute(
            """
            INSERT INTO analysis_snapshots (import_id, business_id, kpis_json, insights_json, briefing_text, summary_stats_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                import_id,
                business_id,
                _to_json_str(analysis.kpis),
                _to_json_str(analysis.insights),
                analysis.briefing or "",
                _to_json_str(summary_stats),
            ),
        )

        if analysis.findings:
            rec_rows = [
                (
                    import_id,
                    business_id,
                    str(f.get("priority", "Medium"))[:20],
                    str(f.get("area", "General"))[:50],
                    str(f.get("title", ""))[:255],
                    str(f.get("evidence", "")),
                    str(f.get("reason", "")),
                    str(f.get("action", "")),
                    str(f.get("metric", ""))[:255],
                    _to_sql_decimal(f.get("impact", 0.0), decimals=4) or 0.0,
                )
                for f in analysis.findings
            ]
            cur.executemany(
                """
                INSERT INTO recommendations (
                    import_id, business_id, priority, area, title,
                    evidence, possible_reason, suggested_action, metric_to_watch, impact_score
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rec_rows,
            )

        failed_rows = max(0, total_rows - imported_count) if dataset_type != "reviews" else 0
        cur.execute(
            "UPDATE data_imports SET imported_rows = ?, failed_rows = ?, import_status = 'completed' WHERE import_id = ?",
            (imported_count, failed_rows, import_id),
        )
        conn.commit()
        return import_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def load_import_dataset(import_id: int, config: DBConfig | None = None) -> tuple[pd.DataFrame, dict]:
    """Rebuild the original DataFrame and import metadata from the local database."""
    imp = get_import(import_id, config=config)
    if not imp:
        raise ValueError(f"Saved dataset #{import_id} was not found (it may be in the Recycle bin).")

    source_cols = imp.get("source_columns_json") or []

    conn = get_connection(config)
    try:
        conn.row_factory = None
        cur = conn.cursor()
        cur.execute(
            "SELECT raw_data_json FROM sales_records WHERE import_id = ? "
            "AND COALESCE(record_status, 'active') = 'active' ORDER BY source_row_number ASC",
            (import_id,),
        )
        raw_strs = [r[0] for r in cur.fetchall()]
        if not raw_strs:
            cur.execute(
                "SELECT raw_data_json FROM customer_reviews WHERE import_id = ? "
                "AND COALESCE(record_status, 'active') = 'active' ORDER BY source_row_number ASC",
                (import_id,),
            )
            raw_strs = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    if not raw_strs:
        raise ValueError(f"Saved dataset #{import_id} has no stored records.")

    records: list[dict] = []
    chunk = 25_000
    for start in range(0, len(raw_strs), chunk):
        slice_strs = raw_strs[start : start + chunk]
        try:
            parsed = json.loads("[" + ",".join(slice_strs) + "]")
            if isinstance(parsed, list):
                records.extend(parsed)
                continue
        except (TypeError, ValueError):
            pass
        records.extend(_parse_json_field(s, {}) for s in slice_strs)

    df = pd.DataFrame.from_records(records)
    if source_cols:
        ordered = [c for c in source_cols if c in df.columns]
        extra = [c for c in df.columns if c not in ordered]
        df = df[ordered + extra]
    return df, imp


# ---------- Recommendations Tracking ----------

def list_recommendations(import_id: int | None = None, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        sql = (
            "SELECT r.*, di.file_name FROM recommendations r "
            "JOIN data_imports di ON di.import_id = r.import_id "
            "WHERE r.business_id = ? AND di.deleted_at IS NULL"
        )
        params: list = [bid]
        if import_id is not None:
            sql += " AND r.import_id = ?"
            params.append(import_id)
        sql += f" ORDER BY {PRIORITY_ORDER_SQL}, r.impact_score DESC, r.recommendation_id ASC"
        cur.execute(sql, params)
        return cur.fetchall()


def update_recommendation_status(
    recommendation_id: int,
    status: str,
    owner_notes: str | None = None,
    config: DBConfig | None = None,
) -> bool:
    if status not in RECOMMENDATION_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Must be one of {RECOMMENDATION_STATUSES}.")
    notes = _to_sql_str(owner_notes)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            """
            UPDATE recommendations
            SET status = ?,
                owner_notes = ?,
                implemented_at = CASE WHEN ? = 'Implemented' THEN COALESCE(implemented_at, ?) ELSE NULL END,
                updated_at = ?
            WHERE recommendation_id = ? AND business_id = ?
            """,
            (status, notes, status, now, now, recommendation_id, bid),
        )
        return cur.rowcount > 0


# ---------- Cross-Import Comparison ----------

def get_import_comparison_metrics(import_id: int, config: DBConfig | None = None) -> dict:
    """Aggregate SQL metrics for an import so two saved datasets/periods can be compared."""
    with db_cursor(config=config) as (_, cur):
        if not _owned_import(cur, import_id):
            raise ValueError(f"Saved dataset #{import_id} not found.")

        cur.execute(
            """
            SELECT di.import_id, di.file_name, di.dataset_type, di.uploaded_at,
                   di.period_start, di.period_end, di.imported_rows, di.meta_json,
                   sn.kpis_json, sn.briefing_text
            FROM data_imports di
            LEFT JOIN analysis_snapshots sn ON sn.import_id = di.import_id
            WHERE di.import_id = ?
            ORDER BY sn.snapshot_id DESC
            LIMIT 1
            """,
            (import_id,),
        )
        meta = cur.fetchone()

        cur.execute(
            """
            SELECT COUNT(*) AS row_count,
                   COUNT(DISTINCT order_id) AS order_count,
                   COUNT(DISTINCT customer_id) AS customer_count,
                   COALESCE(SUM(quantity), 0) AS total_units,
                   COALESCE(SUM(revenue), 0) AS total_revenue,
                   COALESCE(SUM(cost), 0) AS total_cost,
                   COALESCE(SUM(profit), 0) AS total_profit,
                   COALESCE(SUM(discount), 0) AS total_discount
            FROM sales_records
            WHERE import_id = ?
            """,
            (import_id,),
        )
        sales_agg = cur.fetchone() or {}

        cur.execute(
            """
            SELECT product_name AS name,
                   COALESCE(SUM(revenue), 0) AS revenue,
                   COALESCE(SUM(profit), 0) AS profit,
                   COALESCE(SUM(quantity), 0) AS units
            FROM sales_records
            WHERE import_id = ? AND product_name IS NOT NULL
            GROUP BY product_name
            ORDER BY revenue DESC
            LIMIT 25
            """,
            (import_id,),
        )
        by_product = cur.fetchall()

        cur.execute(
            """
            SELECT category AS name,
                   COALESCE(SUM(revenue), 0) AS revenue,
                   COALESCE(SUM(profit), 0) AS profit
            FROM sales_records
            WHERE import_id = ? AND category IS NOT NULL
            GROUP BY category
            ORDER BY revenue DESC
            """,
            (import_id,),
        )
        by_category = cur.fetchall()

        cur.execute(
            """
            SELECT combined_sentiment AS sentiment, COUNT(*) AS count, AVG(rating) AS avg_rating
            FROM customer_reviews
            WHERE import_id = ?
            GROUP BY combined_sentiment
            """,
            (import_id,),
        )
        review_rows = cur.fetchall()

    meta["meta_json"] = _parse_json_field(meta.get("meta_json"), {})
    meta["kpis_json"] = _parse_json_field(meta.get("kpis_json"), [])

    rev = float(sales_agg.get("total_revenue") or 0.0)
    prof = float(sales_agg.get("total_profit") or 0.0)
    sales_agg["profit_margin_pct"] = (prof / rev * 100.0) if (rev > 0 and meta["meta_json"].get("has_profit")) else None
    orders = sales_agg.get("order_count") or 0
    sales_agg["aov"] = (rev / orders) if orders > 0 else None

    sentiment_counts = {"Positive": 0, "Neutral": 0, "Negative": 0}
    total_reviews = 0
    weighted_rating_sum = 0.0
    rated_reviews = 0
    for rr in review_rows:
        s = rr["sentiment"]
        cnt = int(rr["count"])
        if s in sentiment_counts:
            sentiment_counts[s] = cnt
        total_reviews += cnt
        if rr["avg_rating"] is not None:
            weighted_rating_sum += float(rr["avg_rating"]) * cnt
            rated_reviews += cnt

    return {
        "import": meta,
        "sales": sales_agg,
        "by_product": by_product,
        "by_category": by_category,
        "reviews": {
            "total": total_reviews,
            "counts": sentiment_counts,
            "positive_pct": (sentiment_counts["Positive"] / total_reviews * 100.0) if total_reviews else None,
            "negative_pct": (sentiment_counts["Negative"] / total_reviews * 100.0) if total_reviews else None,
            "avg_rating": (weighted_rating_sum / rated_reviews) if rated_reviews else None,
        },
    }


# ---------- Stats, Backup, Restore & Cleanup ----------

def get_database_stats(config: DBConfig | None = None) -> dict:
    active_imports = list_imports(config=config)
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        live = "di.business_id = ? AND di.deleted_at IS NULL AND di.import_status != 'manual_ledger'"

        def count(sql, params=(bid,)):
            cur.execute(sql, params)
            return int(cur.fetchone()["c"])

        manual_sales = count(
            "SELECT COUNT(*) AS c FROM sales_records WHERE business_id = ? "
            "AND source_type = 'manual' AND COALESCE(record_status, 'active') = 'active'"
        )
        manual_reviews = count(
            "SELECT COUNT(*) AS c FROM customer_reviews WHERE business_id = ? "
            "AND source_type = 'manual' AND COALESCE(record_status, 'active') = 'active'"
        )
        return {
            "imports": len(active_imports),
            "sales_records": sum(int(i.get("sales_row_count") or 0) for i in active_imports) + manual_sales,
            "customer_reviews": sum(int(i.get("review_row_count") or 0) for i in active_imports) + manual_reviews,
            "recommendations": sum(int(i.get("recommendation_count") or 0) for i in active_imports),
            "snapshots": count(
                "SELECT COUNT(*) AS c FROM analysis_snapshots s JOIN data_imports di ON di.import_id = s.import_id WHERE " + live
            ),
            "recycle_bin": count(
                "SELECT COUNT(*) AS c FROM data_imports WHERE business_id = ? AND deleted_at IS NOT NULL "
                "AND import_status != 'manual_ledger'"
            ),
            "datasets": count(
                "SELECT COUNT(*) AS c FROM datasets WHERE business_id = ? AND status = 'active'"
            ),
            "expenses": count(
                "SELECT COUNT(*) AS c FROM expenses WHERE business_id = ? AND status = 'active'"
            ),
        }


def export_all_business_data(config: DBConfig | None = None) -> dict:
    """A complete JSON-serializable backup of the signed-in account's business and its active datasets."""
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(f"SELECT {_PROFILE_COLS} FROM business_profile WHERE business_id = ?", (bid,))
        profile = cur.fetchone()
        if not profile:
            raise ValueError("No business profile found to export.")

        cur.execute(
            "SELECT * FROM data_imports WHERE business_id = ? AND deleted_at IS NULL ORDER BY import_id ASC", (bid,)
        )
        imports = cur.fetchall()
        import_ids = [i["import_id"] for i in imports]

        sales_records, reviews, snapshots, recommendations = [], [], [], []
        if import_ids:
            marks = ", ".join(["?"] * len(import_ids))
            cur.execute(f"SELECT * FROM sales_records WHERE import_id IN ({marks}) ORDER BY record_id ASC", import_ids)
            sales_records = cur.fetchall()
            cur.execute(f"SELECT * FROM customer_reviews WHERE import_id IN ({marks}) ORDER BY review_id ASC", import_ids)
            reviews = cur.fetchall()
            cur.execute(f"SELECT * FROM analysis_snapshots WHERE import_id IN ({marks}) ORDER BY snapshot_id ASC", import_ids)
            snapshots = cur.fetchall()
            cur.execute(f"SELECT * FROM recommendations WHERE import_id IN ({marks}) ORDER BY recommendation_id ASC", import_ids)
            recommendations = cur.fetchall()

    def _clean_rows(rows):
        out = []
        for row in rows:
            cleaned = {}
            for k, v in row.items():
                if k.endswith("_json") and isinstance(v, str):
                    cleaned[k] = _parse_json_field(v, v)
                else:
                    cleaned[k] = _clean_json_value(v)
            out.append(cleaned)
        return out

    return {
        "backup_version": 1,
        "exported_at": datetime.now().isoformat(),
        "application": "Smart Business Insights",
        "business_profile": _clean_rows([profile])[0],
        "data_imports": _clean_rows(imports),
        "sales_records": _clean_rows(sales_records),
        "customer_reviews": _clean_rows(reviews),
        "analysis_snapshots": _clean_rows(snapshots),
        "recommendations": _clean_rows(recommendations),
    }


def clear_all_business_data(pin: str, config: DBConfig | None = None) -> int:
    """Move EVERY active dataset to the Recycle bin (recoverable). Needs the PIN. Keeps the business profile."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            "UPDATE data_imports SET deleted_at = ? WHERE business_id = ? AND deleted_at IS NULL", (_now_text(), bid)
        )
        return int(cur.rowcount)


def restore_business_data(
    backup_payload: dict,
    replace_existing: bool = False,
    pin: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Load a JSON backup (from export_all_business_data) into the signed-in account.

    replace_existing=True first moves the current datasets to the Recycle bin, so it needs the PIN.
    """
    if not isinstance(backup_payload, dict) or "business_profile" not in backup_payload:
        raise ValueError("Invalid backup file format.")
    if replace_existing:
        _require_pin(pin)

    conn = get_connection(config)
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -64000")
    cur = conn.cursor()
    try:
        prof_data = backup_payload["business_profile"] or {}
        business_id = _ensure_business(cur)
        if replace_existing:
            cur.execute(
                "UPDATE business_profile SET business_name = ?, business_type = ?, currency = ?, location = ?, "
                "updated_at = ? WHERE business_id = ?",
                (
                    str(prof_data.get("business_name") or "My Store")[:255],
                    str(prof_data.get("business_type") or "Retail / E-Commerce")[:120],
                    str(prof_data.get("currency") or "₹")[:16],
                    _to_sql_str(prof_data.get("location"), 255),
                    _now_text(),
                    business_id,
                ),
            )
            cur.execute(
                "UPDATE data_imports SET deleted_at = ? WHERE business_id = ? AND deleted_at IS NULL",
                (_now_text(), business_id),
            )

        old_to_new_import: dict[int, int] = {}
        restored_imports = 0
        for imp in backup_payload.get("data_imports", []):
            cur.execute(
                """
                INSERT INTO data_imports (
                    business_id, file_name, file_type, dataset_type, uploaded_at,
                    total_rows, imported_rows, failed_rows, import_status, error_message,
                    file_hash, source_columns_json, detected_columns_json, meta_json,
                    period_start, period_end
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    business_id,
                    str(imp["file_name"])[:255],
                    str(imp["file_type"])[:20],
                    str(imp["dataset_type"])[:20],
                    imp.get("uploaded_at") or _now_text(),
                    int(imp.get("total_rows", 0)),
                    int(imp.get("imported_rows", 0)),
                    int(imp.get("failed_rows", 0)),
                    str(imp.get("import_status") or "completed")[:30],
                    imp.get("error_message"),
                    str(imp["file_hash"])[:64],
                    _to_json_str(imp.get("source_columns_json")),
                    _to_json_str(imp.get("detected_columns_json")),
                    _to_json_str(imp.get("meta_json")),
                    imp.get("period_start"),
                    imp.get("period_end"),
                ),
            )
            old_to_new_import[int(imp["import_id"])] = cur.lastrowid
            restored_imports += 1

        old_to_new_record: dict[int, int] = {}
        sales_items = backup_payload.get("sales_records", [])
        restored_sales = 0
        for sr in sales_items:
            new_imp_id = old_to_new_import.get(int(sr["import_id"]))
            if not new_imp_id:
                continue
            cur.execute(
                """
                INSERT INTO sales_records (
                    import_id, source_row_number, transaction_date, order_id, customer_id,
                    product_name, category, region, quantity, unit_price, revenue,
                    cost, profit, discount, raw_data_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_imp_id,
                    int(sr["source_row_number"]),
                    sr.get("transaction_date"),
                    sr.get("order_id"),
                    sr.get("customer_id"),
                    sr.get("product_name"),
                    sr.get("category"),
                    sr.get("region"),
                    sr.get("quantity"),
                    sr.get("unit_price"),
                    sr.get("revenue"),
                    sr.get("cost"),
                    sr.get("profit"),
                    sr.get("discount"),
                    _to_json_str(sr.get("raw_data_json") or {}),
                ),
            )
            restored_sales += 1
            if sr.get("record_id") is not None:
                old_to_new_record[int(sr["record_id"])] = cur.lastrowid

        for cr in backup_payload.get("customer_reviews", []):
            new_imp_id = old_to_new_import.get(int(cr["import_id"]))
            if not new_imp_id:
                continue
            new_rec_id = old_to_new_record.get(int(cr["record_id"])) if cr.get("record_id") is not None else None
            cur.execute(
                """
                INSERT INTO customer_reviews (
                    import_id, record_id, source_row_number, review_date,
                    product_name, category, region, rating, review_text,
                    predicted_sentiment, sentiment_confidence, combined_sentiment,
                    sentiment_basis, themes_json, raw_data_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_imp_id,
                    new_rec_id,
                    int(cr["source_row_number"]),
                    cr.get("review_date"),
                    cr.get("product_name"),
                    cr.get("category"),
                    cr.get("region"),
                    cr.get("rating"),
                    cr.get("review_text", ""),
                    cr.get("predicted_sentiment", "Neutral"),
                    cr.get("sentiment_confidence"),
                    cr.get("combined_sentiment", "Neutral"),
                    cr.get("sentiment_basis"),
                    _to_json_str(cr.get("themes_json")),
                    _to_json_str(cr.get("raw_data_json")),
                ),
            )

        for sn in backup_payload.get("analysis_snapshots", []):
            new_imp_id = old_to_new_import.get(int(sn["import_id"]))
            if not new_imp_id:
                continue
            cur.execute(
                """
                INSERT INTO analysis_snapshots (
                    import_id, business_id, kpis_json, insights_json, briefing_text, summary_stats_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    new_imp_id,
                    business_id,
                    _to_json_str(sn.get("kpis_json") or []),
                    _to_json_str(sn.get("insights_json") or []),
                    sn.get("briefing_text") or "",
                    _to_json_str(sn.get("summary_stats_json")),
                ),
            )

        for rec in backup_payload.get("recommendations", []):
            new_imp_id = old_to_new_import.get(int(rec["import_id"]))
            if not new_imp_id:
                continue
            cur.execute(
                """
                INSERT INTO recommendations (
                    import_id, business_id, priority, area, title,
                    evidence, possible_reason, suggested_action, metric_to_watch,
                    impact_score, status, owner_notes, implemented_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_imp_id,
                    business_id,
                    str(rec.get("priority") or "Medium")[:20],
                    str(rec.get("area") or "General")[:50],
                    str(rec.get("title") or "")[:255],
                    rec.get("evidence") or "",
                    rec.get("possible_reason") or "",
                    rec.get("suggested_action") or "",
                    str(rec.get("metric_to_watch") or "")[:255],
                    rec.get("impact_score") or 0.0,
                    str(rec.get("status") or "Pending")[:30],
                    rec.get("owner_notes"),
                    rec.get("implemented_at"),
                ),
            )

        conn.commit()
        return {"imports": restored_imports, "sales_records": restored_sales}
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()
