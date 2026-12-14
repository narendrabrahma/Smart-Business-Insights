"""Chart builders adapted to both Dark Navy and Light themes."""
import pandas as pd
import plotly.express as px

from src.analysis.sentiment_analysis import LABELS
from src.formatting import fmt_compact
from src.ui.theme import SENTIMENT_COLORS, get_palette


def _short_names(names, limit=32):
    """Shorten long names for the axis, but only if they stay unique."""
    short = names.str.slice(0, limit) + names.str.len().gt(limit).map({True: "…", False: ""})
    return short if short.is_unique else names


def ranked_bar(data, value_label, color=None):
    """Horizontal bars, largest first. `data` has Name and Value columns."""
    pal = get_palette()
    bar_color = color or pal["primary"]
    data = data.assign(
        Label=data["Value"].map(fmt_compact),
        Short=_short_names(data["Name"].astype(str)),
    )
    fig = px.bar(data, x="Value", y="Short", orientation="h", text="Label", custom_data=["Name"])
    fig.update_traces(
        marker_color=bar_color,
        marker_line_width=0,
        textposition="outside",
        cliponaxis=False,
        hovertemplate="<b>%{customdata[0]}</b><br>" + value_label + ": %{x:,.2f}<extra></extra>",
    )
    fig.update_yaxes(autorange="reversed", title_text="", showgrid=False)
    fig.update_xaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def donut(data, value_label, keep=7, center_label: str | None = None):
    """Share ring chart with optional centered total metric."""
    pal = get_palette()
    data = data.sort_values("Value", ascending=False)
    total_val = float(data["Value"].sum()) if not data.empty else 0.0
    if len(data) > keep:
        other = data.iloc[keep:]["Value"].sum()
        data = pd.concat(
            [data.iloc[:keep], pd.DataFrame({"Name": ["Other"], "Value": [other]})],
            ignore_index=True,
        )
    fig = px.pie(data, names="Name", values="Value", hole=0.66, color_discrete_sequence=pal["colorway"])
    fig.update_traces(
        textinfo="percent",
        textposition="inside",
        sort=False,
        marker_line_color=pal["marker_line"],
        marker_line_width=2,
        hovertemplate="<b>%{label}</b><br>" + value_label + ": %{value:,.2f} (%{percent})<extra></extra>",
    )
    center_txt = center_label or f"<b>{fmt_compact(total_val)}</b><br><span style='font-size:11px;color:{pal['muted']}'>Total</span>"
    fig.add_annotation(
        text=center_txt,
        x=0.5,
        y=0.5,
        showarrow=False,
        font=dict(size=15, color=pal["text"]),
    )
    return fig


def trend_line(data, value_label, range_buttons=False, show_avg=False):
    """Smooth spline area trend line over time with optional moving average."""
    pal = get_palette()
    fig = px.line(data, x="Period", y="Value", markers=len(data) <= 36)
    if range_buttons and len(data) >= 6 and (data["Period"].max() - data["Period"].min()).days >= 120:
        fig.update_xaxes(
            rangeselector=dict(
                buttons=[
                    dict(count=3, label="3M", step="month", stepmode="backward"),
                    dict(count=6, label="6M", step="month", stepmode="backward"),
                    dict(count=1, label="1Y", step="year", stepmode="backward"),
                    dict(step="all", label="All"),
                ],
                bgcolor=pal["range_bg"],
                activecolor=pal["range_active"],
                font=dict(color=pal["text"], size=11),
                x=0,
                y=1.02,
                yanchor="bottom",
            )
        )
    fig.update_layout(hovermode="x unified")
    fig.update_traces(
        line_color=pal["primary"],
        line_width=2.8,
        line_shape="spline" if len(data) >= 4 else "linear",
        fill="tozeroy",
        fillcolor=pal["area_fill"],
        marker=dict(size=6, color=pal["primary"], line=dict(width=1.5, color=pal["marker_line"])),
        hovertemplate="%{x|%d %b %Y}<br><b>" + value_label + "</b>: %{y:,.2f}<extra></extra>",
    )
    if show_avg and len(data) >= 3:
        avg_val = float(data["Value"].mean())
        fig.add_hline(
            y=avg_val,
            line_dash="dot",
            line_color=pal["muted"],
            annotation_text=f"Avg: {fmt_compact(avg_val)}",
            annotation_position="top left",
            annotation_font_color=pal["muted"],
        )
    fig.update_xaxes(title_text="", showgrid=False)
    fig.update_yaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def sentiment_donut(counts):
    pal = get_palette()
    data = counts.rename_axis("Sentiment").reset_index(name="Reviews")
    total = int(counts.sum())
    fig = px.pie(
        data,
        names="Sentiment",
        values="Reviews",
        hole=0.66,
        color="Sentiment",
        color_discrete_map=SENTIMENT_COLORS,
        category_orders={"Sentiment": LABELS},
    )
    fig.update_traces(
        textinfo="percent",
        sort=False,
        marker_line_color=pal["marker_line"],
        marker_line_width=2,
        hovertemplate="<b>%{label}</b><br>Reviews: %{value:,} (%{percent})<extra></extra>",
    )
    fig.add_annotation(
        text=f"<b>{total:,}</b><br><span style='font-size:11px;color:{pal['muted']}'>Reviews</span>",
        x=0.5,
        y=0.5,
        showarrow=False,
        font=dict(size=15, color=pal["text"]),
    )
    return fig


