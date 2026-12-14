from pathlib import Path

import streamlit as st

from src.db.auth import account_exists
from src.db.connection import initialize_database
from src.db.repository import get_active_business_profile
from src.page_views.auth import show_auth_page, show_recovery_screen
from src.page_views.compare import show_compare
from src.page_views.data_check import show_data_check
from src.page_views.db_setup import show_db_setup
from src.page_views.feedback import show_feedback
from src.page_views.growth import show_growth
from src.page_views.overview import show_overview
from src.page_views.profit import show_profit
from src.page_views.recommendations import show_recommendations
from src.page_views.sales import show_sales
from src.page_views.sidebar import ANALYTICS_NAV, render_sidebar, reset_filters
from src.page_views.workspace import show_workspace
from src.ui.components import empty_state, go_to, keyed_container, reset_panel_counter
from src.ui.state import ensure_initial_workspace, init_session_state
from src.ui.theme import load_css

st.set_page_config(
    page_title="Smart Business Insights",
    page_icon=":material/analytics:",
    layout="wide",
    initial_sidebar_state="expanded",
)

init_session_state()
load_css()
reset_panel_counter()

PAGES = {
    "Workspace": show_workspace,
    "Overview": show_overview,
    "Sales": show_sales,
    "Profit": show_profit,
    "Growth": show_growth,
    "Feedback": show_feedback,
    "Recommendations": show_recommendations,
    "Compare": show_compare,
    "Data check": show_data_check,
}

NO_DATASET_ALLOWED = ("Workspace",)


def _resolve_page(raw_page: str) -> str:
    """Resolve legacy route aliases seamlessly into Workspace & profile."""
    if raw_page == "Profile":
        st.session_state["ws_section"] = "Store & Profile"
        return "Workspace"
    if raw_page == "Import data":
        st.session_state["ws_section"] = "Data & Import"
        return "Workspace"
    return raw_page if raw_page in PAGES else "Workspace"


def _initials(name: str) -> str:
    parts = [p[0].upper() for p in (name or "U").split() if p]
    return "".join(parts[:2]) or "U"


def _ensure_database():
    """Open (or create) the local database file once per browser session."""
    status = st.session_state.get("db_status")
    file_gone = bool(status is not None and getattr(status, "path", "") and not Path(status.path).exists())
    if status is None or not getattr(status, "ok", False) or file_gone:
        status = initialize_database()
        st.session_state["db_status"] = status
    return status


def _signed_in():
    """True when someone is signed in with an account that still exists."""
    user_id = st.session_state.get("user_id")
    if user_id is None:
        return False
    if not account_exists(user_id):
        st.session_state.clear()
        return False
    if st.session_state.get("business_profile") is None:
        st.session_state["business_profile"] = get_active_business_profile()
    return True


def _render_topbar(current_page: str):
    """Top bar: single straight horizontal row of Analytics buttons + profile circle locked to top-right corner."""
    username = st.session_state.get("username") or "User"

    with keyed_container("top_analytics_bar"):
        with st.container(horizontal=True, vertical_alignment="center", width="stretch"):
            with keyed_container("top_nav_links", width="stretch"):
                with st.container(horizontal=True, vertical_alignment="center", width="stretch"):
                    for page_key, label, _icon in ANALYTICS_NAV:
                        st.button(
                            label,
                            key=f"top_nav_{page_key}",
                            type="primary" if current_page == page_key else "tertiary",
                            on_click=go_to,
                            args=(page_key,),
                            width="content",
                        )
            with keyed_container("top_profile_avatar", width="content"):
                st.button(
                    _initials(username),
                    key="btn_profile_avatar",
                    type="secondary",
                    on_click=go_to,
                    args=("Workspace",),
                    help=f"{username} · Open Workspace & profile",
                )


db_status = _ensure_database()

if not db_status.ok:
    show_db_setup(db_status)
elif not _signed_in():
    show_auth_page()
elif st.session_state.get("pending_recovery"):
    show_recovery_screen()
else:
    raw_page = st.session_state.get("nav_page", "Workspace")
    page = _resolve_page(raw_page)
    st.session_state["nav_page"] = page

    if st.session_state.get("analysis") is None:
        with st.spinner("Loading workspace..."):
            analysis = ensure_initial_workspace()
    else:
        analysis = ensure_initial_workspace()
    view, filtered = render_sidebar(analysis)

    loaded = st.session_state.pop("just_loaded", None)
    if loaded:
        st.toast(f"{loaded} is ready.", icon=":material/check_circle:")

    _render_topbar(page)

    if view is None and page not in NO_DATASET_ALLOWED:
        empty_state(
            "No dataset loaded yet",
            "Upload or open a CSV/Excel dataset in Workspace & profile to view analytics on this page.",
        )
        st.button(
            "Open Workspace & profile",
            type="primary",
            icon=":material/storefront:",
            on_click=go_to,
            args=("Workspace",),
            key="empty_go_ws",
        )
    else:
        if filtered and page != "Workspace":
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown(
                    f'<div class="filter-note">Filters active: showing '
                    f'{len(view.df):,} of {len(analysis.df):,} rows</div>',
                    unsafe_allow_html=True,
                )
                st.button(
                    "Clear filters",
                    icon=":material/filter_alt_off:",
                    type="tertiary",
                    key="top_clear_filters",
                    on_click=reset_filters,
                )

        if view is not None and view.df.empty and page not in ("Workspace", "Compare"):
            empty_state(
                "No matching data",
                "Adjust the date range, category, or region filters in the sidebar to see results.",
            )
            st.button(
                "Reset filters",
                key="reset_empty",
                icon=":material/restart_alt:",
                type="primary",
                on_click=reset_filters,
            )
        else:
            label = "Workspace & profile" if page == "Workspace" else page
            with st.spinner(f"Loading {label}..."):
                PAGES[page](view)
