"""Read-only business, monthly, semiannual and annual sales dashboard UI."""
from html import escape
from math import ceil
from urllib.parse import urlencode

from .app import ROOT, e, fmt
from .calendar_jalali import ASSETS as JALALI_ASSETS, picker as jalali_picker
from .master_v2_ui import page_with_style
from .platform_catalog import PLATFORMS
from .effective_costs import today
from .engine import ImportErrorDetail
from .business_period_report_v1 import (
    BUSINESSES, MONTHS, gregorian_to_jalali, period_dates, business_period_report,
)

PAGE_SIZE = 100
PERIODS = (("month", "ماهانه"), ("half", "شش‌ماهه"),
           ("year", "سالانه"), ("custom", "بازه دلخواه"), ("all", "کل دوره"))
CHANNELS = {"digikala": "دیجی‌کالا", "site": "سایت",
            "basalam": "باسلام", "mold": "قالب / فاکتور", "invoice": "فاکتور مستقیم"}


def _option(value, title, selected):
    return f'<option value="{e(value)}"{" selected" if str(value)==str(selected) else ""}>{e(title)}</option>'


def _field(label, html):
    return f'<div><label>{e(label)}</label>{html}</div>'


def _cell(value):
    return '<span class="m2-unknown">نامشخص</span>' if value is None else fmt(value)


def _profit(value):
    return '<strong>'+_cell(value)+'</strong>'


def _date_caption(start, end):
    return (f"{e(start or 'اول سوابق')} تا {e(end or 'امروز')}")


def _query(filters, page):
    return "?" + urlencode({**filters, "page": page})


