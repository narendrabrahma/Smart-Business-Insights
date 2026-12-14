"""Workspace & profile: unified Store/User Profile, Data & Import, Saved Datasets, Recycle bin, and Security."""
import json
from datetime import datetime

import pandas as pd
import streamlit as st

from src.db import auth
from src.db.auth import AuthError, PIN_MAX
from src.db.backup import (
    create_database_snapshot,
    create_verified_json_backup,
    list_backup_history,
    list_local_backups,
    restore_json_with_safety,
    restore_sqlite_with_safety,
    verify_json_backup,
    verify_sqlite_backup,
)
from src.db.config import load_db_config
from src.db.connection import database_file_bytes, db_cursor
from src.db.context import NotSignedIn
from src.db.repository import (
    clear_all_business_data,
    delete_import,
    empty_recycle_bin,
    export_all_business_data,
    get_active_business_profile,
    get_database_stats,
    list_deleted_imports,
    list_imports,
    purge_import,
    restore_business_data,
    restore_import,
    save_business_profile,
)
from src.formatting import fmt_amount, fmt_number
from src.page_views.upload import render_upload_workflow
from src.ui import charts
from src.ui.components import (
    detail_list,
    empty_state,
    go_to,
    kpi_cards,
    page_header,
    panel,
    section_title,
)
from src.ui.security import ask_pin
from src.ui.state import dataset_serial_map, get_active_currency, load_saved_import_into_session, refresh_active_analysis
from src.ui.theme import show_chart

PROBLEMS = (AuthError, NotSignedIn, ValueError)


def _forget_if_active(import_id):
    """If the active dataset was moved to the Recycle bin, clear it from session."""
    active = st.session_state.get("analysis")
    if active is not None and getattr(active, "import_id", None) == import_id:
        st.session_state["analysis"] = None
        st.session_state["nav_page"] = "Workspace"
        st.session_state["show_home"] = False
        st.session_state.pop("_filtered", None)


def render_saved_datasets_section(compact: bool = False, *, show_table: bool = True, show_selector: bool = True):
    """Searchable table of saved datasets with serial numbers, Open, and PIN-protected Delete."""
    try:
        imports = list_imports()
    except PROBLEMS as exc:
        st.error(f"Could not read your saved datasets: {exc}")
        return

    if not imports:
        empty_state(
            "No saved datasets yet",
            "Upload a CSV or Excel file and it will be saved here for instant access.",
        )
        return

    currency = get_active_currency()
    display_numbers = dataset_serial_map(imports)
    ordered = sorted(imports, key=lambda item: display_numbers[item["import_id"]])

    key_prefix = "home_ds" if compact else "ws_ds"
    filtered = ordered
    if show_table and not compact and len(ordered) > 2:
        c_q, c_t = st.columns([2, 1], vertical_alignment="bottom")
        with c_q:
            q = st.text_input(
                "Search saved datasets",
                placeholder="Search by file name…",
                key=f"{key_prefix}_search",
                label_visibility="collapsed",
            )
        with c_t:
            dtype = st.selectbox(
                "Filter type",
                ["All types", "Sales", "Reviews", "Combined", "Other"],
                key=f"{key_prefix}_type",
                label_visibility="collapsed",
            )
        filtered = [
            imp
            for imp in ordered
            if (not q.strip() or q.strip().lower() in imp["file_name"].lower())
            and (dtype == "All types" or str(imp["dataset_type"]).lower() == dtype.lower())
        ]

    if not filtered:
        st.info("No saved datasets match your search filter.", icon=":material/search_off:")
        return

    if show_table:
        rows = []
        for imp in filtered:
            period = (
                f"{imp['period_start']} → {imp['period_end']}"
                if imp.get("period_start") and imp.get("period_end")
                else "—"
            )
            rows.append(
                {
                    "Dataset": f"#{display_numbers[imp['import_id']]}",
                    "File": imp["file_name"],
                    "Type": str(imp["dataset_type"]).capitalize(),
                    "Rows": f"{imp['imported_rows']:,}",
                    "Sales": fmt_amount(imp["total_revenue"], currency) if imp.get("sales_row_count") else "—",
                    "Reviews": f"{imp['review_row_count']:,}" if imp.get("review_row_count") else "—",
                    "Period": period,
                    "Uploaded": str(imp["uploaded_at"])[:16],
                }
            )

        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    if not show_selector:
        return

    options = {
        imp["import_id"]: (
            f"#{display_numbers[imp['import_id']]} · {imp['file_name']} "
            f"({imp['imported_rows']:,} rows)"
        )
        for imp in filtered
    }
    selected_id = st.selectbox(
        "Select a saved dataset",
        list(options.keys()),
        format_func=lambda i: options[i],
        key=f"{key_prefix}_select",
    )
    if st.button(
        "Open in dashboard",
        type="primary",
        icon=":material/open_in_new:",
        width="stretch",
        key=f"{key_prefix}_open",
    ):
        try:
            with st.spinner("Loading dataset into dashboard..."):
                load_saved_import_into_session(selected_id, target_page="Overview")
            st.rerun()
        except PROBLEMS as exc:
            st.error(f"Could not reopen dataset #{display_numbers.get(selected_id, selected_id)}: {exc}")

    if not compact:
        with st.expander("Move selected dataset to Recycle bin", icon=":material/delete:"):
            st.caption("Moves the dataset to the Recycle bin, where you can restore it later. PIN required.")
            pin = ask_pin(f"{key_prefix}_del_form", "Move to Recycle bin", icon=":material/delete:")
            if pin is not None:
                try:
                    with st.spinner("Moving dataset to Recycle bin..."):
                        deleted_ok = delete_import(selected_id, pin)
                    if deleted_ok:
                        _forget_if_active(selected_id)
                        st.toast(f"Dataset #{display_numbers[selected_id]} moved to the Recycle bin.")
                        st.rerun()
                    st.error("That dataset could not be found.")
                except PROBLEMS as exc:
                    st.error(str(exc))


