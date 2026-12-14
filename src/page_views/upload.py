"""Import data workflow: upload CSV/Excel files, pre-save validation & preview, duplicate check, and save."""
import streamlit as st

from src.analysis.column_detection import detect_columns
from src.analysis.pipeline import run_analysis
from src.data_loader import read_dataframe_with_hash, read_uploaded_file_with_hash
from src.page_views.sidebar import reset_filters
from src.ui.components import go_to, keyed_container, page_header, panel, section_title
from src.ui.state import dataset_serial_map, get_active_currency, load_saved_import_into_session


def _clear_uploader(key_prefix: str):
    """Reset the file uploader widget and parsed upload cache after saving or opening."""
    st.session_state[f"{key_prefix}_uploader_nonce"] = st.session_state.get(f"{key_prefix}_uploader_nonce", 0) + 1
    st.session_state.pop("_cached_upload_payload", None)


def _db_connected() -> bool:
    status = st.session_state.get("db_status")
    return bool(status and getattr(status, "ok", False))


def _start(data, name, file_type="csv", file_hash=None, key_prefix: str = "ws"):
    """Run the analysis with step-by-step status feedback, save to SQLite, and open Overview."""
    try:
        if data.empty:
            st.error("The file is empty. Choose a file with at least one row of data.")
            return
        detected = detect_columns(data)
        has_sales = bool(detected["revenue"] or (detected["price"] and detected["quantity"]) or detected["price"])
        if not has_sales and not detected["review"]:
            st.error(
                "This file does not match supported business columns. Please upload the correct dataset "
                "with sales (Sales, Revenue, or Price & Quantity) or customer review columns.",
                icon=":material/error:",
            )
            return
        with st.status(f"Loading and analysing {name}...", expanded=True) as status_box:
            st.write("Detecting columns and preparing sales metrics...")
            currency = get_active_currency()
            analysis = run_analysis(data, name, file_hash=file_hash, currency=currency)

            if _db_connected():
                from src.db.repository import compute_dataframe_hash, list_imports, save_import_and_analysis

                st.write("Saving normalized records and findings to local SQLite...")
                effective_hash = file_hash or compute_dataframe_hash(data)
                import_id = save_import_and_analysis(data, analysis, file_type, effective_hash)
                serial_map = dataset_serial_map(list_imports())
                serial_no = serial_map.get(import_id, import_id)
                analysis.import_id = import_id
                analysis.serial_number = serial_no
                analysis.file_hash = effective_hash
                st.session_state["just_loaded"] = f"{name} (Saved as Dataset #{serial_no})"
            else:
                st.session_state["just_loaded"] = name

            st.session_state["analysis"] = analysis
            st.session_state["analysis_version"] = st.session_state.get("analysis_version", 0) + 1
            st.session_state["is_demo_preview"] = False
            st.session_state["nav_page"] = "Overview"
            st.session_state["show_home"] = False
            st.session_state.pop("pending_duplicate", None)
            _clear_uploader(key_prefix)
            reset_filters()
            status_box.update(label="Dataset analysed and saved!", state="complete")
        st.rerun()
    except ImportError:
        st.error("An Excel reader is missing. Run: python -m pip install openpyxl xlrd")
    except ValueError as error:
        st.error(str(error))
    except Exception as error:
        st.error(f"Could not process this file: {error}")


