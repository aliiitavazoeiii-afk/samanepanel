"""Audited deletion of a wrongly entered customer receipt."""
import tempfile
import unittest
from pathlib import Path

from daily_sales_service.app import app
from daily_sales_service.engine import init_db, ImportErrorDetail
from daily_sales_service.effective_costs import today
from daily_sales_service.sister_invoices import (
    create_invoice, dispatch_invoice, delete_invoice_receipt, record_receipt,
    invoice_detail, mehr_balance, invoice_audit,
)
from daily_sales_service.sister_invoice_api import detail, receipt_delete_post


class ReceiptDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=init_db(Path(self.tmp.name)/"receipt-delete.sqlite3")
        self.addCleanup(self.db.close)
        self.day=today()
        self.db.execute("""INSERT INTO sister_finance_accounts
          (title,opening_toman,created_at) VALUES ('بانک تست',0,?)""",(self.day,))
        self.account=self.db.execute(
            "SELECT id FROM sister_finance_accounts WHERE title='بانک تست'").fetchone()[0]

    def _invoice(self):
        iid=create_invoice(
            self.db,"دهکده تست","","2026-12-09","factory",{
                "کوچک":{"qty":2,"purchase":40000,"sale":70000},
                "متوسط":{"qty":1,"purchase":50000,"sale":80000},
                "بزرگ":{"qty":0},
            })
        dispatch_invoice(self.db,iid)
        return iid

    def test_delete_extra_mine_receipt_updates_customer_due_and_bankless(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,60000,"mine",self.day,"wrong-mine")
        record_receipt(self.db,iid,20000,"mine",self.day,"real-mine")
        before=mehr_balance(self.db)["net"]
        delete_invoice_receipt(self.db,iid,rid,0,"delete-extra","واریزی تکراری")
        self.assertEqual(mehr_balance(self.db)["net"],before)
        self.assertEqual(sum(r["amount"] for r in invoice_detail(self.db,iid)[2]),20000)
        self.assertEqual(invoice_detail(self.db,iid)[0]["version"],1)
        self.assertEqual(invoice_audit(self.db,iid)[0]["action"],"receipt_delete")
        with self.assertRaises(ImportErrorDetail):
            delete_invoice_receipt(self.db,iid,rid,1,"repeat","تکراری")
        with self.assertRaises(ImportErrorDetail):
            record_receipt(self.db,iid,60000,"mine",self.day,"wrong-mine")
        rid2=record_receipt(self.db,iid,1000,"mine",self.day,"replacement")
        self.assertGreater(rid2,rid)
        self.assertEqual(self.db.execute(
            "SELECT receipt_id FROM sister_invoice_receipt_deletions"
        ).fetchone()[0],rid)

    def test_delete_mehr_receipt_compensates_ledger_without_erasing_history(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,30000,"mehr",self.day,"wrong-mehr")
        before=mehr_balance(self.db)["net"]
        delete_invoice_receipt(self.db,iid,rid,0,"delete-mehr","ثبت اشتباه")
        self.assertEqual(mehr_balance(self.db)["net"],before-30000)
        self.assertEqual(invoice_detail(self.db,iid)[2],[])
        a=list(self.db.execute("SELECT kind,credit_delta FROM sister_mehr_ledger ORDER BY id"))
        self.assertEqual(a[-2]["credit_delta"],30000)
        self.assertEqual(a[-1]["credit_delta"],-30000)
        self.assertEqual(a[-1]["kind"],"customer_to_mehr_reversal")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sister_invoice_audit").fetchone()[0],1)

    def test_bank_receipt_cancelled_in_same_transaction(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,70000,"mine",self.day,"bank-wrong",
                           account_id=self.account)
        delete_invoice_receipt(self.db,iid,rid,0,"delete-bank","ثبت تکراری")
        row=self.db.execute(
            "SELECT cancelled_at FROM sister_finance_movements WHERE reference=?",
            ("invoice-receipt:"+str(rid),)).fetchone()
        self.assertIsNotNone(row["cancelled_at"])

    def test_mismatch_rolls_back_everything(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,10000,"mehr",self.day,"bad-link")
        self.db.execute(
            "UPDATE sister_mehr_ledger SET credit_delta=9000 WHERE reference=?",
            ("invoice-receipt:"+str(rid),))
        with self.assertRaisesRegex(ImportErrorDetail,"مطابقت"):
            delete_invoice_receipt(self.db,iid,rid,0,"mismatch","اشتباه")
        self.assertEqual(len(invoice_detail(self.db,iid)[2]),1)
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM sister_invoice_receipt_deletions").fetchone()[0],0)
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM sister_invoice_audit").fetchone()[0],0)

    def test_blocks_stale_version_and_nonexistent_receipt(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,5000,"mine",self.day,"one")
        with self.assertRaises(ImportErrorDetail):
            delete_invoice_receipt(self.db,iid,rid,99,"stale","اشتباه")
        with self.assertRaises(ImportErrorDetail):
            delete_invoice_receipt(self.db,iid,99999,0,"missing","اشتباه")
        self.assertEqual(len(invoice_detail(self.db,iid)[2]),1)

    def test_visible_delete_form_and_history(self):
        iid=self._invoice()
        rid=record_receipt(self.db,iid,1000,"mine",self.day,"ui-test")
        html=detail(invoice_id=iid,conn=self.db).body.decode()
        self.assertIn("حذف این واریزی اشتباه",html)
        self.assertIn("/receipts/"+str(rid)+"/delete",html)
        delete_invoice_receipt(self.db,iid,rid,0,"remove-ui","اشتباه ثبت شده")
        html=detail(invoice_id=iid,conn=self.db).body.decode()
        self.assertIn("حذف واریزی اشتباه",html)
        self.assertNotIn("/receipts/"+str(rid)+"/delete",html)


if __name__=="__main__":
    unittest.main()
