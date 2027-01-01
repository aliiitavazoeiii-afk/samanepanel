"""Three-way current expenses must be allocated once, without double bookkeeping."""
import tempfile
import unittest
from pathlib import Path
from daily_sales_service.app import app
from daily_sales_service.engine import init_db, ImportErrorDetail
from daily_sales_service.effective_costs import today
from daily_sales_service.sister_outgoings import (
    record_outgoing, cancel_outgoing, expense_total, split_expenses_by_business,
)
from daily_sales_service.sister_business_cash_v1 import business_snapshot,unallocated_summary
from daily_sales_service.sister_business_cash_ui_v1 import page_payments
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.sister_finance_api import business_report_snapshot,finance_home,all_sales


class ThreeBusinessExpenseSplit(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn=init_db(Path(self.tmp.name)/"three.sqlite3")
        self.addCleanup(self.conn.close)
        self.day=today()

    def test_current_expense_divided_once_across_three_and_cancelled(self):
        outgoing=record_outgoing(self.conn,"expense:current",100000,self.day,"shared-current",
            business_code="three_post",item_description="هزینه عمومی")
        self.assertEqual(expense_total(self.conn),100000)
        portions=split_expenses_by_business(self.conn)
        self.assertEqual(portions,{"dia":33334,"bodyguard":33333,"mold":33333})
        self.assertEqual(sum(portions.values()),100000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sister_manual_outgoings").fetchone()[0],1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sister_outgoing_split_allocations").fetchone()[0],3)
        self.assertEqual(unallocated_summary(self.conn)["outgoings_toman"],0)
        cash={r["code"]:r for r in business_snapshot(self.conn)}
        for code in ("dia","bodyguard","mold"):
            self.assertEqual(cash[code]["outflow"],portions[code])
        self.assertEqual(cash["darma"]["outflow"],0)
        report=business_report_snapshot(self.conn,self.day,self.day)
        self.assertEqual({r["code"]:r["other_expenses"] for r in report["businesses"]},
          {"darma":0,**portions})
        self.assertEqual(report["net_profit_after_shared_post"],-100000)
        report2=dashboard_snapshot(self.conn)
        self.assertEqual({r["code"]:r["operating_expenses"] for r in report2["boxes"]},
          {"darma":0,**portions})
        cancel_outgoing(self.conn,outgoing)
        self.assertEqual(expense_total(self.conn),0)
        self.assertEqual(split_expenses_by_business(self.conn),{})
        self.assertEqual(sum(r["outflow"] for r in business_snapshot(self.conn)),0)

    def test_post_is_ordinary_current_expense(self):
        record_outgoing(self.conn,"expense:post",90000,self.day,"three-post",
            business_code="three_post",item_description="ارسال")
        self.assertEqual(split_expenses_by_business(self.conn),
             {"dia":30000,"bodyguard":30000,"mold":30000})
        page=page_payments(self.conn).body.decode()
        self.assertIn('value="three_post"',page)
        self.assertIn("هر سه بیزینس",page)
        self.assertIn("هزینه پست",page)
        self.assertNotIn('value="shared"',page)
        self.assertIn("30,000",page)
        finance=finance_home(conn=self.conn).body.decode()
        self.assertNotIn("سود فروش با پست دریافتی",finance)
        self.assertNotIn("بدون پست",finance)
        sales=all_sales(conn=self.conn).body.decode()
        self.assertNotIn("پست دریافتی از مشتری قالب",sales)

    def test_single_business_and_supplier_settlement_unchanged(self):
        record_outgoing(self.conn,"expense:post",60000,self.day,"darma-post",business_code="darma")
        self.assertEqual(expense_total(self.conn),60000)
        self.assertEqual(split_expenses_by_business(self.conn),{})
        self.assertEqual(next(r for r in business_snapshot(self.conn) if r["code"]=="darma")["outflow"],60000)
        with self.assertRaises(ImportErrorDetail):
            record_outgoing(self.conn,"supplier:dia",60000,self.day,"bad-supplier",business_code="three_post")
        with self.assertRaises(ImportErrorDetail):
            record_outgoing(self.conn,"expense:post",60000,self.day,"darma-post",business_code="darma")

    def test_historical_darma_allocations_survive_schema_upgrade(self):
        from daily_sales_service.sister_outgoings import ensure_schema
        outgoing=record_outgoing(self.conn,"expense:current",100000,self.day,
            "legacy-three-shares",business_code="three_post",item_description="Old")
        # Mimic an old document that was divided between Darma, Bodyguard and Mold.
        self.conn.execute("""UPDATE sister_outgoing_split_allocations
            SET business_code='darma' WHERE outgoing_id=? AND business_code='dia'""",
            (outgoing,))
        before=[tuple(x) for x in self.conn.execute("""
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations ORDER BY business_code""")]
        ensure_schema(self.conn)
        ensure_schema(self.conn)  # Idempotent startup, no historical reassignment.
        after=[tuple(x) for x in self.conn.execute("""
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations ORDER BY business_code""")]
        self.assertEqual(before,after)
        self.assertEqual(split_expenses_by_business(self.conn),
            {"darma":33334,"bodyguard":33333,"mold":33333})

    def test_real_legacy_check_constraint_is_upgraded_without_changing_rows(self):
        from daily_sales_service.sister_outgoings import ensure_schema
        old=record_outgoing(self.conn,"expense:current",99000,self.day,
            "legacy-darma-document",business_code="three_post",
            item_description="historical split")
        self.conn.execute("""UPDATE sister_outgoing_split_allocations
            SET business_code='darma' WHERE outgoing_id=? AND business_code='dia'""",
            (old,))
        prior=[tuple(row) for row in self.conn.execute("""
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations ORDER BY outgoing_id,business_code""")]
        self.conn.execute("DROP TABLE sister_outgoing_split_allocations")
        self.conn.execute("""CREATE TABLE sister_outgoing_split_allocations (
            outgoing_id INTEGER NOT NULL REFERENCES sister_manual_outgoings(id),
            business_code TEXT NOT NULL
              CHECK(business_code IN ('darma','bodyguard','mold')),
            amount_toman INTEGER NOT NULL CHECK(amount_toman>=0),
            PRIMARY KEY(outgoing_id,business_code))""")
        self.conn.executemany("""INSERT INTO sister_outgoing_split_allocations
            (outgoing_id,business_code,amount_toman) VALUES (?,?,?)""",prior)
        ensure_schema(self.conn)
        after=[tuple(row) for row in self.conn.execute("""
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations ORDER BY outgoing_id,business_code""")]
        self.assertEqual(after,prior)
        self.assertIn("'dia'",self.conn.execute("""SELECT sql FROM sqlite_master
            WHERE name='sister_outgoing_split_allocations'""").fetchone()[0])
        ensure_schema(self.conn)
        self.assertEqual(after,[tuple(row) for row in self.conn.execute("""
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations ORDER BY outgoing_id,business_code""")])
        record_outgoing(self.conn,"expense:current",30000,self.day,
            "new-dia-shares-after-upgrade",business_code="three_post")
        self.assertEqual(split_expenses_by_business(self.conn),
            {"darma":33000,"bodyguard":43000,"mold":43000,"dia":10000})

    def test_shared_expense_split_remainder_and_totals(self):
        outgoing=record_outgoing(self.conn,"expense:current",100001,self.day,
            "shared-remainder",business_code="three_post",item_description="New")
        shares=split_expenses_by_business(self.conn)
        self.assertEqual(shares,{"dia":33334,"bodyguard":33334,"mold":33333})
        self.assertEqual(sum(shares.values()),100001)
        self.assertEqual(self.conn.execute("""SELECT amount_toman FROM sister_manual_outgoings
            WHERE id=?""",(outgoing,)).fetchone()[0],100001)

    def test_legacy_unallocated_post_remains_unchanged(self):
        record_outgoing(self.conn,"expense:post",120000,self.day,"legacy-shared",
            business_code="shared",item_description="پست قدیمی")
        self.assertEqual(expense_total(self.conn),120000)
        self.assertEqual(split_expenses_by_business(self.conn),{})
        self.assertEqual(sum(r["outflow"] for r in business_snapshot(self.conn)),0)
        self.assertEqual(dashboard_snapshot(self.conn)["shared_post"],120000)

if __name__=="__main__":
    unittest.main()
