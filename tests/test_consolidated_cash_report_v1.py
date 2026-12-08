"""Consolidated business report must not invent cash or duplicate financial entries."""
import tempfile
import unittest
from pathlib import Path
import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.sister_business_cash_v1 import set_business_opening

class ConsolidatedCashReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn=init_db(Path(self.tmp.name)/"consolidated.sqlite3")
        self.addCleanup(self.conn.close)

    def test_four_boxes_have_zero_known_flow_but_unknown_cash(self):
        v=dashboard_snapshot(self.conn)
        self.assertEqual([r["code"] for r in v["boxes"]],
                         ["dia","darma","bodyguard","mold"])
        for row in v["boxes"]:
            self.assertEqual(row["net_recorded_cash_flow"],0)
            self.assertIsNone(row["cash_toman"])
            self.assertIsNone(row["available_toman"])
        self.assertEqual(v["verified_cashboxes"],0)

    def test_opening_and_reserve_are_independent_from_sales_profit(self):
        set_business_opening(self.conn,"dia","2026-11-25",500000,150000,"report-test-opening")
        v=dashboard_snapshot(self.conn)
        dia=next(r for r in v["boxes"] if r["code"]=="dia")
        self.assertEqual(dia["cash_toman"],500000)
        self.assertEqual(dia["available_toman"],350000)
        self.assertEqual(dia["gross_sales"],0)
        self.assertEqual(dia["profit_after_known_expenses"],0)
        self.assertEqual(v["verified_cashboxes"],1)
        self.assertIsNone(next(r for r in v["boxes"] if r["code"]=="mold")["cash_toman"])

    def test_mehr_offset_does_not_create_cash_or_extra_liability(self):
        self.conn.execute("""INSERT INTO sister_mehr_ledger
             (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
             VALUES('2026-12-02',500000000,0,'purchase','test-debt','2026-12-02')""")
        self.conn.execute("""INSERT INTO sister_mehr_ledger
             (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
             VALUES('2026-12-02',0,300000000,'customer_to_mehr','test-customer','2026-12-02')""")
        before=dashboard_snapshot(self.conn)
        self.conn.execute("""INSERT INTO sister_mehr_ledger
             (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
             VALUES('2026-12-02',-231000000,-231000000,'offset','test-offset','2026-12-02')""")
        after=dashboard_snapshot(self.conn)
        self.assertEqual(before["mehr"]["net_payable"],200000000)
        self.assertEqual(after["mehr"]["net_payable"],200000000)
        self.assertEqual(sum(r["net_recorded_cash_flow"] for r in before["boxes"]),
                         sum(r["net_recorded_cash_flow"] for r in after["boxes"]))

    def test_capital_report_prioritizes_real_cash_and_collapses_accounting_detail(self):
        from daily_sales_service.capital_api import capital_report
        html=capital_report(conn=self.conn).body.decode("utf-8")
        self.assertIn("four-business-cashbox-cards",html)
        self.assertIn("موجودی صندوق از گردش واقعی ثبت‌شده",html)
        self.assertIn("هنوز قابل تأیید نیست",html)
        self.assertIn("جزئیات فروش، سود محاسبه‌شده و گردش هر صندوق",html)
        self.assertIn("حساب مهر و تعهدات نقدی</summary>",html)
        self.assertNotIn("قابل برداشت</th>",html)

    def test_capital_report_only_shows_known_available_after_explicit_reserve(self):
        from daily_sales_service.capital_api import capital_report
        set_business_opening(self.conn,"dia","2026-11-25",500000,150000,
                             "report-actual-opening")
        html=capital_report(conn=self.conn).body.decode("utf-8")
        self.assertIn("350,000",html)
        self.assertIn("500,000",html)
        self.assertIn("هنوز قابل تأیید نیست",html)

    def test_unallocated_receipts_not_fabricated_into_cashboxes(self):
        party=self.conn.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
        self.conn.execute("""INSERT INTO sister_unallocated_receipts
             (party_id,amount_toman,movement_date,request_key,created_at)
             VALUES(?,?,?,?,?)""",
             (party,70000000,"2026-11-25","unallocated-consolidated","2026-11-25"))
        v=dashboard_snapshot(self.conn)
        self.assertEqual(v["unallocated_cash"]["receipts_toman"],70000000)
        self.assertEqual(sum(r["inflow"] for r in v["boxes"]),0)

if __name__=="__main__":
    unittest.main()
