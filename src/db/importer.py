"""Option C CSV & Excel Import System: manual column mapping, row validation, conflict check,
Append / Update / Controlled Replacement modes, import history, and PIN-protected rollback.
"""
import math

import pandas as pd

from src.analysis.column_detection import clean_numeric, detect_columns, find_column
from src.analysis.pipeline import run_analysis
from src.db.config import DBConfig
from src.db.connection import db_cursor, get_connection
from src.db.records import _refresh_parent_import_rollup, _sale_snapshot_dict, log_record_history
from src.db.repository import (
    _business_id,
    _ensure_business,
    _fast_date_col,
    _fast_dec_col,
    _fast_raw_json_list,
    _fast_str_col,
    _now_text,
    _parse_json_field,
    _require_pin,
    _to_json_str,
    _to_sql_str,
    compute_dataframe_hash,
    log_activity,
    save_import_and_analysis,
)

MAPPING_FIELDS = (
    ("date", "Order / Transaction Date"),
    ("order", "Invoice / Order ID"),
    ("product", "Product Name"),
    ("category", "Category"),
    ("quantity", "Quantity"),
    ("price", "Unit Price"),
    ("revenue", "Sales Amount"),
    ("cost", "Unit / Total Cost"),
    ("discount", "Discount"),
    ("customer", "Customer ID / Name"),
    ("region", "Region / Country"),
    ("payment", "Payment Method"),
    ("notes", "Notes"),
    ("review", "Review Text"),
    ("rating", "Rating"),
)


def suggest_column_mapping(df: pd.DataFrame) -> dict[str, str | None]:
    """Auto-detect columns cleanly while adding payment & notes suggestions."""
    detected = detect_columns(df)
    used = {v for v in detected.values() if v is not None}
    cols = list(df.columns)
    detected["payment"] = find_column(cols, ["payment_method", "payment_mode", "payment", "pay_mode"], skip=used)
    if detected["payment"]:
        used.add(detected["payment"])
    detected["notes"] = find_column(cols, ["notes", "note", "remarks", "memo"], skip=used)
    return detected


