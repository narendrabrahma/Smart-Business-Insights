"""Plain-language highlights about the data. These describe what is in the file; they do not predict."""
from src.analysis.sales_analysis import group_measure, measure_keys, measure_label, time_series
from src.analysis.sentiment_analysis import sentiment_counts, theme_summary
from src.formatting import fmt_amount, fmt_compact

MAX_INSIGHTS = 6
DEPENDENCE_SHARE = 40   # % of sales from one item that is worth pointing out
NEGATIVE_WARNING = 30   # % of negative reviews that is worth pointing out
POSITIVE_GOOD = 70


def _amount_text(value, measure, meta):
    unit = {"sales": "in sales", "units": "units sold", "records": "records"}[measure]
    if measure == "sales" and meta["revenue_source"] == "price_only":
        unit = "in price total"
    return f"{fmt_compact(value)} {unit}"


def _leader_insight(a, field, noun):
    measure = measure_keys(a.valid, a.meta)[0]
    groups = group_measure(a.df, f"_{field}", measure)
    if groups.empty:
        return None
    top = groups.iloc[0]
    if measure == "sales" and len(groups) >= 3 and top["Share"] >= DEPENDENCE_SHARE:
        return {"tone": "warn", "text": f"{top['Name']} brings in {top['Share']:.0f}% of sales, "
                                        f"so your results depend heavily on one {noun}."}
    return {"tone": "info", "text": f"{top['Name']} is your top {noun}: "
                                    f"{_amount_text(top['Value'], measure, a.meta)} ({top['Share']:.0f}% of total)."}


def _peak_month_insight(a):
    measure = measure_keys(a.valid, a.meta)[0]
    months = time_series(a.df, measure, "Month")
    if len(months) < 2:
        return None
    peak = months.loc[months["Value"].idxmax()]
    return {"tone": "info", "text": f"{peak['Period']:%B %Y} was your strongest month "
                                    f"with {_amount_text(peak['Value'], measure, a.meta)}."}


def _feedback_insights(a):
    reviews = a.reviews
    if reviews is None or reviews.empty:
        return []
    counts = sentiment_counts(reviews)
    total = int(counts.sum())
    positive, negative = counts["Positive"] / total * 100, counts["Negative"] / total * 100
    tone = "warn" if negative >= NEGATIVE_WARNING else "good" if positive >= POSITIVE_GOOD else "info"
    items = [{"tone": tone, "text": f"{positive:.0f}% of {total:,} reviews are positive and {negative:.0f}% are negative."}]

    themes = theme_summary(reviews)
    complaints = themes[themes["Sentiment"] == "Negative"]
    if not complaints.empty and complaints["Reviews"].max() > 0:
        worst = complaints.loc[complaints["Reviews"].idxmax()]
        items.append({"tone": "warn", "text": f"Most common complaint topic: {worst['Theme']} "
                                              f"({worst['Reviews']:,} negative reviews)."})
    return items


def build_insights(a):
    items = []
    if a.meta["has_sales_value"] or a.valid["quantity"]:
        for field, noun in (("product", "product"), ("category", "category"), ("region", "region")):
            if a.valid[field]:
                items.append(_leader_insight(a, field, noun))
        if a.valid["date"]:
            items.append(_peak_month_insight(a))
    items += _feedback_insights(a)
    # Data warnings matter here, except "no sales columns" for a file that is only reviews.
    reviews_only = a.meta["revenue_source"] == "none" and a.valid["review"]
    items += [{"tone": tone, "text": text} for tone, text in build_data_notes(a)
              if tone == "warn" and not (reviews_only and "No sales" in text)]
    return [item for item in items if item][:MAX_INSIGHTS]


def build_data_notes(a):
    """What the uploaded file does and does not allow. Returns (tone, text) pairs."""
    notes, source = [], a.meta["revenue_source"]
    if source == "uploaded":
        notes.append(("good", "Sales come from the sales column in your file."))
    elif source == "calculated":
        notes.append(("info", "No sales column was found, so sales are calculated as price × quantity."))
    elif source == "price_only":
        notes.append(("warn", "Sales are estimated from prices because no sales or quantity column was found."))
    elif a.valid["quantity"]:
        notes.append(("info", "No sales amount or price was found, so charts use units sold."))
    else:
        notes.append(("warn", "No sales, price or quantity column was found, so sales figures are not shown."))

    if a.meta.get("has_profit"):
        notes.append(("good", f"A cost column was found, so profit is calculated ({a.meta['cost_basis']} cost × quantity where possible)."
                      if a.meta["cost_basis"] == "per unit" else "A cost column was found, so profit is calculated from it."))
    elif a.valid["cost"]:
        notes.append(("warn", "A cost column was found, but there is no reliable sales value to compare it with, so profit is not shown."))
    else:
        notes.append(("info", "No cost column found, so profit is not calculated. Add a column such as Unit Cost to see profit."))
    if not a.valid["date"]:
        notes.append(("info", "No usable date column was found, so trends and period comparisons are hidden."))
    if a.valid["review"]:
        notes.append(("good", "Review text found. Customer feedback is analysed."))
    elif a.valid["rating"]:
        notes.append(("info", "Ratings were found but there is no review text, so sentiment analysis is skipped."))
    else:
        notes.append(("info", "No review text found. Add a review column to see customer feedback."))
    if a.review_error:
        notes.append(("warn", f"Customer feedback could not be analysed: {a.review_error}"))
    return notes


def build_briefing(a):
    """Two or three crisp sentences that summarise the dataset."""
    curr = getattr(a, "currency", "") or ""
    sentences = []
    if a.meta["has_sales_value"]:
        total = a.df["_revenue"].sum()
        sentence = f"{fmt_amount(total, curr)} total {measure_label('sales', a.meta).lower()}"
        if a.valid["order"]:
            sentence += f" across {a.df['_order'].dropna().nunique():,} orders"
        if a.valid["date"]:
            valid_dates = a.df["_date"].dropna()
            if not valid_dates.empty:
                first, last = valid_dates.min(), valid_dates.max()
                sentence += f" ({first:%b %Y} – {last:%b %Y})"
        sentences.append(sentence + ".")
    else:
        sentences.append(f"{len(a.df):,} records loaded.")

    if a.meta.get("has_profit"):
        rows = a.df.dropna(subset=["_profit", "_revenue"])
        if not rows.empty:
            prof_total = rows["_profit"].sum()
            sentences.append(
                f"Total profit is {fmt_amount(prof_total, curr)} on "
                f"{fmt_amount(rows['_revenue'].sum(), curr)} in sales."
            )

    for field, noun in (("category", "category"), ("product", "product")):
        if a.valid[field] and (a.meta["has_sales_value"] or a.valid["quantity"]):
            measure = measure_keys(a.valid, a.meta)[0]
            top = group_measure(a.df, f"_{field}", measure, limit=1)
            if not top.empty:
                sentences.append(f"Top {noun}: {top.iloc[0]['Name']} ({top.iloc[0]['Share']:.0f}% of total).")
                break

    if a.reviews is not None and not a.reviews.empty:
        counts = sentiment_counts(a.reviews)
        negative = counts["Negative"] / counts.sum() * 100
        sentences.append(f"{int(counts.sum()):,} reviews analysed ({negative:.0f}% negative).")
    return " ".join(sentences)
