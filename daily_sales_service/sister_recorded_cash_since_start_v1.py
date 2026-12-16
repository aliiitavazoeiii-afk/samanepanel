"""Cash-flow reporting from the user's FIRST ENTERED transactions, with no
opening-balance prerequisite. Read-only and intentionally NOT a bank statement
or automatic guarantee that customer/supplier obligations are spendable.
"""
from .app import e,fmt
from .sister_business_cash_v1 import BUSINESSES,_rows

def recorded_cash_since_start(conn,as_of=None):
    """All assigned, actual cash movements; no sale totals or unpaid claims."""
    from .effective_costs import today
    through=as_of or today()
    items=[]
    for code,label in BUSINESSES:
        events=list(_rows(conn,code,opening_date=None,until=through))
        incoming=sum(v for _,v,_,_ in events if v>0)
        outgoing=-sum(v for _,v,_,_ in events if v<0)
        earliest=min((d for d,_,_,_ in events),default=None)
        items.append({"code":code,"label":label,"from":earliest,"inflow":incoming,
           "outflow":outgoing,"net":incoming-outgoing,"count":len(events)})
    return items

def recorded_cash_summary_html(conn):
    from .calendar_jalali import label as jlabel
    data=recorded_cash_since_start(conn)
    total_in=sum(x["inflow"] for x in data)
    total_out=sum(x["outflow"] for x in data)
    total_net=total_in-total_out
    shared=conn.execute("""SELECT COUNT(*) AS n,
            COALESCE(SUM(amount_toman),0) AS total
            FROM sister_unallocated_receipts
            WHERE cancelled_at IS NULL
              AND (business_code IS NULL OR business_code='all_businesses')""").fetchone()
    has_split=conn.execute("""SELECT 1 FROM sqlite_master
             WHERE type='table' AND name='sister_outgoing_split_allocations'""").fetchone()
    split_filter=(" AND NOT EXISTS (SELECT 1 FROM sister_outgoing_split_allocations a"
                  " WHERE a.outgoing_id=o.id)" if has_split else "")
    unallocated_out=conn.execute("""SELECT COUNT(*) AS n,
            COALESCE(SUM(amount_toman),0) AS total
            FROM sister_manual_outgoings o
            WHERE o.cancelled_at IS NULL AND o.business_code IS NULL"""
            +split_filter).fetchone()
    legacy=conn.execute("""SELECT COUNT(*) AS n
             FROM sister_finance_movements
             WHERE kind='receipt' AND cancelled_at IS NULL""").fetchone()
    html='<section class="m2-card m2-finance-section"><h3>مانده گردش ثبت‌شده از روز شروع</h3>'
    html+='<p class="m2-hint">بدون نیاز به واردکردن مانده اولیه: فقط پول‌هایی که واقعاً به نام کسب‌وکار دریافت یا پرداخت ثبت شده‌اند جمع می‌شوند؛ فروش تسویه‌نشده پول صندوق نیست. ارقام زیر با فرض صفر بودن مانده قبل از شروع ثبت‌ها هستند و مانده بانکیِ تأییدشده یا سود قابل برداشت قطعی نیستند.</p>'
    html+='<div class="m2-finance-cards"><div class="m2-card m2-finance-tile"><small>کل دریافت ثبت‌شده و تخصیص‌یافته</small><strong class="m2-finance-value">'+fmt(total_in)+'</strong><span class="m2-unit">تومان</span></div>'
    html+='<div class="m2-card m2-finance-tile"><small>کل پرداخت ثبت‌شده و تخصیص‌یافته</small><strong class="m2-finance-value">'+fmt(total_out)+'</strong><span class="m2-unit">تومان</span></div>'
    html+='<div class="m2-card m2-finance-tile"><small>مانده خالص صندوق‌های ثبت‌شده</small><strong class="m2-finance-value">'+fmt(total_net)+'</strong><span class="m2-unit">تومان · پیش از تعهدات</span></div></div>'
    html+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>شروع گردش ثبت‌شده</th><th>ورودی</th><th>خروجی</th><th>مانده ثبت‌شده</th><th>قابل خرج قطعی</th></tr></thead><tbody>'
    for r in data:
        date=jlabel(r["from"]) if r["from"] else "بدون تراکنش ثبت‌شده"
        html+='<tr><th>'+e(r["label"])+'</th><td>'+e(date)+'</td><td>'+fmt(r["inflow"])+'</td><td>'+fmt(r["outflow"])+'</td><td><strong>'+fmt(r["net"])+'</strong></td><td>پس از کسر تعهدات</td></tr>'
    html+='</tbody></table></div>'
    if int(shared["n"]) or int(unallocated_out["n"]) or int(legacy["n"]):
        html+='<div class="m2-msg">برخی گردش‌ها هنوز به کسب‌وکار مشخصی تخصیص ندارند و در مانده صندوق‌های بالا نیامده‌اند: '
        html+='دریافتی تخصیص‌نیافته '+fmt(shared["total"])+' تومان ('+fmt(shared["n"])+' سند)؛ '
        html+='پرداخت تخصیص‌نیافته '+fmt(unallocated_out["total"])+' تومان ('+fmt(unallocated_out["n"])+' سند).'
        if int(legacy["n"]):
            html+=' همچنین '+fmt(legacy["n"])+' دریافت بانکی قدیمی برای جلوگیری از دوباره‌شماری در این صندوق‌ها منظور نشده.'
        html+='</div>'
    html+='<p class="m2-hint">قابل خرج قطعی زمانی مشخص می‌شود که وجوه متعلق به تأمین‌کنندگان، بدهی‌های سررسیددار و سرمایه در گردش از این مانده کسر شوند؛ این عددها فعلاً فقط گردش خالص ثبت‌شده را نشان می‌دهند.</p></section>'
    return html
