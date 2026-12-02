"""Business report is read only and keeps sales distinct from bankless cash."""
import tempfile,unittest
from unittest.mock import patch
from pathlib import Path
from daily_sales_service.engine import init_db
# Load FastAPI app/router graph first. Importing sister_finance_api directly
# triggers app -> master_v2_api -> sister_finance_api while half-initialized.
# This is a test-only import-order issue; no production finance code changes.
import daily_sales_service.app
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.sister_business_cash_v1 import set_business_opening
from daily_sales_service.sister_finance_logic import business_sales_report

class BusinessComprehensiveReportTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.addCleanup(self.tmp.cleanup)
  self.db=init_db(Path(self.tmp.name)/"report.sqlite3")
  self.addCleanup(self.db.close)

 def test_four_independent_businesses_and_unknown_openings(self):
  result=business_report_snapshot(self.db,"2026-10-23","2026-11-29")
  self.assertEqual([b["code"] for b in result["businesses"]],["dia","darma","bodyguard","mold"])
  for row in result["businesses"]:
   self.assertIsNone(row["cash_balance"])
   self.assertIsNone(row["cash_available"])
   self.assertEqual(row["gross"],0)

 def test_one_opening_does_not_make_other_balances_known(self):
  set_business_opening(self.db,"dia","2026-11-25",1000000,300000,"dia-test-opening")
  result=business_report_snapshot(self.db,"2026-10-23","2026-11-29")
  by_code={x["code"]:x for x in result["businesses"]}
  self.assertEqual(by_code["dia"]["cash_balance"],1000000)
  self.assertEqual(by_code["dia"]["cash_available"],700000)
  self.assertIsNone(by_code["bodyguard"]["cash_balance"])

 def test_unknown_bankless_receipt_is_not_fabricated_as_brand_cash(self):
  party=self.db.execute("SELECT id FROM sister_finance_parties WHERE code='digikala'").fetchone()[0]
  self.db.execute("""INSERT INTO sister_unallocated_receipts
    (party_id,amount_toman,movement_date,request_key,created_at)
    VALUES (?,?,?,?,?)""",(party,79501300,"2026-11-11","historical-1","2026-11-11"))
  result=business_report_snapshot(self.db,"2026-10-23","2026-11-29")
  self.assertEqual(result["unallocated_receipts_toman"],79501300)
  self.assertTrue(all(row["cash_inflow"]==0 for row in result["businesses"]))

 def test_digikala_rows_not_customer_orders_and_channel_reconciles(self):
  mock_lines=[
   {"sale_date":"2026-12-02","sale_id":"dk:1","business":"دیا","category":"شورت زنانه دیا",
    "kind":"digikala","source":"digikala","packs":2,"units":6,
    "gross":600000,"fees":90000,"net":510000,"cogs":300000},
   {"sale_date":"2026-12-02","sale_id":"site:2","business":"دیا","category":"شورت زنانه دیا",
    "kind":"v4","source":"site","packs":1,"units":2,
    "gross":200000,"fees":0,"net":200000,"cogs":110000},
  ]
  with patch("daily_sales_service.sister_finance_logic.sale_lines",return_value=mock_lines):
   result=business_sales_report(self.db)
  dia=next(x for x in result if x["business"]=="دیا")
  self.assertEqual(dia["gross"],800000)
  self.assertEqual(dia["units"],8)
  self.assertEqual(dia["orders"],2)  # legacy count means rows, not orders
  self.assertEqual(dia["channels"]["digikala"]["sale_rows"],1)
  self.assertEqual(dia["channels"]["digikala"]["gross"],600000)
  self.assertEqual(dia["channels"]["site"]["gross"],200000)
  self.assertEqual(sum(x["gross"] for x in dia["channels"].values()),dia["gross"])
  self.assertEqual(sum(x["units"] for x in dia["channels"].values()),dia["units"])

if __name__=="__main__":unittest.main()
