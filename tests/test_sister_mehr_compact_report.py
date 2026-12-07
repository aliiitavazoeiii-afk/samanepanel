"""Focused read-only Mehr report checks; never touch real sales or production data."""
import tempfile
import unittest
from pathlib import Path

from daily_sales_service.engine import init_db
from daily_sales_service.sister_invoices import create_invoice, dispatch_invoice, record_receipt, settlement
from daily_sales_service.sister_mehr_invoice_report_v1 import invoice_allocation, invoice_cash_settlement, summarize_invoice_report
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
        self.assertEqual(x, {"claim": 0, "debt": 50000, "surplus": 0})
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

    def test_factory_receipts_and_targeted_supplier_settlement_reconcile(self):
        invoice_id = self.invoice()
        dispatch_invoice(self.db, invoice_id)
        record_receipt(self.db, invoice_id, 60000, "mine", self.day, "cash-60")
        record_receipt(self.db, invoice_id, 30000, "mehr", self.day, "mehr-30")
        before = summarize_invoice_report(self.db)
        item = next(x for x in before["invoices"] if x["id"] == invoice_id)
        self.assertEqual((item["remaining"], item["claim"], item["debt"], item["surplus"]),
                         (60000, 0, 80000, 20000))
        self.assertEqual(before["unallocated_difference"], 0)

        settlement(self.db, "paid_to_mehr", 20000, self.day, "pay-to-mehr-20",
                   target="invoice:" + str(invoice_id))
        after = summarize_invoice_report(self.db)
        item = next(x for x in after["invoices"] if x["id"] == invoice_id)
        self.assertEqual((item["remaining"], item["claim"], item["debt"], item["surplus"]),
                         (60000, 0, 60000, 0))
        self.assertEqual(after["unallocated_difference"], 0)

    def test_factory_profit_at_mehr_reconciles_with_source_ledger(self):
        invoice_id = self.invoice()
        dispatch_invoice(self.db, invoice_id)
        record_receipt(self.db, invoice_id, 60000, "mehr", self.day, "mehr-only-60")
        report = summarize_invoice_report(self.db)
        item = next(x for x in report["invoices"] if x["id"] == invoice_id)
        self.assertEqual((item["claim"], item["debt"], item["surplus"]),
                         (0, 50000, 0))
        self.assertEqual(report["ledger_net"], -50000)
        self.assertEqual(report["unallocated_difference"], 0)

    def test_invoice_7_supplier_document_nets_excess_against_purchase_cost(self):
        # Real-world invoice pattern, reconstructed using rounded amounts,
        # without touching or copying production customer data.
        result = invoice_allocation(
            sale=656000000, cost=492000000,
            mine=0, mehr=650000000, assigned=0)
        self.assertEqual(result, {
            "claim": 158000000, "debt": 0, "surplus": 0})
        self.assertEqual(result["claim"] - result["debt"], 158000000)

    def test_invoice_cannot_show_both_claim_and_debt(self):
        for mehr in (0, 30000, 60000, 110000, 170000):
            result = invoice_allocation(
                sale=150000, cost=110000, mine=0, mehr=mehr)
            self.assertFalse(result["claim"] and result["debt"])

    def test_posted_offset_reduces_both_account_cards_not_customer_balance(self):
        # A supplier claim and an independent factory purchase obligation.
        credit_invoice = create_invoice(
            self.db, "مشتری اول", "", self.day, "factory",
            {"کوچک": {"qty": 1, "purchase": 110000, "sale": 150000}},
            "offset test")
        dispatch_invoice(self.db, credit_invoice)
        record_receipt(self.db, credit_invoice, 150000, "mehr", self.day, "credit-150")
        debt_invoice = create_invoice(
            self.db, "مشتری دوم", "", self.day, "factory",
            {"کوچک": {"qty": 1, "purchase": 110000, "sale": 150000}},
            "debt test")
        dispatch_invoice(self.db, debt_invoice)
        before = summarize_invoice_report(self.db)
        self.assertEqual((before["claim"], before["debt"], before["offset_total"]),
                         (40000, 110000, 0))

        settlement(self.db, "offset", 40000, self.day, "offset-40")
        after = summarize_invoice_report(self.db)
        self.assertEqual((after["claim"], after["debt"], after["offset_applied"]),
                         (0, 70000, 40000))
        self.assertEqual(after["ledger_net"], before["ledger_net"])
        self.assertEqual(after["unallocated_difference"], 0)
        claim_invoice = next(i for i in after["invoices"] if i["id"] == credit_invoice)
        self.assertEqual((claim_invoice["claim"], claim_invoice["remaining"]),
                         (40000, 0))

    def test_partial_offset_reduces_only_recorded_amount(self):
        one = create_invoice(
            self.db, "مشتری یک", "", self.day, "factory",
            {"کوچک": {"qty": 1, "purchase": 110000, "sale": 150000}},
            "partial offset")
        dispatch_invoice(self.db, one)
        record_receipt(self.db, one, 150000, "mehr", self.day, "partial-credit")
        two = create_invoice(
            self.db, "مشتری دو", "", self.day, "factory",
            {"کوچک": {"qty": 1, "purchase": 110000, "sale": 150000}},
            "partial debt")
        dispatch_invoice(self.db, two)
        settlement(self.db, "offset", 15000, self.day, "offset-15")
        report = summarize_invoice_report(self.db)
        self.assertEqual((report["claim"], report["debt"], report["offset_applied"]),
                         (25000, 95000, 15000))
        self.assertEqual(report["unallocated_difference"], 0)

    def test_unposted_factory_advance_is_not_earned_margin_or_purchase_debt(self):
        invoice_id = self.invoice()
        record_receipt(self.db, invoice_id, 30000, "mehr", self.day, "draft-advance")
        report = summarize_invoice_report(self.db)
        item = next(x for x in report["invoices"] if x["id"] == invoice_id)
        self.assertTrue(item["draft"])
        self.assertEqual((item["profit"], item["claim"], item["debt"], item["surplus"]),
                         (None, 0, 0, 0))
        self.assertIn(invoice_id, report["draft_cash"])
        # The existing ledger records draft customer cash. It is not
        # misclassified as earned margin while the invoice is still a draft.
        self.assertEqual(report["ledger_net"], 30000)
        self.assertEqual(report["unallocated_difference"], 30000)

    def test_cash_settlement_for_open_invoice_waits_for_customer_payment(self):
        # Customer owes 133.5m; 40m received stays within 42.5m earned margin.
        result = invoice_cash_settlement(
            sale=173500000, cost=131000000, mine=40000000, mehr=0)
        self.assertEqual(result["cash_due_now"], 0)
        self.assertEqual(result["customer_funded_later"], 131000000)

    def test_cash_settlement_for_paid_invoice_shows_supplier_cash(self):
        # Customer paid 60m against 15m earned margin: 45m belongs to Mehr.
        result = invoice_cash_settlement(
            sale=60000000, cost=45000000, mine=60000000, mehr=0)
        self.assertEqual(result["cash_due_now"], 45000000)
        self.assertEqual(result["customer_funded_later"], 0)

    def test_cash_settlement_respects_linked_paid_to_mehr(self):
        initial = invoice_cash_settlement(
            sale=150000, cost=110000, mine=60000, mehr=30000)
        self.assertEqual((initial["cash_due_now"],initial["customer_funded_later"]),
                         (20000,60000))
        paid = invoice_cash_settlement(
            sale=150000, cost=110000, mine=60000, mehr=30000, assigned=20000)
        self.assertEqual((paid["cash_due_now"],paid["customer_funded_later"]),
                         (0,60000))

    def test_cash_settlement_purchases_or_drafts_not_current_supplier_cash(self):
        self.assertEqual(
            invoice_cash_settlement(150000,110000,60000,0,
                                    status="draft")["cash_due_now"],0)
        self.assertEqual(
            invoice_cash_settlement(150000,110000,60000,0,
                                    origin="home")["cash_due_now"],0)

    def test_independent_purchase_not_in_customer_cash_due(self):
        from daily_sales_service.sister_invoices import receive_purchase
        # A factory invoice is open and its owner receipts do not reach profit.
        invoice_id = self.invoice()
        dispatch_invoice(self.db, invoice_id)
        record_receipt(self.db, invoice_id, 30000, "mine", self.day, "owner-30")
        report = summarize_invoice_report(self.db)
        self.assertEqual(report["cash_due_now_before_unlinked_settlement"], 0)
        self.assertEqual(report["customer_funded_later"], 110000)

    def test_unlinked_supplier_cash_payment_makes_cash_due_unverified(self):
        invoice_id = self.invoice()
        dispatch_invoice(self.db, invoice_id)
        record_receipt(self.db, invoice_id, 150000, "mine", self.day, "owner-all")
        from daily_sales_service.sister_invoices import settlement
        settlement(self.db, "paid_to_mehr", 20000, self.day, "unlinked-20")
        report = summarize_invoice_report(self.db)
        self.assertEqual(report["cash_due_now_before_unlinked_settlement"], 110000)
        self.assertFalse(report["cash_due_now_verified"])
        self.assertEqual(report["unlinked_paid_to_mehr"], 20000)
        from daily_sales_service.app import app
        from daily_sales_service.sister_invoice_api import supplier
        html = supplier(conn=self.db).body.decode("utf-8")
        self.assertIn("نیاز به تطبیق تسویه‌های قبلی", html)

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
        self.assertIn("الان از پول مشتری چقدر باید به مه مهر بدهم؟", summary)
        self.assertIn("جزئیات حساب و خریدهای مستقل", summary)
        self.assertIn("بدهی خرید کالا برای خودم", summary)
        self.assertNotIn("بهای خرید از مهر</th>", summary)


if __name__ == "__main__":
    unittest.main()
