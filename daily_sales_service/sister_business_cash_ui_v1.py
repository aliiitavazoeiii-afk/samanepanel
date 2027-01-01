"""Clean business-first receipts/payments and reconciled cash-box UI.

Never displays Mehr supplier settlements inside the operating payment form.
Existing invoices / Mehr ledgers are read only in the business cash summary.
"""
import uuid
from datetime import date,timedelta
from fastapi import APIRouter,Depends,Form
from fastapi.responses import RedirectResponse
from .app import ROOT,conn_dep,e,fmt
from .calendar_jalali import label as jlabel
from .effective_costs import today
from .master_v2_ui import page_with_style
from .engine import ImportErrorDetail
from .sister_business_cash_v1 import (
    BUSINESSES,BUSINESS_NAMES,CASH_IN_TYPES,business_snapshot,
    unallocated_summary,operations_history,record_cash_operation,
    cancel_cash_operation,set_business_opening,set_business_reserve,
)
from .sister_finance_logic import parties,platform_balances,movements
from .sister_finance_bankless_v1 import receipt_history
from .sister_outgoings import EXPENSES,outgoing_history

router=APIRouter()

def _form_token():
    return uuid.uuid4().hex

def _business_select(name="business_code",selected="",required=True):
    body=f'<select name="{e(name)}" required>' if required else f'<select name="{e(name)}">'
    body+='<option value="">انتخاب کسب‌وکار</option>'
    for code,label in BUSINESSES:
        body+=f'<option value="{code}"'+(" selected" if selected==code else "")+'>'+e(label)+'</option>'
    return body+'</select>'

def _table_header():
    return '<div class="m2-tabs"><a href="'+ROOT+'/finance/movements?section=receipt">دریافتی‌ها</a><a href="'+ROOT+'/finance/movements?section=payment">پرداختی‌ها</a><a href="'+ROOT+'/finance/business-cash">صندوق کسب‌وکارها</a><a href="'+ROOT+'/invoices/mehr">حساب مهر</a></div>'

def _error(exc):
    return page_with_style("خطا",'<h2>عملیات انجام نشد</h2><div class="m2-msg">'+e(exc)+'</div>'
        +'<a href="'+ROOT+'/finance/business-cash">بازگشت به صندوق کسب‌وکارها</a>')

def _summaries(conn):
    data=business_snapshot(conn)
    html='<section class="m2-card m2-finance-section"><h3>صندوق‌های تفکیک‌شده</h3>'
    html+='<p class="m2-hint">موجودی صندوق حاصل مبالغ واقعاً دریافت‌شده و پرداخت‌شده است، نه مبلغ فروش یا سود. برای نمایش مانده قابل برداشت، ابتدا مانده افتتاحیه و ذخیره تعهدات همان کسب‌وکار را وارد کن.</p>'
    html+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>ورودی ثبت‌شده</th><th>خروجی ثبت‌شده</th><th>مانده صندوق</th><th>قابل برداشت پس از ذخیره</th></tr></thead><tbody>'
    for r in data:
        cash=fmt(r["cash_toman"]) if r["cash_toman"] is not None else "نیازمند تعیین مانده اولیه"
        available=fmt(r["available_toman"]) if r["available_toman"] is not None else "نامشخص"
        html+='<tr><th>'+e(r["label"])+'</th><td>'+fmt(r["inflow"])+'</td><td>'+fmt(r["outflow"])+'</td><td>'+cash+'</td><td><strong>'+available+'</strong></td></tr>'
    html+='</tbody></table></div>'
    expenses=list(conn.execute("""SELECT business_code,category,COUNT(*) records,
        SUM(amount_toman) total FROM sister_manual_outgoings
        WHERE kind='expense' AND cancelled_at IS NULL AND business_code IS NOT NULL
        GROUP BY business_code,category ORDER BY business_code,category"""))
    if expenses:
        labels=dict(EXPENSES)
        html+='<h4>ریز هزینه‌ها به تفکیک کسب‌وکار و نوع</h4>'
        html+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>هزینه</th><th>تعداد سند</th><th>مبلغ کل</th></tr></thead><tbody>'
        for x in expenses:
            html+='<tr><td>'+e(BUSINESS_NAMES.get(x["business_code"],"نامشخص"))+'</td><td>'+e(labels.get(x["category"],x["category"]))+'</td><td>'+fmt(x["records"])+'</td><td>'+fmt(x["total"])+'</td></tr>'
        html+='</tbody></table></div>'
    missing=unallocated_summary(conn)
    if missing["receipts_count"] or missing["outgoings_count"]:
        html+='<div class="m2-msg">تراکنش‌های قدیمیِ بدون تعیین کسب‌وکار: '+fmt(missing["receipts_count"])+' دریافت ('+fmt(missing["receipts_toman"])+' تومان) و '+fmt(missing["outgoings_count"])+' پرداخت ('+fmt(missing["outgoings_toman"])+' تومان). برای جلوگیری از تخصیص اشتباه، این‌ها به صندوق هیچ کسب‌وکاری اضافه یا از آن کم نشده‌اند.</div>'
    return html+'</section>'

