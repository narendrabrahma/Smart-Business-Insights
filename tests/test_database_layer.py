"""Tests for the local SQLite database, PIN accounts, Recycle bin and data isolation.

These run against a REAL temporary SQLite file (no mocks), so the SQL itself is exercised.
Run:  python tests/test_database_layer.py      (or: python -m pytest tests/test_database_layer.py)
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import pandas as pd

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analysis.pipeline import run_analysis  # noqa: E402
from src.db import auth  # noqa: E402
from src.db.auth import AccountError, AccountLocked, InvalidPin  # noqa: E402
from src.db.connection import database_file_bytes, get_connection, initialize_database  # noqa: E402
from src.db.context import NotSignedIn, use_user  # noqa: E402
from src.db.repository import (  # noqa: E402
    clear_all_business_data,
    compute_dataframe_hash,
    delete_import,
    empty_recycle_bin,
    export_all_business_data,
    find_import_by_hash,
    get_active_business_profile,
    get_database_stats,
    get_import,
    get_import_comparison_metrics,
    list_deleted_imports,
    list_imports,
    list_recommendations,
    load_import_dataset,
    purge_import,
    restore_business_data,
    restore_import,
    save_business_profile,
    save_import_and_analysis,
    update_recommendation_status,
)

SAMPLE = pd.read_csv(ROOT / "data" / "samples" / "sample_store.csv")


def analyse(df=None, name="sample_store.csv"):
    df = SAMPLE if df is None else df
    return run_analysis(df, name), df


class DbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("SMART_INSIGHTS_DB")
        os.environ["SMART_INSIGHTS_DB"] = str(Path(self._tmp.name) / "test.db")
        self.assertTrue(initialize_database().ok)
        self.alice, self.alice_code = auth.create_account("Alice", "1234", business_name="Alice Shop")
        self.bob, self.bob_code = auth.create_account("Bob", "9876")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("SMART_INSIGHTS_DB", None)
        else:
            os.environ["SMART_INSIGHTS_DB"] = self._old
        self._tmp.cleanup()

    def save_sample(self, user=None, df=None, name="sample_store.csv"):
        user = user or self.alice
        analysis, data = analyse(df, name)
        with use_user(user["user_id"]):
            return save_import_and_analysis(data, analysis, "csv", compute_dataframe_hash(data)), analysis, data

    def count(self, table):
        conn = get_connection()
        try:
            return conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
        finally:
            conn.close()


class TestSetup(DbCase):
    def test_initialize_is_repeatable_and_creates_tables(self):
        self.assertTrue(initialize_database().ok)
        conn = get_connection()
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        for table in ("users", "business_profile", "data_imports", "sales_records", "customer_reviews",
                      "analysis_snapshots", "recommendations"):
            self.assertIn(table, names)

    def test_reading_never_creates_a_stray_database_file(self):
        os.environ["SMART_INSIGHTS_DB"] = str(Path(self._tmp.name) / "never_created.db")
        with self.assertRaises(sqlite3.OperationalError):
            get_connection()
        with self.assertRaises(sqlite3.OperationalError):
            list_imports()  # nobody is signed in AND the file does not exist: still no file appears
        self.assertFalse((Path(self._tmp.name) / "never_created.db").exists())

    def test_unwritable_location_gives_clear_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "afile"
            blocker.write_text("x")
            os.environ["SMART_INSIGHTS_DB"] = str(blocker / "sub" / "x.db")
            status = initialize_database()
        self.assertFalse(status.ok)
        self.assertTrue(status.message and status.hint)

    def test_database_file_download_is_a_valid_sqlite_file(self):
        data = database_file_bytes()
        self.assertTrue(data.startswith(b"SQLite format 3"))
        copy = Path(self._tmp.name) / "copy.db"
        copy.write_bytes(data)
        conn = sqlite3.connect(copy)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 2)
        conn.close()


class TestAccounts(DbCase):
    def test_pin_is_never_stored_in_plain_text(self):
        conn = get_connection()
        row = conn.execute("SELECT * FROM users WHERE username='Alice'").fetchone()
        conn.close()
        blob = json.dumps(row)
        self.assertNotIn("1234", row["pin_hash"])
        self.assertNotIn(self.alice_code.replace("-", ""), blob.replace("-", ""))
        self.assertEqual(len(row["pin_hash"]), 64)

    def test_create_account_rules(self):
        with self.assertRaises(AccountError):
            auth.create_account("alice", "5555")  # same name, any case
        for bad in ("12", "123456789", "12a4", "", "    "):
            with self.assertRaises(InvalidPin):
                auth.create_account("Carol", bad)
        with self.assertRaises(AccountError):
            auth.create_account("!", "1234")
        self.assertEqual([a["username"] for a in auth.list_accounts()], ["Alice", "Bob"])

    def test_login_right_and_wrong_pin(self):
        self.assertEqual(auth.login(self.alice["user_id"], "1234")["username"], "Alice")
        with self.assertRaises(InvalidPin) as ctx:
            auth.login(self.alice["user_id"], "0000")
        self.assertIn("4 attempt", str(ctx.exception))
        self.assertEqual(auth.login(self.alice["user_id"], "1234")["username"], "Alice")  # counter reset

    def test_lockout_after_five_wrong_pins_then_expires(self):
        uid = self.alice["user_id"]
        for _ in range(4):
            with self.assertRaises(InvalidPin):
                auth.login(uid, "0000")
        with self.assertRaises(AccountLocked):
            auth.login(uid, "0000")
        with self.assertRaises(AccountLocked):  # even the RIGHT pin is refused while locked
            auth.login(uid, "1234")
        real = auth.time.time()
        with patch("src.db.auth.time.time", return_value=real + auth.LOCK_SECONDS + 5):
            self.assertEqual(auth.login(uid, "1234")["username"], "Alice")
        # the other account is unaffected
        self.assertEqual(auth.login(self.bob["user_id"], "9876")["username"], "Bob")

    def test_change_pin(self):
        uid = self.alice["user_id"]
        with self.assertRaises(InvalidPin):
            auth.change_pin(uid, "0000", "4321")
        auth.change_pin(uid, "1234", "4321")
        with self.assertRaises(InvalidPin):
            auth.login(uid, "1234")
        self.assertEqual(auth.login(uid, "4321")["username"], "Alice")

    def test_recovery_code_resets_pin_once_and_rotates(self):
        uid = self.alice["user_id"]
        with self.assertRaises(InvalidPin):
            auth.reset_pin_with_recovery(uid, "AAAA-BBBB-CCCC", "7777")
        new_code = auth.reset_pin_with_recovery(uid, self.alice_code.lower().replace("-", " "), "7777")
        self.assertNotEqual(new_code, self.alice_code)
        self.assertEqual(auth.login(uid, "7777")["username"], "Alice")
        with self.assertRaises(InvalidPin):  # old code is dead
            auth.reset_pin_with_recovery(uid, self.alice_code, "8888")

    def test_recovery_guessing_is_rate_limited_too(self):
        uid = self.alice["user_id"]
        with self.assertRaises(InvalidPin):
            auth.reset_pin_with_recovery(uid, "AAAA-BBBB-CCCC", "7777")
        for _ in range(3):
            with self.assertRaises(InvalidPin):
                auth.reset_pin_with_recovery(uid, "AAAA-BBBB-CCCD", "7777")
        with self.assertRaises(AccountLocked):
            auth.reset_pin_with_recovery(uid, "AAAA-BBBB-CCCE", "7777")


class TestSaveAndLoad(DbCase):
    def test_save_then_reopen_gives_same_data(self):
        import_id, analysis, data = self.save_sample()
        with use_user(self.alice["user_id"]):
            rows = list_imports()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["import_id"], import_id)
            self.assertEqual(rows[0]["import_status"], "completed")
            self.assertEqual(rows[0]["imported_rows"], len(data))
            self.assertEqual(rows[0]["file_name"], "sample_store.csv")
            self.assertGreater(rows[0]["sales_row_count"], 0)
            reloaded, imp = load_import_dataset(import_id)
        self.assertEqual(len(reloaded), len(data))
        self.assertEqual(list(reloaded.columns), list(data.columns))
        again = run_analysis(reloaded, "sample_store.csv", import_id=import_id)
        self.assertAlmostEqual(float(again.df["_revenue"].sum()), float(analysis.df["_revenue"].sum()), places=2)
        self.assertEqual(len(again.reviews), len(analysis.reviews))

    def test_duplicate_detection(self):
        _, _, data = self.save_sample()
        with use_user(self.alice["user_id"]):
            self.assertIsNotNone(find_import_by_hash(compute_dataframe_hash(data)))
            self.assertIsNone(find_import_by_hash("0" * 64))
        with use_user(self.bob["user_id"]):
            self.assertIsNone(find_import_by_hash(compute_dataframe_hash(data)))

    def test_reviews_only_file_round_trips(self):
        reviews_only = SAMPLE[["Review Text", "Rating"]]
        import_id, analysis, data = self.save_sample(df=reviews_only, name="reviews.csv")
        with use_user(self.alice["user_id"]):
            self.assertEqual(list_imports()[0]["dataset_type"], "reviews")
            df, _ = load_import_dataset(import_id)
        # Rows with no review text are not reviews, so only the 1,689 real reviews are stored and reopened.
        self.assertEqual(len(df), len(analysis.reviews))
        self.assertLess(len(df), len(data))

    def test_failed_save_leaves_nothing_behind(self):
        analysis, data = analyse()
        with use_user(self.alice["user_id"]):
            with patch("src.db.repository._to_json_str", side_effect=[RuntimeError("boom")]):
                with self.assertRaises(RuntimeError):
                    save_import_and_analysis(data, analysis, "csv", "f" * 64)
            self.assertEqual(list_imports(), [])
        self.assertEqual(self.count("data_imports"), 0)
        self.assertEqual(self.count("sales_records"), 0)

    def test_comparison_metrics_match_pandas(self):
        import_id, analysis, _ = self.save_sample()
        with use_user(self.alice["user_id"]):
            m = get_import_comparison_metrics(import_id)
        self.assertAlmostEqual(m["sales"]["total_revenue"], float(analysis.df["_revenue"].sum()), places=1)
        self.assertEqual(m["sales"]["row_count"], len(analysis.df))
        self.assertEqual(m["reviews"]["total"], len(analysis.reviews))
        self.assertTrue(m["by_product"] and m["by_category"])

    def test_business_profile_per_account(self):
        with use_user(self.alice["user_id"]):
            self.assertEqual(get_active_business_profile()["business_name"], "Alice Shop")
            save_business_profile("Alice & Co", "Other", "$", "Pune")
            p = get_active_business_profile()
            self.assertEqual((p["business_name"], p["currency"], p["location"]), ("Alice & Co", "$", "Pune"))
        with use_user(self.bob["user_id"]):
            self.assertEqual(get_active_business_profile()["business_name"], "Bob's Store")

    def test_nobody_signed_in(self):
        self.assertIsNone(get_active_business_profile())
        with self.assertRaises(NotSignedIn):
            list_imports()


class TestRecommendations(DbCase):
    def test_list_and_update_status(self):
        import_id, analysis, _ = self.save_sample()
        with use_user(self.alice["user_id"]):
            recs = list_recommendations(import_id=import_id)
            self.assertEqual(len(recs), len(analysis.findings))
            if not recs:
                self.skipTest("sample produced no findings")
            order = {"High": 0, "Medium": 1, "Low": 2}
            self.assertEqual([order[r["priority"]] for r in recs], sorted(order[r["priority"]] for r in recs))
            rid = recs[0]["recommendation_id"]
            self.assertTrue(update_recommendation_status(rid, "Implemented", "done"))
            row = [r for r in list_recommendations(import_id=import_id) if r["recommendation_id"] == rid][0]
            self.assertEqual((row["status"], row["owner_notes"]), ("Implemented", "done"))
            self.assertTrue(row["implemented_at"])
            update_recommendation_status(rid, "Pending")
            row = [r for r in list_recommendations(import_id=import_id) if r["recommendation_id"] == rid][0]
            self.assertIsNone(row["implemented_at"])
            with self.assertRaises(ValueError):
                update_recommendation_status(rid, "Nonsense")
        with use_user(self.bob["user_id"]):
            self.assertFalse(update_recommendation_status(rid, "Dismissed"))  # not Bob's


class TestIsolation(DbCase):
    def test_other_account_cannot_see_open_or_touch_my_data(self):
        import_id, _, data = self.save_sample()
        with use_user(self.bob["user_id"]):
            self.assertEqual(list_imports(), [])
            self.assertIsNone(get_import(import_id))
            with self.assertRaises(ValueError):
                load_import_dataset(import_id)
            with self.assertRaises(ValueError):
                get_import_comparison_metrics(import_id)
            self.assertFalse(delete_import(import_id, "9876"))
            self.assertEqual(list_recommendations(), [])
            self.assertEqual(get_database_stats()["imports"], 0)
        with use_user(self.alice["user_id"]):
            self.assertEqual(len(list_imports()), 1)  # still there, untouched


class TestPinProtectedDelete(DbCase):
    def test_delete_needs_the_right_pin_and_goes_to_recycle_bin(self):
        import_id, _, data = self.save_sample()
        with use_user(self.alice["user_id"]):
            with self.assertRaises(InvalidPin):
                delete_import(import_id, "")
            with self.assertRaises(InvalidPin):
                delete_import(import_id, "0000")
            self.assertEqual(len(list_imports()), 1)  # wrong PIN deleted nothing

            self.assertTrue(delete_import(import_id, "1234"))
            self.assertEqual(list_imports(), [])
            self.assertEqual([d["import_id"] for d in list_deleted_imports()], [import_id])
            self.assertIsNone(find_import_by_hash(compute_dataframe_hash(data)))
            with self.assertRaises(ValueError):
                load_import_dataset(import_id)
            self.assertEqual(list_recommendations(), [])
            self.assertEqual(get_database_stats()["recycle_bin"], 1)
            self.assertFalse(delete_import(import_id, "1234"))  # already in the bin
        self.assertGreater(self.count("sales_records"), 0)  # rows are still on disk, recoverable

    def test_restore_brings_everything_back_without_a_pin(self):
        import_id, _, _ = self.save_sample()
        with use_user(self.alice["user_id"]):
            delete_import(import_id, "1234")
            self.assertTrue(restore_import(import_id))
            self.assertFalse(restore_import(import_id))  # nothing left to restore
            self.assertEqual(len(list_imports()), 1)
            self.assertEqual(list_deleted_imports(), [])
            df, _ = load_import_dataset(import_id)
            self.assertGreater(len(df), 0)
        with use_user(self.bob["user_id"]):
            self.assertFalse(restore_import(import_id))

    def test_purge_needs_pin_and_only_works_from_the_bin(self):
        import_id, _, _ = self.save_sample()
        with use_user(self.alice["user_id"]):
            with self.assertRaises(InvalidPin):
                purge_import(import_id, "0000")
            self.assertFalse(purge_import(import_id, "1234"))  # still active, so refused
            delete_import(import_id, "1234")
            with self.assertRaises(InvalidPin):
                purge_import(import_id, "0000")
            self.assertEqual(len(list_deleted_imports()), 1)
            self.assertTrue(purge_import(import_id, "1234"))
        for table in ("data_imports", "sales_records", "customer_reviews", "analysis_snapshots", "recommendations"):
            self.assertEqual(self.count(table), 0, table)

    def test_empty_recycle_bin_and_clear_all(self):
        self.save_sample()
        self.save_sample(df=SAMPLE.head(40), name="small.csv")
        with use_user(self.alice["user_id"]):
            with self.assertRaises(InvalidPin):
                clear_all_business_data("0000")
            self.assertEqual(clear_all_business_data("1234"), 2)
            self.assertEqual(list_imports(), [])
            self.assertEqual(len(list_deleted_imports()), 2)
            with self.assertRaises(InvalidPin):
                empty_recycle_bin("0000")
            self.assertEqual(empty_recycle_bin("1234"), 2)
            self.assertEqual(list_deleted_imports(), [])
            self.assertEqual(get_active_business_profile()["business_name"], "Alice Shop")  # profile kept
        self.assertEqual(self.count("sales_records"), 0)

    def test_locked_account_cannot_delete(self):
        import_id, _, _ = self.save_sample()
        with use_user(self.alice["user_id"]):
            for _ in range(4):
                with self.assertRaises(InvalidPin):
                    delete_import(import_id, "0000")
            with self.assertRaises(AccountLocked):
                delete_import(import_id, "0000")
            with self.assertRaises(AccountLocked):
                delete_import(import_id, "1234")
            self.assertEqual(len(list_imports()), 1)


class TestBackupRestore(DbCase):
    def test_export_is_json_and_restore_round_trips_into_another_account(self):
        import_id, analysis, data = self.save_sample()
        with use_user(self.alice["user_id"]):
            payload = export_all_business_data()
        payload = json.loads(json.dumps(payload))  # must survive a trip through a .json file
        self.assertEqual(len(payload["data_imports"]), 1)
        with use_user(self.bob["user_id"]):
            result = restore_business_data(payload)
            self.assertEqual(result["imports"], 1)
            self.assertEqual(result["sales_records"], len(data))
            rows = list_imports()
            self.assertEqual(len(rows), 1)
            df, _ = load_import_dataset(rows[0]["import_id"])
            self.assertEqual(len(df), len(data))
            self.assertEqual(len(list_recommendations()), len(analysis.findings))
            self.assertEqual(get_database_stats()["customer_reviews"], len(analysis.reviews))

    def test_restore_with_replace_needs_pin_and_keeps_old_data_in_bin(self):
        self.save_sample()
        with use_user(self.alice["user_id"]):
            payload = json.loads(json.dumps(export_all_business_data()))
            with self.assertRaises(InvalidPin):
                restore_business_data(payload, replace_existing=True)
            with self.assertRaises(InvalidPin):
                restore_business_data(payload, replace_existing=True, pin="0000")
            self.assertEqual(len(list_imports()), 1)
            restore_business_data(payload, replace_existing=True, pin="1234")
            self.assertEqual(len(list_imports()), 1)
            self.assertEqual(len(list_deleted_imports()), 1)

    def test_bad_backup_is_rejected(self):
        with use_user(self.alice["user_id"]):
            with self.assertRaises(ValueError):
                restore_business_data({"hello": "world"})
            with self.assertRaises(ValueError):
                restore_business_data([])


class TestDeleteAccount(DbCase):
    def test_account_deletion_needs_pin_and_removes_everything_it_owned(self):
        self.save_sample()
        self.save_sample(user=self.bob)
        with self.assertRaises(InvalidPin):
            auth.delete_account(self.alice["user_id"], "0000")
        auth.delete_account(self.alice["user_id"], "1234")
        self.assertEqual([a["username"] for a in auth.list_accounts()], ["Bob"])
        self.assertEqual(self.count("business_profile"), 1)
        with use_user(self.bob["user_id"]):
            self.assertEqual(len(list_imports()), 1)  # Bob's data survives
            self.assertEqual(get_database_stats()["sales_records"], len(SAMPLE))


if __name__ == "__main__":
    unittest.main(verbosity=2)
