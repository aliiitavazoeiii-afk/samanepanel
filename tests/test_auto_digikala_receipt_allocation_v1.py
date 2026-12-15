"""Only new, dated DigiKala settlements are shared across proven sales."""
import tempfile,unittest
from pathlib import Path
from daily_sales_service.app import app
from daily_sales_service.engine import init_db,ImportErrorDetail
from daily_sales_service.effective_costs import today
from daily_sales_service.sister_finance_bankless_v1 import record_receipt,cancel_receipt,received_total,receipt_history
from daily_sales_service.sister_business_cash_v1 import business_snapshot
from daily_sales_service.sister_finance_logic import platform_balances
from daily_sales_service.sister_platform_receipt_allocation_v1 import allocation_plan
from daily_sales_service.sister_shared_receipts_ui_v1 import page_receipts

class AutoDigiKalaSplit(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.c=init_db(Path(self.tmp.name)/"auto.sqlite3");self.addCleanup(self.c.close)
  self.day=today()
  self.pid=self.c.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  vs=[x[0] for x in self.c.execute("SELECT variant_id FROM products LIMIT 3")]
  assert len(vs)==3
  for n,(cat,variant,net) in enumerate(zip(("شورت زنانه دارما","بادیگارد","قالب"),vs,(60000,30000,10000))):
   cur=self.c.execute("""INSERT INTO master_products
      (category,code,title,created_at,updated_at) VALUES (?,?,?,?,?)""",
      (cat,"auto-"+str(n),cat,self.day,self.day))
   self.c.execute("UPDATE products SET master_id=? WHERE variant_id=?",(cur.lastrowid,variant))
   self.c.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,
      commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
      VALUES (?,'seller',?,1,?,0,0,0,0,1000)""",(self.day,variant,net))
 def view(self):
  return {r["code"]:r["inflow"] for r in business_snapshot(self.c)}
 def test_autosplit_proportional_with_two_payouts_cancellation_and_old_receipt(self):
  initial=platform_balances(self.c)["digikala"]["outstanding"]
  old=record_receipt(self.c,self.pid,10000,self.day,"old-business",business_code="darma")
  rid=record_receipt(self.c,self.pid,45000,self.day,"auto-1",
        business_code="auto_sales",period_from=self.day,period_to=self.day)
  a={x["business_code"]:x["amount_toman"] for x in self.c.execute(
        "SELECT * FROM sister_platform_receipt_allocations WHERE receipt_id=?",(rid,))}
  self.assertEqual(a,{"darma":27000,"bodyguard":13500,"mold":4500})
  self.assertEqual(self.view(),{"dia":0,"darma":37000,"bodyguard":13500,"mold":4500})
  self.assertEqual(platform_balances(self.c)["digikala"]["outstanding"],initial-55000)
  rid2=record_receipt(self.c,self.pid,45000,self.day,"auto-2",
        business_code="auto_sales",period_from=self.day,period_to=self.day)
  a2={x["business_code"]:x["amount_toman"] for x in self.c.execute(
        "SELECT * FROM sister_platform_receipt_allocations WHERE receipt_id=?",(rid2,))}
  self.assertEqual(a2,{"darma":27000,"bodyguard":13500,"mold":4500})
  self.assertEqual(sum(self.view().values()),100000)
  html=page_receipts(self.c).body.decode()
  self.assertIn("تقسیم خودکار",html)
  self.assertIn("27,000",html)
  cancel_receipt(self.c,rid2)
  self.assertEqual(sum(self.view().values()),55000)
  self.assertEqual(receipt_history(self.c)[-1]["id"],old)
 def test_overallocation_and_unmapped_or_overlap_stopped(self):
  record_receipt(self.c,self.pid,90000,self.day,"auto-90",
        business_code="auto_sales",period_from=self.day,period_to=self.day)
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.c,self.pid,11000,self.day,"auto-over",
        business_code="auto_sales",period_from=self.day,period_to=self.day)
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.c,self.pid,1000,self.day,"auto-overlap",
        business_code="auto_sales",period_from="2026-12-01",period_to=self.day)
  self.c.execute("UPDATE products SET master_id=NULL WHERE variant_id=(SELECT variant_id FROM sales LIMIT 1)")
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.c,self.pid,1000,self.day,"auto-unknown",
        business_code="auto_sales",period_from=self.day,period_to=self.day)
 def test_explicit_period_required_and_old_shared_is_untouched(self):
  old=record_receipt(self.c,self.pid,1000,self.day,"shared-old",business_code="all_businesses")
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.c,self.pid,1000,self.day,"missing-dates",business_code="auto_sales")
  self.assertEqual(receipt_history(self.c)[0]["id"],old)
  self.assertEqual(self.view(),{"dia":0,"darma":0,"bodyguard":0,"mold":0})
  self.assertEqual(received_total(self.c),1000)

if __name__=="__main__":unittest.main()
