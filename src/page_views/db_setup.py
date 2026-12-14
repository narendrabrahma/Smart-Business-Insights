"""Shown only when the local database file cannot be opened or created."""
import streamlit as st

from src.db.config import load_db_config
from src.db.connection import ConnectionStatus, initialize_database
from src.ui.components import page_header, panel, section_title


def show_db_setup(status: ConnectionStatus):
    page_header(
        "Local database problem",
        "Smart Business Insights keeps your data in one file on this computer. That file could not be opened.",
    )
    st.error(status.message, icon=":material/database:")
    if status.hint:
        st.warning(status.hint, icon=":material/info:")

    cfg = load_db_config()
    with panel():
        section_title("Where the app is looking", "You can move it by setting the SMART_INSIGHTS_DB environment variable.")
        st.code(str(cfg.path), language=None)
        if st.button("Retry", type="primary", icon=":material/refresh:", key="db_retry"):
            result = initialize_database(cfg)
            st.session_state["db_status"] = result
            if result.ok:
                st.rerun()
            st.error(result.message)
