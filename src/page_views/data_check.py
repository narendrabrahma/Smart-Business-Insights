"""Data check: detected column mapping, completeness chart, data notes, and searchable exportable preview."""
import pandas as pd
import streamlit as st

from src.analysis.column_detection import FIELD_LABELS
from src.analysis.insights import build_data_notes
from src.formatting import fmt_number
from src.ui import charts
from src.ui.components import insight_cards, kpi_cards, page_header, panel, section_title
from src.ui.theme import show_chart

PREVIEW_ROWS = 100


def _status(column, usable):
    if column is None:
        return "Not found"
    return "Active" if usable else "Found, no usable values"


def show_data_check(a):
    page_header(
        "Data check",
        "See which columns were detected, how complete they are, and inspect or export rows.",
        badge=a.filename,
    )

    used = sum(1 for field in FIELD_LABELS if a.valid[field])
    kpi_cards([
        {"label": "Rows loaded", "value": fmt_number(len(a.df))},
        {"label": "Source columns", "value": fmt_number(len(a.source_columns))},
        {"label": "Matched fields", "value": f"{used} of {len(FIELD_LABELS)}", "note": "Used across charts"},
    ])

    panel_h = max(280, 28 * min(len(a.source_columns), 15) + 45)
    left, right = st.columns(2, gap="medium")
    with left, panel():
        section_title("Column mapping", "Matched automatically from your file headers.")
        rows = [
            {
                "Analytics field": label,
                "Matched column": a.detected[field] or "—",
                "Status": _status(a.detected[field], a.valid[field]),
            }
            for field, label in FIELD_LABELS.items()
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=panel_h)

    with right, panel():
        section_title("Column completeness", "% of rows with non-empty values")
        if a.source_columns:
            show_chart(charts.completeness_bar(a.df, a.source_columns), panel_h)

    with panel():
        section_title("What your file supports", "How detected columns power the dashboard.")
        insight_cards([{"tone": tone, "text": text} for tone, text in build_data_notes(a)])

    with panel():
        section_title("Source data preview", f"Showing up to {PREVIEW_ROWS} rows from {a.filename}.")
        query = st.text_input(
            "Filter preview rows",
            placeholder="Type any keyword to search preview rows…",
            key="dc_preview_search",
            label_visibility="collapsed",
        )
        preview = a.df[a.source_columns]
        if query.strip():
            q = query.strip().lower()
            mask = preview.astype(str).apply(lambda col: col.str.lower().str.contains(q, regex=False, na=False)).any(axis=1)
            preview = preview[mask]
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"Showing {min(len(preview), PREVIEW_ROWS):,} of {len(preview):,} rows.")
            if not preview.empty:
                st.download_button(
                    "Download filtered rows CSV",
                    preview.to_csv(index=False).encode("utf-8"),
                    file_name=f"filtered_{a.filename.rsplit('.', 1)[0]}.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    key="dl_dc_filtered",
                )
        st.dataframe(preview.head(PREVIEW_ROWS), hide_index=True, width="stretch")
