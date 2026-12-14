"""Shared session state helpers, logical/imported dataset loading, live refresh, and currency resolution."""
import streamlit as st

from src.analysis.pipeline import run_analysis
from src.analysis.sales_analysis import measure_keys

FILTER_KEYS = ("flt_cat", "flt_reg", "flt_date", "flt_period")


def init_session_state():
    """Initialize top-level session state defaults once."""
    st.session_state.setdefault("user_id", None)
    st.session_state.setdefault("nav_page", "Workspace")
    st.session_state.setdefault("show_home", False)
    st.session_state.setdefault("analysis", None)
    st.session_state.setdefault("analysis_version", 0)
    st.session_state.setdefault("active_dataset_id", None)
    st.session_state.setdefault("active_source_mode", "auto")  # 'dataset' | 'import' | 'continuous' | 'auto'
    st.session_state.setdefault("business_profile", None)
    st.session_state.setdefault("is_demo_preview", False)
    st.session_state.setdefault("ui_theme", "light")


def reset_filter_state():
    for key in FILTER_KEYS:
        st.session_state.pop(key, None)


def current_measure(a):
    """What the charts measure (sales, units or records). Set once in the sidebar."""
    keys = measure_keys(a.valid, a.meta)
    choice = st.session_state.get("measure")
    return choice if choice in keys else keys[0]


def get_active_currency(a=None) -> str:
    """Currency display is intentionally disabled; always return empty prefix."""
    return ""


def dataset_serial_map(imports: list[dict]) -> dict[int, int]:
    """Return contiguous 1-based serial numbers {import_id: serial} ordered chronologically."""
    chronological = sorted(
        imports,
        key=lambda item: (item.get("uploaded_at") or "", item["import_id"]),
    )
    return {item["import_id"]: idx for idx, item in enumerate(chronological, start=1)}


def _attach_expenses_to_analysis(analysis, expenses_df=None, total_expenses: float = 0.0, dataset_id: int | None = None, dataset_meta: dict | None = None):
    analysis.dataset_id = dataset_id
    analysis.dataset_meta = dataset_meta or {}
    analysis.expenses_df = expenses_df
    analysis.total_expenses = float(total_expenses or 0.0)
    return analysis


def load_saved_import_into_session(import_id: int, target_page: str = "Overview"):
    """Load a previously saved file import from the local database into session."""
    from src.db.datasets import load_continuous_ledger_dataframe
    from src.db.repository import list_imports, load_import_dataset

    raw_df, imp = load_import_dataset(import_id)
    serial = imp["import_id"]
    try:
        serial_map = dataset_serial_map(list_imports())
        serial = serial_map.get(imp["import_id"], imp["import_id"])
    except Exception:
        pass

    currency = get_active_currency()
    analysis = run_analysis(
        raw_df,
        imp["file_name"],
        import_id=imp["import_id"],
        dataset_type=imp.get("dataset_type"),
        file_hash=imp.get("file_hash"),
        uploaded_at=str(imp.get("uploaded_at") or ""),
        currency=currency,
    )
    analysis.serial_number = serial

    # Attach matching-period active expenses if dates exist so Profit & Expenses reflects operating costs
    exp_df, exp_tot = None, 0.0
    try:
        if imp.get("period_start") and imp.get("period_end"):
            _, cmeta = load_continuous_ledger_dataframe(start_date=imp["period_start"], end_date=imp["period_end"])
            exp_df = cmeta.get("expenses_df")
            exp_tot = cmeta.get("total_expenses", 0.0)
    except Exception:
        pass

    _attach_expenses_to_analysis(analysis, exp_df, exp_tot, dataset_id=None)
    st.session_state["analysis"] = analysis
    st.session_state["active_dataset_id"] = None
    st.session_state["active_source_mode"] = "import"
    st.session_state["analysis_version"] = st.session_state.get("analysis_version", 0) + 1
    st.session_state["is_demo_preview"] = False
    st.session_state["nav_page"] = target_page
    st.session_state["show_home"] = False
    st.session_state["just_loaded"] = f"{imp['file_name']} (Dataset #{serial})"
    st.session_state.pop("sidebar_logical_ds", None)
    st.session_state.pop("sidebar_ds_switch", None)
    st.session_state.pop("_filtered", None)
    st.session_state.pop("_rec_findings_cache", None)
    reset_filter_state()
    return analysis


