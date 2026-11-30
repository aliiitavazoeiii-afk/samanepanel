"""DIA historical COGS reconciliation: atomic, stock-neutral and repeat safe."""
import tempfile,unittest
from pathlib import Path
import daily_sales_service.app
from daily_sales_service.engine import init_db,ImportErrorDetail
from daily_sales_service.master_engine import add_master
from daily_sales_service.dia_aban_backfill import run
from daily_sales_service.dia_historical_cost_reconcile_v1 import build_plan,apply,totals

class DiaHistoricalCorrectionTest(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory()
  self.addCleanup(temp.cleanup)
  self.conn=init_db(Path(temp.name)/"historical.sqlite3")
  self.addCleanup(self.conn.close)
  for code,color in (("DI-W-01","راه راه مشکی"),("DI-W-02","سرمه ای"),
                     ("DI-W-03","سفید"),("DI-W-04","مشکی")):
   for size in ("M","L","XL","XXL"):
    add_master(self.conn,"شورت زنانه دیا",code,"DIA "+color,size,color,0,65000)
  run(self.conn,apply=True)
  # New backfills correctly use 25k for navy M, including two-packs.
  # Recreate the OLD production snapshot (2 x 65k) in this isolated DB
  # so historical reconciliation can prove it repairs the original error.
  actual=self.conn.execute("""SELECT unit_cost_toman FROM dia_aban_manual_backfill
    WHERE batch_key='dia-aban-1405-days-01-15-v1' AND row_key='navynavy_M'""").fetchone()[0]
  self.assertEqual(actual,50000)
  self.conn.execute("""UPDATE dia_aban_manual_backfill SET unit_cost_toman=130000
    WHERE batch_key='dia-aban-1405-days-01-15-v1' AND row_key='navynavy_M'""")

 def snapshots(self):
  return [tuple(row) for row in self.conn.execute(
    "SELECT id,seller_stock,khorshid_stock,digikala_stock FROM master_products ORDER BY id")]

 def test_abans_only_navy_m_double_pack_corrects_80k_without_stock(self):
  plan=build_plan(self.conn)
  self.assertEqual(len(plan),1)
  self.assertEqual(plan[0]["source"],"dia-aban")
  self.assertTrue(plan[0]["key"].endswith(":navynavy_M"))
  self.assertEqual((plan[0]["old"],plan[0]["new"],plan[0]["delta"]),(130000,50000,-80000))
  before=self.snapshots()
  stats=totals(plan)
  result=apply(self.conn,stats["rows"],stats["total_cogs_delta"],stats["digest"])
  self.assertEqual(result["total_profit_delta"],80000)
  self.assertEqual(self.snapshots(),before)
  self.assertEqual(len(build_plan(self.conn)),0)
  self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM dia_cogs_correction_audit_v1").fetchone()[0],1)
  self.assertEqual(self.conn.execute("SELECT unit_cost_toman FROM dia_aban_manual_backfill WHERE row_key='navynavy_M'").fetchone()[0],50000)
  with self.assertRaises(ImportErrorDetail):
   apply(self.conn,stats["rows"],stats["total_cogs_delta"],stats["digest"])
  self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM dia_cogs_correction_audit_v1").fetchone()[0],1)

 def test_wrong_expected_delta_rolls_back_everything(self):
  before=self.snapshots()
  original=self.conn.execute("SELECT unit_cost_toman FROM dia_aban_manual_backfill WHERE row_key='navynavy_M'").fetchone()[0]
  stats=totals(build_plan(self.conn))
  with self.assertRaises(ImportErrorDetail):
   apply(self.conn,stats["rows"],stats["total_cogs_delta"]+100,stats["digest"])
  self.assertEqual(self.snapshots(),before)
  self.assertEqual(self.conn.execute("SELECT unit_cost_toman FROM dia_aban_manual_backfill WHERE row_key='navynavy_M'").fetchone()[0],original)
  self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='dia_cogs_correction_audit_v1'").fetchone()[0],0)

 def test_digest_mismatch_rejected(self):
  stats=totals(build_plan(self.conn))
  with self.assertRaises(ImportErrorDetail):
   apply(self.conn,stats["rows"],stats["total_cogs_delta"],"wrong-digest")
  self.assertEqual(self.conn.execute("SELECT unit_cost_toman FROM dia_aban_manual_backfill WHERE row_key='navynavy_M'").fetchone()[0],130000)

if __name__=="__main__":unittest.main()
