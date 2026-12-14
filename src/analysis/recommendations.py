"""Phase 4 - Data-Driven Root-Cause Recommendation Engine.

Produces concrete business findings with period-over-period driver decomposition,
cross-linked customer feedback evidence, return leakage tracking, loss-making profit checks,
and specific next actions backed directly by calculations in the dataset.
"""
import re
from collections import Counter

import numpy as np
import pandas as pd

from src.analysis.growth import DEPENDENCE_SHARE, compare_groups, concentration, unusual_periods
from src.analysis.profit import loss_making, profit_by
from src.analysis.sales_analysis import build_comparison_window, measure_keys, measure_label, slice_period
from src.analysis.sentiment_analysis import THEME_PATTERNS, product_sentiment, theme_summary
from src.formatting import fmt_amount, fmt_compact, fmt_number

MAX_FINDINGS = 12
RANK = {"High": 0, "Medium": 1, "Low": 2}
NEGATIVE_SHARE = 28
MIN_NEGATIVE = 5
PRODUCT_NEGATIVE = 35
PRODUCT_MIN_REVIEWS = 5

_WORD_RE = re.compile(r"[a-z]{3,18}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "this", "that", "was", "were", "are", "have", "has",
    "had", "not", "but", "very", "too", "from", "just", "got", "get", "one", "out",
    "all", "its", "they", "them", "she", "him", "her", "you", "your", "our", "product",
    "item", "order", "bought", "ordered", "received", "after", "only", "more", "about",
    "like", "really", "bad", "poor", "good", "great", "nice", "well", "use", "using",
    "used", "when", "what", "which", "there", "here", "because", "even", "much", "also",
    "time", "will", "would", "could", "did", "does", "dont", "didnt", "waste", "worst",
    "disappointed", "disappointing", "stopped", "working", "first", "day", "days",
})


def _finding(area, priority, title, evidence, reason, action, metric, impact=0.0):
    tone = {"High": "warn", "Medium": "info", "Low": "good"}[priority]
    return {
        "area": area,
        "priority": priority,
        "title": title,
        "evidence": evidence,
        "reason": reason,
        "action": action,
        "metric": metric,
        "tone": tone,
        "impact": abs(float(impact)),
    }


def _pct_change(prev: float | None, cur: float | None) -> float | None:
    if prev is None or cur is None or pd.isna(prev) or pd.isna(cur) or abs(prev) < 1e-9:
        return None
    return float((cur - prev) / abs(prev) * 100.0)


def _top_keywords(texts, limit: int = 3) -> list[str]:
    """Extract highest-signal concrete complaint terms from negative review text."""
    counts: Counter[str] = Counter()
    for raw in texts[:500]:
        tokens = set(_WORD_RE.findall(str(raw).lower()))
        for tok in tokens:
            if tok not in _STOPWORDS:
                counts[tok] += 1
    return [word for word, cnt in counts.most_common(limit) if cnt >= 2]


def _review_product_map(a):
    """Cached helper map of product -> sentiment stats & top themes."""
    if getattr(a, "reviews", None) is None or a.reviews.empty or not a.valid.get("product"):
        return {}
    tbl = product_sentiment(a.reviews)
    if tbl.empty:
        return {}
    return tbl.set_index("Product").to_dict(orient="index")


def _theme_share_shift(reviews: pd.DataFrame, theme: str, win) -> str | None:
    if not win or "_date" not in reviews:
        return None
    pat = THEME_PATTERNS.get(theme)
    if pat is None:
        return None
    matched = reviews[reviews["Review_Text"].str.lower().str.contains(pat, na=False)]
    if matched.empty:
        return None
    p_rev = slice_period(matched, win["prev"])
    c_rev = slice_period(matched, win["cur"])
    if len(p_rev) < 3 or len(c_rev) < 3:
        return None
    p_neg = float((p_rev["Combined_Sentiment"] == "Negative").mean() * 100)
    c_neg = float((c_rev["Combined_Sentiment"] == "Negative").mean() * 100)
    diff = c_neg - p_neg
    if abs(diff) >= 8:
        verb = "rose" if diff > 0 else "dropped"
        return f"negative rate {verb} from {p_neg:.0f}% to {c_neg:.0f}% in the current window"
    return None