def load_logical_dataset_into_session(
    dataset_id: int | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    target_page: str = "Overview",
):
    """Load live continuous active records (filtered by logical dataset or custom dates) into session."""
    from src.db.datasets import load_continuous_ledger_dataframe

    raw_df, dmeta = load_continuous_ledger_dataframe(dataset_id=dataset_id, start_date=start_date, end_date=end_date)
    currency = get_active_currency()

    if raw_df.empty:
        # Build a clean empty-dataframe Analysis shell while preserving expenses & dataset metadata
        from src.analysis.pipeline import Analysis

        analysis = Analysis(
            filename=dmeta["name"],
            source_columns=[],
            df=raw_df,
            detected={k: None for k in ("date", "product", "category", "quantity", "revenue", "price", "order", "customer", "region", "discount", "cost", "review", "rating")},
            valid={k: False for k in ("date", "product", "category", "quantity", "revenue", "price", "order", "customer", "region", "discount", "cost", "review", "rating")},
            meta={"revenue_source": "none", "has_sales_value": False, "has_profit": False, "cost_basis": None},
            dataset_type=dmeta["dataset_type"],
            currency=currency,
        )
    else:
        analysis = run_analysis(
            raw_df,
            dmeta["name"],
            dataset_type=dmeta["dataset_type"],
            currency=currency,
        )

    _attach_expenses_to_analysis(
        analysis,
        expenses_df=dmeta.get("expenses_df"),
        total_expenses=dmeta.get("total_expenses", 0.0),
        dataset_id=dataset_id,
        dataset_meta=dmeta,
    )
    st.session_state["analysis"] = analysis
    st.session_state["active_dataset_id"] = dataset_id
    st.session_state["active_source_mode"] = "dataset" if dataset_id is not None else "continuous"
    st.session_state.pop("sidebar_ds_switch", None)
    st.session_state["analysis_version"] = st.session_state.get("analysis_version", 0) + 1
    st.session_state["is_demo_preview"] = False
    st.session_state["nav_page"] = target_page
    st.session_state["show_home"] = False
    st.session_state["just_loaded"] = dmeta["name"]
    st.session_state.pop("_filtered", None)
    st.session_state.pop("_rec_findings_cache", None)
    reset_filter_state()
    return analysis


def refresh_active_analysis():
    """Recompute the currently selected logical dataset, continuous view, or saved import after any data edit."""
    db_status = st.session_state.get("db_status")
    if not (db_status and getattr(db_status, "ok", False)) or not st.session_state.get("user_id"):
        return None
    cur_page = st.session_state.get("nav_page", "Workspace")
    mode = st.session_state.get("active_source_mode", "auto")
    ds_id = st.session_state.get("active_dataset_id")
    cur_analysis = st.session_state.get("analysis")

    try:
        if mode == "dataset" and ds_id is not None:
            res = load_logical_dataset_into_session(ds_id, target_page=cur_page)
            st.session_state.pop("just_loaded", None)
            return res
        if mode == "import" and cur_analysis is not None and getattr(cur_analysis, "import_id", None):
            res = load_saved_import_into_session(cur_analysis.import_id, target_page=cur_page)
            st.session_state.pop("just_loaded", None)
            return res
        res = load_logical_dataset_into_session(None, target_page=cur_page)
        st.session_state.pop("just_loaded", None)
        return res
    except Exception:
        return cur_analysis


def ensure_initial_workspace():
    """After sign-in, load the latest active saved dataset into session silently so Overview is ready."""
    if st.session_state.get("analysis") is not None:
        return st.session_state["analysis"]

    db_status = st.session_state.get("db_status")
    if db_status and getattr(db_status, "ok", False):
        current_page = st.session_state.get("nav_page") or "Workspace"
        try:
            from src.db.repository import list_imports

            completed = [imp for imp in list_imports() if imp.get("import_status") == "completed"]
            if completed:
                analysis = load_saved_import_into_session(completed[0]["import_id"], target_page=current_page)
                st.session_state.pop("just_loaded", None)
                return analysis
        except Exception:
            pass
    return None