def rating_bars(ratings):
    pal = get_palette()
    counts = ratings.round().astype(int).value_counts().sort_index()
    data = counts.rename_axis("Rating").reset_index(name="Reviews")
    data["Rating"] = data["Rating"].astype(str) + " ★"
    fig = px.bar(data, x="Rating", y="Reviews", text="Reviews")
    fig.update_traces(
        marker_color=pal["accent"],
        textposition="outside",
        cliponaxis=False,
        hovertemplate="<b>%{x}</b><br>Reviews: %{y:,}<extra></extra>",
    )
    fig.update_xaxes(title_text="", type="category", showgrid=False)
    fig.update_yaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def stacked_sentiment_bars(data, category, count="Reviews"):
    """Horizontal stacked bars. `data` columns: <category>, Sentiment, Reviews."""
    pal = get_palette()
    fig = px.bar(
        data,
        x=count,
        y=category,
        color="Sentiment",
        orientation="h",
        color_discrete_map=SENTIMENT_COLORS,
        category_orders={"Sentiment": LABELS},
    )
    fig.update_yaxes(autorange="reversed", title_text="", showgrid=False)
    fig.update_xaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def signed_bar(data, value, labels, hover):
    """Horizontal bars that are emerald above zero and rose below."""
    pal = get_palette()
    data = data.assign(
        Direction=data[value].map(lambda v: "Up" if v >= 0 else "Down"),
        Short=_short_names(data["Name"].astype(str)),
        Label=labels,
    )
    fig = px.bar(
        data,
        x=value,
        y="Short",
        orientation="h",
        text="Label",
        color="Direction",
        color_discrete_map={"Up": pal["up"], "Down": pal["down"]},
        custom_data=["Name"],
    )
    fig.update_traces(
        textposition="outside",
        cliponaxis=False,
        hovertemplate=hover + "<extra></extra>",
    )
    fig.update_yaxes(autorange="reversed", title_text="", showgrid=False)
    fig.update_xaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=True, zerolinecolor=pal["muted"])
    return fig


