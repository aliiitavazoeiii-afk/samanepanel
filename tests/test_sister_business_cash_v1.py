"""Business cash accounting is explicit, isolated, idempotent and never duplicate."""
import tempfile,unittest
from pathlib import Path
from daily_sales_service.engine import init_db,ImportErrorDetail
from daily_sales_service.sister_business_cash_v1 import (
 business_snapshot,record_cash_operation,cancel_cash_operation,
 set_business_opening,set_business_reserve,unallocated_summary,classify_legacy_transaction)
from daily_sales_service.sister_finance_bankless_v1 import record_receipt,cancel_receipt
from daily_sales_service.sister_outgoings import record_outgoing,cancel_outgoing

class BusinessCashTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.addCleanup(self.tmp.cleanup)
  self.conn=init_db(Path(self.tmp.name)/"cash.sqlite3")
  self.addCleanup(self.conn.close)
 def view(self,code):
  return next(x for x in business_snapshot(self.conn) if x["code"]==code)

 def test_opening_operations_expenses_and_cancel(self):
  self.assertIsNone(self.view("dia")["cash_toman"])
  self.assertIsNone(self.view("dia")["available_toman"])
  set_business_opening(self.conn,"dia","2026-11-25",1000000,200000,"dia-opening-1")
  self.assertEqual(self.view("dia")["available_toman"],800000)
  payment=record_outgoing(self.conn,"expense:post",120000,"2026-11-27",
      "post-dia-1",business_code="dia",item_description="ارسال بسته پستی دیا")
  self.assertEqual(self.conn.execute(
      "SELECT item_description FROM sister_manual_outgoings WHERE id=?",(payment,)).fetchone()[0],
      "ارسال بسته پستی دیا")
  record_outgoing(self.conn,"expense:carton",25000,"2026-11-27",
      "carton-bdg-1",business_code="bodyguard")
  self.assertEqual(self.view("dia")["cash_toman"],880000)
  self.assertEqual(self.view("bodyguard")["outflow"],25000)
  self.assertIsNone(self.view("bodyguard")["cash_toman"])
  with self.assertRaises(ImportErrorDetail):
   record_outgoing(self.conn,"expense:post",50000,"2026-11-27",
       "post-dia-no-business")
  with self.assertRaises(ImportErrorDetail):
   record_outgoing(self.conn,"expense:post",10000,"2026-11-27",
       "post-dia-1",business_code="dia")
  withdraw=record_cash_operation(self.conn,"dia","withdrawal","owner",
      100000,"2026-11-28","withdraw-dia-1")
  self.assertEqual(self.view("dia")["cash_toman"],780000)
  self.assertEqual(self.view("dia")["available_toman"],580000)
  with self.assertRaises(ImportErrorDetail):
   record_cash_operation(self.conn,"dia","withdrawal","owner",
      900000,"2026-11-28","withdraw-too-much")
  cancel_cash_operation(self.conn,withdraw)
  cancel_outgoing(self.conn,payment)
  self.assertEqual(self.view("dia")["cash_toman"],1000000)
  self.assertEqual(self.view("dia")["available_toman"],800000)
  self.assertEqual(self.view("bodyguard")["cash_toman"],None)
  set_business_reserve(self.conn,"dia",350000,"dia-reserve-2")
  self.assertEqual(self.view("dia")["available_toman"],650000)

 def test_cash_only_non_sales_inflow_doesnt_create_sales(self):
  record_cash_operation(self.conn,"dia","deposit","owner_capital",
      200000,"2026-11-28","owner-capital-dia")
  self.assertEqual(self.view("dia")["inflow"],200000)
  self.assertIsNone(self.view("dia")["available_toman"])
  self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0],0)

 def test_old_records_unallocated(self):
  # Old records without business allocation stay isolated from business totals.
  self.conn.execute("""INSERT INTO sister_manual_outgoings
    (kind,category,party_title,amount_toman,paid_on,request_key,created_at)
    VALUES ('expense','snap','',75000,'2026-11-27','legacy-1','2026-11-27')""")
  self.assertEqual(unallocated_summary(self.conn)["outgoings_toman"],75000)
  self.assertEqual(self.view("dia")["outflow"],0)
  classify_legacy_transaction(self.conn,"outgoing",1,"dia","classify-old-expense-1")
  self.assertEqual(self.view("dia")["outflow"],75000)
  self.assertEqual(unallocated_summary(self.conn)["outgoings_toman"],0)
  with self.assertRaises(ImportErrorDetail):
   classify_legacy_transaction(self.conn,"outgoing",1,"bodyguard","classify-old-expense-again")

 def test_tagged_platform_receipt_increases_cash_once_and_cancels(self):
  # A marketplace receivable is necessary before a bankless payout may post.
  variant=self.conn.execute("SELECT variant_id FROM products LIMIT 1").fetchone()[0]
  self.conn.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,
       commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
       VALUES ('2026-11-28','seller',?,1,300000,0,0,0,0,200000)""",(variant,))
  party=self.conn.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.conn,party,50000,"2026-11-28","missing-business-1")
  receipt=record_receipt(self.conn,party,50000,"2026-11-28",
      "receipt-dia-1",business_code="dia")
  self.assertEqual(self.view("dia")["inflow"],50000)
  self.assertEqual(self.view("bodyguard")["inflow"],0)
  cancel_receipt(self.conn,receipt)
  self.assertEqual(self.view("dia")["inflow"],0)

 def test_finance_pages_render_business_fields(self):
  from daily_sales_service.sister_business_cash_ui_v1 import (
    page_payments,page_receipts,page_cashbox)
  for page in (page_payments,page_receipts,page_cashbox):
   result=page(self.conn)
   body=result.body.decode("utf-8")
   self.assertIn("دیا",body)
   self.assertIn("بادیگارد",body)
   self.assertIn("business_code",body)
  html=page_payments(self.conn).body.decode("utf-8")
  self.assertNotIn('value="supplier:mehr"',html)
  self.assertIn('id="business-outgoing-details" hidden',html)
  self.assertIn('name="item_description"',html)
  self.assertIn('id="business-outgoing-form"',html)
  self.assertNotIn("تسویه بدهی قالب",html)

if __name__=="__main__":unittest.main()
