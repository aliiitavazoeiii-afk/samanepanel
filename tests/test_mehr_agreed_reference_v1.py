"""Never rewrite Mehr's ledger to present the dated, owner-agreed statement."""
import tempfile, unittest
from pathlib import Path
from daily_sales_service.engine import init_db
from daily_sales_service.sister_invoices import create_invoice,dispatch_invoice,record_receipt
from daily_sales_service.mehr_agreed_reference_v1 import agreed_reference_snapshot
from daily_sales_service.app import app
from daily_sales_service.sister_invoice_api import supplier

class ReferenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.addCleanup(self.tmp.cleanup)
  self.c=init_db(Path(self.tmp.name)/"test.sqlite3")
  self.addCleanup(self.c.close)
 def test_missing_open_invoices_disables_illustrative_current_figure(self):
  x=agreed_reference_snapshot(self.c)
  self.assertFalse(x["valid"])
  html=supplier(conn=self.c).body.decode()
  self.assertIn("مانده توافقی تاریخی مه مهر",html)
  self.assertNotIn("جمع مرجع و پول قابل تسویه بررسی‌شده",html)
 def test_historical_reference_never_posts_ledger_entry(self):
  before=self.c.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0]
  agreed_reference_snapshot(self.c)
  self.assertEqual(before,self.c.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0])
if __name__=="__main__": unittest.main()
