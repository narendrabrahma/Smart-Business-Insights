"""Left sidebar: branding, profile card, structured navigation, dataset switcher, and filters."""
from datetime import timedelta

import streamlit as st

from src.analysis.pipeline import filter_analysis
from src.analysis.sales_analysis import measure_keys, measure_label
from src.db.repository import get_database_stats, list_imports
from src.formatting import fmt_compact
from src.ui.components import brand_mark_svg, esc, go_to
from src.ui.state import (
    dataset_serial_map,
    load_saved_import_into_session,
    reset_filter_state,
)

ANALYTICS_NAV = (
    ("Overview", "Overview", ":material/dashboard:"),
    ("Sales", "Sales", ":material/trending_up:"),
    ("Profit", "Profit", ":material/payments:"),
    ("Growth", "Growth", ":material/rocket_launch:"),
    ("Feedback", "Feedback", ":material/reviews:"),
    ("Recommendations", "Recommendations", ":material/lightbulb:"),
    ("Compare", "Compare", ":material/compare_arrows:"),
    ("Data check", "Data check", ":material/fact_check:"),
)

NAV_SECTIONS = (
    ("Workspace", (
        ("Workspace", "Workspace & profile", ":material/storefront:"),
    )),
)


def reset_filters():
    """Reset all active sidebar filters to their defaults."""
    reset_filter_state()


def _sign_out():
    """Clear the active user session."""
    st.session_state.clear()


def _initials(name: str) -> str:
    parts = [p[0].upper() for p in (name or "U").split() if p]
    return "".join(parts[:2]) or "U"