def render_business_sales(conn, *, period="month", jy="", jm="", half="1",
                          start="", end="", business="", channel="", page="1",
                          from_date="", to_date=""):
    if period == "month" and (from_date or to_date) and not (start or end):
        period = "custom"
        start, end = from_date, to_date
    if business and business not in dict(BUSINESSES):
        raise ImportErrorDetail("کسب‌وکار انتخابی نامعتبر است.")
    if channel and channel not in PLATFORMS:
        raise ImportErrorDetail("پلتفرم انتخابی نامعتبر است.")
    start_iso, end_iso = period_dates(period, jy, jm, half, start, end)
    report = business_period_report(conn, start_iso, end_iso, channel, business)
    current_y, current_m, _ = gregorian_to_jalali(__import__("datetime").date.fromisoformat(today()))
    y = str(jy or current_y)
    m = str(jm or current_m)
    h = str(half or "1")
    filters = {"period": period, "jy": y, "jm": m, "half": h,
               "start": start or "", "end": end or "",
               "business": business, "channel": channel}

    body = '<h1>گزارش جامع فروش</h1>'
    body += '<p class="m2-hint">فروش چهار کسب‌وکار؛ مبلغ فروش، تعداد کالا، کارمزد، بهای خرید و سود در بازه انتخابی. تمام مبالغ تومان است.</p>'
    from .sister_finance_api import nav
    body += nav("finance/sales")
    body += '<section class="m2-card m2-finance-section"><h3>انتخاب سریع کسب‌وکار</h3>'
    body += '<div class="m2-brand-shortcuts">'
    for code, label in (("", "همه کسب‌وکارها"), *BUSINESSES):
        url = _query({**filters, "business": code}, 1)
        active = ' aria-current="page"' if business == code else ''
        body += '<a class="m2-brand-link"'+active+' href="'+e(url)+'">'+e(label)+'</a>'
    body += '</div><p class="m2-hint">برای گزارش ماهانه یک برند، روی نام آن بزن و سپس ماه و سال را انتخاب کن؛ کانال فروش نیز مستقل از برند قابل انتخاب است.</p></section>'
    body += f'<section class="m2-filters" aria-label="فیلتر گزارش جامع"><form method="get" action="{ROOT}/finance/sales">'
    body += _field("کسب‌وکار", '<select name="business">'+_option("", "همه کسب‌وکارها", business)+''.join(
        _option(code, name, business) for code,name in BUSINESSES)+'</select>')
    body += _field("دوره", '<select name="period">'+''.join(
        _option(code,title,period) for code,title in PERIODS)+'</select>')
    body += _field("سال شمسی", '<input type="number" name="jy" min="1300" max="1500" value="'+e(y)+'">')
    body += _field("ماه", '<select name="jm">'+''.join(
        _option(str(index),name,m) for index,name in enumerate(MONTHS,1))+'</select>')
    body += _field("شش‌ماهه", '<select name="half">'+_option("1","فروردین تا شهریور",h)+
                   _option("2","مهر تا اسفند",h)+'</select>')
    body += _field("کانال فروش", '<select name="channel">'+_option("","همه کانال‌ها",channel)+''.join(
        _option(c,title,channel) for c,title in PLATFORMS.items())+'</select>')
    body += _field("از تاریخ دلخواه",jalali_picker(start_iso or today()).replace(
        'name="sale_date"', 'name="start"'))
    body += _field("تا تاریخ دلخواه",jalali_picker(end_iso or today()).replace(
        'name="sale_date"', 'name="end"'))
    body += '<div><button class="m2-btn" type="submit">نمایش گزارش</button></div></form>'
    body += '<p class="m2-hint">در دوره ماهانه/شش‌ماهه/سالانه، تاریخ‌های دلخواه نادیده گرفته می‌شوند. برای استفاده از آن‌ها «بازه دلخواه» را انتخاب کن.</p></section>'

    body += '<p class="m2-hint">بازه گزارش: <strong>'+_date_caption(start_iso,end_iso)+'</strong> (میلادیِ معادل تاریخ شمسی انتخابی). مانده صندوق و واریزی‌ها جزو فروش نیستند.</p>'
    total=report["total"]
    body += '<div class="m2-finance-cards">'
    for label, key, hint in (
        ("فروش", "gross", "تومان"),
        ("تعداد کالا", "units", "عدد"),
        ("ردیف فروش", "rows", "نه تعداد سفارش مشتری"),
        ("کارمزد", "fees", "تومان"),
        ("بهای کالای فروخته‌شده", "cogs_known", "مبالغ شناخته‌شده"),
        ("هزینه اختصاصی", "other_expenses", "تومان"),
        ("سود فروش", "sales_profit", "بعد از کارمزد و بهای کالا و حمل ثبت‌شده"),
        ("سود پس از هزینه‌های مشخص", "profit_after_expenses", "قبل از هزینه‌های مشترک"),
    ):
        body += f'<div class="m2-card"><small>{e(label)}</small><div class="m2-big">{_cell(total[key])}</div><small>{e(hint)}</small></div>'
    body += '</div>'
    if total["unknown_cost_lines"]:
        body += f'<div class="m2-msg">توجه: {fmt(total["unknown_cost_lines"])} ردیف بهای تمام‌شده نامشخص دارد؛ سود این بازه قطعی نیست.</div>'
    if report["unmapped_rows"]:
        body += f'<div class="m2-msg">{fmt(report["unmapped_rows"])} ردیف فروش بدون کسب‌وکار قطعی یا پک ترکیبی است؛ این‌ها در جمع فروش لحاظ شده‌اند ولی به هیچ برند نسبت داده نشده‌اند.</div>'

    body += '<section class="m2-card m2-finance-section"><h3>تفکیک کسب‌وکارها</h3>'
    body += '<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>تعداد کالا</th><th>فروش</th><th>کارمزد</th><th>بهای کالا</th><th>هزینه مشخص</th><th>سود پس از هزینه مشخص</th></tr></thead><tbody>'
    for row in report["businesses"]:
        body += (f'<tr><th>{e(row["label"])}</th><td>{fmt(row["units"])}</td><td>{fmt(row["gross"])}</td>'
                 f'<td>{fmt(row["fees"])}</td><td>{fmt(row["cogs_known"])}</td>'
                 f'<td>{fmt(row["other_expenses"])}</td><td>{_profit(row["profit_after_expenses"])}</td></tr>')
    body += '</tbody></table></div></section>'

    body += '<section class="m2-card m2-finance-section"><h3>گزارش ماهانه به تفکیک هر کسب‌وکار</h3>'
    body += '<p class="m2-hint">ماه شمسی و برند جدا هستند؛ هر سطر یک کسب‌وکار در یک ماه است. هزینه‌های عمومی برند فقط در حالت «همه کانال‌ها» نشان داده می‌شوند و فروش یک کانال با صندوق اشتباه نشود.</p>'
    body += '<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>ماه</th><th>کسب‌وکار</th><th>تعداد کالا</th><th>فروش</th><th>خالص پس از کارمزد</th><th>کارمزد</th><th>بهای کالا</th><th>سود فروش</th><th>هزینه‌های ثبت‌شده</th><th>نتیجه پس از هزینه‌ها</th></tr></thead><tbody>'
    for row in report["monthly_businesses"]:
        monthly_filter={**filters,"period":"month","jy":row["month"][:4],"jm":str(int(row["month"][5:])),"business":row["code"]}
        url=_query(monthly_filter,1)
        body += (f'<tr><td>{e(row["month_label"])}</td><th><a href="{e(url)}">{e(row["label"])}</a></th>'
                 f'<td>{fmt(row["units"])}</td><td>{fmt(row["gross"])}</td>'
                 f'<td>{fmt(row["net"])}</td><td>{fmt(row["fees"])}</td>'
                 f'<td>{fmt(row["cogs_known"])}</td><td>{_profit(row["sales_profit"])}</td>'
                 f'<td>{fmt(row["other_expenses"])}</td><td>{_profit(row["profit_after_expenses"])}</td></tr>')
    if not report["monthly_businesses"]:
        body += '<tr><td colspan="10">فروش یا هزینه‌ای در این بازه ثبت نشده است.</td></tr>'
    body += '</tbody></table></div></section>'

    body += '<section class="m2-card m2-finance-section"><h3>فروش و سود ماه‌به‌ماه (جمع انتخاب فعلی)</h3>'
    body += '<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>ماه شمسی</th><th>ردیف فروش</th><th>تعداد کالا</th><th>فروش</th><th>کارمزد</th><th>بهای کالا</th><th>هزینه مشخص</th><th>سود پس از هزینه مشخص</th>'
    if not business:
        body += '<th>پست مشترک</th><th>سود جمع پس از پست مشترک</th>'
    body += '</tr></thead><tbody>'
    for row in report["months"]:
        body += (f'<tr><th>{e(row["label"])}</th><td>{fmt(row["rows"])}</td><td>{fmt(row["units"])}</td>'
                 f'<td>{fmt(row["gross"])}</td><td>{fmt(row["fees"])}</td>'
                 f'<td>{fmt(row["cogs_known"])}</td><td>{fmt(row["other_expenses"])}</td>'
                 f'<td>{_profit(row["profit_after_expenses"])}</td>')
        if not business:
            body += (f'<td>{fmt(row["shared_post_toman"])}</td>'
                     f'<td>{_profit(row["company_profit_after_shared_post"])}</td>')
        body += '</tr>'
    if not report["months"]:
        body += '<tr><td colspan="'+('8' if business else '10')+'">فروش یا هزینه‌ای در این بازه ثبت نشده است.</td></tr>'
    body += '</tbody></table></div></section>'

    body += '<section class="m2-card m2-finance-section"><h3>تفکیک کانال فروش</h3>'
    body += '<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کانال</th><th>ردیف فروش</th><th>کالا</th><th>فروش</th><th>سود فروش</th></tr></thead><tbody>'
    for row in report["channels"]:
        body += (f'<tr><th>{e(CHANNELS.get(row["code"],row["code"]))}</th>'
                 f'<td>{fmt(row["rows"])}</td><td>{fmt(row["units"])}</td><td>{fmt(row["gross"])}</td>'
                 f'<td>{_profit(row["sales_profit"])}</td></tr>')
    body += '</tbody></table></div></section>'

    if not business:
        body += '<div class="m2-msg">هزینه پست مشترک تخصیص‌نیافته: '+fmt(report["shared_post_toman"])+' تومان؛ فقط یک‌بار در جمع کل شرکت محاسبه می‌شود. سود کل پس از پست مشترک: '+_cell(report["company_profit_after_shared_post"])+' تومان.</div>'

    try:
        requested_page = max(1, int(page))
    except (TypeError, ValueError):
        requested_page = 1
    count=len(report["lines"])
    pages=max(1,ceil(count/PAGE_SIZE))
    current=min(requested_page,pages)
    rows=report["lines"][(current-1)*PAGE_SIZE:current*PAGE_SIZE]
    body += '<section class="m2-card m2-finance-section"><h3>ریز فروش‌ها</h3>'
    body += f'<p class="m2-hint">نمایش صفحه {fmt(current)} از {fmt(pages)}؛ مجموع {fmt(count)} ردیف فروش. ریز مبالغ هر فاکتور قالب در صفحه فاکتورهای آن قرار دارد.</p>'
    body += '<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>مسیر</th><th>محصول / سند</th><th>تعداد کالا</th><th>فروش</th><th>کارمزد</th><th>بهای کالا</th><th>هزینه حمل</th><th>سود</th></tr></thead><tbody>'
    for row in rows:
        profit=(None if row.get("cogs") is None
                else int(row["net"])-int(row["cogs"])-int(row.get("shipping") or 0))
        title = (str(row["title"]).split(" · ",1)[0] if row.get("kind")=="invoice"
                 else str(row["title"]))
        body += (f'<tr><td>{e(row["sale_date"])}</td><td>{e(CHANNELS.get(row["source"],row["source"]))}</td>'
                 f'<td>{e(title)}</td><td>{fmt(row["units"])}</td><td>{fmt(row["gross"])}</td>'
                 f'<td>{fmt(row["fees"])}</td><td>{_cell(row.get("cogs"))}</td>'
                 f'<td>{fmt(row.get("shipping") or 0)}</td><td>{_profit(profit)}</td></tr>')
    if not rows:
        body += '<tr><td colspan="9">فروشی در این بازه ثبت نشده است.</td></tr>'
    body += '</tbody></table></div>'
    if pages > 1:
        body += '<nav class="m2-pages" aria-label="صفحه‌بندی فروش">'
        if current>1:
            body += '<a class="m2-btn" href="'+e(_query(filters,current-1))+'">صفحه قبل</a>'
        if current<pages:
            body += '<a class="m2-btn" href="'+e(_query(filters,current+1))+'">صفحه بعد</a>'
        body += '</nav>'
    body += '</section>'
    body += '''<style>
    .m2-big{font-size:clamp(1.15rem,2vw,1.6rem);font-weight:800;color:#fff;margin:9px 0;overflow-wrap:anywhere}
    .m2-unknown{color:#f8ce95}.m2-finance-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:20px 0}
    .m2-finance-section{margin:16px 0}.m2-pages{display:flex;gap:10px;margin-top:14px}
    .m2-filters form{grid-template-columns:repeat(auto-fit,minmax(190px,1fr));align-items:end}
    .m2-brand-shortcuts{display:flex;gap:9px;flex-wrap:wrap;margin-top:12px}
    .m2-brand-link{display:inline-block;border:1px solid #5a758e;padding:10px 14px;border-radius:12px;color:#edf7ff!important;background:#17334c;text-decoration:none;font-weight:700}
    .m2-brand-link[aria-current=page]{background:#315b7c;border-color:#91b6d4}
    .m2-brand-link:focus-visible{outline:3px solid #d4eaff;outline-offset:2px}
    .m2-filters form>div:last-child{align-self:end}
    </style>'''
    return page_with_style("گزارش جامع فروش", body + JALALI_ASSETS)
