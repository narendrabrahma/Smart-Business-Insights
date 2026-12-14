"""Recommendations: flexible period comparison, root-cause diagnostics, and clear next actions."""
import pandas as pd
import streamlit as st

from src.analysis.recommendations import build_findings
from src.analysis.sales_analysis import measure_keys, measure_label, slice_period
from src.ui import charts
from src.ui.components import (
    detail_list,
    empty_state,
    finding_card,
    kpi_cards,
    page_header,
    panel,
    section_title,
    select_comparison_window,
)
from src.ui.theme import show_chart


def _to_finding_dict(rec: dict) -> dict:
    priority = rec.get("priority", "Medium")
    tone = {"High": "warn", "Medium": "info", "Low": "good"}.get(priority, "info")
    return {
        "area": rec.get("area", "General"),
        "priority": priority,
        "title": rec.get("title", ""),
        "evidence": rec.get("evidence", ""),
        "reason": rec.get("possible_reason", ""),
        "action": rec.get("suggested_action", ""),
        "metric": rec.get("metric_to_watch", ""),
        "tone": tone,
        "impact": float(rec.get("impact_score") or 0.0),
    }


def _load_default_findings(a) -> list[dict]:
    if getattr(a, "findings", None):
        return list(a.findings)
    import_id = getattr(a, "import_id", None)
    db_status = st.session_state.get("db_status")
    if import_id is not None and db_status and getattr(db_status, "ok", False):
        try:
            from src.db.repository import list_recommendations

            saved = list_recommendations(import_id=import_id)
            if saved:
                return [_to_finding_dict(r) for r in saved]
        except Exception:
            pass
    return []


def _markdown_report(filename: str, findings: list[dict], window_text: str | None = None) -> bytes:
    lines = [
        "# Smart Business Insights — Action Plan",
        f"**Dataset:** {filename}",
        f"**Issues found:** {len(findings)}",
    ]
    if window_text:
        lines.append(f"**Comparison period:** {window_text}")
    lines.append("")
    for i, f in enumerate(findings, start=1):
        lines += [
            f"## {i}. {f['title']} ({f['priority']} · {f['area']})",
            f"- **What happened:** {f['evidence']}",
            f"- **Why it happened:** {f['reason']}",
            f"- **What to do:** {f['action']}",
            f"- **Track:** {f['metric']}",
            "",
        ]
    return "\n".join(lines).encode("utf-8")


def _window_shift_note(a, win):
    """Return (formatted delta %, area note) between the active comparison windows."""
    if not win or not a.has_sales_data:
        return None
    measure = measure_keys(a.valid, a.meta)[0]
    col = "_revenue" if (measure == "sales" and a.meta.get("has_sales_value")) else ("_quantity" if a.valid.get("quantity") else None)
    p_df = slice_period(a.df, win["prev"])
    c_df = slice_period(a.df, win["cur"])
    if p_df.empty or c_df.empty:
        return None
    pv = float(p_df[col].sum()) if col else float(len(p_df))
    cv = float(c_df[col].sum()) if col else float(len(c_df))
    if abs(pv) < 1e-9:
        return None
    pct = (cv - pv) / abs(pv) * 100.0
    return f"{pct:+.1f}%", f"{measure_label(measure, a.meta)} shift"


def show_recommendations(a):
    page_header(
        "Recommendations",
        "Root-cause business diagnostics, period driver breakdowns, and clear next actions.",
        badge=a.filename,
    )

    mode, win, manual_bounds = select_comparison_window(
        a,
        key_prefix="rec",
        subtitle="Choose which two time windows to compare for drivers & recommendations.",
    )

    if mode == "first_half" and not st.session_state.get("_filtered"):
        findings = _load_default_findings(a) or build_findings(a, comparison_win=win)
    elif mode == "manual" and win is None:
        findings = []
    else:
        cache_key = (
            st.session_state.get("analysis_version"),
            a.filename,
            len(a.df),
            mode,
            tuple(str(x) for x in manual_bounds[0]) if manual_bounds and manual_bounds[0] else None,
            tuple(str(x) for x in manual_bounds[1]) if manual_bounds and manual_bounds[1] else None,
        )
        cached = st.session_state.get("_rec_findings_cache")
        if cached and cached[0] == cache_key:
            findings = cached[1]
        else:
            with st.spinner("Analysing period drivers & root causes..."):
                findings = build_findings(a, comparison_win=win)
            st.session_state["_rec_findings_cache"] = (cache_key, findings)

    if not findings:
        empty_state(
            "Everything looks healthy",
            "No major revenue drops, return leaks, loss-making items, or customer complaints were detected in this selection.",
        )
        return

    high_count = sum(1 for f in findings if f["priority"] == "High")
    commercial_count = sum(1 for f in findings if f["area"] in ("Profit", "Sales", "Growth"))
    cust_count = sum(1 for f in findings if f["area"] == "Customers")
    shift = _window_shift_note(a, win)

    cards = [
        {"label": "Issues found", "value": str(len(findings)), "note": "Ranked by business impact"},
        {"label": "Fix first (High)", "value": str(high_count), "note": "Urgent attention"},
        {"label": "Sales & profit", "value": str(commercial_count), "note": "Growth, returns & profit"},
    ]
    if shift:
        cards.append({"label": shift[1], "value": shift[0], "note": win["label"].capitalize()})
    else:
        cards.append({"label": "Customer issues", "value": str(cust_count), "note": "Negative feedback"})
    kpi_cards(cards)

    chart_h = max(255, 32 * min(len(findings), 8) + 48) if len(findings) >= 2 else 255
    left, right = st.columns([1, 1.65], gap="medium", vertical_alignment="top")
    with left, panel():
        section_title("Urgency split", "High vs medium urgency issues")
        show_chart(charts.priority_donut(findings), chart_h, legend=True)

    with right, panel():
        if len(findings) >= 2:
            section_title("Top issues ranked", "Highest urgency & business impact at the top")
            show_chart(charts.impact_rank_chart(findings), chart_h, legend=True)
        else:
            f0 = findings[0]
            section_title("Priority focus", "Top item to review")
            detail_list([
                ("Issue", f0["title"]),
                ("Area", f0["area"]),
                ("Urgency", f0["priority"]),
                ("Track", f0["metric"]),
            ])

    section_title("Action plan", "Data-backed reasons and priority actions for your store")
    for finding in findings:
        finding_card(finding)

    table = pd.DataFrame(findings)
    cols = [c for c in ["priority", "area", "title", "evidence", "reason", "action", "metric"] if c in table.columns]
    win_text = win["text"] if win else None
    with st.container(horizontal=True):
        st.download_button(
            "Download CSV",
            table[cols].to_csv(index=False).encode("utf-8"),
            file_name="smart_business_insights_recommendations.csv",
            mime="text/csv",
            icon=":material/download:",
            key="dl_recs_csv",
        )
        st.download_button(
            "Download report (.md)",
            _markdown_report(a.filename, findings, window_text=win_text),
            file_name="smart_business_insights_recommendations.md",
            mime="text/markdown",
            icon=":material/description:",
            key="dl_recs_md",
        )