def apply_column_mapping(raw_df: pd.DataFrame, mapping: dict[str, str | None]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Apply user-chosen mapping, validate row types/values, and split into (valid_df, invalid_df, stats)."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(), pd.DataFrame(), {"incoming_count": 0, "valid_count": 0, "invalid_count": 0}

    df = raw_df.loc[:, ~raw_df.columns.duplicated()].copy()
    has_sales_col = bool(mapping.get("revenue") or (mapping.get("price") and mapping.get("quantity")) or mapping.get("price"))
    has_rev_col = bool(mapping.get("review"))
    if not has_sales_col and not has_rev_col:
        raise ValueError("Map at least a Sales/Price column or a Review Text column before importing.")

    # Standardize mapped columns into a clean normalized DataFrame copy for run_analysis & validation
    norm = pd.DataFrame(index=df.index)
    canonical_names = {
        "date": "Order Date",
        "order": "Order ID",
        "product": "Product",
        "category": "Category",
        "quantity": "Quantity",
        "price": "Price",
        "revenue": "Sales",
        "cost": mapping.get("cost") or "Cost",
        "discount": "Discount",
        "customer": "Customer ID",
        "region": "Region",
        "payment": "Payment Method",
        "notes": "Notes",
        "review": "Review Text",
        "rating": "Rating",
    }
    for field, out_name in canonical_names.items():
        src_col = mapping.get(field)
        if src_col and src_col in df.columns:
            norm[out_name] = df[src_col]

    reasons = [[] for _ in range(len(df))]

    if mapping.get("date") and "Order Date" in norm:
        parsed_dates = pd.to_datetime(norm["Order Date"], errors="coerce")
        bad_date = norm["Order Date"].notna() & (norm["Order Date"].astype(str).str.strip() != "") & parsed_dates.isna()
        for idx in df.index[bad_date]:
            reasons[df.index.get_loc(idx)].append("Invalid date")
        # Require usable date when date column is mapped and sales data is present
        empty_date = norm["Order Date"].isna() | (norm["Order Date"].astype(str).str.strip() == "")
        if has_sales_col:
            for idx in df.index[empty_date]:
                reasons[df.index.get_loc(idx)].append("Missing date")

    if "Quantity" in norm:
        q_num = clean_numeric(norm["Quantity"])
        bad_q = norm["Quantity"].notna() & q_num.isna()
        neg_q = q_num.notna() & (q_num <= 0)
        for idx in df.index[bad_q]:
            reasons[df.index.get_loc(idx)].append("Invalid quantity")
        for idx in df.index[neg_q]:
            reasons[df.index.get_loc(idx)].append("Non-positive quantity")
        norm["Quantity"] = q_num

    for num_col, lbl in (("Price", "unit price"), ("Sales", "sales amount"), ("Discount", "discount")):
        if num_col in norm:
            vals = clean_numeric(norm[num_col])
            bad_v = norm[num_col].notna() & vals.isna()
            neg_v = vals.notna() & (vals < 0)
            for idx in df.index[bad_v]:
                reasons[df.index.get_loc(idx)].append(f"Invalid {lbl}")
            for idx in df.index[neg_v]:
                reasons[df.index.get_loc(idx)].append(f"Negative {lbl}")
            norm[num_col] = vals

    invalid_mask = pd.Series([bool(r) for r in reasons], index=df.index)
    invalid_df = df[invalid_mask].copy()
    if not invalid_df.empty:
        invalid_df["Validation Issue"] = [", ".join(reasons[df.index.get_loc(i)]) for i in invalid_df.index]

    valid_df = norm[~invalid_mask].reset_index(drop=True)
    # Preserve cost header name so prepare_sales_data detects Unit Cost vs Total Cost accurately
    cost_src = mapping.get("cost")
    if cost_src and cost_src in df.columns and cost_src not in valid_df.columns:
        valid_df[cost_src] = df.loc[~invalid_mask, cost_src].reset_index(drop=True)

    return valid_df, invalid_df, {
        "incoming_count": len(df),
        "valid_count": len(valid_df),
        "invalid_count": len(invalid_df),
    }


def _row_keys_for_df(valid_df: pd.DataFrame) -> list[str | None]:
    if valid_df.empty:
        return []
    orders = valid_df["Order ID"].astype("string").str.strip() if "Order ID" in valid_df.columns else pd.Series([pd.NA] * len(valid_df))
    prods = valid_df["Product"].astype("string").str.strip() if "Product" in valid_df.columns else pd.Series([pd.NA] * len(valid_df))
    if "Order Date" in valid_df.columns:
        dates = pd.to_datetime(valid_df["Order Date"], errors="coerce").dt.strftime("%Y-%m-%d")
    else:
        dates = pd.Series([pd.NA] * len(valid_df))

    keys: list[str | None] = []
    for o, p, d in zip(orders.tolist(), prods.tolist(), dates.tolist()):
        o_ok = None if (o is pd.NA or o is None or str(o).lower() in ("nan", "none", "")) else str(o)
        p_ok = None if (p is pd.NA or p is None or str(p).lower() in ("nan", "none", "")) else str(p)
        d_ok = None if (d is pd.NA or d is None or str(d).lower() in ("nan", "none", "nat", "")) else str(d)
        if o_ok and p_ok:
            keys.append(f"{o_ok}|{p_ok}|{d_ok or ''}")
        elif o_ok and d_ok:
            keys.append(f"{o_ok}||{d_ok}")
        else:
            keys.append(None)
    return keys


def preview_import_plan(
    raw_df: pd.DataFrame,
    mapping: dict[str, str | None],
    *,
    mode: str = "append",
    target_dataset_id: int | None = None,
    target_import_id: int | None = None,
    conflict_policy: str = "skip_edited",
    config: DBConfig | None = None,
) -> dict:
    """Compute dry-run summary of additions, updates, duplicates, conflicts, and replacement scope."""
    if mode not in ("append", "update", "replace"):
        raise ValueError(f"Unsupported import mode '{mode}'.")

    valid_df, invalid_df, counts = apply_column_mapping(raw_df, mapping)
    keys = _row_keys_for_df(valid_df)

    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        ds_row = None
        if target_dataset_id is not None:
            ds_row = cur.execute(
                "SELECT * FROM datasets WHERE dataset_id = ? AND business_id = ?",
                (target_dataset_id, bid),
            ).fetchone()
            if not ds_row:
                raise ValueError(f"Destination dataset #{target_dataset_id} not found.")

        existing_rows = cur.execute(
            """
            SELECT sr.record_id, sr.external_key, sr.source_type, sr.updated_at, sr.import_id, sr.transaction_date
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE COALESCE(sr.business_id, di.business_id) = ?
              AND di.deleted_at IS NULL
              AND COALESCE(sr.record_status, 'active') = 'active'
            """,
            (bid,),
        ).fetchall()

    by_key: dict[str, dict] = {}
    for er in existing_rows:
        ek = er.get("external_key")
        if ek:
            by_key[ek] = er

    if target_import_id is not None:
        scope_rows = [r for r in existing_rows if int(r["import_id"]) == int(target_import_id)]
    elif ds_row is not None:
        s_iso, e_iso = ds_row["start_date"], ds_row["end_date"]
        scope_rows = [
            r for r in existing_rows
            if r.get("transaction_date") and s_iso <= r["transaction_date"] <= e_iso
        ]
    else:
        scope_rows = []

    matched_keys = [k for k in keys if k and k in by_key]
    edited_conflicts = [
        k for k in matched_keys
        if by_key[k].get("updated_at") is not None or by_key[k].get("source_type") == "manual"
    ]

    if mode == "append":
        dup_cnt = len(matched_keys)
        add_cnt = max(0, len(valid_df) - dup_cnt)
        upd_cnt = 0
        rem_cnt = 0
    elif mode == "update":
        dup_cnt = len(matched_keys)
        if conflict_policy == "skip_edited":
            upd_cnt = max(0, len(matched_keys) - len(edited_conflicts))
        else:
            upd_cnt = len(matched_keys)
        add_cnt = max(0, len(valid_df) - len(matched_keys))
        rem_cnt = 0
    else:  # replace
        rem_cnt = len(scope_rows)
        add_cnt = len(valid_df)
        upd_cnt = 0
        dup_cnt = len(matched_keys)

    return {
        **counts,
        "mode": mode,
        "valid_df": valid_df,
        "invalid_df": invalid_df,
        "row_keys": keys,
        "existing_scope_count": len(scope_rows),
        "to_add_count": add_cnt,
        "to_update_count": upd_cnt,
        "duplicate_count": dup_cnt,
        "conflict_edited_count": len(edited_conflicts),
        "to_replace_remove_count": rem_cnt,
        "target_dataset": ds_row,
        "target_import_id": target_import_id,
    }


def apply_import_plan(
    raw_df: pd.DataFrame,
    filename: str,
    file_type: str,
    mapping: dict[str, str | None],
    *,
    mode: str = "append",
    target_dataset_id: int | None = None,
    target_import_id: int | None = None,
    conflict_policy: str = "skip_edited",
    pin: str | None = None,
    currency: str = "",
    file_hash: str | None = None,
    config: DBConfig | None = None,
) -> dict:
    """Execute Option C import (append / update / replace) atomically with full history & rollback."""
    if mode == "replace":
        _require_pin(pin)
        if target_dataset_id is None and target_import_id is None:
            raise ValueError("Controlled replacement requires selecting a destination dataset or import scope.")

    plan = preview_import_plan(
        raw_df,
        mapping,
        mode=mode,
        target_dataset_id=target_dataset_id,
        target_import_id=target_import_id,
        conflict_policy=conflict_policy,
        config=config,
    )
    valid_df = plan["valid_df"]
    if valid_df.empty:
        raise ValueError("No valid rows remain after validation.")

    effective_hash = file_hash or compute_dataframe_hash(raw_df)
    analysis = run_analysis(valid_df, filename, file_hash=effective_hash, currency=currency)

    # Pure append when zero matched external keys and append mode can reuse fast bulk save + import_history log
    if mode == "append" and plan["duplicate_count"] == 0:
        import_id = save_import_and_analysis(valid_df, analysis, file_type, effective_hash, config=config)
        with db_cursor(commit=True, config=config) as (_, cur):
            bid = _business_id(cur)
            cur.execute(
                """
                INSERT INTO import_history (
                    business_id, import_id, target_dataset_id, original_filename, file_hash,
                    import_mode, added_count, updated_count, rejected_count, duplicate_count,
                    removed_count, status, column_mapping_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'append', ?, 0, ?, 0, 0, 'completed', ?, ?)
                """,
                (
                    bid, import_id, target_dataset_id, filename[:255], effective_hash[:64],
                    len(valid_df), plan["invalid_count"], _to_json_str(mapping), _now_text(),
                ),
            )
            hist_id = int(cur.lastrowid)
            log_activity(cur, bid, "import", f"Imported '{filename}' (append: +{len(valid_df):,} rows)")
        return {
            "import_id": import_id,
            "history_id": hist_id,
            "analysis": analysis,
            "added": len(valid_df),
            "updated": 0,
            "rejected": plan["invalid_count"],
            "duplicates": 0,
            "removed": 0,
        }

    # Update / Replace / Append-skip-duplicates in a single atomic transaction
    conn = get_connection(config)
    cur = conn.cursor()
    now = _now_text()
    try:
        bid = _ensure_business(cur)
        ds_row = plan["target_dataset"]
        removed_count = 0
        updated_count = 0
        added_count = 0
        skipped_dup = 0

        # Prepare incoming rows cleanly
        df = analysis.df.reset_index(drop=True)
        n = len(df)
        keys = plan["row_keys"]
        source_cols = list(analysis.source_columns)
        present = [c for c in source_cols if c in df.columns]
        cost_col = "_cost_total" if "_cost_total" in df.columns else "_cost"
        dates = _fast_date_col(df, "_date", n)
        orders = _fast_str_col(df, "_order", 128, n)
        customers = _fast_str_col(df, "_customer", 128, n)
        products = _fast_str_col(df, "_product", 255, n)
        categories = _fast_str_col(df, "_category", 255, n)
        regions = _fast_str_col(df, "_region", 255, n)
        payments = _fast_str_col(df, "Payment Method", 64, n) if "Payment Method" in df.columns else [None] * n
        notes_col = _fast_str_col(df, "Notes", 500, n) if "Notes" in df.columns else [None] * n
        quantities = _fast_dec_col(df, "_quantity", 4, n)
        prices = _fast_dec_col(df, "_price", 4, n)
        revenues = _fast_dec_col(df, "_revenue", 4, n)
        costs = _fast_dec_col(df, cost_col, 4, n)
        profits = _fast_dec_col(df, "_profit", 4, n)
        discounts = _fast_dec_col(df, "_discount", 4, n)
        raw_jsons = _fast_raw_json_list(df, present, n)

        period_start = min([d for d in dates if d], default=None)
        period_end = max([d for d in dates if d], default=None)

        cur.execute(
            """
            INSERT INTO data_imports (
                business_id, file_name, file_type, dataset_type, uploaded_at,
                total_rows, imported_rows, failed_rows, import_status,
                file_hash, source_columns_json, detected_columns_json, meta_json,
                period_start, period_end
            )
            VALUES (?, ?, ?, 'sales', ?, ?, 0, ?, 'pending', ?, ?, ?, ?, ?, ?)
            """,
            (
                bid, filename[:255], str(file_type).lower().lstrip(".")[:20], now,
                plan["incoming_count"], plan["invalid_count"], effective_hash[:64],
                _to_json_str(source_cols), _to_json_str(analysis.detected), _to_json_str(analysis.meta),
                period_start, period_end,
            ),
        )
        new_import_id = int(cur.lastrowid)

        # Lookup existing active records indexed by external_key
        existing_rows = cur.execute(
            """
            SELECT sr.*
            FROM sales_records sr
            JOIN data_imports di ON di.import_id = sr.import_id
            WHERE COALESCE(sr.business_id, di.business_id) = ?
              AND di.deleted_at IS NULL
              AND COALESCE(sr.record_status, 'active') = 'active'
            """,
            (bid,),
        ).fetchall()
        by_key = {r["external_key"]: r for r in existing_rows if r.get("external_key")}

        # Controlled replacement: archive ONLY records in the targeted dataset date range or target_import_id
        affected_imports: set[int] = set()
        if mode == "replace":
            if target_import_id is not None:
                scope_rows = [r for r in existing_rows if int(r["import_id"]) == int(target_import_id)]
            else:
                s_iso, e_iso = ds_row["start_date"], ds_row["end_date"]
                scope_rows = [
                    r for r in existing_rows
                    if r.get("transaction_date") and s_iso <= r["transaction_date"] <= e_iso
                ]
            for sr in scope_rows:
                prev_snap = _sale_snapshot_dict(sr)
                cur.execute(
                    "UPDATE sales_records SET business_id = ?, record_status = 'archived', "
                    "modified_by_import_id = ?, updated_at = ? WHERE record_id = ?",
                    (bid, new_import_id, now, sr["record_id"]),
                )
                log_record_history(
                    cur, bid, "sale", sr["record_id"], "import_replace_archive",
                    prev_snap, {**prev_snap, "record_status": "archived"},
                    source="import", import_id=new_import_id,
                )
                affected_imports.add(int(sr["import_id"]))
                removed_count += 1

        insert_rows = []
        for i in range(n):
            k = keys[i]
            match = by_key.get(k) if (k and mode != "replace") else None

            if match and mode == "append":
                skipped_dup += 1
                continue

            if match and mode == "update":
                is_edited = (match.get("updated_at") is not None) or (match.get("source_type") == "manual")
                if is_edited and conflict_policy == "skip_edited":
                    skipped_dup += 1
                    continue
                prev_snap = _sale_snapshot_dict(match)
                cur.execute(
                    """
                    UPDATE sales_records
                    SET business_id = ?, transaction_date = ?, order_id = ?, customer_id = ?,
                        product_name = ?, category = ?, region = ?, quantity = ?, unit_price = ?,
                        revenue = ?, cost = ?, profit = ?, discount = ?, payment_method = ?,
                        notes = ?, raw_data_json = ?, modified_by_import_id = ?, updated_at = ?
                    WHERE record_id = ?
                    """,
                    (
                        bid, dates[i], orders[i], customers[i], products[i], categories[i], regions[i],
                        quantities[i], prices[i], revenues[i], costs[i], profits[i], discounts[i],
                        payments[i], notes_col[i], raw_jsons[i], new_import_id, now, match["record_id"],
                    ),
                )
                updated_row = cur.execute("SELECT * FROM sales_records WHERE record_id = ?", (match["record_id"],)).fetchone()
                log_record_history(
                    cur, bid, "sale", match["record_id"], "import_update",
                    prev_snap, _sale_snapshot_dict(updated_row),
                    source="import", import_id=new_import_id,
                )
                affected_imports.add(int(match["import_id"]))
                updated_count += 1
                continue

            insert_rows.append((
                new_import_id, bid, i + 1, dates[i], orders[i], customers[i],
                products[i], categories[i], regions[i], quantities[i], prices[i],
                revenues[i], costs[i], profits[i], discounts[i], payments[i], notes_col[i],
                k, raw_jsons[i], now,
            ))

        if insert_rows:
            insert_sql = """
                INSERT INTO sales_records (
                    import_id, business_id, source_row_number, transaction_date, order_id, customer_id,
                    product_name, category, region, quantity, unit_price, revenue,
                    cost, profit, discount, payment_method, notes, source_type, record_status,
                    external_key, raw_data_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', 'active', ?, ?, ?)
            """
            for start in range(0, len(insert_rows), 10_000):
                cur.executemany(insert_sql, insert_rows[start : start + 10_000])
            added_count = len(insert_rows)

        total_rev = sum(float(r[11] or 0.0) for r in insert_rows)
        total_prof = sum(float(r[13] or 0.0) for r in insert_rows)
        cur.execute(
            """
            INSERT INTO analysis_snapshots (import_id, business_id, kpis_json, insights_json, briefing_text, summary_stats_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                new_import_id,
                bid,
                _to_json_str(analysis.kpis),
                _to_json_str(analysis.insights),
                analysis.briefing or "",
                _to_json_str({
                    "row_count": added_count,
                    "column_count": len(source_cols),
                    "has_sales_data": True,
                    "has_reviews": False,
                    "review_count": 0,
                    "sales_row_count": added_count,
                    "total_revenue": total_rev,
                    "total_profit": total_prof,
                    "review_row_count": 0,
                }),
            ),
        )
        cur.execute(
            "UPDATE data_imports SET imported_rows = ?, import_status = 'completed' WHERE import_id = ?",
            (added_count + updated_count, new_import_id),
        )
        for imp_id in affected_imports:
            _refresh_parent_import_rollup(cur, imp_id)

        cur.execute(
            """
            INSERT INTO import_history (
                business_id, import_id, target_dataset_id, original_filename, file_hash,
                import_mode, added_count, updated_count, rejected_count, duplicate_count,
                removed_count, status, column_mapping_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
            """,
            (
                bid, new_import_id, target_dataset_id, filename[:255], effective_hash[:64],
                mode, added_count, updated_count, plan["invalid_count"], skipped_dup,
                removed_count, _to_json_str(mapping), now,
            ),
        )
        hist_id = int(cur.lastrowid)
        log_activity(
            cur,
            bid,
            "import",
            f"Imported '{filename}' ({mode}: +{added_count:,} added, {updated_count:,} updated, {removed_count:,} replaced)",
            {"history_id": hist_id, "import_id": new_import_id, "mode": mode},
        )
        conn.commit()
        return {
            "import_id": new_import_id,
            "history_id": hist_id,
            "analysis": analysis,
            "added": added_count,
            "updated": updated_count,
            "rejected": plan["invalid_count"],
            "duplicates": skipped_dup,
            "removed": removed_count,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def list_import_history(limit: int = 100, config: DBConfig | None = None) -> list[dict]:
    with db_cursor(config=config) as (_, cur):
        bid = _business_id(cur)
        rows = cur.execute(
            """
            SELECT ih.*, d.name AS dataset_name
            FROM import_history ih
            LEFT JOIN datasets d ON d.dataset_id = ih.target_dataset_id
            WHERE ih.business_id = ?
            ORDER BY ih.history_id DESC
            LIMIT ?
            """,
            (bid, int(limit)),
        ).fetchall()
        for r in rows:
            r["column_mapping_json"] = _parse_json_field(r.get("column_mapping_json"), {})
        return rows


def rollback_import(history_id: int, pin: str, config: DBConfig | None = None) -> dict:
    """Safely undo an import: archives newly inserted rows and restores modified/replaced rows from record_history."""
    _require_pin(pin)
    now = _now_text()
    with db_cursor(commit=True, config=config) as (_, cur):
        bid = _business_id(cur)
        ih = cur.execute(
            "SELECT * FROM import_history WHERE history_id = ? AND business_id = ?",
            (history_id, bid),
        ).fetchone()
        if not ih:
            raise ValueError(f"Import history #{history_id} was not found.")
        if ih["status"] == "rolled_back":
            raise ValueError("This import has already been rolled back.")

        imp_id = ih.get("import_id")
        restored_count = 0
        archived_count = 0
        affected_imports: set[int] = set()

        if imp_id is not None:
            # 1. Restore any rows updated or archived by this import back to previous_json
            hist_rows = cur.execute(
                """
                SELECT * FROM record_history
                WHERE business_id = ? AND import_id = ? AND entity_type = 'sale'
                  AND action IN ('import_update', 'import_replace_archive')
                ORDER BY history_id DESC
                """,
                (bid, imp_id),
            ).fetchall()
            seen_entities = set()
            for hr in hist_rows:
                eid = int(hr["entity_id"])
                if eid in seen_entities:
                    continue
                seen_entities.add(eid)
                prev = _parse_json_field(hr.get("previous_json"), {})
                if not isinstance(prev, dict) or not prev:
                    continue
                cur.execute(
                    """
                    UPDATE sales_records
                    SET transaction_date = ?, order_id = ?, customer_id = ?, product_name = ?,
                        category = ?, region = ?, quantity = ?, unit_price = ?, revenue = ?,
                        cost = ?, profit = ?, discount = ?, payment_method = ?, notes = ?,
                        record_status = ?, updated_at = ?
                    WHERE record_id = ? AND business_id = ?
                    """,
                    (
                        prev.get("transaction_date"), prev.get("order_id"), prev.get("customer_id"),
                        prev.get("product_name"), prev.get("category"), prev.get("region"),
                        prev.get("quantity"), prev.get("unit_price"), prev.get("revenue"),
                        prev.get("cost"), prev.get("profit"), prev.get("discount"),
                        prev.get("payment_method"), prev.get("notes"),
                        prev.get("record_status") or "active", now, eid, bid,
                    ),
                )
                row_imp = cur.execute("SELECT import_id FROM sales_records WHERE record_id = ?", (eid,)).fetchone()
                if row_imp:
                    affected_imports.add(int(row_imp["import_id"]))
                log_record_history(cur, bid, "sale", eid, "import_rollback", None, prev, source="system", import_id=imp_id)
                restored_count += 1

            # 2. Archive rows newly added by this import
            cur.execute(
                "UPDATE sales_records SET record_status = 'archived', updated_at = ? "
                "WHERE import_id = ? AND COALESCE(record_status, 'active') = 'active'",
                (now, imp_id),
            )
            archived_count = int(cur.rowcount)
            cur.execute(
                "UPDATE data_imports SET deleted_at = COALESCE(deleted_at, ?) WHERE import_id = ? AND business_id = ?",
                (now, imp_id, bid),
            )
            affected_imports.add(int(imp_id))
            for aid in affected_imports:
                _refresh_parent_import_rollup(cur, aid)

        cur.execute(
            "UPDATE import_history SET status = 'rolled_back' WHERE history_id = ?",
            (history_id,),
        )
        log_activity(
            cur,
            bid,
            "import",
            f"Rolled back import '{ih['original_filename']}' (archived {archived_count:,}, restored {restored_count:,})",
            {"history_id": history_id, "archived": archived_count, "restored": restored_count},
        )
        return {"archived": archived_count, "restored": restored_count}