def page_payments(conn):
    rows=outgoing_history(conn)
    body='<h1>پرداختی‌ها و هزینه‌های کسب‌وکارها</h1>'
    body+='<p class="m2-hint">ابتدا کسب‌وکار را انتخاب کن. بعد فرم جزئیات پرداخت باز می‌شود: بابت چه چیز، چه کالا یا خدمتی، مبلغ و تاریخ.</p>'
    # Mehr is NOT a payment category, supplier, or tab on this operational page.
    body+='<div class="m2-tabs"><a href="'+ROOT+'/finance/movements?section=receipt">دریافتی‌ها</a><a class="current" href="'+ROOT+'/finance/movements?section=payment">پرداختی‌ها</a><a href="'+ROOT+'/finance/business-cash">صندوق کسب‌وکارها</a></div>'
    body+='<section class="m2-card m2-finance-section"><h3>ثبت پرداخت جدید</h3>'
    body+='<form method="post" action="'+ROOT+'/finance/outgoings/add" class="m2-finance-form" id="business-outgoing-form">'
    body+='<input type="hidden" name="request_key" value="'+_form_token()+'">'
    body+='<div class="m2-fields"><div><label>۱. برای کدام کسب‌وکار پرداخت کردی؟</label><select name="business_code" id="business-outgoing-business" required>'
    body+='<option value="">انتخاب کسب‌وکار</option>'
    for code,label in BUSINESSES:
        body+='<option value="'+e(code)+'">'+e(label)+'</option>'
    body+='<option value="three_post">هر سه بیزینس (دیا، بادیگارد، قالب)</option>'
    body+='</select></div></div>'
    body+='<div id="business-outgoing-details" hidden style="margin-top:20px">'
    body+='<div class="m2-card" style="border-color:#4a7895"><h3 id="business-outgoing-title">جزئیات پرداخت</h3>'
    body+='<div class="m2-fields">'
    body+='<div><label>۲. بابت چی؟</label><select name="purpose" id="business-outgoing-purpose" required disabled>'
    body+='<option value="">نوع هزینه را انتخاب کن</option>'
    for code,label in EXPENSES:
        if code=="post":
            continue  # Postal costs use the ordinary current-expense category.
        body+='<option value="expense:'+e(code)+'">'+e(label)+'</option>'
    body+='</select></div>'
    body+='<div><label>۳. چی خریدی یا چه خدمتی گرفتی؟</label><input name="item_description" id="business-outgoing-item" maxlength="220" placeholder="مثلاً ۵۰ عدد کارتن ارسال یا هزینه پیک" required disabled></div>'
    body+='<div><label>۴. مبلغ پرداختی (تومان)</label><input name="amount" id="business-outgoing-amount" type="number" min="1" required disabled></div>'
    body+='<div><label>۵. تاریخ پرداخت</label><input name="paid_on" id="business-outgoing-day" type="date" value="'+today()+'" required disabled></div>'
    body+='<div><label>توضیحات بیشتر (اختیاری)</label><input name="notes" maxlength="350" placeholder="شماره سفارش، نام فروشنده یا توضیح تکمیلی"></div>'
    body+='</div><div style="margin-top:16px"><button class="m2-btn" type="submit">ثبت این پرداخت</button></div>'
    body+='</div></div></form>'
    body+='<p class="m2-hint">«هر سه بیزینس» هر هزینه جاری را یک بار ثبت و مبلغ آن را سه قسمت مساوی بین دیا، بادیگارد و قالب تقسیم می‌کند؛ دارما شامل این گزینه نیست. انتخاب تکی فقط از همان بیزینس کم می‌کند. هزینه پست نیز یکی از هزینه‌های جاری است.</p>'
    body+='</section>'
    body+=r'''<script>(function(){
      var f=document.getElementById("business-outgoing-form");
      if(!f)return;
      var biz=f.elements["business_code"],panel=document.getElementById("business-outgoing-details"),
          title=document.getElementById("business-outgoing-title");
      var names={dia:"دیا",darma:"دارما",bodyguard:"بادیگارد",mold:"قالب / نوبنیان",three_post:"هر سه بیزینس"};
      var required=["business-outgoing-purpose","business-outgoing-item","business-outgoing-amount","business-outgoing-day"];
      function sync(){
        var chosen=!!names[biz.value];
        panel.hidden=!chosen;
        panel.style.display=chosen?"block":"none";
        title.textContent=chosen?"جزئیات پرداخت "+names[biz.value]:"جزئیات پرداخت";
        required.forEach(function(id){document.getElementById(id).disabled=!chosen;});
        var purpose=document.getElementById("business-outgoing-purpose");
        Array.from(purpose.options).forEach(function(opt){
           opt.disabled=(biz.value==="shared" && !!opt.value && opt.value!=="expense:post");
        });
        if(biz.value==="shared")purpose.value="expense:post";
      }
      biz.addEventListener("change",sync);
      sync();
    })();</script>'''
    body+='<section class="m2-card m2-finance-section"><h3>سوابق پرداخت‌های ثبت‌شده</h3>'
    if rows:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>کسب‌وکار</th><th>نوع هزینه</th><th>خرید / خدمت</th><th>مبلغ</th><th>توضیحات</th><th>وضعیت</th></tr></thead><tbody>'
        expenses=dict(EXPENSES)
        for r in rows:
            cat=r.get("business_code")
            splits=conn.execute("SELECT business_code,amount_toman FROM sister_outgoing_split_allocations WHERE outgoing_id=? ORDER BY business_code",(r["id"],)).fetchall()
            label=("هر سه بیزینس: "+"، ".join(BUSINESS_NAMES.get(x["business_code"],x["business_code"]) for x in splits) if splits else ("پست مشترک قدیمی (تخصیص‌نیافته)" if cat is None and r["kind"]=="expense" and r["category"]=="post" and str(r.get("item_description") or "").startswith("[مشترک]") else BUSINESS_NAMES.get(cat,"قدیمی / تخصیص‌نیافته")))
            purpose=expenses.get(r["category"],"پرداخت تأمین‌کننده از سوابق قدیمی")
            body+='<tr><td>'+jlabel(r["paid_on"])+'</td><td>'+e(label)+(' · '+ ' / '.join(e(BUSINESS_NAMES.get(x["business_code"],x["business_code"]))+': '+fmt(x["amount_toman"]) for x in splits) if splits else '')+'</td><td>'+e(purpose)+'</td><td>'+e(r.get("item_description") or "—")+'</td><td>'+fmt(r["amount_toman"])+'</td><td>'+e(r["notes"])+'</td><td>'
            if r["cancelled_at"]:
                body+='ابطال‌شده'
            else:
                body+='<form method="post" action="'+ROOT+'/finance/outgoings/cancel"><input type="hidden" name="outgoing_id" value="'+str(r["id"])+'"><button class="m2-finance-cancel" onclick="return confirm(\'این پرداخت ابطال شود؟\')">ابطال</button></form>'
            if r.get("business_code") is None and not r["cancelled_at"] and not splits and not (r["kind"]=="expense" and r["category"]=="post" and str(r.get("item_description") or "").startswith("[مشترک]")):
                body+='<form method="post" action="'+ROOT+'/finance/business-cash/classify" class="m2-fields">'
                body+='<input type="hidden" name="request_key" value="'+_form_token()+'"><input type="hidden" name="source" value="outgoing"><input type="hidden" name="source_id" value="'+str(r["id"])+'">'
                body+=_business_select()+'<button class="m2-btn" type="submit">تخصیص سند قدیمی</button></form>'
            body+='</td></tr>'
        body+='</tbody></table></div>'
    else:
        body+='<p class="m2-hint">هنوز پرداختی ثبت نشده است.</p>'
    body+='</section>'
    return page_with_style("پرداختی‌ها",body)