def _read(uploaded):
    """Return (DataFrame, file_type, sha256_hash) using a session cache so reruns never re-parse large files."""
    try:
        raw_bytes = uploaded.getvalue() if hasattr(uploaded, "getvalue") else None
        if raw_bytes is not None:
            import hashlib

            file_hash = hashlib.sha256(raw_bytes).hexdigest()
            cache_key = (uploaded.name, len(raw_bytes), file_hash)
            cached = st.session_state.get("_cached_upload_payload")
            if cached and cached.get("key") == cache_key:
                return cached["data"], cached["file_type"], cached["file_hash"]
            with st.spinner(f"Reading and validating {uploaded.name}..."):
                df, file_type, file_hash = read_dataframe_with_hash(raw_bytes, uploaded.name)
            st.session_state["_cached_upload_payload"] = {
                "key": cache_key,
                "data": df,
                "file_type": file_type,
                "file_hash": file_hash,
            }
            return df, file_type, file_hash

        with st.spinner(f"Reading and validating {uploaded.name}..."):
            return read_uploaded_file_with_hash(uploaded)
    except ImportError:
        st.error("An Excel reader is missing. Run: python -m pip install openpyxl xlrd")
    except ValueError as error:
        st.error(str(error))
    except Exception as error:
        st.error(f"Could not read this file: {error}")
    return None


def _preview_validation(data, filename: str, detected: dict | None = None) -> bool:
    """Show pre-save column detection summary and return True if dataset matches sales or review data."""
    if detected is None:
        detected = detect_columns(data)
    has_sales = bool(detected["revenue"] or (detected["price"] and detected["quantity"]) or detected["price"])
    has_cost = bool(detected["cost"] and has_sales)
    has_dates = bool(detected["date"])
    has_reviews = bool(detected["review"])
    is_valid = has_sales or has_reviews

    badges = []
    if has_sales:
        badges.append(":green-badge[:material/check_circle: Sales ready]")
    if has_cost:
        badges.append(":green-badge[:material/check_circle: Profit ready]")
    elif has_sales and detected["cost"] is None:
        badges.append(":orange-badge[:material/info: No cost column]")
    if has_dates:
        badges.append(":blue-badge[:material/calendar_today: Trends ready]")
    if has_reviews:
        badges.append(":blue-badge[:material/reviews: Reviews ready]")

    st.markdown(f"**File check: {filename}** — `{len(data):,} rows × {len(data.columns)} columns`")
    if badges:
        st.markdown(" ".join(badges))

    if not is_valid:
        st.error(
            "Dataset does not match. Please upload the correct dataset containing store sales "
            "(Sales, Revenue, Price × Quantity) or customer review columns (Review Text).",
            icon=":material/error:",
        )

    with st.expander("Preview first 10 rows", icon=":material/table_view:"):
        st.dataframe(data.head(10), hide_index=True, width="stretch")

    return is_valid


def render_upload_workflow(key_prefix: str = "main"):
    """Reusable upload + pre-save validation + duplicate check workflow."""
    nonce = st.session_state.get(f"{key_prefix}_uploader_nonce", 0)
    uploader_key = f"{key_prefix}_file_uploader" if nonce == 0 else f"{key_prefix}_file_uploader_{nonce}"
    uploaded = st.file_uploader(
        "Choose a CSV or Excel file",
        type=["csv", "xlsx", "xls"],
        key=uploader_key,
        label_visibility="collapsed",
    )
    if uploaded is None:
        return

    loaded = _read(uploaded)
    if loaded is None:
        return

    data, file_type, file_hash = loaded
    if data.empty:
        st.error("This file has 0 data rows. Please upload a non-empty dataset.", icon=":material/error:")
        return

    if not _preview_validation(data, uploaded.name):
        return

    duplicate = None
    serial_map = {}
    if _db_connected():
        from src.db.repository import find_import_by_hash, list_imports

        duplicate = find_import_by_hash(file_hash)
        if duplicate:
            serial_map = dataset_serial_map(list_imports())

    if duplicate:
        dup_num = serial_map.get(duplicate["import_id"], duplicate["import_id"])
        st.warning(
            f"Already in your workspace as **Dataset #{dup_num} · {duplicate['file_name']}** "
            f"(uploaded {str(duplicate['uploaded_at'])[:16]} · {duplicate.get('imported_rows', 0):,} rows). "
            "Open it below or import as a new copy.",
            icon=":material/content_copy:",
        )
        c1, c2 = st.columns(2)
        with c1:
            if st.button(
                "Open existing dataset",
                type="primary",
                icon=":material/open_in_new:",
                width="stretch",
                key=f"{key_prefix}_dup_reopen",
            ):
                with st.spinner(f"Opening Dataset #{dup_num}..."):
                    load_saved_import_into_session(duplicate["import_id"], target_page="Overview")
                    _clear_uploader(key_prefix)
                st.rerun()
        with c2:
            if st.button(
                "Import as new copy",
                icon=":material/add_circle:",
                width="stretch",
                key=f"{key_prefix}_dup_new",
            ):
                _start(data, uploaded.name, file_type=file_type, file_hash=file_hash, key_prefix=key_prefix)
    else:
        if st.button(
            "Analyse & save to workspace",
            type="primary",
            icon=":material/rocket_launch:",
            width="stretch",
            key=f"{key_prefix}_start_btn",
        ):
            _start(data, uploaded.name, file_type=file_type, file_hash=file_hash, key_prefix=key_prefix)


