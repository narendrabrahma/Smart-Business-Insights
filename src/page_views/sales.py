"""Sales analytics: interactive trends, top-N products, category share, regions, and exports."""
import streamlit as st

from src.analysis.sales_analysis import group_measure, measure_label, time_series
from src.formatting import fmt_amount, fmt_compact, fmt_number
from src.ui import charts
from src.ui.components import empty_state, go_to, kpi_cards, page_header, panel, section_title, stat_row
from src.ui.state import current_measure, get_active_currency
from src.ui.theme import show_chart


def _trend(a, measure, label):
    dates = a.df["_date"].dropna()
    span = (dates.max() - dates.min()).days if not dates.empty else 0
    default_freq = "Day" if span < 62 else "Month"

    with panel():
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(gap=None):
                section_title(f"{label} over time", "Choose daily, weekly, or monthly aggregation.")
            freq = st.segmented_control(
                "Granularity",
                ["Day", "Week", "Month"],
                default=default_freq,
                key="sales_trend_freq",
                label_visibility="collapsed",
                width="content",
            )
        frequency = freq if freq in ("Day", "Week", "Month") else default_freq
        data = time_series(a.df, measure, frequency)
        if len(data) < 2:
            st.caption("Not enough time points for a trend line at this granularity.")
            return
        peak = data.loc[data["Value"].idxmax()]
        show_chart(charts.trend_line(data, label, range_buttons=True, show_avg=True), 320, top=28)
        stat_row([
            (f"Highest {frequency.lower()}", fmt_compact(peak["Value"]), f"{peak['Period']:%d %b %Y}"),
            (f"Average per {frequency.lower()}", fmt_compact(data["Value"].mean())),
            (f"{frequency}s shown", f"{len(data):,}"),
        ])


def _products(a, measure, label, top_n: int):
    with panel():
        with st.container(horizontal=True, vertical_alignment="center"):
            total = a.df["_product"].nunique()
            with st.container(gap=None):
                section_title(f"Top {min(top_n, total)} products", f"By {label.lower()} · {total:,} products total")
            picked_n = st.segmented_control(
                "Items shown",
                [5, 10, 15, 25],
                default=10,
                key="sales_top_n",
                label_visibility="collapsed",
                format_func=lambda n: f"Top {n}",
                width="content",
            )
            eff_n = int(picked_n) if picked_n in (5, 10, 15, 25) else top_n
        data = group_measure(a.df, "_product", measure, limit=eff_n)
        show_chart(charts.ranked_bar(data, label), max(250, 30 * len(data) + 38))


def _categories(a, measure, label, top_n: int):
    data = group_measure(a.df, "_category", measure)
    with panel():
        section_title("Category breakdown", f"% of {label.lower()} per category")
        show_chart(charts.donut(data[["Name", "Value"]], label), 330, legend=True)


def _regions(a, measure, label, top_n: int):
    data = group_measure(a.df, "_region", measure, limit=top_n)
    with panel():
        section_title("Performance by region", f"Top regions by {label.lower()}")
        show_chart(charts.ranked_bar(data, label), 300)


def _lowest(a, measure, label, top_n: int):
    data = group_measure(a.df, "_product", measure, limit=top_n, ascending=True)
    with panel():
        section_title("Slowest sellers", f"{len(data)} products with the lowest {label.lower()}")
        shown = data.rename(columns={"Name": "Product", "Value": label, "Share": "% of total"})
        st.dataframe(
            shown,
            hide_index=True,
            width="stretch",
            height=300,
            column_config={
                label: st.column_config.NumberColumn(format="%.2f"),
                "% of total": st.column_config.ProgressColumn(
                    "% of total", min_value=0.0, max_value=100.0, format="%.1f%%"
                ),
            },
        )


def _tables(a, measure, label):
    fields = [
        (n, f)
        for n, f in (("Products", "product"), ("Categories", "category"), ("Regions", "region"))
        if a.valid[f]
    ]
    if not fields:
        return
    with st.expander("Detailed breakdown & CSV export", icon=":material/table_view:"):
        for tab, (name, field) in zip(st.tabs([n for n, _ in fields]), fields):
            with tab:
                col_title = name[:-1] if name != "Categories" else "Category"
                data = group_measure(a.df, f"_{field}", measure).rename(
                    columns={"Name": col_title, "Value": label, "Share": "% of total"}
                )
                st.dataframe(
                    data,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        label: st.column_config.NumberColumn(format="%.2f"),
                        "% of total": st.column_config.NumberColumn(format="%.2f%%"),
                    },
                )
                st.download_button(
                    f"Download {name.lower()} CSV",
                    data.to_csv(index=False).encode("utf-8"),
                    file_name=f"sales_by_{field}.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    key=f"dl_sales_{field}",
                )


def show_sales(a):
    page_header("Sales", "Product, category, regional, and time-series performance.", badge=a.filename)
    if not a.has_sales_data:
        empty_state(
            "No sales columns found",
            "Add columns such as product, quantity, price, or sales amount to unlock sales analytics.",
        )
        st.button("Import dataset in Workspace", type="primary", icon=":material/upload_file:", on_click=go_to, args=("Workspace",), key="sales_empty_imp")
        return

    measure = current_measure(a)
    label = measure_label(measure, a.meta)
    currency = get_active_currency(a)

    cards = []
    if measure == "sales" and a.meta.get("has_sales_value"):
        cards.append({"label": label, "value": fmt_amount(a.df["_revenue"].sum(), currency)})
    elif measure == "units" and a.valid.get("quantity"):
        cards.append({"label": label, "value": fmt_number(a.df["_quantity"].sum())})
    else:
        cards.append({"label": label, "value": fmt_number(len(a.df))})

    if a.valid.get("order"):
        cards.append({"label": "Orders", "value": fmt_number(a.df["_order"].dropna().nunique())})
    if a.valid.get("product"):
        cards.append({"label": "Products", "value": fmt_number(a.df["_product"].dropna().nunique())})
    if a.valid.get("category"):
        cards.append({"label": "Categories", "value": fmt_number(a.df["_category"].dropna().nunique())})
    if a.valid.get("region"):
        cards.append({"label": "Regions", "value": fmt_number(a.df["_region"].dropna().nunique())})
    kpi_cards(cards)

    if a.valid["date"]:
        _trend(a, measure, label)

    picked = st.session_state.get("sales_top_n", 10)
    top_n = int(picked) if picked in (5, 10, 15, 25) else 10

    blocks = []
    if a.valid["product"]:
        blocks.append(_products)
    if a.valid["category"]:
        blocks.append(_categories)
    if a.valid["region"]:
        blocks.append(_regions)
    if a.valid["product"]:
        blocks.append(_lowest)

    if not blocks and not a.valid["date"]:
        empty_state("Nothing to break down", "Add a product, category, region, or date column to explore sales.")
        return

    for i in range(0, len(blocks), 2):
        pair = blocks[i : i + 2]
        for column, draw in zip(st.columns(len(pair), gap="medium"), pair):
            with column:
                draw(a, measure, label, top_n)

    _tables(a, measure, label)
