"""Phase 3 - Growth Opportunity Finder: what is rising, what is falling and what looks unusual."""
import numpy as np
import pandas as pd

from src.analysis.sales_analysis import MEASURE_COLUMNS, slice_period, time_series

RISE_PCT = 20          # % change that counts as a clear rise or fall
FALL_PCT = 20
NOISE_SHARE = 0.01     # groups under 1% of the total in both periods are ignored
UNUSUAL_Z = 2.0        # how far from normal a period must be to be called unusual
DEPENDENCE_SHARE = 40  # % of sales from one item that is worth pointing out


def _totals(part, by, measure):
    part = part.dropna(subset=[by])
    if measure == "records":
        return part.groupby(by).size()
    column = MEASURE_COLUMNS[measure]
    return part.dropna(subset=[column]).groupby(by)[column].sum()


def compare_groups(df, by, measure, win):
    """One row per product/category/region: Previous, Current, Change, Change %, Impact % and Status."""
    previous, current = _totals(slice_period(df, win["prev"]), by, measure), _totals(slice_period(df, win["cur"]), by, measure)
    table = pd.concat([previous.rename("Previous"), current.rename("Current")], axis=1).fillna(0.0)
    prev_total, cur_total = table["Previous"].clip(lower=0).sum(), table["Current"].clip(lower=0).sum()
    quiet = (table["Previous"] < NOISE_SHARE * prev_total) & (table["Current"] < NOISE_SHARE * cur_total)
    table = table[~quiet].copy()
    table["Change"] = table["Current"] - table["Previous"]
    table["Change %"] = np.where(table["Previous"] > 0, table["Change"] / table["Previous"] * 100, np.nan)
    table["Impact %"] = table["Change"] / prev_total * 100 if prev_total else 0.0
    table["Status"] = np.select(
        [(table["Previous"] <= 0) & (table["Current"] > 0), (table["Previous"] > 0) & (table["Current"] <= 0),
         table["Change %"] >= RISE_PCT, table["Change %"] <= -FALL_PCT],
        ["New", "Stopped", "Rising", "Falling"], default="Steady")
    return table.rename_axis("Name").reset_index().sort_values("Change", ascending=False, ignore_index=True)


def unusual_periods(df, measure):
    """Months (or weeks/days for short files) that are far from the normal level. Edge periods are skipped as they are often partial."""
    dates = df["_date"].dropna()
    if dates.empty:
        return []
    span = (dates.max() - dates.min()).days
    frequency = "Month" if span >= 240 else "Week" if span >= 70 else "Day"
    series = time_series(df, measure, frequency)
    series = series.iloc[1:-1] if len(series) > 8 else series
    if len(series) < 6 or series["Value"].std() == 0:
        return []
    z = (series["Value"] - series["Value"].mean()) / series["Value"].std()
    flagged = series[z.abs() >= UNUSUAL_Z].assign(Z=z[z.abs() >= UNUSUAL_Z], Frequency=frequency.lower())
    return flagged.sort_values("Z", key=abs, ascending=False).to_dict("records")


def concentration(df, by, measure):
    """Share (%) of the single biggest group, when there are at least three groups."""
    from src.analysis.sales_analysis import group_measure
    groups = group_measure(df, by, measure)
    if len(groups) < 3:
        return None
    return {"Name": groups.iloc[0]["Name"], "Share": float(groups.iloc[0]["Share"])}