def grouped_comparison_bar(long_df, x_col, y_col, color_col):
    """Side-by-side grouped bars for period or dataset comparison."""
    pal = get_palette()
    fig = px.bar(
        long_df,
        x=x_col,
        y=y_col,
        color=color_col,
        barmode="group",
        color_discrete_sequence=pal["colorway"],
    )
    fig.update_xaxes(title_text="", showgrid=False)
    fig.update_yaxes(title_text="", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def priority_area_chart(findings):
    """Stacked bar chart showing findings by area and priority level."""
    pal = get_palette()
    rows = [{"Area": f["area"], "Priority": f["priority"]} for f in findings]
    df = pd.DataFrame(rows)
    grouped = df.groupby(["Area", "Priority"], as_index=False).size().rename(columns={"size": "Count"})
    fig = px.bar(
        grouped,
        x="Count",
        y="Area",
        color="Priority",
        orientation="h",
        color_discrete_map={"High": pal["down"], "Medium": "#F59E0B", "Low": pal["up"]},
        category_orders={"Priority": ["High", "Medium", "Low"]},
        text="Count",
    )
    fig.update_traces(textposition="inside")
    fig.update_yaxes(title_text="", showgrid=False)
    fig.update_xaxes(title_text="Issues", showgrid=True, gridcolor=pal["grid"], dtick=1, zeroline=False)
    return fig


def priority_donut(findings):
    """Clean urgency ring chart splitting findings by High / Medium / Low priority."""
    pal = get_palette()
    counts = pd.Series([f["priority"] for f in findings]).value_counts().reset_index()
    counts.columns = ["Priority", "Count"]
    fig = px.pie(
        counts,
        names="Priority",
        values="Count",
        hole=0.66,
        color="Priority",
        color_discrete_map={"High": pal["down"], "Medium": "#F59E0B", "Low": pal["up"]},
        category_orders={"Priority": ["High", "Medium", "Low"]},
    )
    fig.update_traces(
        textinfo="value+percent",
        sort=False,
        marker_line_color=pal["marker_line"],
        marker_line_width=2,
        hovertemplate="<b>%{label} urgency</b><br>Findings: %{value} (%{percent})<extra></extra>",
    )
    fig.add_annotation(
        text=f"<b>{len(findings)}</b><br><span style='font-size:11px;color:{pal['muted']}'>Findings</span>",
        x=0.5,
        y=0.5,
        showarrow=False,
        font=dict(size=15, color=pal["text"]),
    )
    return fig


def impact_rank_chart(findings, limit: int = 8):
    """Ranked horizontal bars showing top findings sorted by severity and impact score."""
    pal = get_palette()
    top = list(findings[:limit])
    rows = []
    for idx, f in enumerate(top):
        score = max(float(f.get("impact") or 0.0), 1.0)
        if f["priority"] == "High":
            score += 25.0
        elif f["priority"] == "Medium":
            score += 10.0
        rows.append({
            "Title": f["title"],
            "Score": round(score, 1),
            "Priority": f["priority"],
            "Action": f["action"],
        })
    df = pd.DataFrame(rows)
    df["Short"] = _short_names(df["Title"].astype(str), limit=36)
    fig = px.bar(
        df,
        x="Score",
        y="Short",
        color="Priority",
        orientation="h",
        color_discrete_map={"High": pal["down"], "Medium": "#F59E0B", "Low": pal["up"]},
        category_orders={"Priority": ["High", "Medium", "Low"]},
        custom_data=["Title", "Action"],
    )
    fig.update_traces(
        textposition="none",
        hovertemplate="<b>%{customdata[0]}</b><br>Action: %{customdata[1]}<extra></extra>",
    )
    fig.update_yaxes(autorange="reversed", title_text="", showgrid=False)
    fig.update_xaxes(title_text="Urgency index", showgrid=True, gridcolor=pal["grid"], zeroline=False)
    return fig


def completeness_bar(df, columns):
    """Horizontal bar chart showing % of non-empty values for each source column."""
    pal = get_palette()
    total = max(len(df), 1)
    rows = []
    for col in columns[:15]:
        filled = int(df[col].notna().sum())
        pct = round(filled / total * 100, 1)
        rows.append({"Column": str(col), "Completeness %": pct})
    data = pd.DataFrame(rows).sort_values("Completeness %", ascending=True)
    fig = px.bar(
        data,
        x="Completeness %",
        y="Column",
        orientation="h",
        text=data["Completeness %"].map(lambda v: f"{v:.0f}%"),
    )
    fig.update_traces(
        marker_color=pal["primary"],
        textposition="outside",
        cliponaxis=False,
        hovertemplate="<b>%{y}</b><br>Filled: %{x:.1f}%<extra></extra>",
    )
    fig.update_xaxes(title_text="% filled", range=[0, 112], showgrid=True, gridcolor=pal["grid"], zeroline=False)
    fig.update_yaxes(title_text="", showgrid=False)
    return fig