def render_recycle_bin_section():
    """Deleted datasets: restore them, or delete them forever (PIN)."""
    try:
        deleted = list_deleted_imports()
    except PROBLEMS as exc:
        st.error(f"Could not read the Recycle bin: {exc}")
        return

    if not deleted:
        empty_state("Recycle bin is empty", "Deleted datasets remain recoverable here until permanently removed.")
        return

    bin_numbers = dataset_serial_map(deleted)
    ordered = sorted(deleted, key=lambda item: bin_numbers[item["import_id"]])

    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Item": f"#{bin_numbers[d['import_id']]}",
                    "File": d["file_name"],
                    "Type": str(d["dataset_type"]).capitalize(),
                    "Rows": f"{d['imported_rows']:,}",
                    "Deleted": str(d["deleted_at"])[:16],
                }
                for d in ordered
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    options = {
        d["import_id"]: f"#{bin_numbers[d['import_id']]} · {d['file_name']} (deleted {str(d['deleted_at'])[:16]})"
        for d in ordered
    }
    c_sel, c_btn = st.columns([2.2, 1], vertical_alignment="bottom")
    with c_sel:
        selected_id = st.selectbox(
            "Select a deleted dataset", list(options), format_func=lambda i: options[i], key="bin_select"
        )
    with c_btn:
        if st.button(
            "Restore dataset",
            type="primary",
            icon=":material/restore_from_trash:",
            width="stretch",
            key="bin_restore",
        ):
            try:
                if restore_import(selected_id):
                    st.toast("Dataset restored.", icon=":material/check_circle:")
                    st.rerun()
            except PROBLEMS as exc:
                st.error(str(exc))

    c_del_one, c_empty = st.columns(2, gap="medium")
    with c_del_one, st.expander("Delete selected dataset forever", icon=":material/delete_forever:"):
        st.caption("This permanently removes the dataset and cannot be undone. PIN required.")
        pin = ask_pin("bin_purge_form", "Delete forever", icon=":material/delete_forever:")
        if pin is not None:
            try:
                if purge_import(selected_id, pin):
                    st.toast("Dataset permanently deleted.")
                    st.rerun()
                st.error("That dataset could not be found in the Recycle bin.")
            except PROBLEMS as exc:
                st.error(str(exc))

    with c_empty, st.expander("Empty Recycle bin", icon=":material/delete_sweep:"):
        st.caption(f"Permanently deletes all {len(deleted)} dataset(s) in the Recycle bin. PIN required.")
        pin = ask_pin("bin_empty_form", "Empty Recycle bin", icon=":material/delete_forever:")
        if pin is not None:
            try:
                removed = empty_recycle_bin(pin)
                st.toast(f"Permanently deleted {removed:,} dataset(s).")
                st.rerun()
            except PROBLEMS as exc:
                st.error(str(exc))


