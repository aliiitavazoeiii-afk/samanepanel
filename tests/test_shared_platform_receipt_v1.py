"""Platform receipts spanning businesses must preserve old entries and platform attribution."""
import tempfile, unittest
from pathlib import Path
from daily_sales_service.app import app
from daily_sales_service.engine import init_db, ImportErrorDetail
from daily_sales_service.sister_finance_bankless_v1 import record_receipt,received_total,receipt_history,cancel_receipt
from daily_sales_service.sister_finance_logic import platform_balances
from daily_sales_service.sister_business_cash_v1 import business_snapshot
from daily_sales_service.sister_shared_receipts_ui_v1 import page_receipts
from daily_sales_service.effective_costs import today

class SharedPlatformReceiptTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.db=init_db(Path(self.tmp.name)/"receipts.sqlite3");self.addCleanup(self.db.close)
  self.day=today()
  self.party=self.db.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  # Test-only documented marketplace sale, not an actual or inferred receipt.
  variant=self.db.execute("SELECT variant_id FROM products LIMIT 1").fetchone()[0]
  self.db.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,
     commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
     VALUES (?,'seller',?,1,300000,0,0,0,0,200000)""",(self.day,variant))
 def test_shared_digikala_receipt_preserves_existing_and_does_not_allocate_cash(self):
  old=record_receipt(self.db,self.party,20000,self.day,"prior",business_code="darma")
  before=dict(platform_balances(self.db))
  rid=record_receipt(self.db,self.party,50000,self.day,"new-shared",
                     note="چند کسب و کار",business_code="all_businesses")
  rows={r["id"]:r for r in receipt_history(self.db)}
  self.assertEqual(rows[old]["business_code"],"darma")
  self.assertEqual(rows[rid]["business_code"],"all_businesses")
  self.assertEqual(received_total(self.db),70000)
  self.assertEqual(platform_balances(self.db)["digikala"]["outstanding"],
                   before["digikala"]["outstanding"]-50000)
  self.assertEqual({r["code"]:r["inflow"] for r in business_snapshot(self.db)},
                   {"dia":0,"darma":20000,"bodyguard":0,"mold":0})
  self.assertIn("مشترک بین کسب‌وکارها",page_receipts(self.db).body.decode())
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.db,self.party,50000,self.day,"new-shared",business_code="all_businesses")
  cancel_receipt(self.db,rid)
  self.assertEqual(received_total(self.db),20000)
  self.assertEqual(rows[old]["business_code"],"darma")
 def test_named_business_and_unspecified_business_rules_stay_intact(self):
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.db,self.party,10000,self.day,"missing")
  rid=record_receipt(self.db,self.party,10000,self.day,"explicit",business_code="bodyguard")
  self.assertEqual(receipt_history(self.db)[0]["id"],rid)
 def test_shared_amount_cannot_exceed_digikala_balance(self):
  due=platform_balances(self.db)["digikala"]["outstanding"]
  with self.assertRaises(ImportErrorDetail):
   record_receipt(self.db,self.party,due+1,self.day,"too-large",business_code="all_businesses")
  self.assertEqual(received_total(self.db),0)
if __name__=="__main__":unittest.main()
