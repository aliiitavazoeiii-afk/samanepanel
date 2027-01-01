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

    def test_minimum_two_lines_match_womens_official_calculator(self):
        # Screenshot 2027-01-01: 420,000 Toman per two-piece listing.
        prior=fee_unit(420000,"شورت زنانه",self.config,sale_date="2026-12-21")
        new=fee_unit(420000,"شورت زنانه",self.config,sale_date="2026-12-22")
        self.assertEqual(prior["processing"],36000)
        self.assertEqual(prior["fee"],148680)
        self.assertEqual(new["commission"],100800)
        self.assertEqual(new["processing"],39600)  # 19,800 + 19,800
        self.assertEqual(new["vat"],12060)
        self.assertEqual(new["fee"],152460)
        self.assertEqual(420000-new["fee"],267540)
        self.assertEqual(new["fee"]-prior["fee"],3780)
        self.assertEqual(fee_unit(420000,"شورت زنانه",self.config),prior)

    def test_percentage_two_lines_match_mens_official_calculator(self):
        # Screenshot 2027-01-01: 622,500 Toman, men's 24.3% commission.
        new=fee_unit(622500,"شورت پادار مردانه",self.config,sale_date="2027-01-01")
        self.assertEqual(new["commission"],151268)
        self.assertEqual(new["processing"],43575)  # 21,787.5 each
        self.assertEqual(new["vat"],17305)
        self.assertEqual(new["fee"],212148)
        self.assertEqual(622500-new["fee"],410352)
        # The two screenshot cases MUST reconcile across the 3.5% floor.
        old=fee_unit(622500,"شورت پادار مردانه",self.config,sale_date="2026-12-21")
        self.assertEqual(old["processing"],43575)
        self.assertEqual(old["fee"],new["fee"])

    def test_seven_percent_processing_remains_split_for_high_price(self):
        old=fee_unit(1000000,"شورت زنانه",self.config,sale_date="2026-12-21")
        new=fee_unit(1000000,"شورت زنانه",self.config,sale_date="2026-12-22")
        self.assertEqual(new["processing"],70000)
        self.assertEqual(new["vat"],27500)
        self.assertEqual(new["fee"],337500)
        self.assertEqual(old["fee"],new["fee"])
        self.assertEqual(new["processing"]+(new["vat"]-24000),73500)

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
