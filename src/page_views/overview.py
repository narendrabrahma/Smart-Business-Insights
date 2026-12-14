"""Overview dashboard: visual-first KPIs, product highlight strip, trends, category charts, and priority findings."""
import streamlit as st

from src.analysis.profit import profit_by
from src.analysis.sales_analysis import (
    discount_summary,
    group_measure,
    measure_label,
    time_series,
)
from src.analysis.sentiment_analysis import sentiment_counts
from src.formatting import fmt_amount, fmt_compact, fmt_number
from src.ui import charts
from src.ui.components import (
    briefing,
    esc,
    finding_card,
    format_kpis,
    go_to,
    kpi_cards,
    page_header,
    panel,
    section_title,
)
from src.ui.state import current_measure, get_active_currency
from src.ui.theme import show_chart

BADGE_COLORS = ("#3B82F6", "#10B981", "#F59E0B", "#A855F7")


def _initials(text: str) -> str:
    parts = [p[0].upper() for p in str(text or "P").split() if p]
    return "".join(parts[:2]) or "PR"


def _meta_pills(a, currency):
    pills = [f"{len(a.df):,} records"]
    if a.valid.get("date"):
        dates = a.df["_date"].dropna()
        if not dates.empty:
            pills.append(f"{dates.min():%b %Y} – {dates.max():%b %Y}")
    discount = discount_summary(a.df, a.valid)
    if discount:
        pills.append(f"Avg discount: {fmt_amount(discount['average'])}")
    return pills


def _product_highlight_strip(a, measure: str, label: str, currency: str):
    """Compact 4-card top product strip with share readouts and Sales drill-down."""
    top4 = group_measure(a.df, "_product", measure, limit=4)
    if top4.empty:
        return

    with st.container(horizontal=True, vertical_alignment="center"):
        section_title("Top performing products", f"Leading items by {label.lower()}")
        with st.container(horizontal=True, horizontal_alignment="right", width="stretch"):
            st.button(
                "View all sales ›",
                type="tertiary",
                key="ov_see_more_sales",
                on_click=go_to,
                args=("Sales",),
                width="content",
            )

    cards_html = []
    for idx, row in enumerate(top4.itertuples(index=False)):
        name = str(row.Name)
        bg = BADGE_COLORS[idx % len(BADGE_COLORS)]
        if measure == "sales" and a.meta.get("has_sales_value"):
            val_txt = fmt_amount(row.Value, currency=currency)
        else:
            val_txt = fmt_number(row.Value)

        cls = "up"
        sub_txt = f"{row.Share:.1f}% of total"

        cards_html.append(
            f'<div class="explore-card">'
            f'<div class="explore-badge" style="background:{bg}">{esc(_initials(name))}</div>'
            f'<div class="explore-title">{esc(name)}</div>'
            f'<div class="explore-price">{esc(val_txt)}</div>'
            f'<div class="explore-delta {cls}">{esc(sub_txt)}</div>'
            f'</div>'
        )
    st.markdown(f'<div class="explore-grid">{"".join(cards_html)}</div>', unsafe_allow_html=True)


def _trend_panel(a, measure, label):
    dates = a.df["_date"].dropna()
    span = (dates.max() - dates.min()).days if not dates.empty else 0
    default_freq = "Day" if span < 62 else "Month"

    with panel():
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(gap=None):
                section_title(f"{label} trend", "Daily, weekly, or monthly movement")
            show_avg = st.toggle("Average line", value=True, key="ov_show_avg")
            freq = st.segmented_control(
                "Trend granularity",
                ["Day", "Week", "Month"],
                default=default_freq,
                key="ov_trend_freq",
                label_visibility="collapsed",
                width="content",
            )
        chosen_freq = freq if freq in ("Day", "Week", "Month") else default_freq
        series = time_series(a.df, measure, chosen_freq)
        show_chart(
            charts.trend_line(series, label, range_buttons=chosen_freq == "Day", show_avg=bool(show_avg)),
            305,
            top=16,
        )