def _period_snapshot(df: pd.DataFrame, valid: dict, meta: dict, measure: str) -> dict:
    """Compute core volume, price, order, discount, and return metrics for one window slice."""
    col = "_revenue" if (measure == "sales" and meta.get("has_sales_value")) else ("_quantity" if valid.get("quantity") else None)
    val = float(df[col].sum()) if col else float(len(df))
    orders = int(df["_order"].dropna().nunique()) if valid.get("order") else len(df)
    units = float(df["_quantity"].sum()) if valid.get("quantity") else float(len(df))
    aov = (val / orders) if orders > 0 else 0.0
    unit_price = (float(df["_revenue"].sum()) / units) if (meta.get("has_sales_value") and units > 0) else 0.0
    basket = (units / orders) if orders > 0 else 0.0

    disc_rate = None
    if valid.get("discount") and meta.get("has_sales_value"):
        rev_sum = float(df["_revenue"].sum())
        disc_sum = float(df["_discount"].sum())
        gross = rev_sum + disc_sum
        if gross > 0:
            disc_rate = disc_sum / gross * 100.0

    ret_rate = 0.0
    if meta.get("has_sales_value"):
        neg_rev = float((-df.loc[df["_revenue"] < 0, "_revenue"]).sum())
        pos_rev = float(df.loc[df["_revenue"] > 0, "_revenue"].sum())
        if pos_rev > 0:
            ret_rate = neg_rev / pos_rev * 100.0

    return {
        "value": val,
        "orders": orders,
        "units": units,
        "aov": aov,
        "unit_price": unit_price,
        "basket": basket,
        "disc_rate": disc_rate,
        "ret_rate": ret_rate,
    }


def _biggest_swing(prev_df: pd.DataFrame, cur_df: pd.DataFrame, field: str, col: str | None, direction: int):
    """Find which group in `field` contributed the largest share of overall decline (direction=-1) or growth (+1)."""
    if col:
        s_prev = prev_df.dropna(subset=[field, col]).groupby(field)[col].sum()
        s_cur = cur_df.dropna(subset=[field, col]).groupby(field)[col].sum()
    else:
        s_prev = prev_df.dropna(subset=[field]).groupby(field).size()
        s_cur = cur_df.dropna(subset=[field]).groupby(field).size()

    joined = pd.concat([s_prev.rename("prev"), s_cur.rename("cur")], axis=1).fillna(0.0)
    if joined.empty:
        return None
    joined["diff"] = joined["cur"] - joined["prev"]
    net_total = float(joined["diff"].sum())
    if direction < 0:
        target = joined[joined["diff"] < 0].sort_values("diff", ascending=True)
    else:
        target = joined[joined["diff"] > 0].sort_values("diff", ascending=False)
    if target.empty:
        return None
    top_name = str(target.index[0])
    top_diff = float(target["diff"].iloc[0])
    top_prev = float(target["prev"].iloc[0])
    pct = _pct_change(top_prev, float(target["cur"].iloc[0]))
    share_of_swing = (abs(top_diff) / abs(net_total) * 100.0) if abs(net_total) > 1e-9 else 0.0
    return top_name, pct, min(100.0, share_of_swing)


def _diagnose_group_reason(prev_sub: pd.DataFrame, cur_sub: pd.DataFrame, a, rev_map: dict, name: str, win) -> tuple[str, str]:
    """Infer concrete data-backed root cause and targeted action for a single product or category change."""
    reasons = []
    actions = []

    p_orders = int(prev_sub["_order"].dropna().nunique()) if a.valid.get("order") else len(prev_sub)
    c_orders = int(cur_sub["_order"].dropna().nunique()) if a.valid.get("order") else len(cur_sub)
    ord_chg = _pct_change(p_orders, c_orders)

    if a.meta.get("has_sales_value") and a.valid.get("quantity"):
        p_qty = float(prev_sub["_quantity"].sum())
        c_qty = float(cur_sub["_quantity"].sum())
        p_px = (float(prev_sub["_revenue"].sum()) / p_qty) if p_qty > 0 else None
        c_px = (float(cur_sub["_revenue"].sum()) / c_qty) if c_qty > 0 else None
        px_chg = _pct_change(p_px, c_px)
        qty_chg = _pct_change(p_qty, c_qty)
    else:
        px_chg, qty_chg = None, None

    if c_orders == 0 and p_orders > 0:
        reasons.append(f"recorded {p_orders:,} orders in the prior period and dropped to zero recently (likely out of stock or delisted)")
        actions.append(f"Check inventory availability, supplier lead times, and listing visibility for {name}.")
    else:
        if ord_chg is not None and ord_chg <= -20:
            reasons.append(f"customer orders dropped {abs(ord_chg):.0f}% ({p_orders:,} → {c_orders:,})")
        elif ord_chg is not None and ord_chg >= 25:
            reasons.append(f"order demand expanded {ord_chg:+.0f}% ({p_orders:,} → {c_orders:,})")

        if px_chg is not None and abs(px_chg) >= 8:
            if px_chg > 0 and (ord_chg is not None and ord_chg < -15):
                reasons.append(f"average unit price climbed +{px_chg:.0f}%, likely hurting price-sensitive buyers")
                actions.append(f"Test rolling back recent price increases or adding a bundle discount for {name}.")
            elif px_chg < 0 and (qty_chg is None or qty_chg < 0):
                reasons.append(f"average realized price fell {abs(px_chg):.0f}% without lifting unit demand")
                actions.append(f"Stop deeper discounting on {name} and inspect listing conversion or traffic quality.")
            elif px_chg > 0 and (ord_chg is None or ord_chg > 0):
                reasons.append(f"realized price rose +{px_chg:.0f}% while maintaining buyer demand")

    if a.meta.get("has_sales_value"):
        neg_c = float((-cur_sub.loc[cur_sub["_revenue"] < 0, "_revenue"]).sum())
        pos_c = float(cur_sub.loc[cur_sub["_revenue"] > 0, "_revenue"].sum())
        if pos_c > 0 and neg_c / pos_c * 100 >= 8:
            ret_pct = neg_c / pos_c * 100
            reasons.append(f"returns/cancellations erased {ret_pct:.1f}% of gross sales")
            actions.append(f"Audit product specs, sizing, and packaging damage behind {name} returns.")

    if a.valid.get("region") and not cur_sub.empty and not prev_sub.empty:
        reg_swing = _biggest_swing(prev_sub, cur_sub, "_region", "_revenue" if a.meta.get("has_sales_value") else None, -1)
        if reg_swing and reg_swing[2] >= 45 and reg_swing[1] is not None and reg_swing[1] <= -20:
            reasons.append(f"{reg_swing[2]:.0f}% of the loss came from {reg_swing[0]} ({reg_swing[1]:+.0f}%)")
            actions.append(f"Investigate regional courier SLAs, stockouts, or competitor promos in {reg_swing[0]}.")

    rev_info = rev_map.get(name)
    if rev_info and rev_info.get("Negative %", 0) >= 28:
        reasons.append(f"{rev_info['Negative %']:.0f}% of reviews are negative ({int(rev_info['Negative'])}/{int(rev_info['Reviews'])})")
        actions.append(f"Fix customer complaints highlighted in {name}'s negative reviews before scaling spend.")

    if not reasons:
        if qty_chg is not None and qty_chg <= -15:
            reasons.append(f"unit volume contracted {abs(qty_chg):.0f}% across repeat buyers")
        else:
            reasons.append("purchase frequency weakened compared with the baseline window")
    if not actions:
        actions.append(f"Review traffic, stock levels, and promotional placement for {name} vs top peers.")

    reason_text = "; ".join(reasons).capitalize() + "."
    action_text = " ".join(actions[:2])
    return reason_text, action_text