def show_upload_page(current=None):
    """Import data view. `current` is the active analysis (if any)."""
    profile = st.session_state.get("business_profile") or {}
    biz_label = profile.get("business_name") or "Your workspace"
    page_header(
        "Import data",
        f"Validate, preview, and import CSV or Excel datasets into {biz_label}.",
        badge="CSV · XLSX · XLS",
    )

    left, right = st.columns([1.4, 1], gap="large", vertical_alignment="top")

    with left:
        with keyed_container("upload_card"):
            st.markdown(
                '<div class="upload-title">Upload business dataset</div>'
                '<div class="upload-sub">Files are validated, checked for duplicates, and stored locally in SQLite.</div>',
                unsafe_allow_html=True,
            )
            render_upload_workflow("main")
            st.space("small")
            with st.container(horizontal=True):
                st.button(
                    "Back to Workspace & data",
                    icon=":material/folder_managed:",
                    on_click=go_to,
                    args=("Workspace",),
                    width="stretch",
                    key="back_ws",
                )
                if current is not None:
                    st.button(
                        "Open Dashboard",
                        icon=":material/dashboard:",
                        on_click=go_to,
                        args=("Overview",),
                        width="stretch",
                        key="back_dash",
                    )

    with right:
        with panel():
            section_title("Supported columns", "Smart Business Insights adapts automatically to the columns present.")
            st.table(
                {
                    ":material/calendar_today: Dates": "Order Date, Date, Transaction Date",
                    ":material/shopping_bag: Sales": "Sales, Revenue, Total, or Price × Quantity",
                    ":material/payments: Costs & profit": "Unit Cost, Cost Price, Total Cost, Discount",
                    ":material/category: Breakdowns": "Product, Category, Region, Order ID, Customer ID",
                    ":material/reviews: Feedback": "Review Text, Rating (1–5, 1–10, or 0–1)",
                },
                border="horizontal",
                width="content",
            )

        if _db_connected():
            from src.db.repository import list_imports

            imports = [imp for imp in list_imports() if imp["import_status"] == "completed"]
            if imports:
                serial_map = dataset_serial_map(imports)
                ordered = sorted(imports, key=lambda x: serial_map[x["import_id"]])
                with panel():
                    section_title("Saved datasets", "Jump straight to an existing dataset.")
                    for imp in ordered[:5]:
                        s_no = serial_map[imp["import_id"]]
                        with st.container(horizontal=True, vertical_alignment="center"):
                            st.markdown(
                                f"**#{s_no} · {imp['file_name']}**  \n"
                                f"<small>{imp['imported_rows']:,} rows · {imp['dataset_type']}</small>",
                                unsafe_allow_html=True,
                            )
                            if st.button(
                                "Open",
                                key=f"imp_quick_open_{imp['import_id']}",
                                icon=":material/open_in_new:",
                                width="content",
                            ):
                                load_saved_import_into_session(imp["import_id"], target_page="Overview")
                                st.rerun()
