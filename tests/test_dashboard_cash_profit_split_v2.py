"""Read-only 4-business accounting and cash split regression tests."""
import tempfile
import unittest
from pathlib import Path
import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.capital_api import capital_report

class DashboardSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn=init_db(Path(self.tmp.name)/"dashboard-split.sqlite3")
        self.addCleanup(self.conn.close)

    def _invoice(self, invoice_id, name, cost, sale, owner_received, supplier_received=0):
        d="2026-12-01"
        self.conn.execute("INSERT INTO sister_invoice_customers(id,name,created_at) VALUES(?,?,?)",
                          (invoice_id,name,d))
        self.conn.execute("""INSERT INTO sister_invoices
          (id,customer_id,invoice_date,origin,status,created_at)
          VALUES(?,?,'2026-12-01','factory','dispatched','2026-12-01')""",
                          (invoice_id,invoice_id))
        self.conn.execute("""INSERT INTO sister_invoice_lines
          (invoice_id,size,qty,purchase_unit,sale_unit)
          VALUES(?,'بزرگ',1,?,?)""",(invoice_id,cost,sale))
        if owner_received:
            self.conn.execute("""INSERT INTO sister_invoice_receipts
              (invoice_id,amount,destination,paid_on,request_key,created_at)
              VALUES(?,?,'mine',? ,?,?)""",
              (invoice_id,owner_received,d,"owner-receipt-"+str(invoice_id),d))
        if supplier_received:
            self.conn.execute("""INSERT INTO sister_invoice_receipts
              (invoice_id,amount,destination,paid_on,request_key,created_at)
              VALUES(?,?,'mehr',? ,?,?)""",
              (invoice_id,supplier_received,d,"mehr-receipt-"+str(invoice_id),d))
        self.conn.execute("""INSERT INTO sister_mehr_ledger
          (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
          VALUES(?, ?,0,'factory_invoice',?,?)""",
          (d,cost,"invoice-cost-"+str(invoice_id),d))
        if supplier_received:
            self.conn.execute("""INSERT INTO sister_mehr_ledger
              (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
              VALUES(?,0,?,'customer_to_mehr',?,?)""",
              (d,supplier_received,"invoice-receipt-"+str(invoice_id),d))

    def test_unpaid_customer_not_cash_or_immediately_funded(self):
        self._invoice(101,"open test",110000,150000,60000)
        v=dashboard_snapshot(self.conn)
        mehr=v["mehr"]
        self.assertEqual(mehr["open_manual_customer_claim"],90000)
        self.assertEqual(mehr["owner_receipts_earmarked_before_settlement"],20000)
        self.assertEqual(mehr["customer_funded_supplier_cash_before_unlinked"],20000)
        self.assertEqual(mehr["supplier_commitment_awaiting_customer"],90000)
        self.assertEqual(mehr["net_payable"],110000)
        mold=next(b for b in v["boxes"] if b["code"]=="mold")
        self.assertIsNone(mold["cash_toman"])
        self.assertIsNone(mold["available_toman"])
        self.assertEqual(mold["sales_profit"],40000)
        self.assertEqual(mold["inflow"],60000)

    def test_linked_paid_to_mehr_reduces_supplier_cash_not_profit(self):
        self._invoice(101,"linked payment",110000,150000,60000)
        d="2026-12-01"
        self.conn.execute("""INSERT INTO sister_mehr_ledger
          (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
          VALUES(?,-20000,0,'paid_to_mehr','linked-paid-test',?)""",(d,d))
        self.conn.execute("""INSERT INTO sister_mehr_settlement_links
          (reference,target_type,target_id) VALUES('linked-paid-test','invoice',101)""")
        v=dashboard_snapshot(self.conn)
        self.assertEqual(v["mehr"]["owner_supplier_share_after_linked_settlement"],0)
        self.assertEqual(v["mehr"]["customer_funded_supplier_cash_before_unlinked"],0)
        self.assertEqual(next(b for b in v["boxes"] if b["code"]=="mold")["sales_profit"],40000)

    def test_global_offsets_prevent_verified_cash_due(self):
        self._invoice(101,"offset warning",110000,150000,60000)
        d="2026-12-02"
        self.conn.execute("""INSERT INTO sister_mehr_ledger
          (occurred_on,debt_delta,credit_delta,kind,reference,created_at)
          VALUES(?,-10000,-10000,'offset','offset-test',?)""",(d,d))
        v=dashboard_snapshot(self.conn)
        self.assertFalse(v["mehr"]["customer_funded_supplier_cash_verified"])
        self.assertEqual(v["mehr"]["global_offset_total"],10000)
        self.assertEqual(v["mehr"]["net_payable"],110000)
        html=capital_report(conn=self.conn).body.decode("utf-8")
        self.assertIn("تعهد منتظر دریافت از مشتری",html)
        self.assertIn("تخصیص‌های تاریخی",html)

    def test_four_separate_cards_and_no_fabricated_cash(self):
        v=dashboard_snapshot(self.conn)
        self.assertEqual([x["code"] for x in v["boxes"]],
                         ["dia","darma","bodyguard","mold"])
        for b in v["boxes"]:
            self.assertIsNone(b["cash_toman"])
            self.assertIsNone(b["available_toman"])
            self.assertEqual(b["profit_after_known_expenses"],0)
            self.assertEqual(b["sales_channels"],{})
        html=capital_report(conn=self.conn).body.decode("utf-8")
        self.assertIn("تفکیک سود، وصول و طلب در مسیرهای فروش",html)
        self.assertIn("صندوق‌های چهار کسب‌وکار",html)

if __name__=="__main__":
    unittest.main()