def render_business_profile_section():
    """Edit the store/business profile that belongs to the signed-in account."""
    profile = get_active_business_profile() or {
        "business_name": "My Store",
        "currency": "₹",
        "location": "",
    }
    st.session_state["business_profile"] = profile

    with panel():
        section_title("Store profile", "Stored locally for your account and workspace.")
        with st.form("business_profile_form", border=False):
            c1, c2 = st.columns(2, gap="medium")
            with c1:
                name = st.text_input("Store / business name", value=profile.get("business_name") or "My Store")
            with c2:
                location = st.text_input(
                    "Location (optional)", value=profile.get("location") or "", placeholder="e.g. Jaipur, India"
                )

            save_btn = st.form_submit_button("Save store profile", type="primary", icon=":material/save:")

        if save_btn:
            with st.spinner("Saving store profile..."):
                updated = save_business_profile(
                    name,
                    profile.get("business_type") or "Retail / E-Commerce",
                    profile.get("currency") or "",
                    location,
                )
            st.session_state["business_profile"] = updated
            active = st.session_state.get("analysis")
            if active is not None:
                active.currency = ""
            st.toast("Store profile saved.", icon=":material/check_circle:")
            st.rerun()


def render_backup_and_export_section():
    """Verified backup creation, integrity checks, PIN-protected safety restore, local snapshots, and bulk delete."""
    stats = get_database_stats()
    with st.container(horizontal=True):
        st.metric("Saved datasets", f"{stats['imports']:,}", border=True)
        st.metric("Sales rows", f"{stats['sales_records']:,}", border=True)
        st.metric("Reviews", f"{stats['customer_reviews']:,}", border=True)
        st.metric("Findings", f"{stats['recommendations']:,}", border=True)

    left, right = st.columns(2, gap="medium", vertical_alignment="top")
    with left, panel():
        section_title(
            "Create verified backup",
            "Generate an integrity-checked JSON backup or full SQLite database snapshot locally.",
        )
        c_b1, c_b2 = st.columns(2, gap="small")
        with c_b1:
            if st.button(
                "Save JSON backup",
                type="primary",
                icon=":material/verified:",
                width="stretch",
                key="btn_create_json_bak",
            ):
                try:
                    res = create_verified_json_backup()
                    st.session_state["last_json_bak"] = {
                        "file_name": res["file_name"],
                        "checksum": res["checksum"],
                        "path": res["path"],
                    }
                    st.success(f"Saved {res['file_name']} (SHA-256: {res['checksum'][:12]}...)")
                except PROBLEMS as exc:
                    st.error(str(exc))
        with c_b2:
            if st.button(
                "Save DB snapshot",
                icon=":material/database:",
                width="stretch",
                key="btn_create_db_bak",
            ):
                try:
                    res = create_database_snapshot(prefix="manual_snapshot")
                    st.success(f"Created snapshot {res['file_name']} ({res['size_bytes'] / 1024:,.1f} KB)")
                except PROBLEMS as exc:
                    st.error(str(exc))

        if st.session_state.get("last_json_bak"):
            last_b = st.session_state["last_json_bak"]
            from pathlib import Path
            p = Path(last_b["path"])
            if p.exists():
                st.download_button(
                    "Download last verified backup (.json)",
                    p.read_bytes(),
                    file_name=last_b["file_name"],
                    mime="application/json",
                    icon=":material/download:",
                    width="stretch",
                    key="dl_last_verified_json",
                )

        try:
            backup_bytes = json.dumps(export_all_business_data(), indent=2, ensure_ascii=False).encode("utf-8")
            stamp = datetime.now().strftime("%Y%m%d_%H%M")
            st.download_button(
                "Download full backup (.json)",
                backup_bytes,
                file_name=f"smart_business_insights_backup_{stamp}.json",
                mime="application/json",
                icon=":material/download:",
                width="stretch",
                key="dl_full_backup",
            )
        except PROBLEMS as exc:
            st.error(f"Could not prepare the backup: {exc}")

        st.divider()
        section_title(
            "Verify & restore from backup",
            "Validates backup integrity and saves a pre-restore safety snapshot first.",
        )
        uploaded_backup = st.file_uploader(
            "Choose backup file (.json or .db)",
            type=["json", "db"],
            key="restore_json_upload",
        )
        if uploaded_backup is not None:
            raw = uploaded_backup.getvalue()
            is_db = uploaded_backup.name.lower().endswith(".db")
            if is_db:
                try:
                    chk = verify_sqlite_backup(raw)
                    st.success(
                        f"Valid SQLite backup: integrity={chk['integrity']}, {chk['imports']} dataset(s), {chk['sales_records']} sales row(s).",
                        icon=":material/verified_user:",
                    )
                    pin_db = ask_pin("restore_db_pin_form", "Verify & restore full database (.db)", icon=":material/restore:")
                    if pin_db is not None:
                        try:
                            with st.spinner("Creating safety snapshot & restoring SQLite database..."):
                                res = restore_sqlite_with_safety(raw, pin_db)
                            st.success(f"Database restored safely. Safety backup saved at {res['safety_backup']}.")
                            refresh_active_analysis()
                            st.rerun()
                        except PROBLEMS as exc:
                            st.error(f"Restore failed safely (original database preserved): {exc}")
                except PROBLEMS as exc:
                    st.error(f"Backup integrity check failed: {exc}")
            else:
                try:
                    _, info = verify_json_backup(raw)
                    sha_note = "SHA-256 verified" if info["checksum_verified"] else "legacy v1 JSON"
                    st.success(
                        f"Verified JSON backup ({sha_note}): {info['imports']} dataset(s), {info['sales_records']} sales row(s).",
                        icon=":material/verified_user:",
                    )
                    replace_mode = st.checkbox(
                        "Replace current datasets (moves existing datasets to Recycle bin)",
                        value=True,
                        key="restore_replace",
                    )
                    pin_j = ask_pin("restore_pin_form", "Verify PIN & restore JSON backup", icon=":material/restore:")
                    if pin_j is not None:
                        try:
                            with st.spinner("Creating safety snapshot & restoring backup..."):
                                res = restore_json_with_safety(raw, pin_j, replace_existing=replace_mode)
                            st.success(
                                f"Restored {res['imports']:,} dataset(s) and {res['sales_records']:,} sales row(s). "
                                f"Safety backup: {res['safety_backup']}."
                            )
                            refresh_active_analysis()
                            st.rerun()
                        except PROBLEMS as exc:
                            st.error(f"Restore failed safely: {exc}")
                except PROBLEMS as exc:
                    st.error(f"Backup verification failed: {exc}")

    with right:
        with panel():
            section_title("Clear all datasets", "Moves every active dataset to the Recycle bin while keeping your store profile.")
            pin = ask_pin("clear_all_form", "Move all datasets to Recycle bin", icon=":material/delete:")
            if pin is not None:
                try:
                    removed = clear_all_business_data(pin)
                    st.session_state["analysis"] = None
                    st.session_state["nav_page"] = "Workspace"
                    st.session_state["show_home"] = False
                    st.session_state.pop("_filtered", None)
                    st.toast(f"Moved {removed:,} dataset(s) to the Recycle bin.")
                    st.rerun()
                except PROBLEMS as exc:
                    st.error(str(exc))

        try:
            local_baks = list_local_backups()
            bak_hist = list_backup_history(limit=20)
        except Exception:
            local_baks, bak_hist = [], []

        with panel():
            section_title("Local backups & history", f"{len(local_baks)} saved file(s) · {len(bak_hist)} backup event(s)")
            if local_baks:
                b_df = pd.DataFrame(local_baks[:6])[["file_name", "kind", "size_bytes"]].rename(columns={
                    "file_name": "Backup File",
                    "kind": "Type",
                    "size_bytes": "Bytes",
                })
                st.dataframe(b_df, hide_index=True, width="stretch")
            else:
                st.caption("No local backup files saved in `data/backups` yet. Use Save JSON backup or Save DB snapshot to create one.")
            if bak_hist:
                with st.expander(f"Backup event log ({len(bak_hist)})", icon=":material/history:"):
                    h_df = pd.DataFrame(bak_hist)[["created_at", "backup_kind", "file_name", "checksum_sha256", "size_bytes"]].rename(columns={
                        "created_at": "Timestamp",
                        "backup_kind": "Kind",
                        "file_name": "File",
                        "checksum_sha256": "SHA-256",
                        "size_bytes": "Bytes",
                    })
                    st.dataframe(h_df, hide_index=True, width="stretch")


