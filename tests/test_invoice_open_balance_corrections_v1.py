"""Audited invoice amount corrections may cross existing customer receipts."""
import tempfile
import unittest
from pathlib import Path
import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.sister_invoices import (
 create_invoice,dispatch_invoice,record_receipt,edit_invoice,
 edit_invoice_receipt,invoice_detail,mehr_balance,invoice_audit)
from daily_sales_service.sister_finance_logic import invoice_claims,overview
from daily_sales_service.sister_invoice_api import edit_form,detail,page_invoices
from daily_sales_service.sister_mehr_invoice_report_v1 import summarize_invoice_report
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot

class OpenBalanceCorrectionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.addCleanup(self.tmp.cleanup)
  self.db=init_db(Path(self.tmp.name)/"open-balance.sqlite3")
  self.addCleanup(self.db.close)
  self.day="2026-12-09"

 def invoice(self):
  iid=create_invoice(self.db,"مدرنا آزمون","",self.day,"factory",{
     "بزرگ":{"qty":1,"purchase":113500,"sale":140000}},"")
  dispatch_invoice(self.db,iid)
  return iid

 def test_edit_factory_purchase_below_supplier_credit_preserves_history(self):
  iid=self.invoice()
  rid=record_receipt(self.db,iid,120000,"mehr",self.day,"mehr-credit-open")
  inv,ls,rr=invoice_detail(self.db,iid)
  old=mehr_balance(self.db)
  edit_invoice(self.db,iid,inv["name"],"",self.day,{
    "بزرگ":{"qty":1,"purchase":100000,"sale":110000}
  },"lower both prices",inv["version"],"cost-and-sale-lower")
  newer,lines,receipts=invoice_detail(self.db,iid)
  self.assertEqual(receipts,rr)
  self.assertEqual(mehr_balance(self.db)["credit"],old["credit"])
  self.assertEqual(mehr_balance(self.db)["debt"],old["debt"]-13500)
  self.assertEqual(len(invoice_audit(self.db,iid)),1)
  self.assertEqual(invoice_claims(self.db)["customer_overpayments"],10000)
  self.assertEqual(summarize_invoice_report(self.db)["invoices"][0]["customer_overpayment"],10000)
  html=page_invoices(self.db).body.decode()
  self.assertIn("اضافه‌دریافت مشتری",html)
  self.assertIn("10,000",html)
  self.assertIn("بدهی",detail(iid,conn=self.db).body.decode())
  self.assertIn("اصلاح فروش محدود به دریافتی نیست",edit_form(iid,conn=self.db).body.decode())

 def test_receipt_over_total_posts_exactly_once_and_retains_purchase_profit(self):
  iid=self.invoice()
  ledger_before=mehr_balance(self.db)
  rid=record_receipt(self.db,iid,180000,"mehr",self.day,"over-sale-mehr")
  self.assertEqual(mehr_balance(self.db)["credit"],ledger_before["credit"]+180000)
  self.assertEqual(invoice_claims(self.db)["customer_overpayments"],40000)
  self.assertEqual(invoice_claims(self.db)["customer_receivable"],0)
  with self.assertRaises(Exception):
   record_receipt(self.db,iid,180000,"mehr",self.day,"over-sale-mehr")
  self.assertEqual(len(invoice_detail(self.db,iid)[2]),1)
  self.assertEqual(mehr_balance(self.db)["credit"],ledger_before["credit"]+180000)

 def test_correct_receipt_from_underpayment_to_excess(self):
  iid=self.invoice()
  rid=record_receipt(self.db,iid,50000,"mine",self.day,"under-sale")
  edit_invoice_receipt(self.db,iid,rid,170000,self.day,"",None,"edit-to-excess")
  self.assertEqual(invoice_claims(self.db)["customer_receivable"],0)
  self.assertEqual(invoice_claims(self.db)["customer_overpayments"],30000)
  self.assertEqual(len(invoice_detail(self.db,iid)[2]),1)
  self.assertEqual(next(b for b in dashboard_snapshot(self.db)["boxes"] if b["code"]=="mold")["inflow"],170000)

 def test_new_invoice_initial_receipt_excess_is_distinct_credit(self):
  from daily_sales_service.sister_invoices import submit_invoice
  iid=submit_invoice(self.db,"پیش مشتری","",self.day,"factory",{
    "کوچک":{"qty":1,"purchase":45000,"sale":65000}
  },"","one-step-over",initial_amount="75000",destination="mine",paid_on=self.day)
  self.assertEqual(invoice_claims(self.db)["customer_overpayments"],10000)
  self.assertEqual(len(invoice_detail(self.db,iid)[2]),1)
  self.assertEqual(mehr_balance(self.db)["debt"],45000)
  info=overview(self.db)
  self.assertEqual(info["customer_overpayments"],10000)
  self.assertGreaterEqual(info["total_liabilities_recorded"],10000)

if __name__=="__main__":unittest.main()
