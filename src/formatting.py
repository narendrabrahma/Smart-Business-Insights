"""Small helpers that turn numbers into readable text."""
import pandas as pd


def _is_missing(value):
    return value is None or pd.isna(value)


def fmt_number(value, decimals=0):
    return "N/A" if _is_missing(value) else f"{value:,.{decimals}f}"


def fmt_compact(value):
    """1234 -> 1.2K, 2500000 -> 2.5M. Small numbers keep their decimals."""
    if _is_missing(value):
        return "N/A"
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= limit:
            return f"{value / limit:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def fmt_amount(value, currency=""):
    """Format numeric amount cleanly without currency symbols."""
    if _is_missing(value):
        return "N/A"
    sign = "-" if value < 0 else ""
    mag = abs(value)
    if mag >= 1e6:
        return f"{sign}{fmt_compact(mag)}"
    core = fmt_number(mag, 0) if mag >= 1000 else fmt_compact(mag)
    return f"{sign}{core}"


def fmt_pct(value, decimals=0):
    return "N/A" if _is_missing(value) else f"{value:.{decimals}f}%"
