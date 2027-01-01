"""Regression checks for one-time historical equal-third expense reallocation."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from daily_sales_service.app import app  # initialize source import order
from daily_sales_service.engine import init_db
from daily_sales_service.sister_outgoings import (
    record_outgoing, split_expenses_by_business, expense_total, cancel_outgoing,
)
from daily_sales_service.effective_costs import today
from daily_sales_service.business_period_report_v1 import business_period_report
from daily_sales_service.sister_business_cash_v1 import business_snapshot

class LegacyExpenseReallocationTests(unittest.TestCase):
    def setUp(self):
        import importlib.util
        module_path=(Path(__file__).resolve().parents[1] /
                     "deploy/darma-fresh/reallocate_legacy_three_expenses_to_dia_v1.py")
        spec=importlib.util.spec_from_file_location("legacy_three_migration_v1",module_path)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.m=module
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=init_db(Path(self.tmp.name)/"test.sqlite3")
        self.addCleanup(self.db.close)
        self.day=today()

    def insert_old(self,amount,key,cancelled=False):
        ident=record_outgoing(self.db,"expense:current",amount,self.day,key,
                              business_code="three_post",item_description="shared cost")
        self.db.execute("""UPDATE sister_outgoing_split_allocations SET business_code='darma'
                WHERE outgoing_id=? AND business_code='dia'""",(ident,))
        if cancelled: cancel_outgoing(self.db,ident)
        return ident

    def test_transfer_exact_historical_split_without_ledger_edits(self):
        a=self.insert_old(100000,"old-100k")
        b=self.insert_old(120000,"old-120k")
        new=record_outgoing(self.db,"expense:post",90000,self.day,"already-new",
                            business_code="three_post")
        before_total=expense_total(self.db)
        self.assertEqual(self.m.plan(self.db)["darma_to_dia_toman"],73334)
        before_cash={r["code"]:r["outflow"] for r in business_snapshot(self.db)}
        result=self.m.apply(self.db)
        self.assertEqual(result["changed_documents"],2)
        self.assertEqual(result["darma_to_dia_toman"],73334)
        self.assertEqual(expense_total(self.db),before_total)
        shares=split_expenses_by_business(self.db)
        self.assertEqual(shares,{"dia":103334,"bodyguard":103333,"mold":103333})
        after_cash={r["code"]:r["outflow"] for r in business_snapshot(self.db)}
        self.assertEqual(after_cash["darma"],0)
        self.assertEqual(after_cash["dia"]-before_cash["dia"],73334)
        self.assertEqual(self.m.plan(self.db)["documents_to_change"],0)
        self.assertEqual(self.m.apply(self.db)["changed_documents"],0)
        audit=self.db.execute("SELECT outgoing_id,moved_toman FROM "+self.m.AUDIT_TABLE+
                              " ORDER BY outgoing_id").fetchall()
        self.assertEqual([(v[0],v[1]) for v in audit],[(a,33334),(b,40000)])
        self.assertTrue(self.db.execute("SELECT 1 FROM sister_manual_outgoings WHERE id=?",(new,)).fetchone())

    def test_cancelled_old_split_is_preserved(self):
        older=self.insert_old(100000,"old-cancelled",cancelled=True)
        self.insert_old(30000,"old-current")
        result=self.m.apply(self.db)
        self.assertEqual(result["changed_documents"],1)
        self.assertEqual(result["cancelled_unchanged"],1)
        self.assertEqual({r[0] for r in self.db.execute(
            "SELECT business_code FROM sister_outgoing_split_allocations WHERE outgoing_id=?",(older,)
        )},{"darma","bodyguard","mold"})

    def test_unexpected_share_is_rejected_with_no_changes(self):
        old=self.insert_old(90000,"old-mutated")
        self.db.execute("""UPDATE sister_outgoing_split_allocations SET amount_toman=20000
            WHERE outgoing_id=? AND business_code='darma'""",(old,))
        with self.assertRaises(ValueError):
            self.m.apply(self.db)
        self.assertEqual(self.db.execute("""SELECT business_code FROM sister_outgoing_split_allocations
            WHERE outgoing_id=? AND business_code='darma'""",(old,)).fetchone()[0],"darma")
        self.assertFalse(self.db.in_transaction)

    def test_non_three_and_specific_expenses_remain_unchanged(self):
        ident=record_outgoing(self.db,"expense:current",10000,self.day,"dia-only",
                              business_code="dia")
        result=self.m.apply(self.db)
        self.assertEqual(result["changed_documents"],0)
        self.assertEqual(expense_total(self.db),10000)
        self.assertEqual(self.db.execute("SELECT business_code FROM sister_manual_outgoings WHERE id=?",
                                         (ident,)).fetchone()[0],"dia")

if __name__=="__main__":
    unittest.main()
