"""Period and dataset comparison page: compare time periods or two saved datasets side by side."""
import pandas as pd
import streamlit as st

from src.analysis.sales_analysis import compute_kpis, group_measure, period_windows, slice_period
from src.analysis.sentiment_analysis import sentiment_counts
from src.formatting import fmt_amount, fmt_number, fmt_pct
from src.ui import charts
from src.ui.components import empty_state, go_to, kpi_cards, page_header, panel, section_title
from src.ui.state import dataset_serial_map, get_active_currency
from src.ui.theme import show_chart


def _delta_str(cur_val, prev_val, is_pct=False):
    if cur_val is None or prev_val is None or pd.isna(cur_val) or pd.isna(prev_val):
        return None
    if is_pct:
        diff = cur_val - prev_val
        return f"{diff:+.1f} pts"
    if prev_val == 0:
        return None
    pct = (cur_val - prev_val) / abs(prev_val) * 100
    return f"{pct:+.1f}%"


def _render_metric_cards(items):
    """Render comparison headline metrics with the unified compact KPI card design."""
    kpi_cards([
        {"label": label, "value": value, "note": f"Change: {delta}" if delta else "No baseline change"}
        for label, value, delta in items
    ], compact=True)


def _compare_saved_datasets(a, currency: str):
    from src.db.repository import get_import_comparison_metrics, list_imports

    try:
        imports = [imp for imp in list_imports() if imp["import_status"] == "completed"]
    except Exception as exc:
        st.error(f"Could not load saved datasets: {exc}")
        return

    if len(imports) < 2:
        empty_state(
            "Need at least two saved datasets",
            "Save at least two datasets (for example, last month and this month) to compare them side by side.",
        )
        st.button("Import another dataset in Workspace", type="primary", icon=":material/upload_file:", on_click=go_to, args=("Workspace",), key="cmp_empty_imp")
        return

    serial_map = dataset_serial_map(imports)
    ordered = sorted(imports, key=lambda imp: serial_map[imp["import_id"]])
    labels = {
        imp["import_id"]: (
            f"#{serial_map[imp['import_id']]} · {imp['file_name']} "
            f"({imp['dataset_type']}, {imp['imported_rows']:,} rows)"
        )
        for imp in ordered
    }
    ids = list(labels.keys())
    default_b = a.import_id if getattr(a, "import_id", None) in ids else ids[-1]
    remaining = [i for i in ids if i != default_b]
    default_a = remaining[0] if remaining else ids[0]

    col1, col2 = st.columns(2, gap="medium")
    with col1:
        id_a = st.selectbox(
            "Baseline dataset (previous)",
            ids,
            index=ids.index(default_a),
            format_func=lambda i: labels[i],
            key="cmp_imp_a",
        )
    with col2:
        id_b = st.selectbox(
            "Comparison dataset (current)",
            ids,
            index=ids.index(default_b),
            format_func=lambda i: labels[i],
            key="cmp_imp_b",
        )

    if id_a == id_b:
        st.info("Select two different saved datasets to compare performance.", icon=":material/info:")
        return

    with st.spinner("Loading comparison data..."):
        data_a = get_import_comparison_metrics(id_a)
        data_b = get_import_comparison_metrics(id_b)
    sa, sb = data_a["sales"], data_b["sales"]
    ra, rb = data_a["reviews"], data_b["reviews"]

    cards = [
        ("Sales / revenue", fmt_amount(sb["total_revenue"], currency), _delta_str(sb["total_revenue"], sa["total_revenue"])),
        ("Orders", fmt_number(sb["order_count"]), _delta_str(sb["order_count"], sa["order_count"])),
        ("Units sold", fmt_number(sb["total_units"]), _delta_str(sb["total_units"], sa["total_units"])),
    ]
    if sb.get("profit_margin_pct") is not None or sa.get("profit_margin_pct") is not None:
        cards.append(("Profit", fmt_amount(sb["total_profit"], currency), _delta_str(sb["total_profit"], sa["total_profit"])))
    if rb["total"] > 0 or ra["total"] > 0:
        cards.append((
            "Positive reviews",
            fmt_pct(rb["positive_pct"], 1),
            _delta_str(rb["positive_pct"], ra["positive_pct"], is_pct=True),
        ))

    _render_metric_cards(cards)

    name_a = data_a["import"]["file_name"]
    name_b = data_b["import"]["file_name"]

    cat_a = {r["name"]: r["revenue"] for r in data_a["by_category"]}
    cat_b = {r["name"]: r["revenue"] for r in data_b["by_category"]}
    all_cats = sorted(set(cat_a) | set(cat_b))
    if all_cats:
        base_col = f"Baseline ({name_a})"
        curr_col = f"Current ({name_b})"
        cat_rows = []
        for c in all_cats:
            va, vb = cat_a.get(c, 0.0), cat_b.get(c, 0.0)
            cat_rows.append({
                "Category": c,
                base_col: va,
                curr_col: vb,
                "Change": vb - va,
                "Change %": ((vb - va) / va * 100.0) if va > 0 else None,
            })
        cat_df = pd.DataFrame(cat_rows).sort_values("Change", ascending=False)
        long_df = cat_df.melt(
            id_vars="Category",
            value_vars=[base_col, curr_col],
            var_name="Dataset",
            value_name="Revenue",
        )
        left, right = st.columns(2, gap="medium")
        with left, panel():
            section_title("Category sales comparison", f"{name_a} vs {name_b}")
            show_chart(charts.grouped_comparison_bar(long_df, "Category", "Revenue", "Dataset"), 340, legend=True)
        with right, panel():
            section_title("Category changes", "Difference between current and baseline")
            st.dataframe(
                cat_df,
                hide_index=True,
                column_config={
                    base_col: st.column_config.NumberColumn(format="%.2f"),
                    curr_col: st.column_config.NumberColumn(format="%.2f"),
                    "Change": st.column_config.NumberColumn(format="%+.2f"),
                    "Change %": st.column_config.NumberColumn(format="%+.1f%%"),
                },
            )

    prod_a = {r["name"]: r["revenue"] for r in data_a["by_product"]}
    prod_b = {r["name"]: r["revenue"] for r in data_b["by_product"]}
    all_prods = sorted(set(prod_a) | set(prod_b))
    if all_prods:
        prod_rows = []
        for p in all_prods:
            va, vb = prod_a.get(p, 0.0), prod_b.get(p, 0.0)
            prod_rows.append({
                "Product": p,
                "Baseline sales": va,
                "Current sales": vb,
                "Change": vb - va,
                "Change %": ((vb - va) / va * 100.0) if va > 0 else None,
            })
        prod_df = pd.DataFrame(prod_rows).sort_values("Change", ascending=False)
        with panel():
            section_title("Product comparison", "Top movers across saved datasets")
            st.dataframe(
                prod_df,
                hide_index=True,
                column_config={
                    "Baseline sales": st.column_config.NumberColumn(format="%.2f"),
                    "Current sales": st.column_config.NumberColumn(format="%.2f"),
                    "Change": st.column_config.NumberColumn(format="%+.2f"),
                    "Change %": st.column_config.NumberColumn(format="%+.1f%%"),
                },
            )
            st.download_button(
                "Download comparison CSV",
                prod_df.to_csv(index=False).encode("utf-8"),
                file_name=f"comparison_{serial_map[id_a]}_vs_{serial_map[id_b]}.csv",
                mime="text/csv",
                icon=":material/download:",
                key="dl_dataset_cmp",
            )


