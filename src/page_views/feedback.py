"""Customer feedback: offline sentiment classification, ratings, complaint topics, and searchable reviews."""
import streamlit as st

from src.analysis.sentiment_analysis import LABELS, THEME_PATTERNS, product_sentiment, sentiment_counts, theme_summary
from src.formatting import fmt_number
from src.ui import charts
from src.ui.components import empty_state, go_to, kpi_cards, page_header, panel, section_title
from src.ui.theme import show_chart

MAX_ROWS = 300


def _summary(a, counts):
    left, right = st.columns(2, gap="medium")
    with left, panel():
        section_title("Sentiment split", "% of analysed reviews")
        show_chart(charts.sentiment_donut(counts), 320, legend=True)
    with right, panel():
        ratings = a.reviews["Rating_Clean"].dropna()
        if ratings.empty or ratings.max() <= 1:
            section_title("Reviews by sentiment", "Volume per sentiment class")
            show_chart(charts.ranked_bar(counts.rename_axis("Name").reset_index(name="Value"), "Reviews"), 320)
        else:
            section_title("Rating distribution", "Review volume per star rating")
            show_chart(charts.rating_bars(ratings), 320)


def _topics_and_products(a):
    left, right = st.columns(2, gap="medium")
    themes = theme_summary(a.reviews)
    table = product_sentiment(a.reviews) if a.valid["product"] else None
    has_products = table is not None and not table.empty
    minimum = 5 if (has_products and table["Reviews"].max() >= 5) else 1
    worst = table[table["Reviews"] >= minimum].sort_values("Negative %", ascending=False).head(8) if has_products else None

    theme_order = (
        themes.groupby("Theme")["Reviews"].sum().sort_values(ascending=False).index.tolist()
        if not themes.empty
        else []
    )
    row_count = max(len(theme_order), len(worst) if worst is not None else 0, 1)
    shared_h = max(280, 38 * row_count + 56)

    with left, panel():
        section_title("Customer topics", "Sentiment breakdown by theme mentioned in reviews")
        if themes.empty:
            st.caption("No standard themes (quality, delivery, fit, price, etc.) were matched in these reviews.")
        else:
            themes = themes.set_index("Theme").loc[theme_order].reset_index()
            show_chart(charts.stacked_sentiment_bars(themes, "Theme"), shared_h, legend=True)
    with right, panel():
        if not has_products:
            section_title("Sentiment by product")
            st.caption("Add a product column to compare customer sentiment across products.")
            return
        section_title("Products with most negative reviews", f"Products with at least {minimum} review(s)")
        long = worst[["Product"] + LABELS].melt(id_vars="Product", var_name="Sentiment", value_name="Reviews")
        show_chart(charts.stacked_sentiment_bars(long, "Product"), shared_h, legend=True)


def _reviews(a):
    with panel():
        section_title("Review explorer", "Filter by sentiment, topic keyword, rating, or search text.")
        view = a.reviews
        ratings = view["Rating_Clean"].dropna()
        has_ratings = not ratings.empty and ratings.max() > 1
        if has_ratings:
            r_min, r_max = float(ratings.min()), float(ratings.max())
            has_ratings = r_min < r_max

        if has_ratings:
            c1, c2, c3, c4 = st.columns([1.3, 1.3, 1, 1], vertical_alignment="bottom")
        else:
            c1, c2, c3 = st.columns([1.3, 1.4, 1], vertical_alignment="bottom")
            c4 = None

        with c1:
            chosen = st.segmented_control(
                "Sentiment filter",
                ["All", *LABELS],
                default="All",
                key="fb_filter",
                label_visibility="collapsed",
                width="stretch",
            )
        with c2:
            search = st.text_input(
                "Search in reviews",
                placeholder="Search reviews (e.g. late, quality, size)…",
                key="fb_search",
                label_visibility="collapsed",
            )
        with c3:
            topic_options = ["All topics", *sorted(THEME_PATTERNS.keys())]
            topic = st.selectbox(
                "Topic filter",
                topic_options,
                key="fb_topic",
                label_visibility="collapsed",
            )
        if c4 is not None:
            with c4:
                picked_rating = st.slider(
                    "Rating range",
                    min_value=r_min,
                    max_value=r_max,
                    value=(r_min, r_max),
                    step=0.5 if (r_max - r_min) <= 5 else 1.0,
                    key="fb_rating_range",
                )
                if picked_rating != (r_min, r_max):
                    view = view[view["Rating_Clean"].between(picked_rating[0], picked_rating[1])]

        if chosen and chosen != "All":
            view = view[view["Combined_Sentiment"] == chosen]
        if topic and topic != "All topics" and topic in THEME_PATTERNS:
            view = view[view["Review_Text"].str.lower().str.contains(THEME_PATTERNS[topic], na=False)]
        if search.strip():
            view = view[view["Review_Text"].str.contains(search.strip(), case=False, regex=False, na=False)]

        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"Showing {min(len(view), MAX_ROWS):,} of {len(view):,} matching reviews.")
            if not view.empty:
                export_cols = ["Review_Text", "Combined_Sentiment", "Rating_Clean", "Sentiment_Confidence"]
                st.download_button(
                    "Export filtered reviews CSV",
                    view[export_cols].to_csv(index=False).encode("utf-8"),
                    file_name="customer_reviews_filtered.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    key="dl_reviews_csv",
                )

        columns = {
            "Review_Text": "Review",
            "Combined_Sentiment": "Sentiment",
            "Rating_Clean": "Rating",
            "Sentiment_Confidence": "Confidence %",
        }
        shown_df = view[list(columns)].rename(columns=columns).head(MAX_ROWS)
        st.dataframe(
            shown_df,
            hide_index=True,
            width="stretch",
            column_config={
                "Rating": st.column_config.NumberColumn(format="%.1f"),
                "Confidence %": st.column_config.ProgressColumn(
                    "Confidence %", min_value=0.0, max_value=100.0, format="%.0f%%"
                ),
            },
        )


def show_feedback(a):
    page_header("Customer feedback", "Offline sentiment classification, ratings, and complaint topics.", badge=a.filename)
    if a.reviews is None or a.reviews.empty:
        if a.review_error:
            empty_state("Reviews could not be analysed", a.review_error)
        else:
            empty_state(
                "No reviews in this selection",
                "Upload a dataset with a review text column to view sentiment, complaint topics, and reviews.",
            )
            st.button(
                "Import dataset with reviews",
                type="primary",
                icon=":material/upload_file:",
                on_click=go_to,
                args=("Workspace",),
                key="fb_empty_imp",
            )
        return

    counts = sentiment_counts(a.reviews)
    total = int(counts.sum())
    items = [{"label": "Reviews analysed", "value": fmt_number(total)}]
    items += [
        {
            "label": f"{label} reviews",
            "value": fmt_number(counts[label]),
            "note": f"{counts[label] / total * 100:.0f}% of total" if total else "0%",
        }
        for label in LABELS
    ]
    ratings = a.reviews["Rating_Clean"].dropna()
    if not ratings.empty:
        items.append({"label": "Average rating", "value": f"{ratings.mean():.2f}"})

    kpi_cards(items)
    _summary(a, counts)
    _topics_and_products(a)
    _reviews(a)