def _get_user_meta(user_id: int | None) -> dict:
    if user_id is None:
        return {}
    try:
        with db_cursor() as (_, cur):
            cur.execute(
                "SELECT user_id, username, created_at, last_login_at FROM users WHERE user_id = ?",
                (user_id,),
            )
            return cur.fetchone() or {}
    except Exception:
        return {}


def render_store_and_profile_tab(username: str, profile: dict, curr: str = ""):
    """Combined Store Profile editor, User Account summary, datasets snapshot, PIN change, and account removal."""
    user_meta = _get_user_meta(st.session_state.get("user_id"))
    biz_name = profile.get("business_name") or "My Store"
    loc = profile.get("location") or "Not specified"
    cfg = load_db_config()
    user_id = st.session_state.get("user_id")

    try:
        imports = [imp for imp in list_imports() if imp.get("import_status") == "completed"]
    except Exception:
        imports = []

    chart_panel_args = None
    if imports:
        serial_map = dataset_serial_map(imports)
        chart_rows = [
            {
                "Name": f"#{serial_map[imp['import_id']]} · {imp['file_name']}",
                "Value": float(imp.get("total_revenue") or imp.get("imported_rows") or 0),
            }
            for imp in sorted(imports, key=lambda x: serial_map[x["import_id"]])[:6]
        ]
        if any(r["Value"] > 0 for r in chart_rows):
            has_rev = any((imp.get("total_revenue") or 0) > 0 for imp in imports)
            val_lbl = "Sales" if has_rev else "Rows"
            chart_panel_args = (pd.DataFrame(chart_rows), val_lbl)

    left, right = st.columns([1.05, 1], gap="medium", vertical_alignment="top")
    with left:
        render_business_profile_section()

        with panel():
            section_title("Change PIN", f"Update the local sign-in PIN for {username}.")
            with st.form("change_pin_form", clear_on_submit=True, border=False):
                old = st.text_input("Current PIN", type="password", max_chars=PIN_MAX)
                new = st.text_input("New PIN (4–8 digits)", type="password", max_chars=PIN_MAX)
                again = st.text_input("Confirm new PIN", type="password", max_chars=PIN_MAX)
                pressed = st.form_submit_button("Update PIN", type="primary", icon=":material/key:")
            if pressed:
                try:
                    if new != again:
                        raise ValueError("The two new PINs do not match.")
                    with st.spinner("Updating PIN..."):
                        auth.change_pin(user_id, old, new)
                    st.success("Your PIN has been updated.")
                except PROBLEMS as exc:
                    st.error(str(exc))

    with right:
        with panel():
            section_title("Account & user details", "Local profile and workspace details.")
            detail_list([
                ("User", username),
                ("Store name", biz_name),
                ("Location", loc),
                ("Mode", "Offline local"),
                ("Datasets", f"{len(imports):,}"),
                ("Database", cfg.path.name),
                ("Member since", str(user_meta.get("created_at") or "Current")[:10]),
                ("Last sign-in", str(user_meta.get("last_login_at") or "Active")[:16]),
            ], columns=2)

        if chart_panel_args is not None:
            chart_df, val_lbl = chart_panel_args
            with panel():
                section_title("Saved datasets snapshot", f"Workspace library by {val_lbl.lower()}")
                show_chart(charts.ranked_bar(chart_df, val_lbl), max(175, 30 * len(chart_df) + 34))

        with panel():
            section_title("Local database & account removal", "Accounts and datasets live locally in one SQLite file.")
            st.code(str(cfg.path), language=None)
            if cfg.path.exists():
                st.caption(f"Database file size: {cfg.path.stat().st_size / 1_048_576:,.1f} MB")
            c_db1, c_db2 = st.columns(2, gap="small")
            with c_db1:
                if st.button("Prepare database copy", icon=":material/database:", key="prep_db_copy", width="stretch"):
                    st.session_state["db_copy"] = database_file_bytes()
            with c_db2:
                if st.session_state.get("db_copy"):
                    st.download_button(
                        "Download copy (.db)",
                        st.session_state["db_copy"],
                        file_name=f"smart_business_insights_{datetime.now().strftime('%Y%m%d_%H%M')}.db",
                        mime="application/octet-stream",
                        icon=":material/download:",
                        width="stretch",
                        key="dl_db_copy",
                    )
            with st.expander("Delete my account permanently", icon=":material/person_remove:"):
                st.caption("Permanently deletes your account, saved datasets, and Recycle bin.")
                pin = ask_pin("delete_account_form", "Delete my account forever", icon=":material/person_remove:")
                if pin is not None:
                    try:
                        auth.delete_account(user_id, pin)
                        st.session_state.clear()
                        st.rerun()
                    except PROBLEMS as exc:
                        st.error(str(exc))