def _growth_and_driver_findings(a, win) -> list[dict]:
    if not a.has_sales_data or win is None:
        return []
    prev_df = slice_period(a.df, win["prev"])
    cur_df = slice_period(a.df, win["cur"])
    if prev_df.empty or cur_df.empty:
        return []

    measure = measure_keys(a.valid, a.meta)[0]
    label = measure_label(measure, a.meta)
    curr = getattr(a, "currency", "") or ""
    col = "_revenue" if (measure == "sales" and a.meta.get("has_sales_value")) else ("_quantity" if a.valid.get("quantity") else None)

    snap_p = _period_snapshot(prev_df, a.valid, a.meta, measure)
    snap_c = _period_snapshot(cur_df, a.valid, a.meta, measure)
    overall_chg = _pct_change(snap_p["value"], snap_c["value"])
    items: list[dict] = []

    def _fmt_val(v):
        return fmt_amount(v, curr) if (measure == "sales" and a.meta.get("has_sales_value")) else fmt_number(v)

    # 1. Overall Revenue / Volume Shift + Mathematical Decomposition
    if overall_chg is not None and (overall_chg <= -10 or overall_chg >= 20):
        ord_chg = _pct_change(snap_p["orders"], snap_c["orders"])
        px_chg = _pct_change(snap_p["unit_price"], snap_c["unit_price"])
        basket_chg = _pct_change(snap_p["basket"], snap_c["basket"])

        driver_parts = []
        if ord_chg is not None:
            driver_parts.append(f"orders shifted {ord_chg:+.1f}% ({snap_p['orders']:,} → {snap_c['orders']:,})")
        if px_chg is not None and abs(px_chg) >= 5:
            driver_parts.append(f"avg unit price shifted {px_chg:+.1f}%")
        if basket_chg is not None and abs(basket_chg) >= 5:
            driver_parts.append(f"units per order shifted {basket_chg:+.1f}%")
        if snap_p["ret_rate"] > 0 or snap_c["ret_rate"] >= 2:
            ret_delta = snap_c["ret_rate"] - snap_p["ret_rate"]
            if ret_delta >= 1.5:
                driver_parts.append(f"returns rose from {snap_p['ret_rate']:.1f}% to {snap_c['ret_rate']:.1f}% of sales")

        swing_field = "category" if a.valid.get("category") else ("region" if a.valid.get("region") else ("product" if a.valid.get("product") else None))
        swing = _biggest_swing(prev_df, cur_df, f"_{swing_field}", col, -1 if overall_chg < 0 else 1) if swing_field else None
        if swing and swing[2] >= 25:
            pct_txt = f" ({swing[1]:+.0f}%)" if swing[1] is not None else ""
            driver_parts.append(f"{swing[0]}{pct_txt} alone accounted for {swing[2]:.0f}% of the net shift")

        is_drop = overall_chg < 0
        reason_txt = ("; ".join(driver_parts) + ".") if driver_parts else "Transaction pace changed sharply between the two windows."
        reason_txt = reason_txt[0].upper() + reason_txt[1:]

        if is_drop:
            if ord_chg is not None and ord_chg <= -12 and (px_chg is None or abs(px_chg) < 8):
                act = f"Re-engage lapsed buyers and audit marketing/conversion in {swing[0] if swing else 'top categories'}."
            elif basket_chg is not None and basket_chg <= -10:
                act = "Introduce multi-item bundles and free-shipping thresholds to lift units per order."
            else:
                act = f"Focus recovery efforts on {swing[0] if swing else 'declining SKUs'} and protect repeat order volume."
            items.append(_finding(
                "Growth",
                "High" if overall_chg <= -22 else "Medium",
                f"Overall {label.lower()} fell {abs(overall_chg):.1f}% in recent period",
                f"{_fmt_val(snap_p['value'])} → {_fmt_val(snap_c['value'])} across {win['text']}.",
                reason_txt,
                act,
                f"Period {label.lower()}",
                min(45.0, abs(overall_chg) * 0.9),
            ))
        else:
            act = f"Protect inventory depth for {swing[0] if swing else 'fast-moving items'} and lock in repeat customers from this surge."
            items.append(_finding(
                "Growth",
                "Low",
                f"Overall {label.lower()} grew +{overall_chg:.1f}% vs baseline",
                f"{_fmt_val(snap_p['value'])} → {_fmt_val(snap_c['value'])} across {win['text']}.",
                reason_txt,
                act,
                f"Period {label.lower()}",
                min(30.0, overall_chg * 0.45),
            ))

    rev_map = _review_product_map(a)

    # 2. Top Declining & Stopped Products + Category Drilldown
    if a.valid.get("product"):
        ptbl = compare_groups(a.df, "_product", measure, win)
        if not ptbl.empty:
            falling = ptbl[ptbl["Status"].isin(["Falling", "Stopped"])].sort_values("Change", ascending=True)
            for _, row in falling.head(3).iterrows():
                if row["Previous"] <= 0:
                    continue
                if row["Status"] == "Falling" and (row.get("Impact %", 0) > -1.5 and row.get("Change %", 0) > -28):
                    continue
                name = str(row["Name"])
                p_sub = prev_df[prev_df["_product"] == name]
                c_sub = cur_df[cur_df["_product"] == name]
                reason_txt, act_txt = _diagnose_group_reason(p_sub, c_sub, a, rev_map, name, win)
                chg_txt = "stopped completely" if row["Status"] == "Stopped" else f"dropped {abs(row['Change %']):.0f}%"
                items.append(_finding(
                    "Sales",
                    "High" if (row.get("Impact %", 0) <= -5 or row["Status"] == "Stopped") else "Medium",
                    f"{name} {chg_txt}",
                    f"{_fmt_val(row['Previous'])} → {_fmt_val(row['Current'])} ({row.get('Impact %', 0):+.1f}% of baseline {label.lower()}).",
                    reason_txt,
                    act_txt,
                    f"{name} {label.lower()}",
                    max(8.0, abs(float(row.get("Impact %", 0))) * 2.5 + (8.0 if row["Status"] == "Stopped" else 0.0)),
                ))

            # Rising breakout star opportunity
            rising = ptbl[(ptbl["Status"] == "Rising") & (ptbl["Change %"] >= 30) & (ptbl["Impact %"] >= 2.0)].sort_values("Change", ascending=False)
            if not rising.empty:
                r0 = rising.iloc[0]
                rname = str(r0["Name"])
                p_sub = prev_df[prev_df["_product"] == rname]
                c_sub = cur_df[cur_df["_product"] == rname]
                reason_txt, _ = _diagnose_group_reason(p_sub, c_sub, a, rev_map, rname, win)
                items.append(_finding(
                    "Growth",
                    "Low",
                    f"Scale winner: {rname} surged +{r0['Change %']:.0f}%",
                    f"{_fmt_val(r0['Previous'])} → {_fmt_val(r0['Current'])} (+{r0['Impact %']:.1f}% boost to total {label.lower()}).",
                    reason_txt,
                    f"Increase safety stock for {rname} and cross-sell it alongside slower-moving items.",
                    f"{rname} {label.lower()}",
                    max(6.0, float(r0["Impact %"]) * 1.5),
                ))

    if a.valid.get("category"):
        ctbl = compare_groups(a.df, "_category", measure, win)
        if not ctbl.empty:
            c_fall = ctbl[ctbl["Status"].isin(["Falling", "Stopped"]) & (ctbl["Impact %"] <= -3.0)].sort_values("Change", ascending=True)
            if not c_fall.empty:
                c0 = c_fall.iloc[0]
                cname = str(c0["Name"])
                p_sub = prev_df[prev_df["_category"] == cname]
                c_sub = cur_df[cur_df["_category"] == cname]
                reason_txt, act_txt = _diagnose_group_reason(p_sub, c_sub, a, rev_map, cname, win)
                chg_txt = "stopped" if c0["Status"] == "Stopped" else f"dropped {abs(c0['Change %']):.0f}%"
                items.append(_finding(
                    "Growth",
                    "High" if c0["Impact %"] <= -10 else "Medium",
                    f"Category decline: {cname} {chg_txt}",
                    f"{_fmt_val(c0['Previous'])} → {_fmt_val(c0['Current'])} ({c0['Impact %']:+.1f}% impact on store {label.lower()}).",
                    reason_txt,
                    act_txt,
                    f"{cname} {label.lower()}",
                    max(10.0, abs(float(c0["Impact %"])) * 1.8),
                ))

    return items


