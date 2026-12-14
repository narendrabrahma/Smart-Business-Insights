"""Profitability analytics: sales, cost, and profit by product and category."""
import streamlit as st

from src.analysis.profit import discount_share, loss_making, profit_by
from src.formatting import fmt_amount, fmt_compact, fmt_number, fmt_pct
from src.ui import charts
from src.ui.components import empty_state, go_to, kpi_cards, page_header, panel, section_title
from src.ui.state import get_active_currency
from src.ui.theme import show_chart

TOP_N = 10


def _render_expenses_section(a, currency: str):
    """Display operating expenses recorded in the active date scope when present."""
    exp_df = getattr(a, "expenses_df", None)
    if exp_df is None or exp_df.empty:
        return
    with panel():
        section_title("Operating expenses breakdown", "Actual expenses recorded for this period")
        c1, c2 = st.columns([1, 1.2], gap="medium")
        with c1:
            by_cat = (
                exp_df.groupby("category", as_index=False)["amount"]
                .sum()
                .rename(columns={"category": "Name", "amount": "Value"})
                .sort_values("Value", ascending=False)
            )
            show_chart(charts.donut(by_cat, "Expenses"), 260)
        with c2:
            shown_exp = exp_df[["expense_date", "category", "title", "amount", "payment_method"]].rename(columns={
                "expense_date": "Date",
                "category": "Category",
                "title": "Expense",
                "amount": "Amount",
                "payment_method": "Paid Via",
            })
            st.dataframe(shown_exp.head(50), hide_index=True, width="stretch")


def show_profit(a):
    page_header("Profit", "See which products and categories make or lose money after costs.", badge=a.filename)
    currency = get_active_currency(a)

    if not a.meta.get("has_profit"):
        empty_state(
            "Profit requires a cost column",
            "Add a column such as Unit Cost, Cost Price, or Total Cost to your file. "
            "Profit is never guessed or estimated when cost is missing.",
        )
        st.button(
            "Import a dataset with cost",
            type="primary",
            icon=":material/upload_file:",
            on_click=go_to,
            args=("Workspace",),
            key="profit_empty_imp",
        )
        return

    rows = a.df.dropna(subset=["_profit", "_revenue"])
    total_sales = float(rows["_revenue"].sum())
    total_profit = float(rows["_profit"].sum())
    cost_col = "_cost_total" if "_cost_total" in a.df.columns else None
    total_cost = float(rows[cost_col].sum()) if cost_col else max(0.0, total_sales - total_profit)

    kpi_items = [
        {"label": "Total profit", "value": fmt_amount(total_profit, currency=currency), "note": "Sales minus cost"},
        {"label": "Total cost", "value": fmt_amount(total_cost, currency=currency), "note": "Product cost total"},
    ]

    share = discount_share(a.df, a.valid)
    if share is not None:
        kpi_items.append({"label": "Discount impact", "value": fmt_pct(share, 1), "note": "Off gross list prices"})

    products = profit_by(a.df, "_product") if a.valid["product"] else None
    losses = loss_making(products) if products is not None else None
    if losses is not None:
        kpi_items.append({
            "label": "Products losing money",
            "value": fmt_number(len(losses)),
            "note": "Negative total profit",
        })

    kpi_cards(kpi_items)

    if products is not None and a.valid["category"]:
        categories = profit_by(a.df, "_category")
        left, right = st.columns(2, gap="medium")
        shown = products.head(TOP_N)
        chart_h = max(255, 32 * max(len(shown), len(categories)) + 40)
        with left, panel():
            section_title("Top products by profit", f"Top {len(shown)} · rose bars indicate losses")
            show_chart(
                charts.signed_bar(
                    shown,
                    "Profit",
                    shown["Profit"].map(fmt_compact),
                    "<b>%{customdata[0]}</b><br>Profit: %{x:,.2f}",
                ),
                chart_h,
            )
        with right, panel():
            section_title("Profit by category", "Total profit after product costs")
            show_chart(
                charts.signed_bar(
                    categories,
                    "Profit",
                    categories["Profit"].map(fmt_compact),
                    "<b>%{customdata[0]}</b><br>Profit: %{x:,.2f}",
                ),
                chart_h,
            )
    elif products is not None:
        shown = products.head(TOP_N)
        with panel():
            section_title("Top products by profit", f"Top {len(shown)} · rose bars indicate losses")
            show_chart(
                charts.signed_bar(
                    shown,
                    "Profit",
                    shown["Profit"].map(fmt_compact),
                    "<b>%{customdata[0]}</b><br>Profit: %{x:,.2f}",
                ),
                max(255, 32 * len(shown) + 40),
            )
    elif a.valid["category"]:
        categories = profit_by(a.df, "_category")
        with panel():
            section_title("Profit by category", "Total profit after product costs")
            show_chart(
                charts.signed_bar(
                    categories,
                    "Profit",
                    categories["Profit"].map(fmt_compact),
                    "<b>%{customdata[0]}</b><br>Profit: %{x:,.2f}",
                ),
                max(220, 36 * len(categories) + 44),
            )

    if losses is not None and not losses.empty:
        with panel():
            section_title("Products losing money", "Items where total cost exceeded sales")
            st.dataframe(
                losses.rename(columns={"Name": "Product"}),
                hide_index=True,
                width="stretch",
                column_config={
                    "Sales": st.column_config.NumberColumn(format="%.2f"),
                    "Cost": st.column_config.NumberColumn(format="%.2f"),
                    "Profit": st.column_config.NumberColumn(format="%.2f"),
                },
            )

    _render_expenses_section(a, currency)

    with st.expander("Full profit breakdown & CSV export", icon=":material/table_view:"):
        table = profit_by(a.df, "_product" if a.valid["product"] else "_category")
        st.dataframe(
            table,
            hide_index=True,
            width="stretch",
            column_config={
                "Sales": st.column_config.NumberColumn(format="%.2f"),
                "Cost": st.column_config.NumberColumn(format="%.2f"),
                "Profit": st.column_config.NumberColumn(format="%.2f"),
            },
        )
        st.download_button(
            "Download profit CSV",
            table.to_csv(index=False).encode("utf-8"),
            file_name="profit_breakdown.csv",
            mime="text/csv",
            icon=":material/download:",
            key="dl_profit",
        )
