"""History-only DIA Aban backfill: 122 packs, immutable costs, no stock mutations."""
import tempfile,unittest
from pathlib import Path
from daily_sales_service.app import app
from daily_sales_service.engine import init_db,ImportErrorDetail
from daily_sales_service.master_engine import add_master
from daily_sales_service.sister_finance_logic import sales_report
from daily_sales_service.dia_aban_backfill import run,DETAILS,START,DAY5,END,BATCH

class DiaManualAbanBackfillTests(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory()
  self.addCleanup(temp.cleanup)
  self.db=init_db(Path(temp.name)/"dia-history.sqlite3")
  self.addCleanup(self.db.close)
  for code,color in (("DI-W-01","راه راه مشکی"),
                     ("DI-W-02","سرمه ای"),
                     ("DI-W-03","سفید"),
                     ("DI-W-04","مشکی")):
   for size in ("M","L","XL","XXL"):
    add_master(self.db,"شورت زنانه دیا",code,"DIA "+color,size,color,0,65000)
  self.before_stock=list(self.db.execute("SELECT id,seller_stock,digikala_stock,khorshid_stock FROM master_products ORDER BY id"))
  self.before_events=self.db.execute("SELECT COUNT(*) FROM master_stock_events").fetchone()[0]
  self.before_sales=self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]

 def test_preview_has_confirmed_counts_and_fifth_day_prices(self):
  self.assertEqual(sum(x[2] for x in DETAILS),122)
  self.assertEqual(sum(x[2]*len(x[4]) for x in DETAILS),339)
  self.assertEqual(sum(x[2] for x in DETAILS if x[5]),11)
  self.assertEqual(sum(x[2] for x in DETAILS if x[0].startswith("triple_")),96)
  run(self.db,apply=False)
  self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='dia_aban_manual_backfill'").fetchone())

 def test_apply_reporting_idempotence_and_stock_untouched(self):
  run(self.db,apply=True)
  month=sales_report(self.db,channel="digikala",from_date=START,to_date=END)
  self.assertEqual(month["packs"],122)
  self.assertEqual(month["units"],339)
  self.assertEqual(month["gross"],41710000)
  nov5=sales_report(self.db,channel="digikala",from_date=DAY5,to_date=DAY5)
  self.assertEqual(nov5["packs"],11)
  self.assertEqual(nov5["gross"],3900000)
  self.assertEqual(sales_report(self.db,channel="digikala",
                   from_date="2026-11-07",to_date="2026-11-15")["packs"],0)
  self.assertEqual(len(list(self.db.execute("SELECT * FROM dia_aban_manual_backfill"))),20)
  self.assertEqual(list(self.db.execute("SELECT id,seller_stock,digikala_stock,khorshid_stock FROM master_products ORDER BY id")),self.before_stock)
  self.assertEqual(self.db.execute("SELECT COUNT(*) FROM master_stock_events").fetchone()[0],self.before_events)
  self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0],self.before_sales)
  with self.assertRaises(ImportErrorDetail):
   run(self.db,apply=True)
  self.assertEqual(len(list(self.db.execute("SELECT * FROM dia_aban_manual_backfill"))),20)

if __name__=="__main__":unittest.main()