def _returns_findings(a, win) -> list[dict]:
    """Detect negative quantities/sales (returns & cancellations) and identify top returned SKUs."""
    if not a.has_sales_data:
        return []
    curr = getattr(a, "currency", "") or ""
    df = a.df

    if a.meta.get("has_sales_value"):
        ret_mask = df["_revenue"] < 0
        if not ret_mask.any():
            return []
        ret_val = float((-df.loc[ret_mask, "_revenue"]).sum())
        pos_val = float(df.loc[df["_revenue"] > 0, "_revenue"].sum())
        ret_pct = (ret_val / pos_val * 100.0) if pos_val > 0 else 0.0
        val_txt = fmt_amount(ret_val, curr)
    elif a.valid.get("quantity"):
        ret_mask = df["_quantity"] < 0
        if not ret_mask.any():
            return []
        ret_val = float((-df.loc[ret_mask, "_quantity"]).sum())
        pos_val = float(df.loc[df["_quantity"] > 0, "_quantity"].sum())
        ret_pct = (ret_val / pos_val * 100.0) if pos_val > 0 else 0.0
        val_txt = f"{fmt_number(ret_val)} units"
    else:
        return []

    ret_rows = int(ret_mask.sum())
    if ret_pct < 1.0 and ret_rows < 10:
        return []

    reasons = []
    if a.valid.get("product"):
        ret_df = df.loc[ret_mask].dropna(subset=["_product"])
        metric_col = "_revenue" if a.meta.get("has_sales_value") else "_quantity"
        by_prod = (-ret_df.groupby("_product")[metric_col].sum()).sort_values(ascending=False)
        if not by_prod.empty:
            top_names = [f"{p} ({v / max(ret_val, 1) * 100:.0f}%)" for p, v in by_prod.head(2).items()]
            reasons.append(f"Returns are concentrated in {', '.join(top_names)}")

    if win is not None and a.meta.get("has_sales_value"):
        p_snap = _period_snapshot(slice_period(df, win["prev"]), a.valid, a.meta, "sales")
        c_snap = _period_snapshot(slice_period(df, win["cur"]), a.valid, a.meta, "sales")
        if p_snap["ret_rate"] > 0 or c_snap["ret_rate"] > 0:
            diff = c_snap["ret_rate"] - p_snap["ret_rate"]
            if abs(diff) >= 1.0:
                dir_word = "worsened" if diff > 0 else "improved"
                reasons.append(f"return rate {dir_word} from {p_snap['ret_rate']:.1f}% to {c_snap['ret_rate']:.1f}% across the selected periods")

    if not reasons:
        reasons.append(f"{ret_rows:,} return/cancellation rows offset positive sales volume")

    reason_text = "; ".join(reasons).capitalize() + "."
    return [_finding(
        "Sales",
        "High" if ret_pct >= 5.0 else "Medium",
        f"Returns & cancellations offset {ret_pct:.1f}% of gross sales",
        f"{val_txt} lost across {ret_rows:,} negative transactions.",
        reason_text,
        "Audit the top-returned products for listing accuracy, sizing, or damage during shipping.",
        "Return rate %",
        min(42.0, ret_pct * 4.5 + 8.0),
    )]