def _compare_periods_in_active(a, currency: str):
    if not a.valid.get("date"):
        empty_state(
            "Date column needed",
            "Upload a dataset with an order date column to compare time periods within the active file.",
        )
        return

    dates = a.df["_date"].dropna()
    if dates.empty:
        empty_state("No valid dates", "No valid dates were found in this selection.")
        return

    min_d, max_d = dates.min().date(), dates.max().date()
    win = period_windows(a.df)
    if win:
        default_prev = (win["prev"][0].date(), win["prev"][1].date())
        default_cur = (win["cur"][0].date(), win["cur"][1].date())
    else:
        mid = min_d + (max_d - min_d) / 2
        default_prev = (min_d, mid)
        default_cur = (mid, max_d)

    preset = st.segmented_control(
        "Comparison mode",
        ["First vs Second half", "Custom dates"],
        default="First vs Second half",
        key="cmp_preset",
    )
    if preset == "Custom dates":
        c1, c2 = st.columns(2, gap="medium")
        with c1:
            range_a = st.date_input(
                "Previous period",
                value=default_prev,
                min_value=min_d,
                max_value=max_d,
                key="cmp_period_a",
            )
        with c2:
            range_b = st.date_input(
                "Current period",
                value=default_cur,
                min_value=min_d,
                max_value=max_d,
                key="cmp_period_b",
            )
    else:
        mid = min_d + (max_d - min_d) / 2
        range_a = (min_d, mid)
        range_b = (mid, max_d)
        st.caption(f"Comparing **{range_a[0]} – {range_a[1]}** against **{range_b[0]} – {range_b[1]}**")

    if not (isinstance(range_a, tuple) and len(range_a) == 2 and isinstance(range_b, tuple) and len(range_b) == 2):
        st.info("Pick a start and end date for both periods.", icon=":material/date_range:")
        return

    with st.spinner("Comparing selected periods..."):
        df_prev = slice_period(a.df, (pd.Timestamp(range_a[0]), pd.Timestamp(range_a[1])))
        df_cur = slice_period(a.df, (pd.Timestamp(range_b[0]), pd.Timestamp(range_b[1])))

        kpis_prev = {k["label"]: k["value"] for k in compute_kpis(df_prev, a.valid, a.meta)}
        kpis_cur_list = compute_kpis(df_cur, a.valid, a.meta)
        kpis_cur = {k["label"]: k["value"] for k in kpis_cur_list}

    cards = []
    for k in kpis_cur_list:
        lbl = k["label"]
        cur_v = k["value"]
        prev_v = kpis_prev.get(lbl)
        if k["kind"] == "amount":
            val_txt = fmt_amount(cur_v, currency)
            delta_txt = _delta_str(cur_v, prev_v)
        elif k["kind"] == "percent":
            val_txt = fmt_pct(cur_v, 1)
            delta_txt = _delta_str(cur_v, prev_v, is_pct=True)
        else:
            val_txt = fmt_number(cur_v)
            delta_txt = _delta_str(cur_v, prev_v)
        cards.append((lbl, val_txt, delta_txt))

    if a.reviews is not None and not a.reviews.empty and "_date" in a.reviews:
        rev_prev = slice_period(a.reviews, (pd.Timestamp(range_a[0]), pd.Timestamp(range_a[1])))
        rev_cur = slice_period(a.reviews, (pd.Timestamp(range_b[0]), pd.Timestamp(range_b[1])))
        if not rev_prev.empty and not rev_cur.empty:
            cp = sentiment_counts(rev_prev)
            cc = sentiment_counts(rev_cur)
            pos_prev = cp["Positive"] / cp.sum() * 100 if cp.sum() else None
            pos_cur = cc["Positive"] / cc.sum() * 100 if cc.sum() else None
            cards.append(("Positive reviews", fmt_pct(pos_cur, 1), _delta_str(pos_cur, pos_prev, is_pct=True)))

    _render_metric_cards(cards)

    summary_rows = []
    for lbl in kpis_cur:
        pv, cv = kpis_prev.get(lbl), kpis_cur.get(lbl)
        summary_rows.append({
            "Metric": lbl,
            "Previous period": pv,
            "Current period": cv,
            "Change": (cv - pv) if (pv is not None and cv is not None) else None,
        })

    if a.valid.get("category") and a.meta.get("has_sales_value"):
        g_prev = group_measure(df_prev, "_category", "sales").rename(columns={"Value": "Previous"})
        g_cur = group_measure(df_cur, "_category", "sales").rename(columns={"Value": "Current"})
        merged = pd.merge(g_prev[["Name", "Previous"]], g_cur[["Name", "Current"]], on="Name", how="outer").fillna(0.0)
        if not merged.empty:
            long_df = merged.melt(id_vars="Name", value_vars=["Previous", "Current"], var_name="Period", value_name="Sales")
            left, right = st.columns(2, gap="medium")
            with left, panel():
                section_title("Category sales shift", f"{range_a[0]} – {range_a[1]} vs {range_b[0]} – {range_b[1]}")
                show_chart(charts.grouped_comparison_bar(long_df, "Name", "Sales", "Period"), 320, legend=True)
            with right, panel():
                section_title("Period summary", "Side-by-side KPI comparison")
                st.dataframe(
                    pd.DataFrame(summary_rows),
                    hide_index=True,
                    height=320,
                    column_config={
                        "Previous period": st.column_config.NumberColumn(format="%.2f"),
                        "Current period": st.column_config.NumberColumn(format="%.2f"),
                        "Change": st.column_config.NumberColumn(format="%+.2f"),
                    },
                )
    else:
        with panel():
            section_title("Period summary", f"{range_a[0]} – {range_a[1]} vs {range_b[0]} – {range_b[1]}")
            st.dataframe(
                pd.DataFrame(summary_rows),
                hide_index=True,
                column_config={
                    "Previous period": st.column_config.NumberColumn(format="%.2f"),
                    "Current period": st.column_config.NumberColumn(format="%.2f"),
                    "Change": st.column_config.NumberColumn(format="%+.2f"),
                },
            )

    if a.valid.get("product") and a.meta.get("has_sales_value"):
        p_prev = group_measure(df_prev, "_product", "sales").rename(columns={"Value": "Previous sales"})
        p_cur = group_measure(df_cur, "_product", "sales").rename(columns={"Value": "Current sales"})
        pm = pd.merge(p_prev[["Name", "Previous sales"]], p_cur[["Name", "Current sales"]], on="Name", how="outer").fillna(0.0)
        if not pm.empty:
            pm["Change"] = pm["Current sales"] - pm["Previous sales"]
            pm = pm.rename(columns={"Name": "Product"}).sort_values("Change", ascending=False)
            with panel():
                section_title("Product movers", "Biggest sales changes between selected periods")
                st.dataframe(
                    pm.head(20),
                    hide_index=True,
                    column_config={
                        "Previous sales": st.column_config.NumberColumn(format="%.2f"),
                        "Current sales": st.column_config.NumberColumn(format="%.2f"),
                        "Change": st.column_config.NumberColumn(format="%+.2f"),
                    },
                )


def show_compare(a):
    page_header(
        "Compare performance",
        "Benchmark two time windows within your active dataset or compare two saved datasets.",
        badge=a.filename,
    )
    currency = get_active_currency(a)
    tab_periods, tab_datasets = st.tabs(["Within active dataset", "Between saved datasets"])
    with tab_periods:
        _compare_periods_in_active(a, currency)
    with tab_datasets:
        _compare_saved_datasets(a, currency)