def page_receipts(conn):
    bals=platform_balances(conn)
    rows=receipt_history(conn)
    bank_receipts=[x for x in movements(conn,"receipt",150) if not x["cancelled_at"]]
    # Do NOT double-book an invoice payment. Invoice detail continues to own it.
    platforms=[p for p in parties(conn) if p["code"] in ("digikala","basalam","site","mold")]
    body='<h1>دریافتی‌های پلتفرم‌ها</h1>'
    body+='<p class="m2-hint">برای واریزی دیجی‌کالا، پلتفرم «دیجی‌کالا» را انتخاب کن. اگر واریزی مربوط به چند کسب‌وکار است، گزینه «مشترک بین کسب‌وکارها» را بزن؛ سهم هیچ بیزینسی حدسی تعیین نمی‌شود. این ثبت فقط طلب پلتفرم را کم می‌کند و فروش تازه نیست.</p>'
    body+=_table_header()+_summaries(conn)
    body+='<section class="m2-card m2-finance-section"><h3>ثبت دریافت از پلتفرم</h3>'
    body+='<form method="post" action="'+ROOT+'/finance/receipts/add" class="m2-fields m2-finance-form">'
    body+='<input type="hidden" name="request_key" value="'+_form_token()+'">'
    body+='<div><label>این واریزی متعلق به کدام کسب‌وکار است؟</label><select name="business_code" required>'
    body+='<option value="all_businesses">مشترک بین کسب‌وکارها (بدون تقسیم حدسی)</option>'
    for code,label in BUSINESSES:
        body+='<option value="'+e(code)+'">'+e(label)+'</option>'
    body+='</select></div>'
    body+='<div><label>دریافت از چه پلتفرمی؟</label><select name="party_id" required>'
    body+='<option value="">انتخاب پلتفرم</option>'
    for p in platforms:
        balance=bals[p["code"]]
        body+='<option value="'+str(p["id"])+'">'+e(p["title"])+' (مانده طلب '+fmt(balance["outstanding"])+' تومان)</option>'
    body+='</select></div>'
    body+='<div><label>مبلغ دریافتی (تومان)</label><input name="amount" type="number" min="1" required></div>'
    body+='<div><label>تاریخ دریافت</label><input name="paid_on" type="date" value="'+today()+'" required></div>'
    body+='<div><label>شماره پیگیری</label><input name="reference" maxlength="100"></div>'
    body+='<div><label>توضیحات</label><input name="note" maxlength="500" placeholder="مثلاً تسویه دیجی‌کالا بابت فروش دیا"></div>'
    body+='<div><button class="m2-btn">ثبت دریافتی پلتفرم</button></div></form>'
    body+='<p class="m2-hint">دریافتی مشترک در حساب پلتفرم ثبت می‌شود، اما تا تعیین سهم کسب‌وکارها به صندوق اختصاصی هیچ‌کدام اضافه نمی‌شود. دریافت مشتریان فاکتورهای قالب را فقط در خود فاکتور ثبت کن.</p>'
    body+='</section>'
    body+='<section class="m2-card m2-finance-section"><h3>ریز دریافتی‌های پلتفرم</h3>'
    if rows:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>کسب‌وکار</th><th>پلتفرم</th><th>مبلغ</th><th>پیگیری / شرح</th><th>عملیات</th></tr></thead><tbody>'
        for r in rows:
            label=("مشترک بین کسب‌وکارها" if r.get("business_code")=="all_businesses"
                   else BUSINESS_NAMES.get(r.get("business_code"),"قدیمی / تخصیص‌نیافته"))
            body+='<tr><td>'+jlabel(r["movement_date"])+'</td><td>'+e(label)+'</td><td>'+e(r["party_title"])+'</td><td>'+fmt(r["amount_toman"])+'</td><td>'+e(r["note"] or r["reference"] or "—")+'</td><td>'
            if r["cancelled_at"]:body+='ابطال‌شده'
            else:
                body+='<form method="post" action="'+ROOT+'/finance/receipts/cancel"><input name="receipt_id" type="hidden" value="'+str(r["id"])+'"><button class="m2-finance-cancel" onclick="return confirm(\'دریافت ابطال و مبلغ به طلب پلتفرم برگردد؟\')">ابطال</button></form>'
            if r.get("business_code") is None and not r["cancelled_at"]:
                body+='<form method="post" action="'+ROOT+'/finance/business-cash/classify" class="m2-fields">'
                body+='<input type="hidden" name="request_key" value="'+_form_token()+'"><input type="hidden" name="source" value="receipt"><input type="hidden" name="source_id" value="'+str(r["id"])+'">'
                body+=_business_select()+'<button class="m2-btn" type="submit">تخصیص سند قدیمی</button></form>'
            body+='</td></tr>'
        body+='</tbody></table></div>'
    else:body+='<p class="m2-hint">هنوز دریافتی ثبت نشده است.</p>'
    body+='</section>'
    if bank_receipts:
        body+='<p class="m2-msg">دریافتی‌های بانکی قدیمی بدون برچسب کسب‌وکار محفوظ‌اند و به صندوق‌ها اضافه نشده‌اند. برای جلوگیری از دوباره‌شماری، آن‌ها را دوباره ثبت نکن.</p>'
    return page_with_style("دریافتی‌ها",body)

