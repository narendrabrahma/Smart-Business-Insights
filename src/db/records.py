"""Continuous business data management: manual sales/invoices, products, customers, expenses, reviews, and record editing."""
from datetime import date, datetime
import math
import pandas as pd

from src.db.config import DBConfig
from src.db.connection import db_cursor
from src.db.repository import (
    _business_id,
    _ensure_business,
    _extract_themes,
    _now_text,
    _parse_json_field,
    _to_json_str,
    _to_sql_decimal,
    _to_sql_str,
    get_manual_ledger_import_id,
    log_activity,
)

PAYMENT_METHODS = ("Cash", "UPI", "Card", "Bank Transfer", "Net Banking", "Credit", "Other")
EXPENSE_CATEGORIES = (
    "Inventory & Stock",
    "Shipping & Courier",
    "Packaging",
    "Marketing & Ads",
    "Rent & Utilities",
    "Staff & Payroll",
    "Platform & Payment Fees",
    "Equipment & Maintenance",
    "Other",
)


def _valid_date_iso(val) -> str:
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    ts = pd.to_datetime(val, errors="coerce")
    if pd.isna(ts):
        raise ValueError("Enter a valid date (YYYY-MM-DD).")
    return ts.date().isoformat()


def _valid_float(val, label: str, *, allow_zero: bool = True, allow_none: bool = False) -> float | None:
    if val is None or (isinstance(val, str) and val.strip() == ""):
        if allow_none:
            return None
        return 0.0
    try:
        num = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid number.")
    if math.isnan(num) or math.isinf(num):
        raise ValueError(f"{label} must be a finite number.")
    if allow_zero and num < 0:
        raise ValueError(f"{label} cannot be negative.")
    if not allow_zero and num <= 0:
        raise ValueError(f"{label} must be greater than zero.")
    return round(num, 4)