def render_sidebar(a):
    """Draw the sidebar. Returns (analysis limited by filters, True when any filter is active)."""
    categories, regions = [], []
    start_date, end_date = None, None
    nav_page = st.session_state.get("nav_page", "Workspace")

    with st.sidebar:
        profile = st.session_state.get("business_profile") or {}
        username = st.session_state.get("username") or "User"
        biz_name = profile.get("business_name") or "My Store"

        st.markdown(
            f'<div class="brand-header">'
            f'{brand_mark_svg(28)}'
            f'<div><div class="brand-text">Smart Business Insights</div>'
            f'<div class="brand-sub">{esc(biz_name)} Workspace</div></div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        stats = {"imports": 0, "sales_records": 0, "customer_reviews": 0}
        imports = []
        serial_map = {}
        db_status = st.session_state.get("db_status")
        if db_status and getattr(db_status, "ok", False):
            try:
                stats = get_database_stats()
                imports = [imp for imp in list_imports() if imp["import_status"] == "completed"]
                serial_map = dataset_serial_map(imports)
            except Exception:
                pass

        # Profile card inspired by Reference Image 1
        st.markdown(
            f'<div class="side-profile-card">'
            f'<div class="side-profile-top">'
            f'<div class="side-avatar">{esc(_initials(username))}</div>'
            f'<div><div class="side-user-name">{esc(username)}</div>'
            f'<div class="side-user-role">{esc(biz_name)}</div></div>'
            f'</div>'
            f'<div class="side-micro-stats">'
            f'<div><b>{stats["imports"]}</b><span>Datasets</span></div>'
            f'<div><b>{esc(fmt_compact(stats["sales_records"]))}</b><span>Rows</span></div>'
            f'<div><b>{esc(fmt_compact(stats["customer_reviews"]))}</b><span>Reviews</span></div>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        # Organized Navigation Sections
        for section_name, items in NAV_SECTIONS:
            st.markdown(f'<div class="side-heading">{esc(section_name)}</div>', unsafe_allow_html=True)
            for page_key, label, icon in items:
                st.button(
                    label,
                    key=f"side_nav_{page_key}",
                    icon=icon,
                    type="primary" if nav_page == page_key else "tertiary",
                    on_click=go_to,
                    args=(page_key,),
                    width="stretch",
                )

        # Active Dataset & Serial Switcher
        if a is not None or imports:
            st.markdown('<div class="side-heading">Active dataset</div>', unsafe_allow_html=True)

        if a is not None:
            cur_id = getattr(a, "import_id", None)
            serial_no = serial_map.get(cur_id) if cur_id in serial_map else getattr(a, "serial_number", None)
            badge = f"Dataset #{serial_no}" if serial_no else "Session dataset"
            st.markdown(
                f'<div class="dataset-chip">'
                f'<div class="dataset-name">{esc(a.filename)}</div>'
                f'<div class="dataset-meta">{len(a.df):,} rows · {len(a.source_columns)} cols · {esc(badge)}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

        cur_import_id = getattr(a, "import_id", None) if a is not None else None
        if len(imports) > 1 or (len(imports) == 1 and cur_import_id is None):
            ordered_imports = sorted(imports, key=lambda imp: serial_map[imp["import_id"]])
            imp_ids = [imp["import_id"] for imp in ordered_imports]
            labels = {
                imp["import_id"]: f"#{serial_map[imp['import_id']]} · {imp['file_name']}"
                for imp in ordered_imports
            }
            if cur_import_id in imp_ids:
                opts = imp_ids
                idx = opts.index(cur_import_id)
            else:
                # Currently viewing a created/logical/manual dataset (import_id is None):
                # keep a sentinel at index 0 so selecting ANY uploaded dataset triggers a switch.
                opts = ["__session__", *imp_ids]
                labels["__session__"] = (
                    f"Active: {a.filename}" if a is not None else "— Select an uploaded dataset —"
                )
                idx = 0
                if st.session_state.get("sidebar_ds_switch") not in ("__session__", *imp_ids):
                    st.session_state["sidebar_ds_switch"] = "__session__"
                elif (
                    st.session_state.get("active_source_mode") != "import"
                    and st.session_state.get("_synced_ds_version") != st.session_state.get("analysis_version")
                ):
                    st.session_state["sidebar_ds_switch"] = "__session__"
                st.session_state["_synced_ds_version"] = st.session_state.get("analysis_version")

            chosen_id = st.selectbox(
                "Switch dataset",
                opts,
                index=idx,
                format_func=lambda i: labels[i],
                key="sidebar_ds_switch",
            )
            if chosen_id != "__session__" and chosen_id != cur_import_id:
                target = "Overview" if nav_page == "Workspace" else nav_page
                with st.spinner("Loading dataset..."):
                    load_saved_import_into_session(chosen_id, target_page=target)
                st.rerun()

        # Analysis Measure & Global Filters
        if a is not None:
            keys = measure_keys(a.valid, a.meta)
            if len(keys) > 1:
                st.markdown('<div class="side-heading">Show numbers by</div>', unsafe_allow_html=True)
                current_m = st.session_state.get("measure")
                if current_m not in keys:
                    current_m = keys[0]
                st.segmented_control(
                    "Show results by",
                    keys,
                    default=current_m,
                    key="measure",
                    label_visibility="collapsed",
                    format_func=lambda k: measure_label(k, a.meta),
                    width="stretch",
                )

            has_date_range = False
            if a.valid.get("date"):
                valid_dates = a.df["_date"].dropna()
                if not valid_dates.empty:
                    date_min = valid_dates.min().date()
                    date_max = valid_dates.max().date()
                    has_date_range = date_min < date_max

            has_filters = has_date_range or a.valid["category"] or a.valid["region"]
            active = False
            if has_filters:
                granularity = st.session_state.get("flt_period", "All-time")
                existing_active = bool(
                    st.session_state.get("flt_cat")
                    or st.session_state.get("flt_reg")
                    or granularity != "All-time"
                    or (
                        isinstance(st.session_state.get("flt_date"), (tuple, list))
                        and len(st.session_state.get("flt_date")) == 2
                        and has_date_range
                        and (st.session_state["flt_date"][0] > date_min or st.session_state["flt_date"][1] < date_max)
                    )
                )
                with st.expander("Filters", expanded=existing_active, icon=":material/tune:"):
                    if has_date_range:
                        period_opts = ("All-time", "Daily", "Weekly", "Monthly", "Quarterly", "Yearly", "Custom range")
                        picked_period = st.selectbox(
                            "Analysis period",
                            period_opts,
                            key="flt_period",
                        )
                        if picked_period == "Custom range":
                            picked_dates = st.date_input(
                                "Date range",
                                value=(date_min, date_max),
                                min_value=date_min,
                                max_value=date_max,
                                key="flt_date",
                            )
                            if isinstance(picked_dates, (tuple, list)) and len(picked_dates) == 2:
                                s_d, e_d = picked_dates
                                if s_d > date_min or e_d < date_max:
                                    start_date, end_date = s_d, e_d
                        elif picked_period != "All-time":
                            span_days = {"Daily": 0, "Weekly": 6, "Monthly": 29, "Quarterly": 89, "Yearly": 364}[picked_period]
                            end_date = date_max
                            start_date = max(date_min, date_max - timedelta(days=span_days))

                    if a.valid["category"]:
                        options = sorted(a.df["_category"].dropna().unique().tolist())
                        categories = st.multiselect(
                            "Category", options, key="flt_cat", placeholder="All categories"
                        )
                    if a.valid["region"]:
                        options = sorted(a.df["_region"].dropna().unique().tolist())
                        regions = st.multiselect(
                            "Region", options, key="flt_reg", placeholder="All regions"
                        )

                    active = bool(categories or regions or start_date is not None or end_date is not None)
                    if active:
                        st.button(
                            "Reset filters",
                            key="reset_filters",
                            icon=":material/filter_alt_off:",
                            on_click=reset_filters,
                            width="stretch",
                        )
        else:
            active = False

        st.divider()
        st.button(
            "Sign out",
            key="sign_out",
            type="tertiary",
            icon=":material/logout:",
            on_click=_sign_out,
            width="stretch",
        )

    if a is None or not active:
        return a, False

    key = (
        st.session_state.get("analysis_version"),
        start_date,
        end_date,
        tuple(categories),
        tuple(regions),
    )
    cached = st.session_state.get("_filtered")
    if not cached or cached[0] != key:
        with st.spinner("Updating filters..."):
            cached = (key, filter_analysis(a, start_date, end_date, categories, regions))
        st.session_state["_filtered"] = cached
    return cached[1], True