def _category_donut_panel(a, measure, label):
    data = group_measure(a.df, "_category", measure)
    with panel():
        section_title("Sales by category", f"% of {label.lower()}")
        show_chart(charts.donut(data[["Name", "Value"]], label), 305, legend=True)


def _products_panel(a, measure, label):
    data = group_measure(a.df, "_product", measure, limit=6)
    with panel():
        section_title("Product ranking", f"Top {len(data)} by {label.lower()}")
        show_chart(charts.ranked_bar(data, label), 285, top=8)


def _secondary_visual_panel(a, measure, label):
    """Show the most useful cross-domain visual (Profit, Sentiment, or Region)."""
    if a.meta.get("has_profit") and a.valid.get("product"):
        products = profit_by(a.df, "_product").head(6)
        with panel():
            section_title("Top profit earners", "Green = profit · rose = loss")
            show_chart(
                charts.signed_bar(
                    products,
                    "Profit",
                    products["Profit"].map(fmt_compact),
                    "<b>%{customdata[0]}</b><br>Profit: %{x:,.2f}",
                ),
                285,
                top=8,
            )
        return
    if a.reviews is not None and not a.reviews.empty:
        counts = sentiment_counts(a.reviews)
        with panel():
            section_title("Customer sentiment", f"{int(counts.sum()):,} analysed reviews")
            show_chart(charts.sentiment_donut(counts), 285, legend=True)
        return
    if a.valid.get("region"):
        data = group_measure(a.df, "_region", measure, limit=6)
        with panel():
            section_title("Top regions", f"By {label.lower()}")
            show_chart(charts.ranked_bar(data, label), 285, top=8)


def show_overview(a):
    currency = get_active_currency(a)
    page_header(
        "Dashboard overview",
        "Key metrics, trends, top products, and priority actions.",
        badge=a.filename,
    )

    kpi_cards(format_kpis(a.kpis, currency=currency))

    if a.has_sales_data:
        measure = current_measure(a)
        label = measure_label(measure, a.meta)
        if a.valid["product"]:
            _product_highlight_strip(a, measure, label, currency)

        if a.valid["date"] and a.valid["category"]:
            left, right = st.columns([3, 2], gap="medium")
            with left:
                _trend_panel(a, measure, label)
            with right:
                _category_donut_panel(a, measure, label)
        elif a.valid["date"]:
            _trend_panel(a, measure, label)
        elif a.valid["category"]:
            _category_donut_panel(a, measure, label)

        if a.valid["product"] and (a.meta.get("has_profit") or (a.reviews is not None and not a.reviews.empty) or a.valid.get("region")):
            c_left, c_right = st.columns(2, gap="medium")
            with c_left:
                _products_panel(a, measure, label)
            with c_right:
                _secondary_visual_panel(a, measure, label)
        elif a.valid["product"]:
            _products_panel(a, measure, label)
    elif a.reviews is not None and not a.reviews.empty:
        counts = sentiment_counts(a.reviews)
        left, right = st.columns(2, gap="medium")
        with left, panel():
            section_title("Customer sentiment", "% of analysed reviews")
            show_chart(charts.sentiment_donut(counts), 300, legend=True)
        with right, panel():
            ratings = a.reviews["Rating_Clean"].dropna()
            if not ratings.empty and ratings.max() > 1:
                section_title("Ratings breakdown", "Reviews per star rating")
                show_chart(charts.rating_bars(ratings), 300)

    briefing(a.briefing, meta=_meta_pills(a, currency))

    urgent = [f for f in a.findings if f["priority"] == "High"][:2] or a.findings[:2]
    if urgent:
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(gap=None):
                section_title("What needs attention", "Top urgent actions")
            st.button(
                "View all recommendations",
                icon=":material/arrow_forward:",
                on_click=go_to,
                args=("Recommendations",),
                key="go_recs",
                width="content",
            )
        for column, finding in zip(st.columns(len(urgent), gap="medium"), urgent):
            with column:
                finding_card(finding, compact=True)
