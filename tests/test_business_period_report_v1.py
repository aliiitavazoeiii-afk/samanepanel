"""Read-only comprehensive sales report: Persian periods and allocation invariants."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import daily_sales_service.app  # Initialize router graph before finance modules.
from daily_sales_service.engine import init_db
from daily_sales_service.business_period_report_v1 import (
    business_period_report, gregorian_to_jalali, jalali_to_gregorian, period_dates
)


def sale(day, business, source, gross, fees, cogs, *, shipping=0, units=1, key="1"):
    return {"sale_date":day,"business":business,"source":source,
            "kind":"invoice" if source=="mold" else "digikala",
            "sale_id":key,"title":"Test item","packs":1,"units":units,
            "gross":gross,"fees":fees,"net":gross-fees,
            "cogs":cogs,"shipping":shipping,"profit":None if cogs is None
                else gross-fees-cogs-shipping}


class BusinessPeriodReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = init_db(Path(self.tmp.name)/"period-report.sqlite3")
        self.addCleanup(self.conn.close)

    def test_known_persian_dates_and_leap_boundary(self):
        from datetime import date
        for y,m,d,gregorian in (
            (1405,1,1,date(2026,3,21)),
            (1405,7,1,date(2026,9,23)),
            (1405,10,4,date(2026,12,25)),
            (1405,12,29,date(2027,3,20)),
            (1406,1,1,date(2027,3,21)),
            (1403,1,1,date(2024,3,20)),
        ):
            self.assertEqual(jalali_to_gregorian(y,m,d),gregorian)
            self.assertEqual(gregorian_to_jalali(gregorian),(y,m,d))
        with self.assertRaises(Exception):
            jalali_to_gregorian(1405,12,30)

    def test_month_half_year_and_year_period_boundaries(self):
        self.assertEqual(period_dates("month","1405","10"),
                         ("2026-12-22","2027-01-20"))
        self.assertEqual(period_dates("half","1405",half="1"),
                         ("2026-03-21","2026-09-22"))
        self.assertEqual(period_dates("half","1405",half="2"),
                         ("2026-09-23","2027-03-20"))
        self.assertEqual(period_dates("year","1405"),
                         ("2026-03-21","2027-03-20"))
        with self.assertRaises(Exception):
            period_dates("custom",start="2026-12-25",end="2026-12-24")
        self.assertEqual(period_dates("all"),(None,None))

    def test_per_brand_month_and_channel_reconcile(self):
        entries = [
            sale("2026-12-25","دیا","digikala",400000,80000,200000,units=2,key="d"),
            sale("2026-12-02","دارما","site",150000,0,90000,key="a"),
            sale("2026-12-25","قالب","mold",300000,0,190000,shipping=10000,key="m"),
            sale("2026-11-28","نامشخص / نیازمند اتصال","digikala",50000,10000,30000,key="u"),
        ]
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            all_report=business_period_report(self.conn)
        self.assertEqual(all_report["total"]["gross"],900000)
        self.assertEqual(all_report["total"]["sales_profit"],290000)
        self.assertEqual(sum(x["gross"] for x in all_report["businesses"]),850000)
        self.assertEqual(all_report["unmapped_rows"],1)
        self.assertEqual(sum(x["gross"] for x in all_report["channels"]),900000)
        self.assertEqual(sum(x["gross"] for x in all_report["months"]),900000)
        self.assertEqual([x["month"] for x in all_report["months"]],["1405/10","1405/09"])
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            single=business_period_report(self.conn,business="dia")
        self.assertEqual(single["total"]["gross"],400000)
        self.assertEqual(single["total"]["sales_profit"],120000)
        self.assertEqual(len(single["businesses"]),1)

    def test_monthly_brand_rows_reconcile_and_honor_filters(self):
        entries = [
            sale("2026-11-21","دیا","digikala",100000,20000,50000,key="d8"),
            sale("2026-11-22","دیا","digikala",200000,40000,100000,key="d9"),
            sale("2026-11-23","دارما","digikala",90000,10000,40000,key="a9"),
            sale("2026-12-25","بادیگارد","site",150000,0,70000,key="b10"),
            sale("2026-12-25","قالب","mold",120000,0,60000,key="m10"),
        ]
        self.conn.execute("""INSERT INTO sister_manual_outgoings
            (kind,category,amount_toman,paid_on,request_key,business_code,item_description,created_at)
            VALUES('expense','current',7000,'2026-11-22','monthly-dia-cost','dia','Current','2026-11-22')""")
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            report=business_period_report(self.conn)
        matrix={(r["month"],r["code"]):r for r in report["monthly_businesses"]}
        self.assertEqual(len(matrix),12)  # 3 months x 4 distinct businesses
        self.assertEqual(matrix["1405/09","dia"]["gross"],200000)
        self.assertEqual(matrix["1405/09","dia"]["net"],160000)
        self.assertEqual(matrix["1405/09","dia"]["sales_profit"],60000)
        self.assertEqual(matrix["1405/09","dia"]["other_expenses"],7000)
        self.assertEqual(matrix["1405/09","dia"]["profit_after_expenses"],53000)
        self.assertEqual(matrix["1405/09","darma"]["gross"],90000)
        self.assertEqual(matrix["1405/10","bodyguard"]["gross"],150000)
        self.assertEqual(matrix["1405/08","dia"]["gross"],100000)
        for month in {r["month"] for r in report["monthly_businesses"]}:
            self.assertEqual(sum(r["gross"] for r in report["monthly_businesses"]
                                 if r["month"]==month),
                             next(r["gross"] for r in report["months"] if r["month"]==month))
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            dia=business_period_report(self.conn,business="dia")
            channel=business_period_report(self.conn,business="dia",channel="digikala")
        self.assertTrue(all(r["code"]=="dia" for r in dia["monthly_businesses"]))
        self.assertEqual(dia["total"]["gross"],300000)
        self.assertEqual(channel["total"]["other_expenses"],0)
        self.assertEqual(sum(r["other_expenses"] for r in channel["monthly_businesses"]),0)

    def test_brand_shortcuts_and_monthly_table_are_visible(self):
        from daily_sales_service.business_report_ui_v1 import render_business_sales
        entries = [sale("2026-12-25","دیا","digikala",100000,20000,30000,key="d")]
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            page=render_business_sales(self.conn,period="month",jy="1405",jm="10")
        html=page.body.decode("utf-8")
        self.assertIn("از تاریخ",html)
        self.assertIn("تا تاریخ",html)
        self.assertIn("گزارش ماهانه به تفکیک هر کسب‌وکار",html)
        self.assertIn('business=dia',html)
        self.assertIn('business=darma',html)
        self.assertIn('business=bodyguard',html)
        self.assertIn('business=mold',html)
        self.assertIn("خالص پس از کارمزد",html)
        self.assertIn("نتیجه پس از هزینه‌ها",html)

    def test_single_date_range_and_optional_persian_picker(self):
        from daily_sales_service.business_report_ui_v1 import render_business_sales
        entries=[sale("2026-12-25","دیا","digikala",100000,20000,30000,key="one")]
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            response=render_business_sales(self.conn)
            filtered=render_business_sales(self.conn,start="2026-12-22",end="2027-01-01",
                                          business="dia",channel="digikala")
        html=response.body.decode("utf-8")
        selected=filtered.body.decode("utf-8")
        for option in ('name="start"','name="end"','name="business"','name="channel"'):
            self.assertIn(option,html)
        for obsolete in ('name="period"','name="jy"','name="jm"','name="half"'):
            self.assertNotIn(obsolete,html)
        self.assertIn('value=""',html)
        self.assertIn('value="2026-12-22"',selected)
        self.assertIn('value="2027-01-01"',selected)
        self.assertIn('business=dia',selected)
        self.assertIn('channel=digikala',selected)

    def test_old_month_link_converts_to_same_range_and_preserves_channel(self):
        from daily_sales_service.business_report_ui_v1 import render_business_sales
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=[]):
            res=render_business_sales(self.conn,period="month",jy="1405",jm="8",
                                      channel="digikala")
        html=res.body.decode("utf-8")
        self.assertIn('value="2026-10-23"',html)
        self.assertIn('value="2026-11-21"',html)
        self.assertNotIn('name="period"',html)

    def test_unknown_cost_is_never_zero_profit(self):
        with patch("daily_sales_service.business_period_report_v1.sale_lines",
                   return_value=[sale("2026-12-25","دیا","digikala",100000,0,None)]):
            value=business_period_report(self.conn)
        self.assertIsNone(value["total"]["sales_profit"])
        self.assertIsNone(value["total"]["profit_after_expenses"])
        self.assertIsNone(value["months"][0]["profit_after_expenses"])

    def test_direct_expenses_and_shared_post_are_not_double_booked(self):
        self.conn.execute("""INSERT INTO sister_manual_outgoings
           (kind,category,amount_toman,paid_on,request_key,business_code,item_description,created_at)
           VALUES('expense','other',10000,'2026-12-25','period-dia-expense','dia','Other','2026-12-25')""")
        self.conn.execute("""INSERT INTO sister_manual_outgoings
           (kind,category,amount_toman,paid_on,request_key,business_code,item_description,created_at)
           VALUES('expense','post',4000,'2026-12-25','period-shared-post',NULL,'[مشترک] shipping','2026-12-25')""")
        entries=[sale("2026-12-25","دیا","digikala",100000,10000,40000)]
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            whole=business_period_report(self.conn)
            dia=business_period_report(self.conn,business="dia")
        self.assertEqual(whole["total"]["sales_profit"],50000)
        self.assertEqual(whole["total"]["other_expenses"],10000)
        self.assertEqual(whole["shared_post_toman"],4000)
        self.assertEqual(whole["company_profit_after_shared_post"],36000)
        self.assertEqual(whole["months"][0]["company_profit_after_shared_post"],36000)
        self.assertEqual(dia["total"]["profit_after_expenses"],40000)
        self.assertEqual(dia["shared_post_toman"],0)
        self.assertIsNone(dia["company_profit_after_shared_post"])

    def test_channel_filter_excludes_business_wide_expenses(self):
        self.conn.execute("""INSERT INTO sister_manual_outgoings
           (kind,category,amount_toman,paid_on,request_key,business_code,item_description,created_at)
           VALUES('expense','other',25000,'2026-12-25','period-only-expense','dia','Other','2026-12-25')""")
        entries = [sale("2026-12-25","دیا","digikala",100000,20000,30000)]
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            filtered=business_period_report(self.conn,channel="digikala",business="dia")
            all_channels=business_period_report(self.conn,business="dia")
        self.assertEqual(filtered["total"]["other_expenses"],0)
        self.assertEqual(filtered["total"]["sales_profit"],50000)
        self.assertEqual(all_channels["total"]["other_expenses"],25000)
        self.assertEqual(all_channels["total"]["profit_after_expenses"],25000)

    def test_sales_ui_renders_filters_and_paginated_details(self):
        from daily_sales_service.business_report_ui_v1 import render_business_sales
        entries=[sale("2026-12-25","دیا","digikala",100000,10000,40000,key=str(i))
                 for i in range(101)]
        for index,row in enumerate(entries):
            row["title"]="Test product "+str(index)
        with patch("daily_sales_service.business_period_report_v1.sale_lines",return_value=entries):
            page=render_business_sales(self.conn,period="month",jy="1405",jm="10",
                                       business="dia",page="2")
        html=page.body.decode("utf-8")
        self.assertIn("گزارش جامع فروش",html)
        self.assertIn("از تاریخ",html)
        self.assertIn("تا تاریخ",html)
        self.assertNotIn('name="period"',html)
        self.assertNotIn('name="jy"',html)
        self.assertNotIn('name="jm"',html)
        self.assertNotIn('name="half"',html)
        self.assertIn("گزارش ماهانه به تفکیک هر کسب‌وکار",html)
        self.assertIn("Test product 100",html)
        self.assertNotIn("Test product 0</td>",html)
        self.assertIn("page=1",html)

if __name__ == "__main__":
    unittest.main()
