"""Run the whole analysis once after upload, so pages only have to display results."""
from dataclasses import dataclass, field, replace

import pandas as pd

from src.analysis.insights import build_briefing, build_insights
from src.analysis.recommendations import build_findings
from src.analysis.sales_analysis import compute_kpis, has_sales_data, prepare_sales_data
from src.analysis.sentiment_analysis import analyze_reviews


@dataclass
class Analysis:
    filename: str
    source_columns: list
    df: pd.DataFrame
    detected: dict
    valid: dict
    meta: dict
    kpis: list = field(default_factory=list)
    reviews: pd.DataFrame | None = None     # only rows that have review text
    review_error: str | None = None
    insights: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    briefing: str = ""
    import_id: int | None = None
    dataset_type: str | None = None
    file_hash: str | None = None
    uploaded_at: str | None = None
    currency: str = ""
    dataset_id: int | None = None
    dataset_meta: dict = field(default_factory=dict)
    expenses_df: pd.DataFrame | None = None
    total_expenses: float = 0.0
    serial_number: int | None = None

    @property
    def has_sales_data(self):
        return has_sales_data(self.df, self.valid, self.meta)


def _refresh(a):
    """Recalculate everything that depends on the rows currently in a.df."""
    a.kpis = compute_kpis(a.df, a.valid, a.meta)
    a.insights = build_insights(a)
    a.briefing = build_briefing(a)
    a.findings = build_findings(a)
    return a


def run_analysis(
    data,
    filename,
    import_id: int | None = None,
    dataset_type: str | None = None,
    file_hash: str | None = None,
    uploaded_at: str | None = None,
    currency: str = "",
):
    df, detected, valid, meta = prepare_sales_data(data)
    analysis = Analysis(
        filename=filename,
        source_columns=list(data.loc[:, ~data.columns.duplicated()].columns),
        df=df,
        detected=detected,
        valid=valid,
        meta=meta,
        import_id=import_id,
        dataset_type=dataset_type,
        file_hash=file_hash,
        uploaded_at=uploaded_at,
        currency=currency,
    )

    # Sentiment is only calculated when the file really has review text.
    if valid["review"]:
        try:
            analysis.reviews = analyze_reviews(df, "_review", "_rating" if valid["rating"] else None)
        except Exception as error:  # a missing or broken model must not stop the sales pages
            analysis.review_error = str(error)
    return _refresh(analysis)


def filter_analysis(a, start=None, end=None, categories=(), regions=()):
    """A copy of the analysis limited to a date range, categories and regions (all empty = everything)."""
    def keep(table):
        mask = pd.Series(True, index=table.index)
        if start is not None and a.valid["date"]:
            mask &= table["_date"] >= pd.Timestamp(start)
        if end is not None and a.valid["date"]:
            mask &= table["_date"] < pd.Timestamp(end) + pd.Timedelta(days=1)
        if categories and a.valid["category"]:
            mask &= table["_category"].isin(categories)
        if regions and a.valid["region"]:
            mask &= table["_region"].isin(regions)
        return table[mask]

    reviews = keep(a.reviews) if a.reviews is not None else None
    exp_df = getattr(a, "expenses_df", None)
    exp_total = float(getattr(a, "total_expenses", 0.0) or 0.0)
    if exp_df is not None and not exp_df.empty and (start is not None or end is not None):
        exp_dates = pd.to_datetime(exp_df["expense_date"], errors="coerce")
        exp_mask = pd.Series(True, index=exp_df.index)
        if start is not None:
            exp_mask &= exp_dates >= pd.Timestamp(start)
        if end is not None:
            exp_mask &= exp_dates < pd.Timestamp(end) + pd.Timedelta(days=1)
        exp_df = exp_df[exp_mask]
        exp_total = float(pd.to_numeric(exp_df["amount"], errors="coerce").fillna(0).sum())
    return _refresh(replace(a, df=keep(a.df), reviews=reviews, expenses_df=exp_df, total_expenses=exp_total))
