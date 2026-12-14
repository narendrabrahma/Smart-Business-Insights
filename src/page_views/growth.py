"""Growth signals: rising & falling products, categories, regions, new/stopped tables, and anomalies."""
import pandas as pd
import streamlit as st

from src.analysis.growth import DEPENDENCE_SHARE, RISE_PCT, compare_groups, concentration, unusual_periods
from src.analysis.sales_analysis import measure_label
from src.formatting import fmt_amount
from src.ui import charts
from src.ui.components import empty_state, go_to, insight_cards, kpi_cards, page_header, panel, section_title, select_comparison_window
from src.ui.state import current_measure, get_active_currency
from src.ui.theme import show_chart

PER_SIDE = 5
DIMENSIONS = (("product", "Products"), ("category", "Categories"), ("region", "Regions"))


def _movers(table):
    """Biggest risers and fallers by % change (items that sold in both periods)."""
    both = table[(table["Previous"] > 0) & (table["Current"] > 0)].sort_values("Change %", ascending=False)
    if len(both) <= 2 * PER_SIDE:
        return both
    return pd.concat([both.head(PER_SIDE), both.tail(PER_SIDE)])


def _dimension(a, field, title, measure, label, win):
    table = compare_groups(a.df, f"_{field}", measure, win)
    if table.empty:
        return
    movers = _movers(table)
    new = table[table["Status"] == "New"]
    stopped = table[table["Status"] == "Stopped"]
    with panel():
        section_title(f"{title}: period movers", f"{label} change in the {win['text']}")
        if movers.empty:
            st.caption("No items appeared in both periods, so there is no overlap to compare.")
        else:
            labels = movers["Change %"].map(lambda v: f"{v:+.0f}%")
            hover = "<b>%{customdata[0]}</b><br>Change: %{x:+.1f}%"
            show_chart(
                charts.signed_bar(movers.reset_index(drop=True), "Change %", labels.reset_index(drop=True), hover),
                275,
            )
        if not new.empty or not stopped.empty:
            with st.expander(f"New ({len(new)}) & stopped ({len(stopped)}) {title.lower()}", icon=":material/swap_horiz:"):
                if not new.empty:
                    st.markdown("**New in latest period**")
                    st.dataframe(
                        new[["Name", "Current"]].rename(columns={"Name": title[:-1] if title != "Categories" else "Category", "Current": label}),
                        hide_index=True,
                        column_config={label: st.column_config.NumberColumn(format="%.2f")},
                    )
                if not stopped.empty:
                    st.markdown("**No sales in latest period**")
                    st.dataframe(
                        stopped[["Name", "Previous"]].rename(columns={"Name": title[:-1] if title != "Categories" else "Category", "Previous": f"Prior {label.lower()}"}),
                        hide_index=True,
                        column_config={f"Prior {label.lower()}": st.column_config.NumberColumn(format="%.2f")},
                    )


def show_growth(a):
    page_header("Growth signals", "Spot rising momentum, declining items, concentration risks, and anomalies.", badge=a.filename)
    if not a.has_sales_data or not a.valid["date"]:
        empty_state(
            "Growth analysis needs dates",
            "Add an order date column alongside sales, price, or quantity to measure period-over-period growth.",
        )
        st.button("Import dataset in Workspace", type="primary", icon=":material/upload_file:", on_click=go_to, args=("Workspace",), key="growth_empty_imp")
        return

    dates = a.df["_date"].dropna()
    if dates.empty or (dates.max().normalize() - dates.min().normalize()).days + 1 < 2:
        empty_state(
            "Not enough date span to compare",
            "Growth compares two time windows, which requires at least 2 days of dates. "
            "If sidebar date filters are active, try widening them.",
        )
        return

    _mode, win, _bounds = select_comparison_window(
        a,
        key_prefix="growth",
        subtitle="Compare first half vs next half or pick custom baseline and current dates.",
    )
    if not win:
        return

    measure = current_measure(a)
    label = measure_label(measure, a.meta)
    currency = get_active_currency(a)

    rising, falling, steady = 0, 0, 0
    for field, _ in DIMENSIONS:
        if a.valid[field]:
            table = compare_groups(a.df, f"_{field}", measure, win)
            rising += int(table["Status"].isin(["Rising", "New"]).sum())
            falling += int(table["Status"].isin(["Falling", "Stopped"]).sum())
            steady += int((table["Status"] == "Steady").sum())

    kpi_cards([
        {"label": "Comparison window", "value": win["label"].capitalize(), "note": win["text"]},
        {"label": "Rising / new", "value": str(rising), "note": f"Up {RISE_PCT}%+ or newly active"},
        {"label": "Falling / stopped", "value": str(falling), "note": f"Down {RISE_PCT}%+ or inactive"},
        {"label": "Steady", "value": str(steady), "note": f"Within ±{RISE_PCT}%"},
    ])

    shown = [(f, t) for f, t in DIMENSIONS if a.valid[f]]
    if len(shown) <= 3 and shown:
        for column, (field, title) in zip(st.columns(len(shown), gap="medium"), shown):
            with column:
                _dimension(a, field, title, measure, label, win)
    else:
        for i in range(0, len(shown), 2):
            pair = shown[i : i + 2]
            for column, (field, title) in zip(st.columns(len(pair), gap="medium"), pair):
                with column:
                    _dimension(a, field, title, measure, label, win)

    unusual = unusual_periods(a.df, measure)
    risks = []
    for field, noun in (("product", "product"), ("category", "category"), ("region", "region")):
        top = concentration(a.df, f"_{field}", measure) if a.valid[field] else None
        if top and top["Share"] >= DEPENDENCE_SHARE:
            risks.append({
                "tone": "warn",
                "text": f"{top['Name']} accounts for {top['Share']:.0f}% of {label.lower()} — high reliance on one {noun}.",
            })
    for row in unusual[:3]:
        when = f"{row['Period']:%B %Y}" if row["Frequency"] == "month" else f"{row['Period']:%d %b %Y}"
        val_txt = fmt_amount(row["Value"], currency) if measure == "sales" else f"{row['Value']:,.0f}"
        risks.append({
            "tone": "info",
            "text": f"{when} was unusually {'strong' if row['Z'] > 0 else 'weak'}: {val_txt} ({label.lower()}).",
        })
    if risks:
        section_title("Anomalies & concentration risks", "Descriptive signals from your data — check context before acting.")
        insight_cards(risks)
