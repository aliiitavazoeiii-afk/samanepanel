"""Postage income vs common real postage, including immutable legacy shipping costs."""
import tempfile,unittest
from pathlib import Path
from daily_sales_service.engine import init_db,ImportErrorDetail
import daily_sales_service.app
from daily_sales_service.sister_invoices import submit_invoice,invoice_detail
from daily_sales_service.sister_finance_logic import invoice_claims
from daily_sales_service.mold_daily_orders_v1 import save_daily_order
from daily_sales_service.sister_finance_logic import sales_report
from daily_sales_service.sister_outgoings import record_outgoing,expense_total
from daily_sales_service.sister_business_cash_v1 import business_snapshot,unallocated_summary
from daily_sales_service.sister_finance_api import business_report_snapshot

DAY="2026-11-28"
def small_line(n=2):
 return {"کوچک":{"qty":n,"sale":120000,"purchase":65000}}

class SharedPostAccountingTests(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.conn=init_db(Path(tmp.name)/"post.sqlite3")
  self.addCleanup(self.conn.close)
 def scalar(self,sql):
  return self.conn.execute(sql).fetchone()[0]
 def test_new_invoice_collected_postage_is_revenue_not_expense(self):
  iid=submit_invoice(self.conn,"مشتری تست پست","",DAY,"factory",small_line(),"",
       "new-post-invoice",initial_amount="260000",destination="mine",
       shipping_charge="20000")
  self.assertEqual(invoice_detail(self.conn,iid)[0]["shipping_charge_toman"],20000)
  self.assertEqual(invoice_claims(self.conn)["customer_receivable"],0)
  report=sales_report(self.conn,"mold",DAY,DAY)
  self.assertEqual(report["gross"],260000)
  self.assertEqual(report["shipping_income"],20000)
  self.assertEqual(report["shipping"],0)
  self.assertEqual(report["profit"],130000)
  self.assertEqual(self.scalar("SELECT COUNT(*) FROM sister_manual_outgoings"),0)
 def test_shared_post_is_one_company_expense_not_business_cash(self):
  iid=save_daily_order(self.conn,DAY,"factory",small_line(),20000,"daily-post-1",
                       customer_name="مشتری تست دوم",
                       initial_amount=260000)
  self.assertEqual(self.scalar("SELECT shipping_toman FROM sister_mold_daily_orders"),0)
  self.assertEqual(self.scalar("SELECT shipping_charge_toman FROM sister_invoices"),20000)
  record_outgoing(self.conn,"expense:post",18000,DAY,"post-shared-1",
                  item_description="بسته‌های دیا و قالب",business_code="shared")
  self.assertEqual(expense_total(self.conn),18000)
  self.assertEqual(self.scalar("SELECT COUNT(*) FROM sister_manual_outgoings"),1)
  self.assertEqual(unallocated_summary(self.conn)["outgoings_count"],0)
  info=business_report_snapshot(self.conn,DAY,DAY)
  self.assertEqual(info["shared_post_toman"],18000)
  self.assertEqual(info["shared_post_count"],1)
  self.assertEqual(info["net_profit_after_shared_post"],112000)
  mold=next(x for x in business_snapshot(self.conn) if x["code"]=="mold")
  self.assertEqual(mold["known_net"],260000)
  self.assertIsNone(mold["cash_balance"])
  row=self.conn.execute("SELECT item_description,business_code FROM sister_manual_outgoings").fetchone()
  self.assertIsNone(row["business_code"])
  self.assertTrue(row["item_description"].startswith("[مشترک]"))
 def test_legacy_per_order_post_cost_keeps_old_profit(self):
  iid=save_daily_order(self.conn,DAY,"factory",small_line(),0,"old-post-1",
                       customer_name="مشتری تست سوم",initial_amount=240000)
  self.conn.execute("UPDATE sister_mold_daily_orders SET shipping_toman=12000 WHERE invoice_id=?",(iid,))
  report=sales_report(self.conn,"mold",DAY,DAY)
  self.assertEqual(report["gross"],240000)
  self.assertEqual(report["shipping"],12000)
  self.assertEqual(report["shipping_income"],0)
  self.assertEqual(report["profit"],98000)
  cash=next(x for x in business_snapshot(self.conn) if x["code"]=="mold")
  self.assertEqual(cash["known_net"],228000)
 def test_shared_is_restricted_to_post(self):
  with self.assertRaises(ImportErrorDetail):
   record_outgoing(self.conn,"expense:carton",10000,DAY,"invalid-shared",
                  business_code="shared",item_description="کارتن")
  self.assertEqual(self.scalar("SELECT COUNT(*) FROM sister_manual_outgoings"),0)

if __name__=="__main__":
 unittest.main()
