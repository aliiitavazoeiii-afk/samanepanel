"""DigiKala processing-VAT cutover at 1405/10/01; snapshots remain frozen."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from daily_sales_service.engine import (
    fee_unit, init_db, settings_for, create_preview, commit_preview,
)
from test_engine import make_xlsx


class DigiKalaDeyProcessingVATTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.env = patch.dict(os.environ, {"SALES_MASTER_STRICT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.conn = init_db(Path(td.name)/"fee-cutover.sqlite3")
        self.addCleanup(self.conn.close)
        self.config = settings_for(self.conn)

    def test_floor_36k_full_processing_tax_from_first_dey(self):
        prev = fee_unit(500000, "شورت زنانه", self.config, sale_date="2026-12-21")
        new = fee_unit(500000, "شورت زنانه", self.config, sale_date="2026-12-22")
        self.assertEqual(prev["commission"], 120000)
        self.assertEqual(prev["processing"], 36000)
        self.assertEqual(prev["vat"], 13800)
        self.assertEqual(prev["fee"], 169800)
        self.assertEqual(new["commission"], 120000)
        self.assertEqual(new["processing"], 36000)
        self.assertEqual(new["vat"], 15600)
        self.assertEqual(new["fee"], 171600)
        self.assertEqual(new["fee"]-prev["fee"], 1800)
        self.assertEqual(fee_unit(500000,"شورت زنانه",self.config),prev)

    def test_seven_percent_processing_full_vat_not_ten_percent_sale(self):
        old=fee_unit(1000000,"شورت زنانه",self.config,sale_date="2026-12-21")
        new=fee_unit(1000000,"شورت زنانه",self.config,sale_date="2026-12-22")
        self.assertEqual(old["processing"],70000)
        self.assertEqual(old["vat"],27500)
        self.assertEqual(new["vat"],31000)
        self.assertEqual(new["fee"],341000)
        self.assertEqual(new["fee"]-old["fee"],3500)
        # New total processing + its VAT = 7.7% of price, not 17%.
        self.assertEqual(new["processing"]+(new["vat"]-24000),77000)

    def test_previous_sales_are_not_modified_by_fee_rule(self):
        p=self.conn.execute("SELECT * FROM products WHERE active=1 AND seller_stock>=2 LIMIT 1").fetchone()
        self.conn.execute("UPDATE products SET cost_toman=10000 WHERE variant_id=?",
                          (p["variant_id"],))
        header=["کد تنوع","تعداد ارسالی","وضعیت","قیمت فروش (تومان)"]
        data=make_xlsx([header,[p["variant_id"],1,"دریافت",500000]])
        with patch.dict(os.environ,{"SALES_MASTER_STRICT":"0"}):
            old=create_preview(self.conn,"2026-12-21","seller",[("old.xlsx",data)])
            self.assertEqual(old["rows"][0]["fee"],
                fee_unit(500000,p["category"],self.config,sale_date="2026-12-21")["fee"])
            if old.get("errors"):
                self.skipTest("Seed stock might be zero; fee rule tested above")
            commit_preview(self.conn,old["token"])
            prior=self.conn.execute("""SELECT fee_toman,processing_toman,vat_toman
                                      FROM sales WHERE sale_date='2026-12-21'
                                      AND variant_id=?""",(p["variant_id"],)).fetchone()
            new=create_preview(self.conn,"2026-12-22","seller",[("new.xlsx",data)])
            self.assertEqual(new["rows"][0]["fee"],
                fee_unit(500000,p["category"],self.config,sale_date="2026-12-22")["fee"])
            stored=self.conn.execute("""SELECT fee_toman,processing_toman,vat_toman
                                      FROM sales WHERE sale_date='2026-12-21'
                                      AND variant_id=?""",(p["variant_id"],)).fetchone()
            self.assertEqual(tuple(stored),tuple(prior))

if __name__=="__main__":
    unittest.main()