def _profit_findings(a, win) -> list[dict]:
    items = []
    curr = getattr(a, "currency", "") or ""
    df = a.df

    if a.has_sales_data and a.meta.get("has_profit") and a.valid.get("product"):
        table = profit_by(df, "_product")
        if not table.empty:
            total_sales = max(float(table["Sales"].sum()), 1.0)
            valid_rows = df.dropna(subset=["_revenue", "_cost_total" if "_cost_total" in df.columns else "_cost"])
            cost_col = "_cost_total" if "_cost_total" in df.columns else "_cost"
            store_cost_ratio = (
                float(valid_rows[cost_col].sum() / valid_rows["_revenue"].sum() * 100)
                if (not valid_rows.empty and valid_rows["_revenue"].sum() > 0)
                else None
            )
            store_disc = None
            if a.valid.get("discount"):
                gross = float(df["_revenue"].sum() + df["_discount"].sum())
                if gross > 0:
                    store_disc = float(df["_discount"].sum() / gross * 100)

            for _, row in loss_making(table).head(4).iterrows():
                name = str(row["Name"])
                sales_share = max(float(row["Sales"]), 0.0) / total_sales * 100
                sub = df[df["_product"] == name]

                # Infer why this product lost money from cost ratio, discounts, returns & price change
                causes = []
                actions = []
                sub_rev = float(sub["_revenue"].sum())
                if cost_col in sub and sub_rev > 0:
                    c_ratio = float(sub[cost_col].sum() / sub_rev * 100)
                    if store_cost_ratio is not None and c_ratio >= store_cost_ratio + 8:
                        causes.append(f"unit cost consumes {c_ratio:.0f}% of sales (vs {store_cost_ratio:.0f}% store average)")
                        actions.append(f"Renegotiate supplier cost or raise base price for {name}.")
                if a.valid.get("discount"):
                    sg = float(sub["_revenue"].sum() + sub["_discount"].sum())
                    if sg > 0:
                        d_rate = float(sub["_discount"].sum() / sg * 100)
                        if store_disc is not None and d_rate >= max(10.0, store_disc + 4):
                            causes.append(f"discounting averages {d_rate:.1f}% (vs {store_disc:.1f}% store average)")
                            actions.append(f"Cap promo discounts on {name} below {max(5.0, d_rate - 5):.0f}%.")
                if win is not None and a.valid.get("quantity"):
                    ps = slice_period(sub, win["prev"])
                    cs = slice_period(sub, win["cur"])
                    pq, cq = float(ps["_quantity"].sum()), float(cs["_quantity"].sum())
                    if pq > 0 and cq > 0:
                        p_px = float(ps["_revenue"].sum()) / pq
                        c_px = float(cs["_revenue"].sum()) / cq
                        px_d = _pct_change(p_px, c_px)
                        if px_d is not None and px_d <= -8:
                            causes.append(f"average selling price dropped {abs(px_d):.0f}% vs the prior period")
                if sub_rev > 0 and float((-sub.loc[sub["_revenue"] < 0, "_revenue"]).sum()) / sub_rev * 100 >= 5:
                    causes.append("frequent returns are eroding realized profit")

                if not causes:
                    causes.append(
                        f"product cost ({fmt_amount(row['Cost'], curr)}) exceeded sales ({fmt_amount(row['Sales'], curr)})"
                    )
                if not actions:
                    actions.append(f"Raise selling price or reduce cost for {name} so sales exceed total cost.")

                items.append(_finding(
                    "Profit",
                    "High",
                    f"{name} is losing money",
                    f"Sales: {fmt_amount(row['Sales'], curr)} · Cost: {fmt_amount(row['Cost'], curr)} · Loss: {fmt_amount(abs(row['Profit']), curr)}.",
                    ("; ".join(causes)).capitalize() + ".",
                    " ".join(actions[:2]),
                    f"{name} profit",
                    sales_share + 22.0,
                ))
    elif a.has_sales_data and a.valid.get("discount") and a.meta.get("has_sales_value") and a.valid.get("product"):
        # No cost column, but discount column exists: flag heavy discount erosion!
        g = df.dropna(subset=["_product"]).groupby("_product").agg(
            rev=("_revenue", "sum"),
            disc=("_discount", "sum"),
        )
        g["gross"] = g["rev"] + g["disc"]
        g = g[g["gross"] > 0].copy()
        if not g.empty:
            total_rev = max(float(g["rev"].clip(lower=0).sum()), 1.0)
            g["disc_pct"] = g["disc"] / g["gross"] * 100.0
            heavy = g[(g["disc_pct"] >= 18.0) & (g["rev"] / total_rev * 100 >= 1.5)].sort_values("disc", ascending=False)
            for pname, row in heavy.head(2).iterrows():
                items.append(_finding(
                    "Profit",
                    "Medium",
                    f"Heavy discounting on {pname} ({row['disc_pct']:.0f}% off)",
                    f"{fmt_amount(row['disc'], curr)} given away in discounts on {fmt_amount(row['rev'], curr)} net sales.",
                    f"Discount rate ({row['disc_pct']:.1f}%) is taking a large cut before costs.",
                    f"Test tightening promo codes or switching {pname} to bundle offers instead of flat markdowns.",
                    f"{pname} discount %",
                    float(row["disc_pct"]) * 0.8,
                ))
    return items