def _cashbook_section(conn, code):
    """Compact Excel-like view: actual cash flows, separate sale profit."""
    from .sister_cashbook_ledger_v1 import cashbook_snapshot
    from .business_period_report_v1 import BUSINESSES as BRANDS
    book = cashbook_snapshot(conn, code)
    body='<section class="m2-card m2-finance-section" id="business-cashbook">'
    body+='<h2>دفتر صندوق و سود — مثل اکسل</h2>'
    body+='<p class="m2-hint">دریافتی واقعی به مانده اضافه می‌شود و هر پرداخت واقعی پارچه، دوخت، تأمین‌کننده، هزینه جاری یا برداشت، از آن کم می‌شود. سود فروش جدا محاسبه شده و دوباره به صندوق اضافه نمی‌شود.</p>'
    body+='<form method="get" action="'+ROOT+'/finance/business-cash" class="m2-fields">'
    body+='<div><label>کسب‌وکار</label><select name="business">'
    for business_code,label in BRANDS:
        body+='<option value="'+business_code+'"'+(' selected' if code==business_code else '')+'>'+e(label)+'</option>'
    body+='</select></div><div><button class="m2-btn" type="submit">نمایش دفتر</button></div></form>'
    def amount(value):
        return fmt(value) if value is not None else 'نامشخص'
    body+='<div class="m2-finance-cards">'
    cards=(
        ("مانده صندوق از پول واقعی",book["cash_toman"],
         "مانده افتتاحیه + دریافتی‌های وصول‌شده − تمام پرداخت‌ها"),
        ("خالص فروش بعد از کارمزد",book["sales_net"],
         "فروش ثبت‌شده؛ شامل طلب وصول‌نشده از دیجی‌کالا"),
        ("سود فروش",book["sales_profit"],
         "پس از کارمزد و بهای کالای فروخته‌شده؛ قبل از هزینه‌های جاری"),
        ("جمع پرداختی‌های ثبت‌شده",book["outflow"],
         "هم هزینه‌های جاری، هم خرید و دوخت، هم برداشت"),
    )
    for name,value,foot in cards:
        body+='<div class="m2-card"><small>'+e(name)+'</small>'
        body+='<strong class="m2-finance-value">'+amount(value)+'</strong>'
        body+='<p class="m2-hint">'+e(foot)+'</p></div>'
    body+='</div>'
    body+='<p class="m2-hint">خالص فروش منهای پرداخت‌های این دوره: <strong>'+fmt(book["sale_net_less_payments"])+'</strong> تومان؛ فقط یک شاخص دفتری است، نه موجودی نقدی، سرمایه یا سود نهایی.</p>'
    if book["cash_toman"] is None:
        body+='<div class="m2-msg">مانده واقعی صندوق هنوز مشخص نیست: ابتدا مانده افتتاحیه را از موجودی نقدی واقعی در یک تاریخ مشخص ثبت کن. فروش تسویه‌نشده دیجی‌کالا نباید به‌عنوان پول موجود نمایش داده شود.</div>'
    if book["unallocated"]["receipts_count"]:
        body+='<div class="m2-msg">دریافتی‌هایی که هنوز بین کسب‌وکارها مشخص نشده‌اند: '+fmt(book["unallocated"]["receipts_count"])+' سند، '+fmt(book["unallocated"]["receipts_toman"])+' تومان. تا تعیین سهم مستند، هیچ مبلغی از آن‌ها به صندوق این کسب‌وکار افزوده نشده است.</div>'
    if book["unknown_cost_lines"] or book["profit_after_expenses"] is not None:
        profit=amount(book["profit_after_expenses"])
        body+='<p class="m2-hint">سود پس از هزینه‌های ثبت‌شده: '+profit+' تومان. پرداخت خرید و دوختی که در بهای تمام‌شده هم آمده باید قبل از اتکا به این عدد تطبیق داده شود؛ این بررسی هیچ سندی را خودکار تغییر نمی‌دهد.</p>'
    body+='<h3>ریز دفتر صندوق: دریافتی، پرداختی و مانده بعد از هر ردیف</h3>'
    body+='<p class="m2-hint">این دفتر فقط گردش‌های ثبت‌شده برای همین کسب‌وکار را نشان می‌دهد، نه فروش‌های تسویه‌نشده. هر سند با شماره منبع قابل پیگیری است. مانده افتتاحیه پایان روز مبناست.</p>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>شرح / طرف حساب</th><th>دریافتی</th><th>پرداختی</th><th>مانده</th><th>شماره سند</th></tr></thead><tbody>'
    if book["opening_date"] is not None:
        body+='<tr><td>'+jlabel(book["opening_date"])+'</td><td><strong>مانده افتتاحیه</strong></td><td>—</td><td>—</td><td>'+fmt(book["opening_toman"])+'</td><td>افتتاحیه</td></tr>'
    for item in book["entries"]:
        body+='<tr><td>'+jlabel(item["date"])+'</td>'
        body+='<td>'+e(item["description"])+'</td>'
        body+='<td>'+ (fmt(item["inflow"]) if item["inflow"] else "—")+'</td>'
        body+='<td>'+ (fmt(item["outflow"]) if item["outflow"] else "—")+'</td>'
        body+='<td>'+amount(item["running"])+'</td><td>'+e(item["source"])+'</td></tr>'
    if not book["entries"]:
        body+='<tr><td colspan="6">در این صندوق هنوز گردش انتساب‌یافته‌ای ثبت نشده است.</td></tr>'
    body+='</tbody></table></div>'
    body+='<p class="m2-hint">برای حساب شریک، آورده، برداشت و تسویه با شریک را با نام و شرح دقیق ثبت کن. این دفتر سهم سود شریک را بدون قرارداد یا درصد توافق‌شده حدس نمی‌زند.</p></section>'
    return body


