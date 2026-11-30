"""Regression tests for multi-sale per-day mold invoicing and financial integration."""
import tempfile
import unittest
from pathlib import Path
from daily_sales_service.engine import init_db,ImportErrorDetail
from daily_sales_service.master_engine import add_master
from daily_sales_service.mold_daily_orders_v1 import save_daily_order,order_history
from daily_sales_service.sister_finance_logic import sales_report,business_sales_report
from daily_sales_service.sister_business_cash_v1 import business_snapshot

DAY="2026-11-28"
def lines(small=(0,0,0,None),medium=(0,0,0,None),large=(0,0,0,None)):
    return {size:{"qty":data[0],"purchase":data[1],"sale":data[2],"master_id":data[3]}
            for size,data in zip(("کوچک","متوسط","بزرگ"),(small,medium,large))}

class MoldDailySaleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn=init_db(Path(self.tmp.name)/"test.sqlite3")
        self.addCleanup(self.conn.close)

    def value(self,sql,args=()):
        return self.conn.execute(sql,args).fetchone()[0]

    def test_multiple_factory_sales_one_day_with_shipping_and_financial_totals(self):
        c=self.conn
        first=save_daily_order(c,DAY,"factory",
             lines(small=(3,60000,120000,None),
                   large=(2,75000,140000,None)),
             shipping=45000,request_key="daily-factory-1",customer_name="خریدار اول",
             initial_amount=200000,destination="mine")
        second=save_daily_order(c,DAY,"factory",
             lines(medium=(4,67000,130000,None)),
             shipping=30000,request_key="daily-factory-2",customer_name="خریدار دوم",
             initial_amount=150000,destination="mehr")
        self.assertNotEqual(first,second)
        self.assertEqual(save_daily_order(c,DAY,"factory",
             lines(small=(3,60000,120000,None),
                   large=(2,75000,140000,None)),
             shipping=45000,request_key="daily-factory-1",customer_name="خریدار اول",
             initial_amount=200000,destination="mine"),first)
        daily=order_history(c,DAY)
        self.assertEqual(len(daily),2)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_invoices"),2)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_invoice_receipts"),2)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_mold_daily_orders"),2)
        self.assertEqual(self.value("SELECT COUNT(*) FROM master_stock_events"),0)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_mehr_ledger WHERE kind='factory_invoice'"),2)
        self.assertEqual(self.value("SELECT SUM(debt_delta) FROM sister_mehr_ledger WHERE kind='factory_invoice'"),3*60000+2*75000+4*67000)
        self.assertEqual(self.value("SELECT SUM(credit_delta) FROM sister_mehr_ledger WHERE kind='customer_to_mehr'"),150000)
        self.assertEqual(self.value("SELECT SUM(shipping_toman) FROM sister_mold_daily_orders"),0)
        self.assertEqual(self.value("SELECT SUM(shipping_charge_toman) FROM sister_invoices"),75000)
        gross=3*120000+2*140000+4*130000
        cost=3*60000+2*75000+4*67000
        report=sales_report(c,"mold",DAY,DAY)
        self.assertEqual(report["orders"],2)
        self.assertEqual(report["units"],9)
        self.assertEqual(report["gross"],gross+75000)
        self.assertEqual(report["shipping_income"],75000)
        self.assertEqual(report["cogs_known"],cost)
        self.assertEqual(report["shipping"],0)
        self.assertEqual(report["profit"],gross+75000-cost)
        business=next(r for r in business_sales_report(c,"mold",DAY,DAY) if r["business"]=="قالب")
        self.assertEqual(business["profit"],gross+75000-cost)
        cash=next(r for r in business_snapshot(c) if r["code"]=="mold")
        # Owner receives 200k, pays post 75k; the 150k to Mehr stays in Mehr.
        self.assertEqual(cash["known_net"],200000)
        self.assertEqual(daily[0]["balance"],4*130000+30000-150000)

    def test_home_sale_deducts_selected_sku_only(self):
        c=self.conn
        small=add_master(c,"قالب","MOLD-SM-TEST","قالب کوچک تست",size="کوچک",color="مشکی",cost=65000)
        medium=add_master(c,"قالب","MOLD-MD-TEST","قالب متوسط تست",size="متوسط",color="مشکی",cost=67000)
        c.execute("UPDATE master_products SET seller_stock=25 WHERE id IN (?,?)",(small,medium))
        invoice=save_daily_order(c,DAY,"home",
              lines(small=(5,65000,120000,small),
                    medium=(3,67000,130000,medium)),
              shipping=18000,request_key="daily-home-1",
              customer_name="فروش حضوری")
        self.assertEqual(self.value("SELECT seller_stock FROM master_products WHERE id=?",(small,)),20)
        self.assertEqual(self.value("SELECT seller_stock FROM master_products WHERE id=?",(medium,)),22)
        self.assertEqual(self.value("SELECT COUNT(*) FROM master_stock_events WHERE reference=?",("sister-invoice:"+str(invoice),)),2)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_mehr_ledger WHERE kind='factory_invoice'"),0)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_mold_daily_orders"),1)
        self.assertEqual(sales_report(c,"mold",DAY,DAY)["profit"],5*(120000-65000)+3*(130000-67000)+18000)

    def test_invalid_order_rolls_back_and_keeps_money_stock(self):
        c=self.conn
        with self.assertRaises(ImportErrorDetail):
            save_daily_order(c,DAY,"factory",lines(large=(1,0,140000,None)),
                             shipping=20000,request_key="invalid-cost")
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_invoices"),0)
        self.assertEqual(self.value("SELECT COUNT(*) FROM sister_mehr_ledger"),0)
        with self.assertRaises(ImportErrorDetail):
            save_daily_order(c,DAY,"home",lines(small=(1,50000,120000,None)),
                             shipping=20000,request_key="invalid-home")

    def test_live_calculator_accepts_grouped_persian_money(self):
        # The global Django ERP turns monetary number inputs into formatted
        # text (e.g. 120٬000); live calculation must normalize such values.
        from daily_sales_service.mold_daily_ui_v1 import daily_mold_page
        import re
        html=daily_mold_page(self.conn,DAY).body.decode("utf-8")
        self.assertIn("var moneyRaw=function(value)",html)
        self.assertIn("Number(moneyRaw(field?field.value:\"\"))",html)
        self.assertIn(r"/[٬,\s\u00a0]/g",html)
        normal=lambda v: int(re.sub(r"[٬,\s\u00a0]", "", str(v).translate(
            str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩","01234567890123456789"))))
        for raw in ("120٬000","120,000","۱۲۰٬۰۰۰","١٢٠٬٠٠٠","120 000"):
            self.assertEqual(normal(raw),120000)
        qty,price,purchase,shipping=3,normal("۱۲۰٬۰۰۰"),normal("۶۵٬۰۰۰"),normal("۲۰٬۰۰۰")
        self.assertEqual(qty*price,360000)
        self.assertEqual(qty*(price-purchase)+shipping,185000)

    def test_page_has_three_size_rows_and_post_link(self):
        from daily_sales_service.mold_daily_ui_v1 import daily_mold_page
        body=daily_mold_page(self.conn,DAY).body.decode("utf-8")
        for marker in ('name="qty_small"','name="qty_medium"','name="qty_large"',
                       'name="shipping"','name="origin"',
                       'platforms/mold/daily/add','id="mold-daily-profit"'):
            self.assertIn(marker,body)

if __name__=="__main__":unittest.main()
