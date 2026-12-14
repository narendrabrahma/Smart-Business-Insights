"""Reusable UI components for Smart Business Insights."""
import html
import threading

import streamlit as st

from src.analysis.sales_analysis import build_comparison_window
from src.formatting import fmt_amount, fmt_number, fmt_pct
from src.ui.theme import get_palette

_tls = threading.local()
TONE_ICON = {"good": "✓", "warn": "!", "info": "i"}


def esc(text):
    return html.escape(str(text), quote=True)


def reset_panel_counter():
    _tls.panels = 0


def keyed_container(key, **kwargs):
    """A container the stylesheet can find by name."""
    try:
        return st.container(key=key, **kwargs)
    except TypeError:
        return st.container()


def panel():
    """A bordered card container around a chart, table, or form."""
    _tls.panels = getattr(_tls, "panels", 0) + 1
    try:
        return st.container(border=True, key=f"panel_{_tls.panels}")
    except TypeError:
        return st.container(border=True)


def page_header(title, subtitle, badge: str | None = None):
    badge_html = f'<div class="page-badge">{esc(badge)}</div>' if badge else ""
    st.markdown(
        f'<div class="page-head">'
        f'<div class="page-head-main"><h1>{esc(title)}</h1><p>{esc(subtitle)}</p></div>'
        f'{badge_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def section_title(title, hint=None):
    hint_html = f'<div class="section-hint">{esc(hint)}</div>' if hint else ""
    st.markdown(
        f'<div class="section-title">{esc(title)}</div>{hint_html}',
        unsafe_allow_html=True,
    )


def briefing(text, meta: list[str] | None = None):
    pills = ""
    if meta:
        pills = '<div class="briefing-meta">' + "".join(
            f'<span class="briefing-pill">{esc(m)}</span>' for m in meta if m
        ) + "</div>"
    st.markdown(
        f'<div class="briefing">'
        f'<div class="briefing-top"><div class="briefing-label">Business snapshot</div>{pills}</div>'
        f'<p>{esc(text)}</p></div>',
        unsafe_allow_html=True,
    )


def format_kpis(kpis, currency=""):
    """Turn raw KPI numbers into display text."""
    def show(k):
        if k["kind"] == "amount":
            return fmt_amount(k["value"], currency=currency)
        return fmt_pct(k["value"], 1) if k["kind"] == "percent" else fmt_number(k["value"])

    return [{**k, "value": show(k)} for k in kpis]


def kpi_cards(items, deltas=None, trends=None, compact: bool = False):
    """Headline numbers as clean metric cards without inline delta badges or sparklines."""
    cards = []
    for item in items:
        note = esc(item.get("note") or "")
        bottom = f'<div class="kpi-bottom"><span class="kpi-note">{note}</span></div>' if note else ""
        cards.append(
            f'<div class="kpi-card"><div class="kpi-top"><span class="kpi-label">{esc(item["label"])}</span></div>'
            f'<div class="kpi-value">{esc(item["value"])}</div>'
            f'{bottom}</div>'
        )
    grid_cls = "kpi-grid compact" if compact else "kpi-grid"
    st.markdown(f'<div class="{grid_cls}">{"".join(cards)}</div>', unsafe_allow_html=True)


def stat_row(items):
    """Small figures under a chart. Each item: (label, value, optional note)."""
    cells = "".join(
        f'<div class="stat"><div class="stat-label">{esc(i[0])}</div><div class="stat-value">{esc(i[1])}</div>'
        + (f'<div class="stat-note">{esc(i[2])}</div>' if len(i) > 2 and i[2] else "") + "</div>"
        for i in items
    )
    st.markdown(f'<div class="stat-row">{cells}</div>', unsafe_allow_html=True)


def insight_cards(items):
    """Short highlights. The coloured badge shows the tone: good, warn or info."""
    cards = "".join(
        f'<div class="insight-card {esc(i["tone"])}"><span class="badge">{TONE_ICON.get(i["tone"], "i")}</span>'
        f'<p>{esc(i["text"])}</p></div>'
        for i in items
    )
    st.markdown(f'<div class="insight-grid">{cards}</div>', unsafe_allow_html=True)


def insight_list(items):
    insight_cards(items)


def finding_card(f, compact=False, status: str | None = None):
    """Clear business finding: what happened, likely reason, what to do, and tracking metric."""
    track_chip = f'<span class="chip">Track: {esc(f["metric"])}</span>' if (not compact and f.get("metric")) else ""
    head = (
        f'<div class="finding-top">'
        f'<span class="chip prio-{esc(f["priority"])}">{esc(f["priority"])} urgency</span>'
        f'<span class="chip">{esc(f["area"])}</span>'
        f'{track_chip}'
        f'</div>'
        f'<div class="finding-title">{esc(f["title"])}</div>'
    )
    if compact:
        body = (
            '<div class="finding-grid">'
            f'<div class="finding-box"><div class="finding-label">What happened</div><p>{esc(f["evidence"])}</p>'
            f'<p><b>Why:</b> {esc(f["reason"])}</p></div>'
            f'<div class="finding-box do-box"><div class="finding-label">What to do</div><p>{esc(f["action"])}</p></div>'
            '</div>'
        )
    else:
        parts = (
            ("What happened", f["evidence"], False),
            ("Why it happened", f["reason"], False),
            ("What to do", f["action"], True),
        )
        body = '<div class="finding-grid">' + "".join(
            f'<div class="finding-box{" do-box" if is_do else ""}">'
            f'<div class="finding-label">{label}</div><p>{esc(text)}</p></div>'
            for label, text, is_do in parts
        ) + "</div>"
    st.markdown(f'<div class="finding {esc(f["tone"])}">{head}{body}</div>', unsafe_allow_html=True)


def empty_state(title, text, icon=None):
    st.markdown(
        f'<div class="empty">'
        f'<div class="empty-title">{esc(title)}</div>'
        f'<p>{esc(text)}</p>'
        f'</div>',
        unsafe_allow_html=True,
    )


def brand_mark_svg(size: int = 28) -> str:
    """Geometric emerald-and-indigo brand emblem (no text initials)."""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 36 36" fill="none" '
        'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        '<defs><linearGradient id="sbiGrad" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#00D09C"/><stop offset="100%" stop-color="#5367FF"/>'
        '</linearGradient></defs>'
        '<circle cx="18" cy="18" r="17" fill="url(#sbiGrad)"/>'
        '<path d="M5 23.5C9.5 18 13.5 19.5 17.5 16C21.5 12.5 25.5 14 31 9.5V35H5V23.5Z" '
        'fill="#FFFFFF" fill-opacity="0.22"/>'
        '<path d="M9 22L15 16.5L20 19.5L27 12.5" stroke="#FFFFFF" stroke-width="2.6" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    )


def detail_list(rows, columns: int = 1):
    """Clean key-value summary card for account, store, and dataset metadata."""
    items_html = "".join(
        f'<div class="detail-row"><span class="detail-key">{esc(k)}</span>'
        f'<span class="detail-val">{esc(v)}</span></div>'
        for k, v in rows
    )
    cls = "detail-list two-col" if columns == 2 else "detail-list"
    st.markdown(f'<div class="{cls}">{items_html}</div>', unsafe_allow_html=True)


def go_to(page):
    """Button callback: switch the active page."""
    st.session_state["nav_page"] = page


COMPARE_MODES = (
    ("first_half", "First half vs Next half"),
    ("manual", "Manual dates"),
)
COMPARE_MODE_LABELS = dict(COMPARE_MODES)


def select_comparison_window(a, *, key_prefix: str = "cmp", subtitle: str = "Choose which two time windows to compare."):
    """Render shared First-half vs Next-half or Manual-dates comparison selector."""
    if not a.valid.get("date"):
        return "first_half", None, None

    dates = a.df["_date"].dropna()
    if dates.empty:
        return "first_half", None, None

    min_d, max_d = dates.min().date(), dates.max().date()
    if (max_d - min_d).days + 1 < 2:
        return "first_half", None, None

    default_half = build_comparison_window(a.df, mode="first_half")
    def_prev = (default_half["prev"][0].date(), default_half["prev"][1].date()) if default_half else (min_d, max_d)
    def_cur = (default_half["cur"][0].date(), default_half["cur"][1].date()) if default_half else (min_d, max_d)

    with panel():
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(gap=None):
                section_title("Comparison period", subtitle)
            mode = st.segmented_control(
                "Comparison mode",
                [k for k, _ in COMPARE_MODES],
                default="first_half",
                format_func=lambda k: COMPARE_MODE_LABELS[k],
                key=f"{key_prefix}_cmp_mode",
                label_visibility="collapsed",
                width="content",
            )
        mode = mode if mode in COMPARE_MODE_LABELS else "first_half"

        prev_bounds, cur_bounds = None, None
        if mode == "manual":
            c1, c2 = st.columns(2, gap="medium")
            with c1:
                picked_prev = st.date_input(
                    "Baseline (Previous period)",
                    value=def_prev,
                    min_value=min_d,
                    max_value=max_d,
                    key=f"{key_prefix}_manual_prev",
                )
            with c2:
                picked_cur = st.date_input(
                    "Current (Recent period)",
                    value=def_cur,
                    min_value=min_d,
                    max_value=max_d,
                    key=f"{key_prefix}_manual_cur",
                )
            if (
                isinstance(picked_prev, (tuple, list))
                and len(picked_prev) == 2
                and isinstance(picked_cur, (tuple, list))
                and len(picked_cur) == 2
            ):
                prev_bounds, cur_bounds = picked_prev, picked_cur
            else:
                st.info("Select both a start and end date for each comparison period.", icon=":material/date_range:")
                return mode, None, None

        win = build_comparison_window(a.df, mode=mode, prev_bounds=prev_bounds, cur_bounds=cur_bounds)
        if win:
            st.caption(f"Active comparison: **{win['text']}**")
        elif mode == "manual":
            st.warning("Ensure each start date is on or before its end date.", icon=":material/date_range:")
        return mode, win, (prev_bounds, cur_bounds)