def _concentration_and_anomaly_findings(a, win) -> list[dict]:
    if not a.has_sales_data:
        return []
    measure = measure_keys(a.valid, a.meta)[0]
    label = measure_label(measure, a.meta)
    curr = getattr(a, "currency", "") or ""
    items = []

    for field, noun in (("category", "category"), ("product", "product"), ("region", "region")):
        if not a.valid.get(field):
            continue
        top = concentration(a.df, f"_{field}", measure)
        if top and top["Share"] >= DEPENDENCE_SHARE:
            reason_parts = [f"{top['Name']} generates {top['Share']:.0f}% of all {label.lower()}"]
            if win is not None:
                c_prev = concentration(slice_period(a.df, win["prev"]), f"_{field}", measure)
                c_cur = concentration(slice_period(a.df, win["cur"]), f"_{field}", measure)
                if c_prev and c_cur and c_cur["Name"] == top["Name"]:
                    diff = c_cur["Share"] - c_prev["Share"]
                    if abs(diff) >= 4:
                        reason_parts.append(f"concentration {'increased' if diff > 0 else 'eased'} ({c_prev['Share']:.0f}% → {c_cur['Share']:.0f}%)")
            items.append(_finding(
                "Growth",
                "Medium",
                f"High reliance on one {noun}: {top['Name']} ({top['Share']:.0f}%)",
                f"Single {noun} holds {top['Share']:.1f}% of total {label.lower()}.",
                ("; ".join(reason_parts)).capitalize() + " — creating revenue risk if demand shifts.",
                f"Grow secondary {noun}s with targeted promotions so no single {noun} dominates above 40%.",
                f"Top {noun} %",
                top["Share"] * 0.3,
            ))
            break  # surface the highest-priority single concentration risk cleanly

    if a.valid.get("date"):
        unusual = unusual_periods(a.df, measure)
        if unusual:
            u = unusual[0]
            per = pd.Timestamp(u["Period"])
            freq = u["Frequency"]
            when = f"{per:%B %Y}" if freq == "month" else f"{per:%d %b %Y}"
            val_txt = fmt_amount(u["Value"], curr) if (measure == "sales" and a.meta.get("has_sales_value")) else fmt_number(u["Value"])

            # Find what category/product actually caused that spike or slump!
            if freq == "month":
                u_end = per + pd.offsets.MonthEnd(1)
            elif freq == "week":
                u_end = per + pd.Timedelta(days=6)
            else:
                u_end = per
            u_slice = slice_period(a.df, (per, u_end))
            driver_txt = f"{when} deviated {abs(u['Z']):.1f}× from your normal period average."
            col = "_revenue" if (measure == "sales" and a.meta.get("has_sales_value")) else ("_quantity" if a.valid.get("quantity") else None)
            if not u_slice.empty:
                drv_field = "_category" if a.valid.get("category") else ("_product" if a.valid.get("product") else None)
                if drv_field:
                    grp = u_slice.dropna(subset=[drv_field]).groupby(drv_field)[col].sum() if col else u_slice.dropna(subset=[drv_field]).groupby(drv_field).size()
                    if not grp.empty and grp.sum() > 0:
                        top_d = grp.idxmax()
                        top_s = float(grp.max() / grp.sum() * 100)
                        driver_txt = f"{top_d} drove {top_s:.0f}% of the volume during {when} (z-score {u['Z']:+.1f})."
            is_spike = u["Z"] > 0
            items.append(_finding(
                "Growth",
                "Low" if is_spike else "Medium",
                f"Unusual {'surge' if is_spike else 'drop'} in {when}",
                f"{val_txt} ({label.lower()}) vs typical baseline.",
                driver_txt,
                f"{'Repeat the campaign/stock mix from' if is_spike else 'Audit stockouts or outages during'} {when} to stabilize future planning.",
                f"Period {label.lower()}",
                min(24.0, abs(float(u["Z"])) * 5.0),
            ))
    return items