def render_account_section(chart_panel_args=None):
    """Compatibility wrapper for tests importing render_account_section directly."""
    profile = get_active_business_profile() or st.session_state.get("business_profile") or {}
    render_store_and_profile_tab(st.session_state.get("username") or "User", profile)


def show_workspace(a=None):
    profile = get_active_business_profile() or st.session_state.get("business_profile") or {}
    st.session_state["business_profile"] = profile
    username = st.session_state.get("username") or "User"
    biz_name = profile.get("business_name") or "My Store"
    loc = profile.get("location") or "Location not set"

    page_header(
        "Workspace & profile",
        f"{biz_name} · Manage datasets, store settings, and your local account.",
    )

    stats = {"imports": 0, "sales_records": 0, "customer_reviews": 0, "recycle_bin": 0}
    serial_map = {}
    try:
        stats = get_database_stats()
        imports = [imp for imp in list_imports() if imp.get("import_status") == "completed"]
        serial_map = dataset_serial_map(imports)
    except Exception:
        pass

    active_label = a.filename if a is not None else "None loaded"
    active_note = (
        f"{len(a.df):,} rows · {len(a.source_columns)} cols"
        if a is not None
        else "Import or open a dataset below"
    )

    kpi_cards([
        {"label": "Store", "value": biz_name, "note": "Local workspace"},
        {"label": "User", "value": username, "note": loc},
        {"label": "Active dataset", "value": active_label, "note": active_note},
        {"label": "Saved datasets", "value": fmt_number(stats["imports"]), "note": f"{fmt_number(stats['sales_records'])} rows · {stats['recycle_bin']:,} in bin"},
    ], compact=True)

    sections = ["Data & Import", "Store & Profile", "Recycle bin & Backups"]
    if st.session_state.get("ws_section") not in sections:
        st.session_state["ws_section"] = sections[0]

    section = st.segmented_control(
        "Workspace section",
        sections,
        key="ws_section",
        label_visibility="collapsed",
        width="content",
    )

    if section == "Store & Profile":
        render_store_and_profile_tab(username, profile)
    elif section == "Recycle bin & Backups":
        with panel():
            section_title("Recycle bin", "Deleted datasets remain recoverable until permanently removed.")
            render_recycle_bin_section()
        render_backup_and_export_section()
    else:
        top_left, top_right = st.columns([1.05, 1], gap="medium", vertical_alignment="top")
        with top_left, panel():
            section_title("Upload new dataset", "Validate, preview, check duplicates, and save CSV or Excel files locally.")
            render_upload_workflow("ws")
        with top_right, panel():
            section_title("Select a saved dataset", "Open any saved file directly in the analytics dashboard or move it to Recycle bin.")
            render_saved_datasets_section(compact=False, show_table=False, show_selector=True)

        with panel():
            section_title("Saved datasets library", "Complete list of saved CSV and Excel datasets in your local workspace.")
            render_saved_datasets_section(compact=False, show_table=True, show_selector=False)
