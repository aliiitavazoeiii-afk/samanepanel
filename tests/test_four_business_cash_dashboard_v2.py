"""Read-only dashboard separation regression tests (isolated SQLite only)."""
import tempfile
import unittest
from pathlib import Path

import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.capital_api import capital_report


class FourBusinessCashDashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.conn = init_db(Path(temp.name) / "dashboard-v2.sqlite3")
        self.addCleanup(self.conn.close)

    def test_unknown_cash_is_not_reported_as_withdrawable_profit(self):
        report = dashboard_snapshot(self.conn)
        self.assertEqual([x["code"] for x in report["boxes"]],
                         ["dia", "darma", "bodyguard", "mold"])
        for b in report["boxes"]:
            self.assertIsNone(b["cash_toman"])
            self.assertIsNone(b["available_toman"])
            self.assertEqual(b["profit_after_known_expenses"], 0)
            self.assertEqual(b["sales_channels"], {})
        self.assertEqual(report["mehr"]["open_manual_customer_claim"], 0)
        self.assertTrue(report["mehr"]["customer_funded_supplier_cash_verified"])
        html = capital_report(conn=self.conn).body.decode("utf-8")
        for phrase in (
            "تفکیک سود، وصول و طلب در مسیرهای فروش",
            "فاکتورهای قالب؛ تعهدات جدا از پول وصول‌شده",
            "سود فروش پس از هزینه‌های مستقیم ثبت‌شده",
            "دیجی‌کالا",
            "هنوز قابل تأیید نیست",
        ):
            self.assertIn(phrase, html)

    def test_open_factory_invoice_cash_does_not_become_immediate_total_debt(self):
        c = self.conn
        c.execute("INSERT INTO sister_invoice_customers(id,name,created_at) VALUES (991,'Test customer','2026-12-01')")
        c.execute("""INSERT INTO sister_invoices
            (id,customer_id,invoice_date,origin,status,created_at)
            VALUES (991,991,'2026-12-01','factory','dispatched','2026-12-01')""")
        c.execute("""INSERT INTO sister_invoice_lines
            (invoice_id,size,qty,purchase_unit,sale_unit)
            VALUES (991,'بزرگ',1,110000,150000)""")
        c.execute("""INSERT INTO sister_invoice_receipts
            (invoice_id,amount,destination,paid_on,request_key,created_at)
            VALUES (991,60000,'mine','2026-12-01','dashboard-invoice','2026-12-01')""")
        c.execute("""INSERT INTO sister_mehr_ledger
            (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
            VALUES ('2026-12-01',110000,0,'factory_invoice','test-dash-v2','2026-12-01')""")
        before=c.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0]
        snapshot=dashboard_snapshot(c)
        m=snapshot["mehr"]
        self.assertEqual(m["open_manual_customer_claim"],90000)
        self.assertEqual(m["owner_receipts_earmarked_before_settlement"],20000)
        self.assertEqual(m["owner_supplier_share_after_linked_settlement"],20000)
        self.assertEqual(m["customer_funded_supplier_cash_before_unlinked"],20000)
        self.assertEqual(m["supplier_commitment_awaiting_customer"],90000)
        self.assertEqual(m["net_payable"],110000)
        self.assertTrue(m["customer_funded_supplier_cash_verified"])
        self.assertEqual(snapshot["boxes"][-1]["sales_profit"],40000)
        self.assertEqual(snapshot["boxes"][-1]["inflow"],60000)
        self.assertIsNone(snapshot["boxes"][-1]["available_toman"])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0],before)

    def test_global_offset_flags_cash_split_as_unverified(self):
        c=self.conn
        c.execute("""INSERT INTO sister_mehr_ledger
            (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
            VALUES ('2026-12-02',-5000,-5000,'offset','test-global-offset','2026-12-02')""")
        v=dashboard_snapshot(c)
        m=v["mehr"]
        self.assertEqual(m["global_offset_total"],5000)
        self.assertTrue(m["historical_global_offset_requires_allocation"])
        self.assertFalse(m["customer_funded_supplier_cash_verified"])
        html=capital_report(conn=c).body.decode("utf-8")
        self.assertIn("مبلغ قطعی قابل تسویه نقدی اکنون نامشخص است",html)


if __name__ == "__main__":
    unittest.main()
