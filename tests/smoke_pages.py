"""Draws every page with a stand-in for Streamlit and Plotly, to catch crashes in our own code.

It does NOT check how the pages look. It needs only pandas, numpy and scikit-learn. Run:  python tests/smoke_pages.py
"""
import sys
import warnings
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HTML = []


class State(dict):
    __getattr__ = dict.get

    def setdefault(self, key, value=None):
        return dict.setdefault(self, key, value)


def make_streamlit():
    st = MagicMock(name="streamlit")
    st.session_state = State()
    st.markdown.side_effect = lambda text, **kw: HTML.append(text)
    st.columns.side_effect = lambda spec, **kw: [MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))]
    st.tabs.side_effect = lambda names: [MagicMock() for _ in names]
    st.radio.side_effect = lambda label, options, **kw: list(options)[0]
    st.segmented_control.side_effect = lambda label, options, default=None, **kw: default if default is not None else (list(options)[0] if options else None)
    st.slider.side_effect = lambda label, min_value=0, max_value=100, value=None, **kw: value if value is not None else min_value
    st.number_input.side_effect = lambda label, min_value=0.0, max_value=None, value=None, **kw: value if value is not None else (min_value if min_value is not None else 0.0)
    st.toggle.side_effect = lambda label, value=False, **kw: value
    st.checkbox.side_effect = lambda label, value=False, **kw: value
    st.multiselect.side_effect = lambda *a, **kw: []
    st.text_input.side_effect = lambda *a, **kw: ""
    st.text_area.side_effect = lambda *a, **kw: ""
    st.date_input.side_effect = lambda label, value=None, **kw: value
    st.selectbox.side_effect = lambda label, options, index=0, **kw: list(options)[index] if options else None
    st.form_submit_button.return_value = False
    st.button.return_value = False
    st.file_uploader.return_value = None
    return st


st = make_streamlit()
sys.modules["streamlit"] = st
for name in ("plotly", "plotly.express", "plotly.graph_objects"):
    sys.modules[name] = MagicMock()

from src.analysis.pipeline import filter_analysis, run_analysis  # noqa: E402
from src.db.connection import ConnectionStatus  # noqa: E402
from src.page_views.compare import show_compare  # noqa: E402
from src.page_views.data_check import show_data_check  # noqa: E402
from src.page_views.db_setup import show_db_setup  # noqa: E402
from src.page_views.feedback import show_feedback  # noqa: E402
from src.page_views.growth import show_growth  # noqa: E402
from src.page_views.overview import show_overview  # noqa: E402
from src.page_views.profit import show_profit  # noqa: E402
from src.page_views.recommendations import show_recommendations  # noqa: E402
from src.page_views.sales import show_sales  # noqa: E402
from src.page_views.sidebar import render_sidebar  # noqa: E402
from src.page_views.upload import show_upload_page  # noqa: E402
from src.ui.components import reset_panel_counter  # noqa: E402

PAGES = [
    show_overview,
    show_sales,
    show_profit,
    show_growth,
    show_feedback,
    show_recommendations,
    show_compare,
    show_data_check,
]


def draw(analysis, label):
    for page in PAGES:
        reset_panel_counter()
        page(analysis)
    st.session_state["analysis"] = analysis
    render_sidebar(analysis)
    print(f"ok  {label}")


sample = pd.read_csv(ROOT / "data" / "samples" / "sample_store.csv")
full = run_analysis(sample, "sample_store.csv")
draw(full, "full sample (sales, cost, reviews)")
draw(filter_analysis(full, categories=["Footwear"], regions=["North"]), "filtered by category and region")
draw(filter_analysis(full, start="2026-09-01", end="2026-09-10"), "very short date range")
draw(run_analysis(sample.drop(columns=["Unit Cost"]), "no_cost.csv"), "no cost column")
draw(run_analysis(sample.drop(columns=["Review Text", "Rating"]), "no_reviews.csv"), "no reviews")
draw(run_analysis(sample.drop(columns=["Order Date"]), "no_dates.csv"), "no dates")
draw(run_analysis(sample[["Product Name", "Unit Price"]], "price_only.csv"), "price only")
draw(run_analysis(sample[["Review Text", "Rating"]], "reviews_only.csv"), "reviews only")
draw(run_analysis(pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}), "nothing_useful.csv"), "no useful columns")
show_upload_page()
print("ok  home page")
show_db_setup(ConnectionStatus(ok=False, message="Test: database file cannot be opened", hint="Move the folder"))
print("ok  database problem page")

# ---- Accounts, PIN screens, saved datasets and the Recycle bin, against a real temporary database ----
import os  # noqa: E402
import tempfile  # noqa: E402

_tmp = tempfile.TemporaryDirectory()
os.environ["SMART_INSIGHTS_DB"] = str(Path(_tmp.name) / "smoke.db")
from src.db import auth  # noqa: E402
from src.db.connection import initialize_database  # noqa: E402
from src.db.repository import compute_dataframe_hash, delete_import, save_import_and_analysis  # noqa: E402
from src.page_views.auth import show_auth_page, show_recovery_screen  # noqa: E402
from src.page_views.workspace import show_workspace  # noqa: E402

assert initialize_database().ok
show_auth_page()
print("ok  create-first-account page")
_user, _code = auth.create_account("Smoke", "1234", business_name="Smoke Shop")
show_auth_page()
print("ok  sign-in page")
st.session_state["user_id"] = _user["user_id"]
st.session_state["username"] = "Smoke"
st.session_state["pending_recovery"] = _code
show_recovery_screen()
print("ok  recovery code page")
st.session_state.pop("pending_recovery")
st.session_state["db_status"] = ConnectionStatus(ok=True, message="ready")

for _name in ("first.csv", "second.csv"):
    _a = run_analysis(sample, _name)
    _id = save_import_and_analysis(sample, _a, "csv", compute_dataframe_hash(sample) + _name[:1])
show_upload_page()
print("ok  home page with saved datasets")
reset_panel_counter()
show_workspace()
print("ok  workspace (with datasets)")
st.session_state["ws_section"] = "Store & Profile"
show_workspace()
st.session_state["ws_section"] = "Data & Import"
print("ok  store & profile tab")
delete_import(_id, "1234")
reset_panel_counter()
show_workspace()
print("ok  workspace (with a dataset in the Recycle bin)")
reset_panel_counter()
st.session_state["analysis"] = run_analysis(sample, "first.csv", import_id=_id - 1)
render_sidebar(st.session_state["analysis"])
show_recommendations(st.session_state["analysis"])
print("ok  sidebar and tracked recommendations")
_tmp.cleanup()
print(f"{len(HTML)} HTML blocks produced, no crashes.")