def page_cashbox(conn, business="dia"):
    from .sister_finance_logic import business_sales_report
    from .sister_business_cash_v1 import validate_business
    code=validate_business(business or "dia")
    body='<h1>صندوق و مبلغ قابل برداشت هر کسب‌وکار</h1>'
    body+='<p class="m2-hint">فروش، سود، طلب دیجی‌کالا و صندوق نقدی یکسان نیستند. ثبت مانده افتتاحیه باید از شمارش واقعی پول باشد و فقط یک‌بار انجام می‌شود.</p>'
    body+=_table_header()+_cashbook_section(conn,code)
    body+='<details class="m2-card m2-finance-section"><summary>نمای کلی صندوق‌های چهار کسب‌وکار و ریز هزینه‌ها</summary>'
    body+=_summaries(conn)+'</details>'
    report={x["business"]:x for x in business_sales_report(conn)}
    body+='<section class="m2-card m2-finance-section"><h3>فروش و سود در مقابل پول نقد</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>فروش ثبت‌شده</th><th>سود پس از بهای کالا و کارمزد</th></tr></thead><tbody>'
    for code,label in BUSINESSES:
        sale=report.get(label) or report.get("قالب" if code=="mold" else label)
        if sale:
            body+='<tr><th>'+e(label)+'</th><td>'+fmt(sale["gross"])+'</td><td>'+fmt(sale["profit"])+'</td></tr>'
        else:
            body+='<tr><th>'+e(label)+'</th><td>۰</td><td>—</td></tr>'
    body+='</tbody></table></div></section>'
    settings={r["business_code"]:dict(r) for r in conn.execute("SELECT * FROM sister_business_cash_settings")}
    body+='<section class="m2-card m2-finance-section"><h3>تعریف مانده افتتاحیه و مبلغ کنارگذاشته‌شده</h3>'
    body+='<p class="m2-hint">مانده افتتاحیه یعنی پول واقعی متعلق به کسب‌وکار در پایان تاریخ انتخاب‌شده. فقط دریافتی‌ها و پرداختی‌های بعد از آن تاریخ به مانده اضافه/از آن کم می‌شود. ذخیره تعهدات پولی است که فعلاً نباید برداشت کنی.</p>'
    for code,label in BUSINESSES:
        cfg=settings.get(code)
        if cfg:
            body+='<div class="m2-card"><h4>'+e(label)+'</h4><p>مانده اولیه '+fmt(cfg["opening_toman"])+' تومان در '+jlabel(cfg["opening_date"])+'؛ ذخیره '+(fmt(cfg["reserve_toman"]) if cfg["reserve_toman"] is not None else "نامشخص")+' تومان</p>'
            body+='<form method="post" action="'+ROOT+'/finance/business-cash/reserve" class="m2-fields"><input type="hidden" name="request_key" value="'+_form_token()+'"><input type="hidden" name="business_code" value="'+code+'">'
            body+='<div><label>اصلاح مبلغ ذخیره تعهدات (تومان)</label><input type="number" min="0" name="reserve" value="'+(str(cfg["reserve_toman"]) if cfg["reserve_toman"] is not None else "")+'" required></div><button class="m2-btn">ذخیره تعهدات</button></form></div>'
        else:
            body+='<form method="post" action="'+ROOT+'/finance/business-cash/opening" class="m2-fields m2-card">'
            body+='<input type="hidden" name="request_key" value="'+_form_token()+'"><input type="hidden" name="business_code" value="'+code+'">'
            body+='<div><label>کسب‌وکار</label><strong>'+e(label)+'</strong></div>'
            body+='<div><label>تاریخ مانده واقعی</label><input name="opening_date" type="date" value="'+(date.fromisoformat(today())-timedelta(days=1)).isoformat()+'" required></div>'
            body+='<div><label>مانده پول واقعی (تومان)</label><input name="opening" type="number" min="0" required></div>'
            body+='<div><label>مبلغ کنارگذاشته‌شده برای بدهی‌ها/سرمایه در گردش</label><input name="reserve" type="number" min="0" placeholder="برای اعلام قابل برداشت لازم است"></div>'
            body+='<div><button class="m2-btn">ثبت مانده اولیه '+e(label)+'</button></div></form>'
    body+='</section>'
    body+='<section class="m2-card m2-finance-section"><h3>ثبت آورده مالک، برگشت وجه یا برداشت</h3>'
    body+='<form method="post" action="'+ROOT+'/finance/business-cash/operation" class="m2-fields">'
    body+='<input type="hidden" name="request_key" value="'+_form_token()+'">'
    body+='<div><label>کسب‌وکار</label>'+_business_select()+'</div>'
    body+='<div><label>نوع عملیات</label><select name="kind" id="cashbox-kind"><option value="deposit">افزایش موجودی صندوق (غیر از فروش)</option><option value="withdrawal">برداشت شخصی</option></select></div>'
    body+='<div><label>بابت</label><select name="purpose" id="cashbox-purpose">'
    for key,label in CASH_IN_TYPES:body+='<option value="'+key+'">'+e(label)+'</option>'
    body+='</select></div>'
    body+='<div><label>مبلغ (تومان)</label><input type="number" min="1" name="amount" required></div>'
    body+='<div><label>تاریخ</label><input type="date" name="movement_date" value="'+today()+'" required></div>'
    body+='<div><label>شماره پیگیری</label><input name="reference" maxlength="100"></div>'
    body+='<div><label>شرح</label><input name="note" maxlength="500"></div>'
    body+='<button class="m2-btn">ثبت گردش صندوق</button></form>'
    body+='<script>(function(){var k=document.getElementById("cashbox-kind"),p=document.getElementById("cashbox-purpose");if(!k||!p)return;function sync(){if(k.value==="withdrawal"){p.innerHTML="<option value=owner>برداشت مالک</option>";}else{p.innerHTML="<option value=owner_capital>آورده مالک</option><option value=refund>برگشت وجه</option><option value=other>سایر دریافت غیر از فروش</option>";}}k.addEventListener("change",sync);sync()})();</script>'
    history=operations_history(conn)
    if history:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>کسب‌وکار</th><th>عملیات</th><th>مبلغ</th><th>توضیحات</th><th>عملیات</th></tr></thead><tbody>'
        for r in history:
            body+='<tr><td>'+jlabel(r["movement_date"])+'</td><td>'+e(BUSINESS_NAMES[r["business_code"]])+'</td>'
            body+='<td>'+("دریافت" if r["kind"]=="deposit" else "برداشت")+'</td><td>'+fmt(r["amount_toman"])+'</td><td>'+e(r["note"])+'</td><td>'
            if r["cancelled_at"]:body+='ابطال‌شده'
            else:body+='<form method="post" action="'+ROOT+'/finance/business-cash/cancel"><input name="operation_id" type="hidden" value="'+str(r["id"])+'"><button class="m2-finance-cancel" onclick="return confirm(\'گردش صندوق ابطال شود؟\')">ابطال</button></form>'
            body+='</td></tr>'
        body+='</tbody></table></div>'
    body+='</section>'
    return page_with_style("صندوق کسب‌وکارها",body)

