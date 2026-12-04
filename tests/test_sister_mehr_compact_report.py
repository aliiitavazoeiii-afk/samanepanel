"""Focused read-only Mehr report checks; never touch real sales or production data."""
import tempfile
import unittest
from pathlib import Path

from daily_sales_service.engine import init_db
from daily_sales_service.sister_invoices import create_invoice, dispatch_invoice, record_receipt
from daily_sales_service.sister_mehr_invoice_report_v1 import invoice_allocation, summarize_invoice_report
from daily_sales_service.effective_costs import today


class MehrCompactReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = init_db(Path(self.tmp.name) / "test.sqlite3")
        self.day = today()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def invoice(self, origin="factory"):
        return create_invoice(
            self.db, "مشتری نمونه", "", self.day, origin,
            {"کوچک": {"qty": 1, "purchase": 110000, "sale": 150000}},
            "test only")

    def test_pure_allocation_owner_has_20k_supplier_cash(self):
        x = invoice_allocation(150000, 110000, 60000, 0)
        self.assertEqual(x, {"claim": 0, "debt": 110000, "surplus": 20000})
        self.assertEqual(invoice_allocation(150000, 110000, 60000, 90000),
                         {"claim": 0, "debt": 20000, "surplus": 20000})

    def test_pure_allocation_owner_profit_held_by_supplier(self):
        x = invoice_allocation(150000, 110000, 0, 60000)
        self.assertEqual(x, {"claim": 40000, "debt": 90000, "surplus": 0})
        self.assertEqual(x["claim"] - x["debt"], -50000)

    def test_read_only_snapshot_with_customer_balance(self):
        iid = self.invoice()
        dispatch_invoice(self.db, iid)
        record_receipt(self.db, iid, 60000, "mine", self.day, "owner-60")
        before = (self.db.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0],
                  self.db.execute("SELECT COUNT(*) FROM sister_invoice_receipts").fetchone()[0])
        report = summarize_invoice_report(self.db)
        item = next(x for x in report["invoices"] if x["id"] == iid)
        self.assertEqual((item["sale"], item["profit"], item["remaining"]),
                         (150000, 40000, 90000))
        self.assertEqual((item["mine"], item["mehr"], item["claim"], item["debt"], item["surplus"]),
                         (60000, 0, 0, 110000, 20000))
        after = (self.db.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0],
                 self.db.execute("SELECT COUNT(*) FROM sister_invoice_receipts").fetchone()[0])
        self.assertEqual(before, after)
        self.assertEqual(report["unallocated_difference"], 0)

    def test_invoice_and_mehr_pages_show_separate_content(self):
        from daily_sales_service.app import app  # initialize registered routes first
        from daily_sales_service.sister_invoice_api import page_invoices, supplier
        iid = self.invoice()
        dispatch_invoice(self.db, iid)
        html = page_invoices(self.db).body.decode("utf-8")
        self.assertIn("واریزی به مه مهر", html)
        self.assertIn("مازاد نزد من", html)
        self.assertIn("مانده مشتری", html)
        self.assertIn("مشتری نمونه", html)
        self.assertNotIn("گزارش روزانه", html)
        summary = supplier(conn=self.db).body.decode("utf-8")
        for label in ("طلب من", "بدهی من", "مازاد نزد من"):
            self.assertIn(label, summary)
        self.assertNotIn("بهای خرید از مهر</th>", summary)


if __name__ == "__main__":
    unittest.main()
