"""Excel-like cashbook: no invented receipts, no doubled COGS, auditable rows."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.sister_cashbook_ledger_v1 import cashbook_snapshot
from daily_sales_service.sister_business_cash_v1 import (
    business_snapshot, set_business_opening, record_cash_operation,
    unallocated_summary,
)
from daily_sales_service.sister_outgoings import record_outgoing


def sale(day="2026-11-23", business="دیا", gross=500000, fees=100000, cogs=300000):
    return dict(sale_date=day,business=business,source="digikala",kind="digikala",
        title="Sample",packs=1,units=1,gross=gross,fees=fees,net=gross-fees,
        cogs=cogs,shipping=0)


class ExcelStyleCashbookTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn=init_db(Path(tmp.name)/"cashbook.sqlite3")
        self.addCleanup(self.conn.close)
        self.platform_id=int(self.conn.execute(
            "SELECT id FROM sister_finance_parties WHERE code='digikala'"
        ).fetchone()[0])

    def insert_platform_cash(self, amount, code, key, when="2026-11-22"):
        self.conn.execute("""INSERT INTO sister_unallocated_receipts
            (party_id,amount_toman,movement_date,request_key,created_at,business_code)
            VALUES (?,?,?,?,?,?)""",
            (self.platform_id,amount,when,key,when,code))

    def test_cashbook_balance_ledger_and_profit_are_independent(self):
        c=self.conn
        set_business_opening(c,"dia","2026-11-20",1000000,0,"open-excel")
        record_cash_operation(c,"dia","deposit","owner_capital",100000,
                              "2026-11-21","capital-100")
        self.insert_platform_cash(200000,"dia","payout-dia")
        expense_id=record_outgoing(c,"expense:current",80000,"2026-11-23",
                        "fabric-expense",business_code="dia",
                        item_description="پارچه و دوخت")
        supplier_id=record_outgoing(c,"supplier:other",50000,"2026-11-24",
                        "supplier-ali",other_supplier="علی",business_code="dia",
                        item_description="تسویه تولید")
        record_cash_operation(c,"dia","withdrawal","owner",20000,
                              "2026-11-25","owner-draw",note="برداشت شریک")
        with patch("daily_sales_service.business_period_report_v1.sale_lines",
                   return_value=[sale()]):
            book=cashbook_snapshot(c,"dia",as_of="2026-11-30")
        self.assertEqual(book["inflow"],300000)
        self.assertEqual(book["outflow"],150000)
        self.assertEqual(book["cash_toman"],1150000)
        self.assertEqual(book["entries"][-1]["running"],1150000)
        self.assertEqual(book["sales_net"],400000)
        self.assertEqual(book["sales_profit"],100000)
        self.assertEqual(book["profit_after_expenses"],20000)
        self.assertEqual(book["sale_net_less_payments"],250000)
        self.assertEqual(book["unknown_cost_lines"],0)
        descriptions=[x["description"] for x in book["entries"]]
        self.assertTrue(any("پارچه و دوخت" in x for x in descriptions))
        self.assertTrue(any("علی" in x for x in descriptions))
        self.assertTrue(any("برداشت شریک" in x for x in descriptions))
        self.assertEqual(len(book["entries"]),5)
        self.assertTrue(any(x["source"]=="outgoing:"+str(expense_id)
                            for x in book["entries"]))
        self.assertTrue(any(x["source"]=="outgoing:"+str(supplier_id)
                            for x in book["entries"]))

    def test_missing_opening_is_unknown_even_with_paid_sales(self):
        self.insert_platform_cash(120000,"dia","payout-unverified")
        with patch("daily_sales_service.business_period_report_v1.sale_lines",
                   return_value=[sale()]):
            result=cashbook_snapshot(self.conn,"dia",as_of="2026-11-30")
        self.assertIsNone(result["cash_toman"])
        self.assertIsNone(result["entries"][-1]["running"])
        self.assertEqual(result["sales_net"],400000)
        from daily_sales_service.sister_business_cash_ui_v1 import page_cashbox
        html=page_cashbox(self.conn,business="dia").body.decode("utf-8")
        self.assertIn("دفتر صندوق و سود",html)
        self.assertIn("مانده واقعی صندوق هنوز مشخص نیست",html)
        self.assertIn("ریز دفتر صندوق",html)
        self.assertIn('name="business"',html)

    def test_shared_bank_payouts_cannot_become_dia_cash(self):
        self.insert_platform_cash(79501300,None,"r1")
        self.insert_platform_cash(54739000,None,"r2")
        self.insert_platform_cash(74814300,"all_businesses","r3")
        self.insert_platform_cash(144075000,"all_businesses","r4")
        self.insert_platform_cash(60300000,"all_businesses","r5")
        summary=unallocated_summary(self.conn)
        self.assertEqual(summary["receipts_count"],5)
        self.assertEqual(summary["receipts_toman"],413429600)
        with patch("daily_sales_service.business_period_report_v1.sale_lines",
                   return_value=[]):
            book=cashbook_snapshot(self.conn,"dia",as_of="2026-11-30")
        self.assertEqual(book["inflow"],0)
        self.assertEqual(book["unallocated"]["receipts_toman"],413429600)
        self.assertIsNone(book["cash_toman"])


if __name__=="__main__":
    unittest.main()
