"""Profitability calculations: sales, cost, and profit (sales minus cost). Only used when cost is present."""
import numpy as np


def profit_by(df, by):
    """Name, Sales, Cost, Profit for each group, best profit first."""
    cost_col = "_cost_total" if "_cost_total" in df.columns else None
    rows = df.dropna(subset=[by, "_profit", "_revenue"])
    if cost_col:
        table = rows.groupby(by).agg(Sales=("_revenue", "sum"), Cost=(cost_col, "sum"), Profit=("_profit", "sum"))
    else:
        table = rows.groupby(by).agg(Sales=("_revenue", "sum"), Profit=("_profit", "sum"))
        table["Cost"] = table["Sales"] - table["Profit"]
    table = table[["Sales", "Cost", "Profit"]]
    return table.rename_axis("Name").reset_index().sort_values("Profit", ascending=False, ignore_index=True)


def loss_making(table):
    """Products or categories where total profit is below zero, worst loss first."""
    if table.empty:
        return table
    return table[table["Profit"] < 0].sort_values("Profit", ascending=True)


def discount_share(df, valid):
    """Discounts as % of sales before discount, or None when the file has no discount column."""
    if not valid["discount"] or not valid["revenue"]:
        return None
    rows = df.dropna(subset=["_discount", "_revenue"])
    gross = rows["_revenue"].sum() + rows["_discount"].sum()
    return float(rows["_discount"].sum() / gross * 100) if gross > 0 else None