def log_record_history(
    cur,
    business_id: int,
    entity_type: str,
    entity_id: int,
    action: str,
    previous_obj: dict | None,
    new_obj: dict | None,
    *,
    source: str = "manual",
    import_id: int | None = None,
) -> None:
    cur.execute(
        """
        INSERT INTO record_history (
            business_id, entity_type, entity_id, action, previous_json, new_json, source, import_id, changed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            business_id,
            entity_type,
            int(entity_id),
            action,
            _to_json_str(previous_obj) if previous_obj is not None else None,
            _to_json_str(new_obj) if new_obj is not None else None,
            source,
            import_id,
            _now_text(),
        ),
    )


def _refresh_parent_import_rollup(cur, import_id: int) -> None:
    """Keep cached snapshot summary counts in sync after editing/archiving an imported record."""
    import json

    snap = cur.execute(
        "SELECT snapshot_id, summary_stats_json FROM analysis_snapshots WHERE import_id = ? ORDER BY snapshot_id DESC LIMIT 1",
        (import_id,),
    ).fetchone()
    if not snap:
        return
    sr = cur.execute(
        "SELECT COUNT(*) AS c, COALESCE(SUM(revenue), 0) AS rev, COALESCE(SUM(profit), 0) AS prof "
        "FROM sales_records WHERE import_id = ? AND COALESCE(record_status, 'active') = 'active'",
        (import_id,),
    ).fetchone()
    cr = cur.execute(
        "SELECT COUNT(*) AS c FROM customer_reviews "
        "WHERE import_id = ? AND COALESCE(record_status, 'active') = 'active'",
        (import_id,),
    ).fetchone()
    stats = _parse_json_field(snap["summary_stats_json"], {})
    if not isinstance(stats, dict):
        stats = {}
    stats["sales_row_count"] = int(sr["c"]) if sr else 0
    stats["total_revenue"] = float(sr["rev"]) if sr else 0.0
    stats["total_profit"] = float(sr["prof"]) if sr else 0.0
    stats["review_row_count"] = int(cr["c"]) if cr else 0
    cur.execute(
        "UPDATE analysis_snapshots SET summary_stats_json = ? WHERE snapshot_id = ?",
        (json.dumps(stats, ensure_ascii=False), snap["snapshot_id"]),
    )


def _sale_snapshot_dict(row: dict) -> dict:
    return {
        "record_id": row.get("record_id"),
        "transaction_date": row.get("transaction_date"),
        "order_id": row.get("order_id"),
        "customer_id": row.get("customer_id"),
        "product_name": row.get("product_name"),
        "category": row.get("category"),
        "region": row.get("region"),
        "quantity": row.get("quantity"),
        "unit_price": row.get("unit_price"),
        "discount": row.get("discount"),
        "revenue": row.get("revenue"),
        "cost": row.get("cost"),
        "profit": row.get("profit"),
        "payment_method": row.get("payment_method"),
        "notes": row.get("notes"),
        "record_status": row.get("record_status"),
    }


# ---------- Manual Sales & Multi-Line Invoice Entry ----------

def create_manual_invoice(
    *,
    transaction_date,
    lines: list[dict],
    order_id: str | None = None,
    customer_id: str | None = None,
    region: str | None = None,
    payment_method: str | None = "Cash",
    notes: str | None = None,
    config: DBConfig | None = None,
) -> list[int]:
    """Insert one or more line items under a single invoice/order atomically."""
    if not lines:
        raise ValueError("Add at least one product line item.")
    tx_date = _valid_date_iso(transaction_date)
    now = _now_text()
    clean_order = _to_sql_str(order_id, 128) or f"INV-{datetime.now():%Y%m%d-%H%M%S}"
    clean_cust = _to_sql_str(customer_id, 128)
    clean_region = _to_sql_str(region, 255)
    clean_pay = _to_sql_str(payment_method, 64) or "Cash"
    clean_notes = _to_sql_str(notes, 500)

    prepared_lines = []
    for idx, line in enumerate(lines, start=1):
        prod = _to_sql_str(line.get("product_name") or line.get("product"), 255)
        if not prod:
            raise ValueError(f"Line {idx}: product name is required.")
        cat = _to_sql_str(line.get("category"), 255)
        qty = _valid_float(line.get("quantity"), f"Line {idx} quantity", allow_zero=False)
        unit_px = _valid_float(line.get("unit_price"), f"Line {idx} unit price", allow_zero=True)
        disc = _valid_float(line.get("discount"), f"Line {idx} discount", allow_zero=True)
        explicit_rev = _valid_float(line.get("revenue"), f"Line {idx} sales amount", allow_zero=True, allow_none=True)
        computed_rev = round(max(0.0, qty * unit_px - disc), 4)
        revenue = explicit_rev if explicit_rev is not None else computed_rev
        if disc > qty * unit_px and explicit_rev is None:
            raise ValueError(f"Line {idx}: discount cannot exceed line gross total.")

        unit_cost = _valid_float(line.get("unit_cost"), f"Line {idx} unit cost", allow_zero=True, allow_none=True)
        total_cost = round(unit_cost * qty, 4) if unit_cost is not None else _valid_float(line.get("cost"), f"Line {idx} cost", allow_zero=True, allow_none=True)
        profit = round(revenue - total_cost, 4) if total_cost is not None else None
        prepared_lines.append({
            "product_name": prod,
            "category": cat,
            "quantity": qty,
            "unit_price": unit_px,
            "discount": disc,
            "revenue": revenue,
            "cost": total_cost,
            "profit": profit,
        })

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        ledger_imp = get_manual_ledger_import_id(cur, bid)
        max_row = cur.execute(
            "SELECT COALESCE(MAX(source_row_number), 0) AS m FROM sales_records WHERE import_id = ?",
            (ledger_imp,),
        ).fetchone()["m"]
        next_row = int(max_row) + 1

        created_ids: list[int] = []
        total_rev = 0.0
        for item in prepared_lines:
            raw_payload = {
                "Order Date": tx_date,
                "Order ID": clean_order,
                "Customer ID": clean_cust,
                "Product": item["product_name"],
                "Category": item["category"],
                "Region": clean_region,
                "Quantity": item["quantity"],
                "Unit Price": item["unit_price"],
                "Discount": item["discount"],
                "Sales": item["revenue"],
                "Total Cost": item["cost"],
                "Payment Method": clean_pay,
                "Notes": clean_notes,
            }
            ext_key = f"{clean_order}|{item['product_name']}|{tx_date}"
            cur.execute(
                """
                INSERT INTO sales_records (
                    import_id, business_id, source_row_number, transaction_date, order_id, customer_id,
                    product_name, category, region, quantity, unit_price, revenue, cost, profit, discount,
                    payment_method, notes, source_type, record_status, external_key, raw_data_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', 'active', ?, ?, ?)
                """,
                (
                    ledger_imp, bid, next_row, tx_date, clean_order, clean_cust,
                    item["product_name"], item["category"], clean_region,
                    item["quantity"], item["unit_price"], item["revenue"], item["cost"], item["profit"], item["discount"],
                    clean_pay, clean_notes, ext_key, _to_json_str(raw_payload), now,
                ),
            )
            rid = int(cur.lastrowid)
            created_ids.append(rid)
            next_row += 1
            total_rev += float(item["revenue"])
            saved_row = cur.execute("SELECT * FROM sales_records WHERE record_id = ?", (rid,)).fetchone()
            log_record_history(cur, bid, "sale", rid, "create", None, _sale_snapshot_dict(saved_row), source="manual", import_id=ledger_imp)

        log_activity(
            cur,
            bid,
            "record",
            f"Entered invoice {clean_order} ({len(created_ids)} line item(s), total {total_rev:,.2f}) for {tx_date}",
            {"order_id": clean_order, "transaction_date": tx_date, "record_ids": created_ids},
        )
        return created_ids


def create_manual_sale(
    *,
    transaction_date,
    product_name: str,
    quantity: float,
    unit_price: float,
    discount: float = 0.0,
    revenue: float | None = None,
    category: str | None = None,
    order_id: str | None = None,
    customer_id: str | None = None,
    region: str | None = None,
    unit_cost: float | None = None,
    payment_method: str | None = "Cash",
    notes: str | None = None,
    config: DBConfig | None = None,
) -> int:
    ids = create_manual_invoice(
        transaction_date=transaction_date,
        lines=[{
            "product_name": product_name,
            "category": category,
            "quantity": quantity,
            "unit_price": unit_price,
            "discount": discount,
            "revenue": revenue,
            "unit_cost": unit_cost,
        }],
        order_id=order_id,
        customer_id=customer_id,
        region=region,
        payment_method=payment_method,
        notes=notes,
        config=config,
    )
    return ids[0]


# ---------- Individual Record Search, Edit, Archive & Restore ----------

def search_sales_records(
    *,
    search: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    source_filter: str = "all",
    status_filter: str = "active",
    sort_by: str = "newest_date",
    page: int = 1,
    page_size: int = 25,
    config: DBConfig | None = None,
) -> tuple[list[dict], int]:
    """Paginated search across all continuous sales records (manual and imported)."""
    order_map = {
        "newest_date": "COALESCE(sr.transaction_date, '') DESC, sr.record_id DESC",
        "oldest_date": "COALESCE(sr.transaction_date, '') ASC, sr.record_id ASC",
        "highest_sales": "COALESCE(sr.revenue, 0) DESC, sr.record_id DESC",
        "lowest_sales": "COALESCE(sr.revenue, 0) ASC, sr.record_id DESC",
        "recently_modified": "COALESCE(sr.updated_at, sr.created_at) DESC, sr.record_id DESC",
    }
    order_sql = order_map.get(sort_by, order_map["newest_date"])

    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        clauses = ["COALESCE(sr.business_id, di.business_id) = ?", "di.deleted_at IS NULL"]
        params: list = [bid]

        if status_filter in ("active", "archived"):
            clauses.append("COALESCE(sr.record_status, 'active') = ?")
            params.append(status_filter)
        if source_filter in ("manual", "imported"):
            clauses.append("COALESCE(sr.source_type, 'imported') = ?")
            params.append(source_filter)
        if start_date:
            clauses.append("sr.transaction_date IS NOT NULL AND sr.transaction_date >= ?")
            params.append(_valid_date_iso(start_date))
        if end_date:
            clauses.append("sr.transaction_date IS NOT NULL AND sr.transaction_date <= ?")
            params.append(_valid_date_iso(end_date))
        q = (search or "").strip()
        if q:
            like = f"%{q}%"
            clauses.append(
                "(COALESCE(sr.product_name, '') LIKE ? OR COALESCE(sr.order_id, '') LIKE ? "
                "OR COALESCE(sr.customer_id, '') LIKE ? OR COALESCE(sr.category, '') LIKE ? "
                "OR COALESCE(sr.notes, '') LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = " AND ".join(clauses)
        total = int(
            cur.execute(
                f"SELECT COUNT(*) AS c FROM sales_records sr JOIN data_imports di ON di.import_id = sr.import_id WHERE {where_sql}",
                params,
            ).fetchone()["c"]
        )
        offset = max(0, (int(page) - 1) * int(page_size))
        rows = cur.execute(
            f"""
            SELECT sr.*, di.file_name
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, int(page_size), offset],
        ).fetchall()
        return rows, total