def _feedback_findings(a, win) -> list[dict]:
    reviews = getattr(a, "reviews", None)
    if reviews is None or reviews.empty:
        return []
    items, themes = [], theme_summary(reviews)
    neg_reviews = reviews[reviews["Combined_Sentiment"] == "Negative"]

    if not themes.empty:
        for theme, group in themes.groupby("Theme"):
            total = int(group["Reviews"].sum())
            negative = int(group.loc[group["Sentiment"] == "Negative", "Reviews"].sum())
            share = negative / total * 100 if total else 0
            if negative >= MIN_NEGATIVE and share >= NEGATIVE_SHARE:
                pat = THEME_PATTERNS.get(theme)
                matched_neg = neg_reviews[neg_reviews["Review_Text"].str.lower().str.contains(pat, na=False)] if pat else neg_reviews
                kws = _top_keywords(matched_neg["Review_Text"].tolist()) if not matched_neg.empty else []

                parts = []
                if a.valid.get("product") and "_product" in matched_neg.columns and not matched_neg["_product"].dropna().empty:
                    top_p = matched_neg["_product"].dropna().value_counts().head(2)
                    parts.append("most reported on " + ", ".join(f"{p} ({c})" for p, c in top_p.items()))
                shift = _theme_share_shift(reviews, theme, win)
                if shift:
                    parts.append(shift)
                if kws:
                    parts.append("frequent words: " + ", ".join(f"'{w}'" for w in kws))
                reason_txt = ("; ".join(parts)).capitalize() + "." if parts else f"{negative:,} customer reviews raised complaints about {theme.lower()}."

                top_p_name = (
                    str(matched_neg["_product"].dropna().value_counts().index[0])
                    if (a.valid.get("product") and "_product" in matched_neg.columns and not matched_neg["_product"].dropna().empty)
                    else "affected items"
                )
                theme_actions = {
                    "Quality": f"Inspect batch defects and quality control for {top_p_name}.",
                    "Fit and size": f"Update size guides and fit notes on {top_p_name} listings.",
                    "Delivery": "Audit courier SLA delays and dispatch cutoff times for delayed orders.",
                    "Price and value": f"Review value perception or bundle pricing on {top_p_name}.",
                    "Comfort": f"Review material/ergonomic complaints on {top_p_name} before restocking.",
                    "Appearance": f"Align product photos and descriptions with actual {top_p_name} stock.",
                    "Packaging": f"Upgrade protective packaging for {top_p_name} to prevent transit damage.",
                    "Customer service": "Speed up support response and streamline replacement handling.",
                }
                action_txt = theme_actions.get(theme, f"Review recent negative comments on {top_p_name} to resolve root issues.")

                items.append(_finding(
                    "Customers",
                    "High" if share >= 50 else "Medium",
                    f"Negative feedback about {theme.lower()} ({share:.0f}%)",
                    f"{negative:,} of {total:,} {theme.lower()} reviews are negative.",
                    reason_txt,
                    action_txt,
                    f"{theme} negative %",
                    share / 4.0 + min(15.0, negative / 5.0),
                ))

    if a.valid.get("product"):
        table = product_sentiment(reviews)
        if not table.empty:
            min_rev = PRODUCT_MIN_REVIEWS if table["Reviews"].max() >= PRODUCT_MIN_REVIEWS else 3
            worst = table[(table["Reviews"] >= min_rev) & (table["Negative %"] >= PRODUCT_NEGATIVE)]
            prev_df = slice_period(a.df, win["prev"]) if (win and a.valid.get("date")) else None
            cur_df = slice_period(a.df, win["cur"]) if (win and a.valid.get("date")) else None

            for _, row in worst.sort_values(["Negative %", "Negative"], ascending=[False, False]).head(3).iterrows():
                pname = str(row["Product"])
                p_neg = neg_reviews[neg_reviews["_product"] == pname] if "_product" in neg_reviews else pd.DataFrame()
                reasons = []
                matched_themes = []
                if not p_neg.empty:
                    low_txt = p_neg["Review_Text"].str.lower()
                    for tname, tpat in THEME_PATTERNS.items():
                        cnt = int(low_txt.str.contains(tpat, na=False).sum())
                        if cnt > 0:
                            matched_themes.append((cnt, tname))
                    matched_themes.sort(reverse=True)
                    if matched_themes:
                        reasons.append("complaints center on " + ", ".join(f"{t} ({c})" for c, t in matched_themes[:2]))
                    kws = _top_keywords(p_neg["Review_Text"].tolist())
                    if kws:
                        reasons.append("buyers mention " + ", ".join(f"'{w}'" for w in kws))

                if prev_df is not None and cur_df is not None and a.has_sales_data:
                    col = "_revenue" if a.meta.get("has_sales_value") else "_quantity"
                    ps_val = float(prev_df[prev_df["_product"] == pname][col].sum())
                    cs_val = float(cur_df[cur_df["_product"] == pname][col].sum())
                    chg = _pct_change(ps_val, cs_val)
                    if chg is not None and chg <= -15:
                        reasons.append(f"sales also fell {abs(chg):.0f}% in the current period")

                reason_txt = ("; ".join(reasons)).capitalize() + "." if reasons else "Repeated negative customer feedback on recent orders."
                top_topic = matched_themes[0][1].lower() if matched_themes else "product quality"
                items.append(_finding(
                    "Customers",
                    "High" if row["Negative %"] >= 50 else "Medium",
                    f"{pname} has {row['Negative %']:.0f}% negative reviews",
                    f"{int(row['Negative'])} of {int(row['Reviews'])} reviews are negative.",
                    reason_txt,
                    f"Prioritize fixing {top_topic} complaints on {pname} and monitor ratings after changes.",
                    f"{pname} negative %",
                    row["Negative %"] / 3.5 + min(10.0, float(row["Negative"])),
                ))
    return items


def build_findings(a, comparison_win=None):
    """Build prioritized, root-cause findings for the active data and selected comparison window."""
    if comparison_win is None and a.valid.get("date"):
        comparison_win = build_comparison_window(a.df, mode="first_half")

    items = []
    items += _profit_findings(a, comparison_win)
    items += _returns_findings(a, comparison_win)
    items += _growth_and_driver_findings(a, comparison_win)
    items += _concentration_and_anomaly_findings(a, comparison_win)
    items += _feedback_findings(a, comparison_win)

    items.sort(key=lambda f: (RANK[f["priority"]], -f["impact"]))
    # Deduplicate by title if multiple detectors flagged the exact same headline
    seen_titles = set()
    unique = []
    for f in items:
        if f["title"] not in seen_titles:
            seen_titles.add(f["title"])
            unique.append(f)
    return unique[:MAX_FINDINGS]
