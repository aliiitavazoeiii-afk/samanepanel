"""No-opening cash-flow from first tagged receipt/expense, with no DB writes."""
import tempfile,unittest
from pathlib import Path
from daily_sales_service.app import app
from daily_sales_service.engine import init_db
from daily_sales_service.sister_recorded_cash_since_start_v1 import (
 recorded_cash_since_start,recorded_cash_summary_html)
from daily_sales_service.sister_outgoings import record_outgoing
from daily_sales_service.sister_finance_bankless_v1 import record_receipt
from daily_sales_service.effective_costs import today

class RecordedSinceStart(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory()
  self.addCleanup(self.t.cleanup)
  self.c=init_db(Path(self.t.name)/"cash.sqlite3")
  self.addCleanup(self.c.close)
  self.day=today()
 def positions(self):
  return {p["code"]:p for p in recorded_cash_since_start(self.c)}
 def test_no_opening_required_and_zero_without_entries(self):
  p=self.positions()
  self.assertEqual(set(p),{"dia","darma","bodyguard","mold"})
  self.assertEqual([x["net"] for x in p.values()],[0,0,0,0])
  html=recorded_cash_summary_html(self.c)
  self.assertIn("مانده گردش ثبت‌شده از روز شروع",html)
  self.assertIn("قابل خرج قطعی",html)
  self.assertNotIn("نیازمند تعیین مانده اولیه",html)
 def test_receipt_and_cost_from_first_entry_without_opening(self):
  variant=self.c.execute("SELECT variant_id FROM products LIMIT 1").fetchone()[0]
  self.c.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,
     commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
     VALUES (?,'seller',?,1,300000,0,0,0,0,200000)""",(self.day,variant))
  party=self.c.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  record_receipt(self.c,party,100000,self.day,"receipt-from-start",business_code="darma")
  record_outgoing(self.c,"expense:current",35000,self.day,"cost-from-start",business_code="darma")
  darma=self.positions()["darma"]
  self.assertEqual(darma["inflow"],100000)
  self.assertEqual(darma["outflow"],35000)
  self.assertEqual(darma["net"],65000)
  self.assertEqual(darma["from"],self.day)
  self.assertIsNone(self.c.execute("SELECT 1 FROM sister_business_cash_settings WHERE business_code='darma'").fetchone())
  self.assertIn("65,000",recorded_cash_summary_html(self.c))
 def test_explicitly_shared_receipts_are_not_guessed_into_businesses(self):
  variant=self.c.execute("SELECT variant_id FROM products LIMIT 1").fetchone()[0]
  self.c.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,
     commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
     VALUES (?,'seller',?,1,300000,0,0,0,0,200000)""",(self.day,variant))
  party=self.c.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  record_receipt(self.c,party,20000,self.day,"shared-from-start",business_code="all_businesses")
  self.assertEqual(sum(p["net"] for p in self.positions().values()),0)
  html=recorded_cash_summary_html(self.c)
  self.assertIn("20,000",html)
  self.assertIn("دریافتی تخصیص‌نیافته",html)
if __name__=="__main__":
 unittest.main()
