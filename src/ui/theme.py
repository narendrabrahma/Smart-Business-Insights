"""Dark Navy BI theme palette, Plotly styling, and stylesheet loader."""
from pathlib import Path

import streamlit as st

FONT = "Plus Jakarta Sans, Inter, Segoe UI, system-ui, -apple-system, sans-serif"

DARK_PALETTE = {
    "text": "#F8FAFC",
    "ink_soft": "#DBEAFE",
    "muted": "#9DBCE2",
    "line": "#28477B",
    "grid": "rgba(157, 188, 226, 0.14)",
    "primary": "#38BDF8",
    "accent": "#60A5FA",
    "colorway": [
        "#3B82F6",
        "#10B981",
        "#F59E0B",
        "#F43F5E",
        "#A855F7",
        "#06B6D4",
        "#F97316",
        "#EC4899",
        "#84CC16",
        "#EAB308",
    ],
    "up": "#34D399",
    "down": "#FB7185",
    "hover_bg": "#102342",
    "marker_line": "#102342",
    "area_fill": "rgba(56, 189, 248, 0.16)",
    "range_bg": "#162D54",
    "range_active": "#24477C",
}

LIGHT_PALETTE = DARK_PALETTE

# Backwards-compatible module constants
TEXT, MUTED, LINE = DARK_PALETTE["text"], DARK_PALETTE["muted"], DARK_PALETTE["line"]
GRID = DARK_PALETTE["grid"]
PRIMARY = DARK_PALETTE["primary"]
ACCENT = DARK_PALETTE["accent"]
COLORWAY = DARK_PALETTE["colorway"]
UP, DOWN = DARK_PALETTE["up"], DARK_PALETTE["down"]
SENTIMENT_COLORS = {"Positive": "#059669", "Neutral": "#64748B", "Negative": "#E11D48"}

CSS_PATH = Path(__file__).resolve().parents[2] / "assets" / "style.css"
CHART_CONFIG = {
    "displayModeBar": "hover",
    "displaylogo": False,
    "responsive": True,
    "modeBarButtonsToRemove": ["select2d", "lasso2d", "autoScale2d", "pan2d"],
    "toImageButtonOptions": {"format": "png", "filename": "smart_business_insights", "scale": 2},
}

_DARK_OVERRIDE_CSS = """
<style>
[data-testid="stAppViewContainer"],
[data-testid="stMain"],
section.main {
    background-color: #0B1220 !important;
    background-image: none !important;
    color: #F1F5F9 !important;
}
section[data-testid="stSidebar"] {
    background-color: #0E1628 !important;
    border-right: 1px solid #1D2D49 !important;
    color: #F1F5F9 !important;
}
[data-testid="stHeader"] {
    background: transparent !important;
    height: 0 !important;
    min-height: 0 !important;
    overflow: visible !important;
}
[data-testid="stAppDeployButton"],
[data-testid="stToolbarActions"],
[data-testid="stMainMenu"],
[data-testid="stDecoration"] {
    display: none !important;
}
[data-testid="stStatusWidget"] {
    opacity: 0 !important;
    pointer-events: none !important;
    position: fixed !important;
    top: -100px !important;
    width: 1px !important;
    height: 1px !important;
    overflow: hidden !important;
}
</style>
"""


def active_theme_mode() -> str:
    """Return the fixed application theme mode."""
    return "dark"


def get_palette() -> dict:
    return DARK_PALETTE


def load_css():
    if CSS_PATH.exists():
        st.markdown(f"<style>{CSS_PATH.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
    st.markdown(_DARK_OVERRIDE_CSS, unsafe_allow_html=True)


def style_figure(fig, height=360, legend=False, top=12):
    pal = get_palette()
    top_margin = max(top, 34) if legend else top
    fig.update_layout(
        height=height,
        margin=dict(l=6, r=12, t=top_margin, b=10),
        showlegend=legend,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=pal["colorway"],
        font=dict(family=FONT, size=12.5, color=pal["text"]),
        hovermode=fig.layout.hovermode or "closest",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1,
            title_text="",
            font=dict(size=11.5, color=pal["muted"]),
        ),
        hoverlabel=dict(
            font=dict(family=FONT, size=12.5, color=pal["text"]),
            bgcolor=pal["hover_bg"],
            bordercolor=pal["line"],
            align="left",
        ),
    )
    fig.update_xaxes(
        automargin=True,
        linecolor=pal["line"],
        tickfont=dict(color=pal["muted"], size=11.5),
        title_font=dict(color=pal["muted"], size=12),
    )
    fig.update_yaxes(
        automargin=True,
        linecolor=pal["line"],
        gridcolor=pal["grid"],
        tickfont=dict(color=pal["muted"], size=11.5),
        title_font=dict(color=pal["muted"], size=12),
    )
    return fig


def show_chart(fig, height=360, legend=False, top=12):
    fig = style_figure(fig, height, legend, top)
    try:
        st.plotly_chart(fig, config=CHART_CONFIG, theme=None)
    except TypeError:
        st.plotly_chart(fig, config=CHART_CONFIG)