def get_sales_record(record_id: int, config: DBConfig | None = None) -> dict | None:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        return cur.execute(
            """
            SELECT sr.*, di.file_name
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE sr.record_id = ? AND COALESCE(sr.business_id, di.business_id) = ? AND di.deleted_at IS NULL
            """,
            (record_id, bid),
        ).fetchone()


def update_sales_record(
    record_id: int,
    *,
    transaction_date,
    product_name: str,
    category: str | None = None,
    region: str | None = None,
    order_id: str | None = None,
    customer_id: str | None = None,
    quantity: float,
    unit_price: float,
    discount: float = 0.0,
    revenue: float | None = None,
    cost: float | None = None,
    payment_method: str | None = None,
    notes: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Edit an existing transaction (manual or imported) in place, preserving previous values in record_history."""
    tx_date = _valid_date_iso(transaction_date)
    clean_prod = _to_sql_str(product_name, 255)
    if not clean_prod:
        raise ValueError("Product name is required.")
    qty = _valid_float(quantity, "Quantity", allow_zero=False)
    unit_px = _valid_float(unit_price, "Unit price", allow_zero=True)
    disc = _valid_float(discount, "Discount", allow_zero=True)
    rev_in = _valid_float(revenue, "Sales amount", allow_zero=True, allow_none=True)
    final_rev = rev_in if rev_in is not None else round(max(0.0, qty * unit_px - disc), 4)
    final_cost = _valid_float(cost, "Total cost", allow_zero=True, allow_none=True)
    final_profit = round(final_rev - final_cost, 4) if final_cost is not None else None

    clean_cat = _to_sql_str(category, 255)
    clean_reg = _to_sql_str(region, 255)
    clean_ord = _to_sql_str(order_id, 128)
    clean_cust = _to_sql_str(customer_id, 128)
    clean_pay = _to_sql_str(payment_method, 64)
    clean_notes = _to_sql_str(notes, 500)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        existing = cur.execute(
            """
            SELECT sr.*
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE sr.record_id = ? AND COALESCE(sr.business_id, di.business_id) = ? AND di.deleted_at IS NULL
            """,
            (record_id, bid),
        ).fetchone()
        if not existing:
            raise ValueError(f"Record #{record_id} was not found.")

        prev_snap = _sale_snapshot_dict(existing)
        raw_obj = _parse_json_field(existing.get("raw_data_json"), {})
        if not isinstance(raw_obj, dict):
            raw_obj = {}
        raw_obj.update({
            "Order Date": tx_date,
            "Product": clean_prod,
            "Category": clean_cat,
            "Region": clean_reg,
            "Order ID": clean_ord,
            "Customer ID": clean_cust,
            "Quantity": qty,
            "Unit Price": unit_px,
            "Discount": disc,
            "Sales": final_rev,
            "Total Cost": final_cost,
            "Payment Method": clean_pay,
            "Notes": clean_notes,
        })
        ext_key = f"{clean_ord}|{clean_prod}|{tx_date}" if (clean_ord and clean_prod) else existing.get("external_key")

        cur.execute(
            """
            UPDATE sales_records
            SET business_id = ?, transaction_date = ?, order_id = ?, customer_id = ?,
                product_name = ?, category = ?, region = ?, quantity = ?, unit_price = ?,
                revenue = ?, cost = ?, profit = ?, discount = ?, payment_method = ?,
                notes = ?, external_key = ?, raw_data_json = ?, updated_at = ?
            WHERE record_id = ?
            """,
            (
                bid, tx_date, clean_ord, clean_cust,
                clean_prod, clean_cat, clean_reg, qty, unit_px,
                final_rev, final_cost, final_profit, disc, clean_pay,
                clean_notes, ext_key, _to_json_str(raw_obj), now, record_id,
            ),
        )
        updated = cur.execute("SELECT * FROM sales_records WHERE record_id = ?", (record_id,)).fetchone()
        log_record_history(
            cur, bid, "sale", record_id, "edit", prev_snap, _sale_snapshot_dict(updated),
            source="manual", import_id=existing["import_id"],
        )
        _refresh_parent_import_rollup(cur, existing["import_id"])
        log_activity(cur, bid, "record", f"Edited sale record #{record_id} ({clean_prod}, {tx_date})")
        return updated


def set_sales_record_status(record_id: int, status: str, config: DBConfig | None = None) -> bool:
    """Archive or restore one sales record while logging history."""
    if status not in ("active", "archived"):
        raise ValueError("Invalid record status.")
    now = _now_text()
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        existing = cur.execute(
            """
            SELECT sr.*
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE sr.record_id = ? AND COALESCE(sr.business_id, di.business_id) = ? AND di.deleted_at IS NULL
            """,
            (record_id, bid),
        ).fetchone()
        if not existing:
            return False
        prev_snap = _sale_snapshot_dict(existing)
        cur.execute(
            "UPDATE sales_records SET business_id = ?, record_status = ?, updated_at = ? WHERE record_id = ?",
            (bid, status, now, record_id),
        )
        updated = cur.execute("SELECT * FROM sales_records WHERE record_id = ?", (record_id,)).fetchone()
        action = "archive" if status == "archived" else "restore"
        log_record_history(cur, bid, "sale", record_id, action, prev_snap, _sale_snapshot_dict(updated), source="manual")
        _refresh_parent_import_rollup(cur, existing["import_id"])
        log_activity(cur, bid, "record", f"{action.capitalize()}d sale record #{record_id}")
        return True


# ---------- Products Catalog ----------

def upsert_product(
    name: str,
    current_price: float,
    *,
    sku: str | None = None,
    category: str | None = None,
    unit_cost: float | None = None,
    notes: str | None = None,
    product_id: int | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Add or update a catalog product. Never alters past transaction prices in sales_records."""
    clean_name = _to_sql_str(name, 255)
    if not clean_name:
        raise ValueError("Product name is required.")
    price = _valid_float(current_price, "Selling price", allow_zero=True)
    cost = _valid_float(unit_cost, "Unit cost", allow_zero=True, allow_none=True)
    clean_sku = _to_sql_str(sku, 64)
    clean_cat = _to_sql_str(category, 255)
    clean_notes = _to_sql_str(notes, 500)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        existing = None
        if product_id is not None:
            existing = cur.execute(
                "SELECT * FROM products WHERE product_id = ? AND business_id = ?",
                (product_id, bid),
            ).fetchone()
        else:
            existing = cur.execute(
                "SELECT * FROM products WHERE business_id = ? AND name = ? COLLATE NOCASE",
                (bid, clean_name),
            ).fetchone()

        if existing:
            cur.execute(
                """
                UPDATE products
                SET sku = ?, name = ?, category = ?, current_price = ?, unit_cost = ?, notes = ?,
                    status = 'active', updated_at = ?
                WHERE product_id = ? AND business_id = ?
                """,
                (clean_sku, clean_name, clean_cat, price, cost, clean_notes, now, existing["product_id"], bid),
            )
            pid = int(existing["product_id"])
            updated = cur.execute("SELECT * FROM products WHERE product_id = ?", (pid,)).fetchone()
            log_record_history(cur, bid, "product", pid, "edit", existing, updated, source="manual")
            log_activity(cur, bid, "catalog", f"Updated product '{clean_name}' (price {price:,.2f})")
            return updated

        cur.execute(
            """
            INSERT INTO products (business_id, sku, name, category, current_price, unit_cost, notes, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (bid, clean_sku, clean_name, clean_cat, price, cost, clean_notes, now, now),
        )
        pid = int(cur.lastrowid)
        created = cur.execute("SELECT * FROM products WHERE product_id = ?", (pid,)).fetchone()
        log_record_history(cur, bid, "product", pid, "create", None, created, source="manual")
        log_activity(cur, bid, "catalog", f"Added product '{clean_name}'")
        return created


def list_products(status: str = "active", config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        return cur.execute(
            "SELECT * FROM products WHERE business_id = ? AND status = ? ORDER BY name COLLATE NOCASE",
            (bid, status),
        ).fetchall()


def set_product_status(product_id: int, status: str, config: DBConfig | None = None) -> bool:
    if status not in ("active", "archived"):
        raise ValueError("Invalid status.")
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        cur.execute(
            "UPDATE products SET status = ?, updated_at = ? WHERE product_id = ? AND business_id = ?",
            (status, _now_text(), product_id, bid),
        )
        return cur.rowcount > 0


# ---------- Customers Directory ----------

def upsert_customer(
    name: str,
    *,
    customer_code: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    region: str | None = None,
    notes: str | None = None,
    customer_id: int | None = None,
    config: DBConfig | None = None,
) -> dict:
    clean_name = _to_sql_str(name, 255)
    if not clean_name:
        raise ValueError("Customer name is required.")
    clean_code = _to_sql_str(customer_code, 64) or clean_name
    clean_phone = _to_sql_str(phone, 40)
    clean_email = _to_sql_str(email, 160)
    clean_reg = _to_sql_str(region, 255)
    clean_notes = _to_sql_str(notes, 500)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        existing = None
        if customer_id is not None:
            existing = cur.execute(
                "SELECT * FROM customers WHERE customer_id = ? AND business_id = ?",
                (customer_id, bid),
            ).fetchone()
        else:
            existing = cur.execute(
                "SELECT * FROM customers WHERE business_id = ? AND customer_code = ? COLLATE NOCASE",
                (bid, clean_code),
            ).fetchone()

        if existing:
            cur.execute(
                """
                UPDATE customers
                SET customer_code = ?, name = ?, phone = ?, email = ?, region = ?, notes = ?,
                    status = 'active', updated_at = ?
                WHERE customer_id = ? AND business_id = ?
                """,
                (clean_code, clean_name, clean_phone, clean_email, clean_reg, clean_notes, now, existing["customer_id"], bid),
            )
            cid = int(existing["customer_id"])
            updated = cur.execute("SELECT * FROM customers WHERE customer_id = ?", (cid,)).fetchone()
            log_record_history(cur, bid, "customer", cid, "edit", existing, updated, source="manual")
            return updated

        cur.execute(
            """
            INSERT INTO customers (business_id, customer_code, name, phone, email, region, notes, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (bid, clean_code, clean_name, clean_phone, clean_email, clean_reg, clean_notes, now, now),
        )
        cid = int(cur.lastrowid)
        created = cur.execute("SELECT * FROM customers WHERE customer_id = ?", (cid,)).fetchone()
        log_record_history(cur, bid, "customer", cid, "create", None, created, source="manual")
        log_activity(cur, bid, "catalog", f"Added customer '{clean_name}'")
        return created


def list_customers(status: str = "active", config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        return cur.execute(
            "SELECT * FROM customers WHERE business_id = ? AND status = ? ORDER BY name COLLATE NOCASE",
            (bid, status),
        ).fetchall()


# ---------- Operating Expenses ----------

def create_expense(
    *,
    expense_date,
    category: str,
    title: str,
    amount: float,
    payment_method: str | None = "Cash",
    notes: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    ex_date = _valid_date_iso(expense_date)
    clean_cat = _to_sql_str(category, 120) or "Other"
    clean_title = _to_sql_str(title, 255)
    if not clean_title:
        raise ValueError("Expense description/title is required.")
    amt = _valid_float(amount, "Expense amount", allow_zero=False)
    clean_pay = _to_sql_str(payment_method, 64) or "Cash"
    clean_notes = _to_sql_str(notes, 500)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        cur.execute(
            """
            INSERT INTO expenses (business_id, expense_date, category, title, amount, payment_method, notes, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (bid, ex_date, clean_cat, clean_title, amt, clean_pay, clean_notes, now, now),
        )
        eid = int(cur.lastrowid)
        row = cur.execute("SELECT * FROM expenses WHERE expense_id = ?", (eid,)).fetchone()
        log_record_history(cur, bid, "expense", eid, "create", None, row, source="manual")
        log_activity(cur, bid, "record", f"Added expense '{clean_title}' ({amt:,.2f}) on {ex_date}")
        return row


def list_expenses(
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    status: str = "active",
    config: DBConfig | None = None,
) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        clauses = ["business_id = ?", "status = ?"]
        params: list = [bid, status]
        if start_date:
            clauses.append("expense_date >= ?")
            params.append(_valid_date_iso(start_date))
        if end_date:
            clauses.append("expense_date <= ?")
            params.append(_valid_date_iso(end_date))
        return cur.execute(
            f"SELECT * FROM expenses WHERE {' AND '.join(clauses)} ORDER BY expense_date DESC, expense_id DESC",
            params,
        ).fetchall()


def update_expense(
    expense_id: int,
    *,
    expense_date,
    category: str,
    title: str,
    amount: float,
    payment_method: str | None = None,
    notes: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    ex_date = _valid_date_iso(expense_date)
    clean_cat = _to_sql_str(category, 120) or "Other"
    clean_title = _to_sql_str(title, 255)
    if not clean_title:
        raise ValueError("Expense title is required.")
    amt = _valid_float(amount, "Expense amount", allow_zero=False)
    clean_pay = _to_sql_str(payment_method, 64)
    clean_notes = _to_sql_str(notes, 500)
    now = _now_text()

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        existing = cur.execute(
            "SELECT * FROM expenses WHERE expense_id = ? AND business_id = ?",
            (expense_id, bid),
        ).fetchone()
        if not existing:
            raise ValueError(f"Expense #{expense_id} was not found.")
        cur.execute(
            """
            UPDATE expenses
            SET expense_date = ?, category = ?, title = ?, amount = ?, payment_method = ?, notes = ?, updated_at = ?
            WHERE expense_id = ? AND business_id = ?
            """,
            (ex_date, clean_cat, clean_title, amt, clean_pay, clean_notes, now, expense_id, bid),
        )
        updated = cur.execute("SELECT * FROM expenses WHERE expense_id = ?", (expense_id,)).fetchone()
        log_record_history(cur, bid, "expense", expense_id, "edit", existing, updated, source="manual")
        log_activity(cur, bid, "record", f"Edited expense #{expense_id} ({clean_title})")
        return updated


def set_expense_status(expense_id: int, status: str, config: DBConfig | None = None) -> bool:
    if status not in ("active", "archived"):
        raise ValueError("Invalid status.")
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        existing = cur.execute("SELECT * FROM expenses WHERE expense_id = ? AND business_id = ?", (expense_id, bid)).fetchone()
        if not existing:
            return False
        cur.execute("UPDATE expenses SET status = ?, updated_at = ? WHERE expense_id = ?", (status, _now_text(), expense_id))
        updated = cur.execute("SELECT * FROM expenses WHERE expense_id = ?", (expense_id,)).fetchone()
        log_record_history(cur, bid, "expense", expense_id, "archive" if status == "archived" else "restore", existing, updated, source="manual")
        return True


# ---------- Manual Customer Feedback / Reviews ----------

def create_manual_review(
    *,
    review_date,
    review_text: str,
    product_name: str | None = None,
    category: str | None = None,
    region: str | None = None,
    rating: float | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Save a manually entered customer review and run offline scikit-learn sentiment classification."""
    from src.analysis.sentiment_analysis import analyze_reviews

    rv_date = _valid_date_iso(review_date)
    clean_text = _to_sql_str(review_text, 4000)
    if not clean_text or len(clean_text) < 2:
        raise ValueError("Enter customer feedback text.")
    clean_prod = _to_sql_str(product_name, 255)
    clean_cat = _to_sql_str(category, 255)
    clean_reg = _to_sql_str(region, 255)
    rating_val = _valid_float(rating, "Rating", allow_zero=True, allow_none=True)

    mini = pd.DataFrame({"_review": [clean_text], "_rating": [rating_val] if rating_val is not None else [None]})
    try:
        scored = analyze_reviews(mini, "_review", "_rating" if rating_val is not None else None).iloc[0]
        pred_sent = str(scored.get("Predicted_Sentiment") or "Neutral")
        conf = _to_sql_decimal(scored.get("Sentiment_Confidence"), 2)
        comb = str(scored.get("Combined_Sentiment") or pred_sent)
        basis = str(scored.get("Sentiment_Basis") or "Offline model")
        clean_rating = _to_sql_decimal(scored.get("Rating_Clean"), 2) if rating_val is not None else None
    except Exception:
        pred_sent, conf, comb, basis = "Neutral", 50.0, "Neutral", "Manual entry"
        clean_rating = _to_sql_decimal(rating_val, 2)

    now = _now_text()
    themes = _extract_themes(clean_text)
    raw_payload = {
        "Order Date": rv_date,
        "Product": clean_prod,
        "Category": clean_cat,
        "Region": clean_reg,
        "Rating": clean_rating,
        "Review Text": clean_text,
    }

    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _ensure_business(cur)
        ledger_imp = get_manual_ledger_import_id(cur, bid)
        max_row = cur.execute(
            "SELECT COALESCE(MAX(source_row_number), 0) AS m FROM customer_reviews WHERE import_id = ?",
            (ledger_imp,),
        ).fetchone()["m"]
        cur.execute(
            """
            INSERT INTO customer_reviews (
                import_id, business_id, record_id, source_row_number, review_date,
                product_name, category, region, rating, review_text,
                predicted_sentiment, sentiment_confidence, combined_sentiment, sentiment_basis,
                themes_json, raw_data_json, source_type, record_status, created_at
            )
            VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', 'active', ?)
            """,
            (
                ledger_imp, bid, int(max_row) + 1, rv_date, clean_prod, clean_cat, clean_reg, clean_rating,
                clean_text, pred_sent, conf, comb, basis, _to_json_str(themes), _to_json_str(raw_payload), now,
            ),
        )
        rid = int(cur.lastrowid)
        row = cur.execute("SELECT * FROM customer_reviews WHERE review_id = ?", (rid,)).fetchone()
        log_record_history(cur, bid, "review", rid, "create", None, row, source="manual", import_id=ledger_imp)
        log_activity(cur, bid, "record", f"Added customer review #{rid} ({comb})")
        return row


def list_reviews_ledger(status: str = "active", limit: int = 200, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        return cur.execute(
            """
            SELECT cr.*, di.file_name
            FROM customer_reviews cr
            JOIN data_imports di ON di.import_id = cr.import_id
            WHERE COALESCE(cr.business_id, di.business_id) = ?
              AND di.deleted_at IS NULL
              AND COALESCE(cr.record_status, 'active') = ?
            ORDER BY COALESCE(cr.review_date, '') DESC, cr.review_id DESC
            LIMIT ?
            """,
            (bid, status, int(limit)),
        ).fetchall()


# ---------- Audit Histories ----------

def list_record_history(
    entity_type: str | None = None,
    entity_id: int | None = None,
    limit: int = 150,
    config: DBConfig | None = None,
) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        clauses = ["business_id = ?"]
        params: list = [bid]
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if entity_id is not None:
            clauses.append("entity_id = ?")
            params.append(int(entity_id))
        rows = cur.execute(
            f"SELECT * FROM record_history WHERE {' AND '.join(clauses)} ORDER BY history_id DESC LIMIT ?",
            [*params, int(limit)],
        ).fetchall()
        for r in rows:
            r["previous_json"] = _parse_json_field(r.get("previous_json"), None)
            r["new_json"] = _parse_json_field(r.get("new_json"), None)
        return rows


def list_activity_history(limit: int = 150, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        rows = cur.execute(
            "SELECT * FROM activity_history WHERE business_id = ? ORDER BY activity_id DESC LIMIT ?",
            (bid, int(limit)),
        ).fetchall()
        for r in rows:
            r["details_json"] = _parse_json_field(r.get("details_json"), {})
        return rows
