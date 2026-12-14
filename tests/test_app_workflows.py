"""End-to-end Streamlit AppTest checks for auth, dedicated recovery, Workspace landing, themes, and all pages."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analysis.pipeline import run_analysis  # noqa: E402
from src.db import auth  # noqa: E402
from src.db.connection import initialize_database  # noqa: E402
from src.db.context import use_user  # noqa: E402
from src.db.repository import compute_dataframe_hash, delete_import, save_import_and_analysis  # noqa: E402


class TestAppWorkflows(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("SMART_INSIGHTS_DB")
        os.environ["SMART_INSIGHTS_DB"] = str(Path(self._tmp.name) / "apptest.db")
        self.assertTrue(initialize_database().ok)
        self.user, self.recovery = auth.create_account("Tester", "1234", business_name="Tester Mart")

    def tearDown(self):
        if self._old_db is None:
            os.environ.pop("SMART_INSIGHTS_DB", None)
        else:
            os.environ["SMART_INSIGHTS_DB"] = self._old_db
        self._tmp.cleanup()

    def test_auth_screen_has_no_dropdowns_no_recover_pin_no_show_pin_no_theme_picker(self):
        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=15).run()
        self.assertFalse(at.exception)
        self.assertIsNone(at.session_state["user_id"])
        self.assertEqual(len(at.selectbox), 0)
        self.assertEqual(len(at.toggle), 0)
        self.assertNotIn("Recover PIN", [b.label for b in at.button])
        self.assertIn("Forgot password?", [b.label for b in at.button])
        self.assertNotIn("auth_theme_pick", [w.key for w in at.segmented_control])
        self.assertNotIn("Offline Business Intelligence", "\n".join(m.value for m in at.markdown))
        self.assertNotIn("Local PIN authentication", "\n".join(c.value for c in at.caption))
        self.assertEqual(at.text_input(key="signin_username").label, "Username")

    def test_forgot_password_recovery_and_sign_in_with_new_pin(self):
        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        self.assertFalse(at.exception)
        at.button(key="forgot_password_btn").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(at.session_state["auth_forgot_password"])
        self.assertEqual(len(at.selectbox), 0)

        # Invalid recovery code shows clear error
        at.text_input(key="recover_username").set_value("Tester")
        at.text_input(key="recover_code").set_value("ZZZZ-ZZZZ-ZZZZ")
        at.text_input(key="recover_pin").set_value("9999")
        at.text_input(key="recover_pin2").set_value("9999")
        at.button(key="FormSubmitter:forgot_password_form-Reset PIN").click().run()
        self.assertFalse(at.exception)
        self.assertGreater(len(at.error), 0)

        # Valid recovery code rotates recovery code and allows signing in with new PIN
        at.text_input(key="recover_username").set_value("Tester")
        at.text_input(key="recover_code").set_value(self.recovery)
        at.text_input(key="recover_pin").set_value("9999")
        at.text_input(key="recover_pin2").set_value("9999")
        at.button(key="FormSubmitter:forgot_password_form-Reset PIN").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(bool(at.session_state["recover_done_code"]))
        self.assertNotEqual(at.session_state["recover_done_code"], self.recovery)

        at.button(key="recover_return_login").click().run()
        self.assertFalse(at.exception)
        at.text_input(key="signin_pin").set_value("9999")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["user_id"], self.user["user_id"])
        self.assertEqual(at.session_state["nav_page"], "Workspace")

    def test_login_lands_directly_on_workspace_and_serial_switch_works(self):
        sample = pd.read_csv(ROOT / "data" / "samples" / "sample_store.csv")
        analysis_a = run_analysis(sample, "first.csv")
        analysis_b = run_analysis(sample.head(20), "second_deleted.csv")
        analysis_c = run_analysis(sample.tail(25), "third.csv")
        with use_user(self.user["user_id"]):
            id_a = save_import_and_analysis(sample, analysis_a, "csv", compute_dataframe_hash(sample))
            id_b = save_import_and_analysis(sample.head(20), analysis_b, "csv", compute_dataframe_hash(sample.head(20)))
            id_c = save_import_and_analysis(sample.tail(25), analysis_c, "csv", compute_dataframe_hash(sample.tail(25)))
            delete_import(id_b, "1234")

        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        self.assertFalse(at.exception)
        at.text_input(key="signin_username").set_value("tester")
        at.text_input(key="signin_pin").set_value("1234")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["user_id"], self.user["user_id"])
        self.assertEqual(at.session_state["nav_page"], "Workspace")

        switch = at.sidebar.selectbox(key="sidebar_ds_switch")
        self.assertEqual(list(switch.options), ["#1 · first.csv", "#2 · third.csv"])
        self.assertEqual(id_a, 1)
        self.assertEqual(id_c, 3)

        button_labels = [b.label for b in at.button]
        self.assertNotIn("Import sample store dataset into workspace", button_labels)
        self.assertNotIn("Save sample", button_labels)
        self.assertNotIn("side_theme_pick", [w.key for w in at.sidebar.segmented_control])
        self.assertNotIn("side_nav_Import data", [b.key for b in at.sidebar.button])
        self.assertNotIn("side_nav_Profile", [b.key for b in at.sidebar.button])
        self.assertNotIn("side_nav_Overview", [b.key for b in at.sidebar.button])
        self.assertIn("side_nav_Workspace", [b.key for b in at.sidebar.button])
        self.assertIn("top_nav_Overview", [b.key for b in at.button])
        self.assertIn("btn_profile_avatar", [b.key for b in at.button])
        self.assertNotIn("global_search", [t.key for t in at.text_input])

        # Clicking top-right profile circle routes directly to Workspace & profile
        at.button(key="top_nav_Overview").click().run()
        self.assertEqual(at.session_state["nav_page"], "Overview")
        at.button(key="btn_profile_avatar").click().run()
        self.assertEqual(at.session_state["nav_page"], "Workspace")

        for ws_tab in ("Data & Import", "Store & Profile", "Recycle bin & Backups"):
            at.session_state["ws_section"] = ws_tab
            at.run()
            self.assertFalse(at.exception, f"Exception in Workspace tab {ws_tab}: {at.exception}")
            ws_md = "\n".join(m.value for m in at.markdown)
            self.assertIn(">User<", ws_md)
            self.assertNotIn(">Owner<", ws_md)
            self.assertNotIn("Store category", ws_md)
            self.assertNotIn("Store category", [w.label for w in at.selectbox])

        for page_name in (
            "Overview",
            "Sales",
            "Profit",
            "Growth",
            "Feedback",
            "Recommendations",
            "Compare",
            "Data check",
            "Workspace",
        ):
            at.session_state["nav_page"] = page_name
            at.run()
            self.assertFalse(at.exception, f"Exception on {page_name}: {at.exception}")
            if page_name == "Recommendations":
                self.assertNotIn("rec_prio_flt", [w.key for w in at.segmented_control])
                self.assertNotIn("rec_area_flt", [w.key for w in at.segmented_control])
                self.assertNotIn("Issues by area", "\n".join(m.value for m in at.markdown))
            if page_name == "Compare":
                cmp_ctrl = [w for w in at.segmented_control if w.key == "cmp_preset"]
                if cmp_ctrl:
                    self.assertNotIn("Auto split", list(cmp_ctrl[0].options))

    def test_upload_rejects_mismatched_dataset_with_clear_message(self):
        from src.page_views.upload import _preview_validation

        bad_df = pd.DataFrame({"foo": [1, 2], "bar": ["x", "y"]})
        self.assertFalse(_preview_validation(bad_df, "random.csv"))
        good_df = pd.DataFrame({"Product": ["Shoes"], "Sales": [1500]})
        self.assertTrue(_preview_validation(good_df, "sales.csv"))

    def test_login_without_saved_datasets_lands_on_workspace_without_sample_demo(self):
        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        at.text_input(key="signin_username").set_value("Tester")
        at.text_input(key="signin_pin").set_value("1234")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["nav_page"], "Workspace")
        self.assertIsNone(at.session_state["analysis"])

    def test_create_account_and_continue_to_workspace(self):
        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        at.session_state["auth_mode"] = "Create account"
        at.run()
        self.assertNotIn("create_btype", [w.key for w in at.selectbox])
        self.assertNotIn("Store category", [w.label for w in at.selectbox])
        at.text_input(key="create_name").set_value("NewOwner")
        at.text_input(key="create_biz").set_value("New Mart")
        at.text_input(key="create_pin").set_value("5678")
        at.text_input(key="create_pin2").set_value("5678")
        at.button(key="FormSubmitter:create_form-Create account").click().run()
        self.assertFalse(at.exception)
        # Must remain signed out and display recovery code before routing to Sign in
        self.assertIsNone(at.session_state["user_id"])
        self.assertTrue(bool(at.session_state["created_recovery_code"]))

        at.checkbox(key="signup_recovery_saved").set_value(True).run()
        at.button(key="signup_go_signin").click().run()
        self.assertFalse(at.exception)
        self.assertIsNone(at.session_state["user_id"])
        self.assertEqual(at.session_state["auth_mode"], "Sign in")
        self.assertEqual(at.text_input(key="signin_username").value, "NewOwner")

        at.text_input(key="signin_pin").set_value("5678")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["username"], "NewOwner")
        self.assertEqual(at.session_state["nav_page"], "Workspace")

    def test_recommendations_flexible_comparison_modes_and_root_causes(self):
        from src.analysis.pipeline import run_analysis
        from src.analysis.recommendations import build_findings
        from src.analysis.sales_analysis import build_comparison_window

        # Sales-only dataset (no cost, no reviews) with clear product decline and returns
        df = pd.DataFrame({
            "Order Date": (
                ["2025-01-10"] * 12
                + ["2025-02-10"] * 12
                + ["2025-06-10"] * 6
                + ["2025-07-10"] * 6
            ),
            "Product": (
                ["Widget Pro"] * 10 + ["Cable"] * 2
                + ["Widget Pro"] * 10 + ["Cable"] * 2
                + ["Widget Pro"] * 2 + ["Cable"] * 4
                + ["Widget Pro"] * 1 + ["Cable"] * 5
            ),
            "Category": ["Electronics"] * 36,
            "Quantity": [2] * 24 + [-1, 2, 2, 2, 2, 2, -2, 2, 2, 2, 2, 2],
            "Price": [100] * 36,
        })
        analysis = run_analysis(df, "no_cost_sales.csv")

        win_half = build_comparison_window(analysis.df, mode="first_half")
        win_manual = build_comparison_window(
            analysis.df,
            mode="manual",
            prev_bounds=("2025-01-01", "2025-03-01"),
            cur_bounds=("2025-06-01", "2025-07-31"),
        )
        self.assertIsNotNone(win_half)
        self.assertEqual(win_half["label"], "first vs next half")
        self.assertIsNotNone(win_manual)

        findings = build_findings(analysis, comparison_win=win_half)
        self.assertTrue(len(findings) >= 2, "Expected growth/return root causes even without cost column")
        titles = " | ".join(f["title"] for f in findings)
        reasons = " | ".join(f["reason"] for f in findings)
        self.assertTrue("Widget Pro" in titles or "Overall sales" in titles)
        self.assertIn("Returns", titles)
        self.assertIn("orders dropped", reasons.lower())

        # Interactive AppTest verification across comparison modes on Recommendations page
        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        at.text_input(key="signin_username").set_value("Tester")
        at.text_input(key="signin_pin").set_value("1234")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        at.session_state["analysis"] = analysis
        at.session_state["nav_page"] = "Recommendations"
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any(w.key == "rec_cmp_mode" for w in at.segmented_control))

        for mode_val in ("first_half", "manual"):
            at.segmented_control(key="rec_cmp_mode").set_value(mode_val).run()
            self.assertFalse(at.exception, f"Exception on Recommendations mode {mode_val}: {at.exception}")

        # Verify Growth page uses the same First-half vs Next-half & Manual-dates controls
        at.session_state["nav_page"] = "Growth"
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any(w.key == "growth_cmp_mode" for w in at.segmented_control))
        for mode_val in ("first_half", "manual"):
            at.segmented_control(key="growth_cmp_mode").set_value(mode_val).run()
            self.assertFalse(at.exception, f"Exception on Growth mode {mode_val}: {at.exception}")

    def test_switch_from_created_session_dataset_back_to_uploaded_dataset(self):
        sample = pd.read_csv(ROOT / "data" / "samples" / "sample_store.csv")
        analysis_up = run_analysis(sample, "uploaded_store.csv")
        with use_user(self.user["user_id"]):
            up_id = save_import_and_analysis(sample, analysis_up, "csv", compute_dataframe_hash(sample))

        at = AppTest.from_file(str(ROOT / "index.py"), default_timeout=20).run()
        at.text_input(key="signin_username").set_value("Tester")
        at.text_input(key="signin_pin").set_value("1234")
        at.button(key="FormSubmitter:signin_form-Sign in to Workspace").click().run()
        self.assertFalse(at.exception)

        # Workspace should NOT show top Open Dashboard button
        self.assertNotIn("ws_top_overview", [b.key for b in at.button])

        # Load a created/manual session dataset (import_id=None)
        manual_df = pd.DataFrame({
            "Order Date": ["2026-12-10"],
            "Product": ["Manual Shirt"],
            "Quantity": [2],
            "Price": [500],
            "Sales": [1000],
        })
        at.session_state["analysis"] = run_analysis(manual_df, "Tester_manual_sales_entries.xlsx")
        at.session_state["active_source_mode"] = "manual_excel"
        at.session_state["analysis_version"] = 99
        at.session_state["nav_page"] = "Overview"
        at.run()
        self.assertFalse(at.exception)
        self.assertIsNone(at.session_state["analysis"].import_id)

        # Switch back from created session dataset to the uploaded dataset using sidebar_ds_switch
        sw = at.sidebar.selectbox(key="sidebar_ds_switch")
        self.assertEqual(len(sw.options), 2)
        at.sidebar.selectbox(key="sidebar_ds_switch").select(sw.options[1]).run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["analysis"].import_id, up_id)
        self.assertEqual(at.session_state["analysis"].filename, "uploaded_store.csv")


if __name__ == "__main__":
    unittest.main(verbosity=2)
