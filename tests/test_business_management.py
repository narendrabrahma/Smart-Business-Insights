"""Comprehensive unit and integration tests for Smart Business Insights v2 management, Option C import, live refresh, and verified backup/restore."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analysis.pipeline import filter_analysis, run_analysis  # noqa: E402
from src.db import auth  # noqa: E402
from src.db.auth import InvalidPin  # noqa: E402
from src.db.backup import (  # noqa: E402
    create_database_snapshot,
    create_verified_json_backup,
    restore_json_with_safety,
    restore_sqlite_with_safety,
    verify_json_backup,
    verify_sqlite_backup,
)
from src.db.config import load_db_config  # noqa: E402
from src.db.connection import get_connection, initialize_database  # noqa: E402
from src.db.context import use_user  # noqa: E402
from src.db.datasets import (  # noqa: E402
    archive_dataset,
    create_dataset,
    delete_dataset_permanently,
    list_dataset_history,
    list_datasets,
    load_continuous_ledger_dataframe,
    preview_date_range_change,
    restore_dataset,
    suggest_period_dates,
    update_dataset,
)
from src.db.importer import (  # noqa: E402
    apply_column_mapping,
    apply_import_plan,
    list_import_history,
    preview_import_plan,
    rollback_import,
    suggest_column_mapping,
)
from src.db.records import (  # noqa: E402
    create_expense,
    create_manual_invoice,
    create_manual_review,
    get_sales_record,
    list_activity_history,
    list_products,
    list_record_history,
    search_sales_records,
    set_sales_record_status,
    update_sales_record,
    upsert_customer,
    upsert_product,
)


class BusinessManagementCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("SMART_INSIGHTS_DB")
        self.db_path = Path(self._tmp.name) / "sbi_v2_test.db"
        os.environ["SMART_INSIGHTS_DB"] = str(self.db_path)
        status = initialize_database()
        self.assertTrue(status.ok)
        self.user, self.recovery = auth.create_account("OwnerOne", "1234", business_name="Metro Retail")
        self.uid = self.user["user_id"]
        self.cfg = load_db_config()

    def tearDown(self):
        if self._old_db is None:
            os.environ.pop("SMART_INSIGHTS_DB", None)
        else:
            os.environ["SMART_INSIGHTS_DB"] = self._old_db
        self._tmp.cleanup()

    def test_overlapping_datasets_periods_and_pin_enforcement(self):
        with use_user(self.uid):
            for preset in ("daily", "weekly", "monthly", "yearly", "custom"):
                s, e, _ = suggest_period_dates(preset)
                self.assertLessEqual(s, e)

            # Wrong PIN cannot create dataset
            with self.assertRaises(InvalidPin):
                create_dataset("Bad PIN", "2026-12-01", "2026-12-31", "9999", config=self.cfg)

            # Create overlapping datasets: Dec 1-31, Dec 10-15, Full Year 2026
            ds_dec = create_dataset("December Sales", "2026-12-01", "2026-12-31", "1234", dataset_type="sales", period_preset="monthly", config=self.cfg)
            ds_mid = create_dataset("Mid-Dec Promo", "2026-12-10", "2026-12-15", "1234", dataset_type="sales", period_preset="custom", config=self.cfg)
            ds_yr = create_dataset("Annual 2026", "2026-01-01", "2026-12-31", "1234", dataset_type="all", period_preset="yearly", config=self.cfg)

            # Single manual sale on 2026-12-10 (distinct transaction date vs entry date)
            ids = create_manual_invoice(
                transaction_date="2026-12-10",
                lines=[
                    {"product_name": "Widget A", "category": "Hardware", "quantity": 2, "unit_price": 500.0, "unit_cost": 300.0, "discount": 50.0},
                ],
                customer_id="C-101",
                payment_method="UPI",
                order_id="INV-1001",
                config=self.cfg,
            )
            self.assertEqual(len(ids), 1)

            # Sale exists ONCE in SQLite even though all 3 overlapping datasets show it
            conn = get_connection(self.cfg)
            row_count = conn.execute("SELECT COUNT(*) AS c FROM sales_records").fetchone()["c"]
            conn.close()
            self.assertEqual(row_count, 1)

            df_dec, _ = load_continuous_ledger_dataframe(ds_dec["dataset_id"], config=self.cfg)
            df_mid, _ = load_continuous_ledger_dataframe(ds_mid["dataset_id"], config=self.cfg)
            df_yr, _ = load_continuous_ledger_dataframe(ds_yr["dataset_id"], config=self.cfg)
            self.assertEqual(len(df_dec), 1)
            self.assertEqual(len(df_mid), 1)
            self.assertEqual(len(df_yr), 1)

            # Shorten ds_mid to Dec 12-15 -> warns that 1 transaction moves outside range, WITHOUT deleting it!
            preview = preview_date_range_change(ds_mid["dataset_id"], "2026-12-12", "2026-12-15", config=self.cfg)
            self.assertEqual(preview["records_outside_new_range"], 1)

            update_dataset(ds_mid["dataset_id"], "1234", name="Late Mid-Dec", start_date="2026-12-12", end_date="2026-12-15", config=self.cfg)
            df_mid_after, _ = load_continuous_ledger_dataframe(ds_mid["dataset_id"], config=self.cfg)
            df_dec_still, _ = load_continuous_ledger_dataframe(ds_dec["dataset_id"], config=self.cfg)
            self.assertEqual(len(df_mid_after), 0)
            self.assertEqual(len(df_dec_still), 1)  # Transaction never deleted or date-mutated!

            # Archive, restore, and protected permanent delete (must be archived first)
            with self.assertRaises(ValueError):
                delete_dataset_permanently(ds_mid["dataset_id"], "1234", config=self.cfg)
            archive_dataset(ds_mid["dataset_id"], "1234", config=self.cfg)
            self.assertEqual(len(list_datasets("archived", config=self.cfg)), 1)
            restore_dataset(ds_mid["dataset_id"], config=self.cfg)
            self.assertEqual(len(list_datasets("active", config=self.cfg)), 3)
            self.assertGreaterEqual(len(list_dataset_history(ds_mid["dataset_id"], config=self.cfg)), 3)

    def test_manual_invoice_catalog_price_isolation_and_record_editing_live_refresh(self):
        with use_user(self.uid):
            upsert_product("Coffee Mug", 250.0, sku="SKU-1", category="Home", unit_cost=120.0, config=self.cfg)
            upsert_customer("Asha Rao", customer_code="CUST-9", region="West", config=self.cfg)

            ids = create_manual_invoice(
                transaction_date="2026-12-05",
                lines=[
                    {"product_name": "Coffee Mug", "category": "Home", "quantity": 2, "unit_price": 250.0, "unit_cost": 120.0},
                    {"product_name": "Coaster Set", "category": "Home", "quantity": 1, "unit_price": 150.0, "unit_cost": 70.0},
                ],
                order_id="ORD-501",
                customer_id="Asha Rao",
                config=self.cfg,
            )
            self.assertEqual(len(ids), 2)
            rid = ids[0]

            # Update catalog price later — historical record MUST stay at 250.0
            upsert_product("Coffee Mug", 399.0, sku="SKU-1", category="Home", unit_cost=150.0, config=self.cfg)
            rec = get_sales_record(rid, config=self.cfg)
            self.assertEqual(rec["unit_price"], 250.0)
            self.assertEqual(rec["revenue"], 500.0)
            prods = list_products(config=self.cfg)
            self.assertEqual(prods[0]["current_price"], 399.0)

            # Log expense and review
            create_expense(expense_date="2026-12-06", category="Rent", title="Shop Rent", amount=200.0, config=self.cfg)
            create_manual_review(
                review_date="2026-12-05",
                product_name="Coffee Mug",
                review_text="Great sturdy mug!",
                rating=5.0,
                config=self.cfg,
            )

            # Verify manual entries export cleanly to a valid .xlsx workbook via openpyxl
            manual_rows, _ = search_sales_records(source_filter="manual", status_filter="active", config=self.cfg)
            self.assertEqual(len(manual_rows), 2)
            xlsx_buf = io.BytesIO()
            pd.DataFrame([
                {
                    "Order Date": r["transaction_date"],
                    "Order ID": r["order_id"],
                    "Product": r["product_name"],
                    "Quantity": r["quantity"],
                    "Unit Price": r["unit_price"],
                    "Sales": r["revenue"],
                }
                for r in manual_rows
            ]).to_excel(xlsx_buf, index=False, engine="openpyxl")
            reloaded_xlsx = pd.read_excel(io.BytesIO(xlsx_buf.getvalue()))
            self.assertEqual(len(reloaded_xlsx), 2)
            self.assertAlmostEqual(float(reloaded_xlsx["Sales"].sum()), 650.0)

            # Live analytics before edit: sales = 500 + 150 = 650, expenses = 200
            df1, meta1 = load_continuous_ledger_dataframe(config=self.cfg)
            a1 = run_analysis(df1, "All Records")
            self.assertAlmostEqual(a1.df["_revenue"].sum(), 650.0)
            self.assertTrue(a1.meta["has_profit"])
            self.assertAlmostEqual(meta1["total_expenses"], 200.0)

            # Cost column name must avoid double-multiplying unit cost by quantity
            self.assertEqual(a1.meta["cost_basis"], "per row")
            # Coffee Mug profit = 500 - 240 = 260; Coaster = 150 - 70 = 80 -> 340
            self.assertAlmostEqual(a1.df["_profit"].sum(), 340.0)

            # Edit Coffee Mug quantity from 2 to 4 in place -> record_id preserved, sales=1000, record_history logged
            upd = update_sales_record(
                rid,
                transaction_date="2026-12-05",
                product_name="Coffee Mug",
                category="Home",
                order_id="ORD-501",
                customer_id="Asha Rao",
                quantity=4,
                unit_price=250.0,
                revenue=1000.0,
                cost=480.0,
                config=self.cfg,
            )
            self.assertEqual(upd["record_id"], rid)
            hist = list_record_history("sale", rid, config=self.cfg)
            self.assertGreaterEqual(len(hist), 2)
            self.assertEqual(hist[0]["action"], "edit")

            # Live refresh after edit -> total revenue becomes 1150
            df2, _ = load_continuous_ledger_dataframe(config=self.cfg)
            a2 = run_analysis(df2, "All Records")
            self.assertAlmostEqual(a2.df["_revenue"].sum(), 1150.0)

            # Monthly vs All-time slice via filter_analysis
            m_view = filter_analysis(a2, start="2026-12-01", end="2026-12-31")
            self.assertAlmostEqual(m_view.df["_revenue"].sum(), 1150.0)
            empty_view = filter_analysis(a2, start="2026-11-01", end="2026-11-30")
            self.assertEqual(len(empty_view.df), 0)

            # Archive record excludes from active analytics, restore brings it back
            set_sales_record_status(rid, "archived", config=self.cfg)
            df_arch, meta_arch = load_continuous_ledger_dataframe(config=self.cfg)
            self.assertEqual(meta_arch["sales_count"], 1)
            self.assertAlmostEqual(float(df_arch["Sales"].dropna().sum()), 150.0)
            # Also verify profit & expense filtering on empty/archived views
            a_with_exp = run_analysis(df_arch, "All Records")
            a_with_exp.expenses_df = meta_arch["expenses_df"]
            a_with_exp.total_expenses = meta_arch["total_expenses"]
            sliced = filter_analysis(a_with_exp, start="2026-12-01", end="2026-12-31")
            self.assertAlmostEqual(sliced.total_expenses, 200.0)
            set_sales_record_status(rid, "active", config=self.cfg)
            rows_found, total = search_sales_records(search="Coffee", config=self.cfg)
            self.assertEqual(total, 1)

    def test_option_c_csv_and_excel_import_modes_conflicts_and_rollback(self):
        with use_user(self.uid):
            raw_df = pd.DataFrame([
                {"Txn Date": "2026-12-01", "Invoice": "INV-1", "Item": "Phone Case", "Cat": "Accessories", "Qty": 2, "Unit Price": 300.0, "Sales": 600.0, "Total Cost": 200.0, "Buyer": "Ravi"},
                {"Txn Date": "2026-12-02", "Invoice": "INV-2", "Item": "USB Cable", "Cat": "Accessories", "Qty": 3, "Unit Price": 150.0, "Sales": 450.0, "Total Cost": 150.0, "Buyer": "Meera"},
                {"Txn Date": "bad-date", "Invoice": "INV-3", "Item": "Broken Row", "Cat": "Accessories", "Qty": -1, "Unit Price": 100.0, "Sales": 100.0, "Total Cost": 50.0, "Buyer": "X"},
            ])
            mapping = suggest_column_mapping(raw_df)
            # Manual column mapping overrides for custom headers ("Txn Date", "Cat", "Buyer")
            mapping["date"] = "Txn Date"
            mapping["category"] = "Cat"
            mapping["customer"] = "Buyer"
            valid_df, invalid_df, counts = apply_column_mapping(raw_df, mapping)
            self.assertEqual(len(valid_df), 2)
            self.assertEqual(len(invalid_df), 1)

            # 1. Append valid CSV rows
            plan1 = preview_import_plan(raw_df, mapping, mode="append", config=self.cfg)
            self.assertEqual(plan1["to_add_count"], 2)
            res1 = apply_import_plan(raw_df, "sales_dec.csv", "csv", mapping, mode="append", config=self.cfg)
            self.assertEqual(res1["added"], 2)

            # 2. Manually edit INV-1 in Record Manager
            rows, _ = search_sales_records(search="INV-1", config=self.cfg)
            rid1 = rows[0]["record_id"]
            update_sales_record(
                rid1,
                transaction_date="2026-12-01",
                product_name="Phone Case",
                category="Accessories",
                order_id="INV-1",
                customer_id="Ravi",
                quantity=2,
                unit_price=300.0,
                revenue=777.0,
                cost=200.0,
                config=self.cfg,
            )

            # 3. Excel (.xlsx) Update import touches INV-1 and INV-2 -> skips INV-1 under skip_edited conflict policy
            xlsx_df = pd.DataFrame([
                {"order_date": "2026-12-01", "order_id": "INV-1", "product_name": "Phone Case", "category": "Accessories", "quantity": 2, "unit_price": 300.0, "sales": 620.0, "total_cost": 200.0, "customer_name": "Ravi"},
                {"order_date": "2026-12-02", "order_id": "INV-2", "product_name": "USB Cable", "category": "Accessories", "quantity": 4, "unit_price": 150.0, "sales": 600.0, "total_cost": 200.0, "customer_name": "Meera"},
            ])
            buf = io.BytesIO()
            xlsx_df.to_excel(buf, index=False)
            read_xlsx = pd.read_excel(io.BytesIO(buf.getvalue()))
            m2 = suggest_column_mapping(read_xlsx)
            plan2 = preview_import_plan(read_xlsx, m2, mode="update", config=self.cfg)
            self.assertEqual(plan2["to_update_count"], 1)  # 2 matched, 1 skipped because manually edited
            self.assertEqual(plan2["conflict_edited_count"], 1)

            res2 = apply_import_plan(read_xlsx, "update_dec.xlsx", "xlsx", m2, mode="update", conflict_policy="skip_edited", config=self.cfg)
            self.assertEqual(res2["updated"], 1)
            # Manually edited INV-1 kept 777.0 while INV-2 updated to 600.0
            self.assertEqual(get_sales_record(rid1, config=self.cfg)["revenue"], 777.0)

            # 4. Controlled Replacement within date scope requires PIN and archives prior rows in scope
            ds = create_dataset("Dec 1-5", "2026-12-01", "2026-12-05", "1234", config=self.cfg)
            plan_rep = preview_import_plan(read_xlsx, m2, mode="replace", target_dataset_id=ds["dataset_id"], config=self.cfg)
            self.assertGreaterEqual(plan_rep["to_replace_remove_count"], 1)
            with self.assertRaises(InvalidPin):
                apply_import_plan(read_xlsx, "replace.xlsx", "xlsx", m2, mode="replace", pin="9999", target_dataset_id=ds["dataset_id"], config=self.cfg)

            res_rep = apply_import_plan(read_xlsx, "replace.xlsx", "xlsx", m2, mode="replace", pin="1234", target_dataset_id=ds["dataset_id"], config=self.cfg)
            self.assertGreater(res_rep["history_id"], 0)

            # 5. Roll back controlled replacement via PIN -> restores exact pre-replacement state!
            rollback_import(res_rep["history_id"], "1234", config=self.cfg)
            self.assertEqual(get_sales_record(rid1, config=self.cfg)["revenue"], 777.0)
            hist_list = list_import_history(config=self.cfg)
            self.assertGreaterEqual(len(hist_list), 3)

    def test_verified_backup_and_safety_restore(self):
        with use_user(self.uid):
            create_manual_invoice(
                transaction_date="2026-12-08",
                lines=[{"product_name": "Lamp", "category": "Decor", "quantity": 1, "unit_price": 900.0, "unit_cost": 400.0}],
                order_id="L-1",
                config=self.cfg,
            )
            create_expense(expense_date="2026-12-08", category="Utilities", title="Power Bill", amount=120.0, config=self.cfg)

            bak = create_verified_json_backup(config=self.cfg)
            raw_json = Path(bak["path"]).read_bytes()
            _, info_j = verify_json_backup(raw_json)
            self.assertTrue(info_j["checksum_verified"])
            with self.assertRaises(ValueError):
                verify_json_backup(b"not json")

            snap = create_database_snapshot(prefix="before_test", config=self.cfg)
            raw_db = Path(snap["path"]).read_bytes()
            chk_db = verify_sqlite_backup(raw_db)
            self.assertEqual(chk_db["integrity"], "ok")
            with self.assertRaises(ValueError):
                verify_sqlite_backup(b"corrupt-db")

            # Add extra sale AFTER snapshot, then restore JSON with wrong PIN fails, right PIN restores cleanly
            create_manual_invoice(
                transaction_date="2026-12-09",
                lines=[{"product_name": "Extra", "category": "Decor", "quantity": 1, "unit_price": 100.0}],
                order_id="L-2",
                config=self.cfg,
            )
            with self.assertRaises(InvalidPin):
                restore_json_with_safety(raw_json, "9999", replace_existing=True, config=self.cfg)

            res_j = restore_json_with_safety(raw_json, "1234", replace_existing=True, config=self.cfg)
            self.assertIn("safety_backup", res_j)

            res_db = restore_sqlite_with_safety(raw_db, "1234", config=self.cfg)
            self.assertIn("safety_backup", res_db)
            df_restored, _ = load_continuous_ledger_dataframe(config=self.cfg)
            self.assertEqual(len(df_restored), 1)
            self.assertGreater(len(list_activity_history(config=self.cfg)), 0)


if __name__ == "__main__":
    unittest.main()
