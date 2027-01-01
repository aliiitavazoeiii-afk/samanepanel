"""Six historical [مشترک] entries: allocate without changing original expenses."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.business_period_report_v1 import business_period_report
from daily_sales_service.sister_outgoings import split_expenses_by_business
from daily_sales_service.sister_business_cash_v1 import business_snapshot

MODULE_PATH=Path(__file__).resolve().parents[1]/"deploy/darma-fresh/allocate_six_shared_expenses_v1.py"
spec=importlib.util.spec_from_file_location("allocate_six_shared",MODULE_PATH)
migration=importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class SixSharedExpensesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=init_db(Path(self.tmp.name)/"test.sqlite3")
        self.addCleanup(self.db.close)
        for ident,day,amount,description in migration.DOCUMENTS:
            self.db.execute("""INSERT INTO sister_manual_outgoings
                (id,kind,category,amount_toman,paid_on,item_description,
                 request_key,created_at)
                VALUES (?,'expense','post',?,?,?,?,?)""",
                (ident,amount,day,description,"test:"+str(ident),day))

    def test_six_equal_totals_without_changing_original_docs(self):
        self.assertEqual(migration.plan(self.db)["documents_to_allocate"],6)
        before=list(self.db.execute("""SELECT id,amount_toman,paid_on,item_description
            FROM sister_manual_outgoings ORDER BY id"""))
        old_snapshot=dashboard_snapshot(self.db)
        self.assertEqual(old_snapshot["shared_post"],5_121_000)
        self.assertEqual(sum(r["outflow"] for r in business_snapshot(self.db)),0)
        response=migration.apply(self.db)
        self.assertEqual(response["changed_documents"],6)
        self.assertEqual(response["new_allocation_rows"],18)
        self.assertEqual(split_expenses_by_business(self.db),
             {"dia":1_707_000,"bodyguard":1_707_000,"mold":1_707_000})
        self.assertEqual(before,list(self.db.execute("""SELECT id,amount_toman,paid_on,item_description
            FROM sister_manual_outgoings ORDER BY id""")))
        after=dashboard_snapshot(self.db)
        self.assertEqual(after["shared_post"],0)
        self.assertEqual({x["code"]:x["operating_expenses"] for x in after["boxes"]},
           {"dia":1_707_000,"darma":0,"bodyguard":1_707_000,"mold":1_707_000})
        self.assertEqual({x["code"]:x["outflow"] for x in business_snapshot(self.db)},
           {"dia":1_707_000,"darma":0,"bodyguard":1_707_000,"mold":1_707_000})
        self.assertEqual(business_report_snapshot(self.db,"2026-10-01","2026-12-31")
                         ["shared_post_toman"],0)
        with patch("daily_sales_service.business_period_report_v1.sale_lines",
                   return_value=[]):
            report=business_period_report(self.db,start="2026-10-01",end="2026-12-31")
        self.assertEqual(report["shared_post_toman"],0)
        self.assertEqual(report["total"]["other_expenses"],5_121_000)
        self.assertEqual(report["company_profit_after_shared_post"],-5_121_000)
        self.assertEqual(migration.plan(self.db)["documents_to_allocate"],0)
        self.assertEqual(migration.apply(self.db)["changed_documents"],0)

    def test_transaction_rolls_back_if_one_document_differs(self):
        self.db.execute("UPDATE sister_manual_outgoings SET amount_toman=500000 WHERE id=37")
        with self.assertRaises(ValueError):
            migration.apply(self.db)
        self.assertEqual(self.db.execute("""SELECT COUNT(*) FROM sister_outgoing_split_allocations
            WHERE outgoing_id IN (41,27,40,37,38,39)""").fetchone()[0],0)
        self.assertFalse(self.db.in_transaction)

    def test_already_partially_split_is_rejected(self):
        self.db.execute("""INSERT INTO sister_outgoing_split_allocations
            (outgoing_id,business_code,amount_toman) VALUES (41,'dia',333334)""")
        with self.assertRaises(ValueError):
            migration.apply(self.db)
        self.assertEqual(self.db.execute("""SELECT COUNT(*) FROM sister_outgoing_split_allocations
            WHERE outgoing_id IN (41,27,40,37,38,39)""").fetchone()[0],1)

    def test_no_guessing_cancelled_or_reclassified_expenses(self):
        self.db.execute("UPDATE sister_manual_outgoings SET cancelled_at='2027-01-01' WHERE id=38")
        with self.assertRaises(ValueError):
            migration.apply(self.db)
        self.db.execute("UPDATE sister_manual_outgoings SET cancelled_at=NULL,business_code='dia' WHERE id=38")
        with self.assertRaises(ValueError):
            migration.apply(self.db)


if __name__ == "__main__":
    unittest.main()