@router.get(ROOT+"/finance/business-cash")
def cashbox(business:str="dia",conn=Depends(conn_dep)):
    try:return page_cashbox(conn,business=business)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)

@router.post(ROOT+"/finance/business-cash/operation")
def cashbox_operation(business_code:str=Form(...),kind:str=Form(...),purpose:str=Form(...),
        amount:str=Form(...),movement_date:str=Form(...),request_key:str=Form(...),
        note:str=Form(""),reference:str=Form(""),conn=Depends(conn_dep)):
    try:record_cash_operation(conn,business_code,kind,purpose,amount,movement_date,
                              request_key,note,reference)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/cancel")
def cashbox_cancel(operation_id:str=Form(...),conn=Depends(conn_dep)):
    try:cancel_cash_operation(conn,operation_id)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/opening")
def cashbox_opening(business_code:str=Form(...),opening_date:str=Form(...),
        opening:str=Form(...),reserve:str=Form(""),request_key:str=Form(...),
        conn=Depends(conn_dep)):
    try:set_business_opening(conn,business_code,opening_date,opening,reserve,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/reserve")
def cashbox_reserve(business_code:str=Form(...),reserve:str=Form(...),
        request_key:str=Form(...),conn=Depends(conn_dep)):
    try:set_business_reserve(conn,business_code,reserve,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/classify")
def cashbox_classify(source:str=Form(...),source_id:str=Form(...),
         business_code:str=Form(...),request_key:str=Form(...),conn=Depends(conn_dep)):
    from .sister_business_cash_v1 import classify_legacy_transaction
    try:classify_legacy_transaction(conn,source,source_id,business_code,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    section="receipt" if source=="receipt" else "payment"
    return RedirectResponse(ROOT+"/finance/movements?section="+section,status_code=303)
