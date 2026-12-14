"""Logical Dataset Manager: overlapping date-range views over central continuous business records."""
import calendar
from datetime import date, timedelta

import pandas as pd

from src.db.config import DBConfig
from src.db.connection import db_cursor, get_connection
from src.db.repository import (
    _business_id,
    _ensure_business,
    _now_text,
    _parse_json_field,
    _require_pin,
    _to_json_str,
    _to_sql_str,
    log_activity,
)

DATASET_TYPES = ("sales", "combined", "reviews", "expenses", "all")
PERIOD_PRESETS = (
    ("daily", "One day"),
    ("weekly", "One week"),
    ("monthly", "One month"),
    ("multi_month", "Multiple months"),
    ("yearly", "One year"),
    ("custom", "Custom date range"),
)
PRESET_KEYS = {k for k, _ in PERIOD_PRESETS}


def _to_iso_date(value) -> str:
    if isinstance(value, date):
        return value.isoformat()
    ts = pd.to_datetime(value, errors="coerce")
    if pd.isna(ts):
        raise ValueError("Enter a valid date (YYYY-MM-DD).")
    return ts.date().isoformat()


def suggest_period_dates(preset: str, ref_date: date | None = None) -> tuple[date, date, str]:
    """Return (start_date, end_date, suggested_name) for any supported dataset period preset."""
    d = ref_date or date.today()
    if preset == "daily":
        return d, d, f"Daily Sales – {d:%d %B %Y}"
    if preset == "weekly":
        start = d - timedelta(days=d.weekday())
        end = start + timedelta(days=6)
        return start, end, f"Weekly Sales – {start:%d %b} to {end:%d %b %Y}"
    if preset == "monthly":
        last = calendar.monthrange(d.year, d.month)[1]
        start, end = date(d.year, d.month, 1), date(d.year, d.month, last)
        return start, end, f"{d:%B %Y} Sales Records"
    if preset == "multi_month":
        # Current quarter by default (3-month span)
        q_start_month = ((d.month - 1) // 3) * 3 + 1
        q_end_month = q_start_month + 2
        last = calendar.monthrange(d.year, q_end_month)[1]
        start, end = date(d.year, q_start_month, 1), date(d.year, q_end_month, last)
        return start, end, f"{start:%b}–{end:%b %Y} Business Records"
    if preset == "yearly":
        return date(d.year, 1, 1), date(d.year, 12, 31), f"Annual Business Records {d.year}"
    return date(d.year, d.month, 1), d, f"Custom Business Dataset ({d:%b %Y})"


def _log_dataset_history(cur, business_id: int, dataset_id: int | None, action: str, details: dict) -> None:
    cur.execute(
        "INSERT INTO dataset_history (business_id, dataset_id, action, details_json, changed_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (business_id, dataset_id, action, _to_json_str(details), _now_text()),
    )


def _live_counts_for_range(cur, business_id: int, start_iso: str, end_iso: str) -> dict:
    """Count active central records falling inside [start_iso, end_iso] without duplicating data."""
    sr = cur.execute(
        """
        SELECT COUNT(*) AS c,
               COALESCE(SUM(sr.revenue), 0) AS total_revenue,
               COALESCE(SUM(sr.profit), 0) AS total_profit
        FROM sales_records sr
        JOIN data_imports di ON di.import_id = sr.import_id
        WHERE COALESCE(sr.business_id, di.business_id) = ?
          AND di.deleted_at IS NULL
          AND COALESCE(sr.record_status, 'active') = 'active'
          AND sr.transaction_date IS NOT NULL
          AND sr.transaction_date >= ?
          AND sr.transaction_date <= ?
        """,
        (business_id, start_iso, end_iso),
    ).fetchone()
    cr = cur.execute(
        """
        SELECT COUNT(*) AS c
        FROM customer_reviews cr
        JOIN data_imports di ON di.import_id = cr.import_id
        WHERE COALESCE(cr.business_id, di.business_id) = ?
          AND di.deleted_at IS NULL
          AND COALESCE(cr.record_status, 'active') = 'active'
          AND cr.review_date IS NOT NULL
          AND cr.review_date >= ?
          AND cr.review_date <= ?
        """,
        (business_id, start_iso, end_iso),
    ).fetchone()
    ex = cur.execute(
        """
        SELECT COUNT(*) AS c, COALESCE(SUM(amount), 0) AS total_expenses
        FROM expenses
        WHERE business_id = ?
          AND status = 'active'
          AND expense_date >= ?
          AND expense_date <= ?
        """,
        (business_id, start_iso, end_iso),
    ).fetchone()
    return {
        "sales_count": int(sr["c"]) if sr else 0,
        "total_revenue": float(sr["total_revenue"]) if sr else 0.0,
        "total_profit": float(sr["total_profit"]) if sr else 0.0,
        "review_count": int(cr["c"]) if cr else 0,
        "expense_count": int(ex["c"]) if ex else 0,
        "total_expenses": float(ex["total_expenses"]) if ex else 0.0,
    }


def create_dataset(
    name: str,
    start_date,
    end_date,
    pin: str,
    *,
    description: str = "",
    dataset_type: str = "sales",
    period_preset: str = "custom",
    config: DBConfig | None = None,
) -> dict:
    """Create a logical overlapping dataset view protected by account PIN verification."""
    _require_pin(pin)
    clean_name = (name or "").strip()[:120]
    if len(clean_name) < 2:
        raise ValueError("Dataset name must be at least 2 characters.")
    if dataset_type not in DATASET_TYPES:
        raise ValueError(f"Unsupported dataset type '{dataset_type}'.")
    preset = period_preset if period_preset in PRESET_KEYS else "custom"
    s_iso, e_iso = _to_iso_date(start_date), _to_iso_date(end_date)
    if s_iso > e_iso:
        raise ValueError("Start date cannot be after end date.")
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        dup = cur.execute(
            "SELECT dataset_id FROM datasets WHERE business_id = ? AND name = ? COLLATE NOCASE",
            (bid, clean_name),
        ).fetchone()
        if dup:
            raise ValueError(f"A dataset named '{clean_name}' already exists.")

        cur.execute(
            """
            INSERT INTO datasets (
                business_id, name, description, dataset_type, period_preset,
                start_date, end_date, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (bid, clean_name, _to_sql_str(description, 500), dataset_type, preset, s_iso, e_iso, now, now),
        )
        dataset_id = int(cur.lastrowid)
        details = {
            "name": clean_name,
            "dataset_type": dataset_type,
            "period_preset": preset,
            "start_date": s_iso,
            "end_date": e_iso,
        }
        _log_dataset_history(cur, bid, dataset_id, "create", details)
        log_activity(cur, bid, "dataset", f"Created dataset '{clean_name}' ({s_iso} to {e_iso})", details)
        row = cur.execute("SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,)).fetchone()
        row.update(_live_counts_for_range(cur, bid, s_iso, e_iso))
        return row


def list_datasets(
    status: str | None = "active",
    include_counts: bool = True,
    config: DBConfig | None = None,
) -> list[dict]:
    """List logical datasets for the signed-in business (active, archived, or None for all)."""
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        sql = "SELECT * FROM datasets WHERE business_id = ?"
        params: list = [bid]
        if status in ("active", "archived"):
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY updated_at DESC, dataset_id DESC"
        rows = cur.execute(sql, params).fetchall()
        if include_counts:
            for r in rows:
                r.update(_live_counts_for_range(cur, bid, r["start_date"], r["end_date"]))
        return rows


def get_dataset(dataset_id: int, config: DBConfig | None = None) -> dict | None:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        row = cur.execute(
            "SELECT * FROM datasets WHERE dataset_id = ? AND business_id = ?",
            (dataset_id, bid),
        ).fetchone()
        if row:
            row.update(_live_counts_for_range(cur, bid, row["start_date"], row["end_date"]))
        return row


def preview_date_range_change(dataset_id: int, new_start_date, new_end_date, config: DBConfig | None = None) -> dict:
    """Preview how many central records stay inside, drop out of view, or enter view if dates change."""
    s_iso, e_iso = _to_iso_date(new_start_date), _to_iso_date(new_end_date)
    if s_iso > e_iso:
        raise ValueError("Start date cannot be after end date.")
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        ds = cur.execute(
            "SELECT * FROM datasets WHERE dataset_id = ? AND business_id = ?",
            (dataset_id, bid),
        ).fetchone()
        if not ds:
            raise ValueError(f"Dataset #{dataset_id} was not found.")
        old_s, old_e = ds["start_date"], ds["end_date"]
        base_where = """
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE COALESCE(sr.business_id, di.business_id) = ?
              AND di.deleted_at IS NULL
              AND COALESCE(sr.record_status, 'active') = 'active'
              AND sr.transaction_date IS NOT NULL
        """
        old_cnt = cur.execute(
            f"SELECT COUNT(*) AS c {base_where} AND sr.transaction_date >= ? AND sr.transaction_date <= ?",
            (bid, old_s, old_e),
        ).fetchone()["c"]
        new_cnt = cur.execute(
            f"SELECT COUNT(*) AS c {base_where} AND sr.transaction_date >= ? AND sr.transaction_date <= ?",
            (bid, s_iso, e_iso),
        ).fetchone()["c"]
        hidden_cnt = cur.execute(
            f"""
            SELECT COUNT(*) AS c {base_where}
              AND (sr.transaction_date >= ? AND sr.transaction_date <= ?)
              AND NOT (sr.transaction_date >= ? AND sr.transaction_date <= ?)
            """,
            (bid, old_s, old_e, s_iso, e_iso),
        ).fetchone()["c"]
        added_cnt = cur.execute(
            f"""
            SELECT COUNT(*) AS c {base_where}
              AND (sr.transaction_date >= ? AND sr.transaction_date <= ?)
              AND NOT (sr.transaction_date >= ? AND sr.transaction_date <= ?)
            """,
            (bid, s_iso, e_iso, old_s, old_e),
        ).fetchone()["c"]
        return {
            "old_count": int(old_cnt),
            "new_count": int(new_cnt),
            "records_outside_new_range": int(hidden_cnt),
            "records_newly_visible": int(added_cnt),
            "old_range": (old_s, old_e),
            "new_range": (s_iso, e_iso),
        }


def update_dataset(
    dataset_id: int,
    pin: str,
    *,
    name: str | None = None,
    description: str | None = None,
    dataset_type: str | None = None,
    start_date=None,
    end_date=None,
    period_preset: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Update dataset name, description, type, or date range (PIN protected). Never deletes or mutates transactions."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        ds = cur.execute(
            "SELECT * FROM datasets WHERE dataset_id = ? AND business_id = ?",
            (dataset_id, bid),
        ).fetchone()
        if not ds:
            raise ValueError(f"Dataset #{dataset_id} was not found.")

        new_name = (name if name is not None else ds["name"]).strip()[:120]
        if len(new_name) < 2:
            raise ValueError("Dataset name must be at least 2 characters.")
        if new_name.lower() != ds["name"].lower():
            dup = cur.execute(
                "SELECT dataset_id FROM datasets WHERE business_id = ? AND name = ? COLLATE NOCASE AND dataset_id != ?",
                (bid, new_name, dataset_id),
            ).fetchone()
            if dup:
                raise ValueError(f"Another dataset named '{new_name}' already exists.")

        new_desc = _to_sql_str(description, 500) if description is not None else ds["description"]
        new_type = dataset_type if dataset_type is not None else ds["dataset_type"]
        if new_type not in DATASET_TYPES:
            raise ValueError(f"Unsupported dataset type '{new_type}'.")
        new_preset = period_preset if (period_preset in PRESET_KEYS) else ds["period_preset"]
        new_s = _to_iso_date(start_date) if start_date is not None else ds["start_date"]
        new_e = _to_iso_date(end_date) if end_date is not None else ds["end_date"]
        if new_s > new_e:
            raise ValueError("Start date cannot be after end date.")

        dates_changed = (new_s != ds["start_date"]) or (new_e != ds["end_date"])
        now = _now_text()
        cur.execute(
            """
            UPDATE datasets
            SET name = ?, description = ?, dataset_type = ?, period_preset = ?,
                start_date = ?, end_date = ?, updated_at = ?
            WHERE dataset_id = ? AND business_id = ?
            """,
            (new_name, new_desc, new_type, new_preset, new_s, new_e, now, dataset_id, bid),
        )
        diff = {
            "before": {
                "name": ds["name"], "description": ds["description"],
                "dataset_type": ds["dataset_type"], "start_date": ds["start_date"], "end_date": ds["end_date"],
            },
            "after": {
                "name": new_name, "description": new_desc,
                "dataset_type": new_type, "start_date": new_s, "end_date": new_e,
            },
        }
        action = "change_dates" if dates_changed else "edit_settings"
        _log_dataset_history(cur, bid, dataset_id, action, diff)
        log_activity(cur, bid, "dataset", f"Updated dataset '{new_name}' ({new_s} to {new_e})", diff)
        updated = cur.execute("SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,)).fetchone()
        updated.update(_live_counts_for_range(cur, bid, new_s, new_e))
        return updated


def archive_dataset(dataset_id: int, pin: str, config: DBConfig | None = None) -> bool:
    """Archive a logical dataset view (PIN protected). Central records stay untouched."""
    _require_pin(pin)
    now = _now_text()
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        ds = cur.execute(
            "SELECT dataset_id, name FROM datasets WHERE dataset_id = ? AND business_id = ? AND status = 'active'",
            (dataset_id, bid),
        ).fetchone()
        if not ds:
            return False
        cur.execute(
            "UPDATE datasets SET status = 'archived', archived_at = ?, updated_at = ? WHERE dataset_id = ?",
            (now, now, dataset_id),
        )
        _log_dataset_history(cur, bid, dataset_id, "archive", {"name": ds["name"]})
        log_activity(cur, bid, "dataset", f"Archived dataset '{ds['name']}'")
        return True


def restore_dataset(dataset_id: int, config: DBConfig | None = None) -> bool:
    """Restore an archived logical dataset view."""
    now = _now_text()
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        ds = cur.execute(
            "SELECT dataset_id, name FROM datasets WHERE dataset_id = ? AND business_id = ? AND status = 'archived'",
            (dataset_id, bid),
        ).fetchone()
        if not ds:
            return False
        cur.execute(
            "UPDATE datasets SET status = 'active', archived_at = NULL, updated_at = ? WHERE dataset_id = ?",
            (now, dataset_id),
        )
        _log_dataset_history(cur, bid, dataset_id, "restore", {"name": ds["name"]})
        log_activity(cur, bid, "dataset", f"Restored dataset '{ds['name']}'")
        return True


def delete_dataset_permanently(dataset_id: int, pin: str, config: DBConfig | None = None) -> bool:
    """Permanently remove an archived dataset definition (PIN protected). Never deletes transactions."""
    _require_pin(pin)
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        ds = cur.execute(
            "SELECT dataset_id, name, status FROM datasets WHERE dataset_id = ? AND business_id = ?",
            (dataset_id, bid),
        ).fetchone()
        if not ds:
            return False
        if ds["status"] != "archived":
            raise ValueError("Archive the dataset first before permanently deleting it.")
        _log_dataset_history(cur, bid, dataset_id, "delete", {"name": ds["name"]})
        log_activity(cur, bid, "dataset", f"Permanently removed dataset view '{ds['name']}'")
        cur.execute("DELETE FROM datasets WHERE dataset_id = ? AND business_id = ?", (dataset_id, bid))
        return cur.rowcount > 0


def list_dataset_history(dataset_id: int | None = None, limit: int = 100, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        sql = (
            "SELECT dh.*, d.name AS dataset_name FROM dataset_history dh "
            "LEFT JOIN datasets d ON d.dataset_id = dh.dataset_id "
            "WHERE dh.business_id = ?"
        )
        params: list = [bid]
        if dataset_id is not None:
            sql += " AND dh.dataset_id = ?"
            params.append(dataset_id)
        sql += " ORDER BY dh.history_id DESC LIMIT ?"
        params.append(int(limit))
        rows = cur.execute(sql, params).fetchall()
        for r in rows:
            r["details_json"] = _parse_json_field(r.get("details_json"), {})
        return rows


def load_continuous_ledger_dataframe(
    dataset_id: int | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    config: DBConfig | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Load deduplicated central active records (sales + reviews + expenses metadata) for a dataset or date span."""
    ds_meta: dict | None = None
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        if dataset_id is not None:
            ds_meta = cur.execute(
                "SELECT * FROM datasets WHERE dataset_id = ? AND business_id = ?",
                (dataset_id, bid),
            ).fetchone()
            if not ds_meta:
                raise ValueError(f"Dataset #{dataset_id} was not found.")
            start_iso = ds_meta["start_date"]
            end_iso = ds_meta["end_date"]
            view_name = ds_meta["name"]
            dtype = ds_meta["dataset_type"]
        else:
            start_iso = _to_iso_date(start_date) if start_date else None
            end_iso = _to_iso_date(end_date) if end_date else None
            view_name = "All Continuous Records"
            dtype = "all"

    conn = get_connection(config)
    try:
        conn.row_factory = None
        cur = conn.cursor()
        sales_where = [
            "COALESCE(sr.business_id, di.business_id) = ?",
            "di.deleted_at IS NULL",
            "COALESCE(sr.record_status, 'active') = 'active'",
        ]
        params: list = [bid]
        if start_iso:
            sales_where.append("sr.transaction_date IS NOT NULL AND sr.transaction_date >= ?")
            params.append(start_iso)
        if end_iso:
            sales_where.append("sr.transaction_date IS NOT NULL AND sr.transaction_date <= ?")
            params.append(end_iso)

        sales_rows = []
        if dtype in ("sales", "combined", "all", "expenses"):
            sales_rows = cur.execute(
                f"""
                SELECT sr.record_id, sr.transaction_date, sr.order_id, sr.customer_id,
                       sr.product_name, sr.category, sr.region, sr.quantity,
                       sr.unit_price, sr.revenue, sr.cost, sr.profit, sr.discount,
                       sr.payment_method, sr.notes, sr.source_type
                FROM sales_records sr
                JOIN data_imports di ON di.import_id = sr.import_id
                WHERE {' AND '.join(sales_where)}
                ORDER BY COALESCE(sr.transaction_date, '') ASC, sr.record_id ASC
                """,
                params,
            ).fetchall()

        rev_where = [
            "COALESCE(cr.business_id, di.business_id) = ?",
            "di.deleted_at IS NULL",
            "COALESCE(cr.record_status, 'active') = 'active'",
        ]
        rev_params: list = [bid]
        if start_iso:
            rev_where.append("cr.review_date IS NOT NULL AND cr.review_date >= ?")
            rev_params.append(start_iso)
        if end_iso:
            rev_where.append("cr.review_date IS NOT NULL AND cr.review_date <= ?")
            rev_params.append(end_iso)

        rev_rows = []
        if dtype in ("reviews", "combined", "all"):
            rev_rows = cur.execute(
                f"""
                SELECT cr.review_id, cr.record_id, cr.review_date, cr.product_name,
                       cr.category, cr.region, cr.rating, cr.review_text
                FROM customer_reviews cr
                JOIN data_imports di ON di.import_id = cr.import_id
                WHERE {' AND '.join(rev_where)}
                ORDER BY COALESCE(cr.review_date, '') ASC, cr.review_id ASC
                """,
                rev_params,
            ).fetchall()

        exp_where = ["business_id = ?", "status = 'active'"]
        exp_params: list = [bid]
        if start_iso:
            exp_where.append("expense_date >= ?")
            exp_params.append(start_iso)
        if end_iso:
            exp_where.append("expense_date <= ?")
            exp_params.append(end_iso)
        exp_rows = cur.execute(
            f"""
            SELECT expense_id, expense_date, category, title, amount, payment_method, notes
            FROM expenses
            WHERE {' AND '.join(exp_where)}
            ORDER BY expense_date ASC, expense_id ASC
            """,
            exp_params,
        ).fetchall()
    finally:
        conn.close()

    sales_cols = [
        "_record_id", "Order Date", "Order ID", "Customer ID", "Product", "Category",
        "Region", "Quantity", "Unit Price", "Sales", "Total Cost", "Profit",
        "Discount", "Payment Method", "Notes", "Source",
    ]
    if sales_rows:
        df = pd.DataFrame.from_records(sales_rows, columns=sales_cols)
        # Drop completely null optional columns so column_detection and Data Check stay honest
        for optional in ("Order ID", "Customer ID", "Product", "Category", "Region", "Total Cost", "Discount", "Payment Method", "Notes"):
            if df[optional].isna().all():
                df = df.drop(columns=[optional])
        if df["Quantity"].isna().all():
            df = df.drop(columns=["Quantity"])
        if df["Unit Price"].isna().all():
            df = df.drop(columns=["Unit Price"])
        if df["Sales"].isna().all():
            df = df.drop(columns=["Sales"])
        if "Profit" in df.columns:
            df = df.drop(columns=["Profit"])  # run_analysis computes _profit consistently from Total Cost
        if rev_rows:
            rev_df = pd.DataFrame.from_records(
                rev_rows,
                columns=["_review_id", "record_id", "Order Date", "Product", "Category", "Region", "Rating", "Review Text"],
            )
            linked = rev_df.dropna(subset=["record_id"]).drop_duplicates(subset=["record_id"])
            if not linked.empty:
                link_map = linked.set_index("record_id")[["Rating", "Review Text"]]
                df["Rating"] = df["_record_id"].map(link_map["Rating"])
                df["Review Text"] = df["_record_id"].map(link_map["Review Text"])
            unlinked = rev_df[rev_df["record_id"].isna()].drop(columns=["_review_id", "record_id"])
            if not unlinked.empty:
                df = pd.concat([df, unlinked], ignore_index=True)
        # Remove internal _record_id helper before prepare_sales_data sees it in source_columns
        df = df.drop(columns=["_record_id"])
    elif rev_rows:
        df = pd.DataFrame.from_records(
            rev_rows,
            columns=["_review_id", "_record_id", "Order Date", "Product", "Category", "Region", "Rating", "Review Text"],
        ).drop(columns=["_review_id", "_record_id"])
        for optional in ("Product", "Category", "Region", "Rating"):
            if df[optional].isna().all():
                df = df.drop(columns=[optional])
    else:
        df = pd.DataFrame()

    expenses_df = (
        pd.DataFrame.from_records(
            exp_rows,
            columns=["expense_id", "expense_date", "category", "title", "amount", "payment_method", "notes"],
        )
        if exp_rows
        else pd.DataFrame(columns=["expense_id", "expense_date", "category", "title", "amount", "payment_method", "notes"])
    )

    meta = {
        "dataset_id": dataset_id,
        "name": view_name,
        "dataset_type": dtype,
        "start_date": start_iso,
        "end_date": end_iso,
        "dataset_row": ds_meta,
        "expenses_df": expenses_df,
        "total_expenses": float(expenses_df["amount"].sum()) if not expenses_df.empty else 0.0,
        "sales_count": len(sales_rows),
        "review_count": len(rev_rows),
        "expense_count": len(exp_rows),
    }
    return df, meta
