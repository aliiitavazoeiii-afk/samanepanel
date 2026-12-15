"""Only the receipt form for multi-business marketplace payouts.

This deliberately leaves legacy invoice, expense, postage, and cash UI as-is.
Cash allocation is not guessed: a shared payout is accounted at its original
marketplace and remains unallocated until an explicit business breakdown.
"""
from .app import ROOT,e,fmt
from .calendar_jalali import label as jlabel
from .effective_costs import today
from .master_v2_ui import page_with_style
from .sister_finance_logic import parties,platform_balances,movements
from .sister_finance_bankless_v1 import receipt_history
from .sister_business_cash_v1 import BUSINESSES,BUSINESS_NAMES
from .sister_business_cash_ui_v1 import _form_token,_business_select,_table_header,_summaries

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
    body+='<option value="auto_sales">تقسیم خودکار دیجی‌کالا بر اساس فروش دوره تسویه</option>'
    for code,label in BUSINESSES:
        body+='<option value="'+e(code)+'">'+e(label)+'</option>'
    body+='</select></div>'
    body+='<div id="receipt-sales-period" hidden><p class="m2-hint">بازه فروشهایی را وارد کن که این واریزی دیجی‌کالا بابت آنهاست؛ نه تاریخ واریز. مبنا فروش خالص پس از کارمزد است. اگر محصول نامشخص باشد، ثبت این حالت متوقف می‌شود.</p>'
    body+='<div><label>شروع دوره فروش مربوط به تسویه</label><input id="receipt-period-from" name="period_from" type="date"></div>'
    body+='<div><label>پایان دوره فروش مربوط به تسویه</label><input id="receipt-period-to" name="period_to" type="date"></div></div>'
    body+='<div><label>دریافت از چه پلتفرمی؟</label><select name="party_id" required>'
    body+='<option value="">انتخاب پلتفرم</option>'
    for p in platforms:
        balance=bals[p["code"]]
        body+='<option value="'+str(p["id"])+'" data-code="'+e(p["code"])+'">'+e(p["title"])+' (مانده طلب '+fmt(balance["outstanding"])+' تومان)</option>'
    body+='</select></div>'
    body+='<script>(function(){var f=document.querySelector("form[action=\\"'+ROOT+'/finance/receipts/add\\"]");if(!f)return;'
    body+='var b=f.elements["business_code"],p=f.elements["party_id"],d=document.getElementById("receipt-sales-period"),a=document.getElementById("receipt-period-from"),z=document.getElementById("receipt-period-to");'
    body+='function sync(){var auto=b.value==="auto_sales";d.hidden=!auto;a.required=z.required=auto;for(var o of p.options){if(o.value&&o.dataset.code!=="digikala")o.disabled=auto;}if(auto&&p.selectedOptions.length&&p.selectedOptions[0].disabled)p.value="";}'
    body+='b.addEventListener("change",sync);sync();})();</script>'
    body+='<div><label>مبلغ دریافتی (تومان)</label><input name="amount" type="number" min="1" required></div>'
    body+='<div><label>تاریخ دریافت</label><input name="paid_on" type="date" value="'+today()+'" required></div>'
    body+='<div><label>شماره پیگیری</label><input name="reference" maxlength="100"></div>'
    body+='<div><label>توضیحات</label><input name="note" maxlength="500" placeholder="مثلاً تسویه دیجی‌کالا بابت فروش دیا"></div>'
    body+='<div><button class="m2-btn">ثبت دریافتی پلتفرم</button></div></form>'
    body+='<p class="m2-hint">در حالت «خودکار»، مبلغ واقعی واریزی متناسب با فروش خالص هر کسب‌وکار در دوره مشخص تقسیم و در همان تاریخ واریز وارد صندوق‌ها می‌شود؛ فروش دوباره ثبت نمی‌شود. حالت مشترک بدون تقسیم هم باقی مانده است. دریافتی فاکتور قالب را فقط در همان فاکتور ثبت کن.</p>'
    body+='</section>'
    body+='<section class="m2-card m2-finance-section"><h3>ریز دریافتی‌های پلتفرم</h3>'
    if rows:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>کسب‌وکار</th><th>پلتفرم</th><th>مبلغ</th><th>پیگیری / شرح</th><th>عملیات</th></tr></thead><tbody>'
        for r in rows:
            label=("مشترک بین کسب‌وکارها" if r.get("business_code")=="all_businesses"
                   else ("خودکار از فروش دوره" if r.get("business_code")=="auto_sales"
                         else BUSINESS_NAMES.get(r.get("business_code"),"قدیمی / تخصیص‌نیافته")))
            allocated=conn.execute("""SELECT business_code,amount_toman,period_from,period_to
                 FROM sister_platform_receipt_allocations WHERE receipt_id=? ORDER BY business_code""",
                 (r["id"],)).fetchall()
            if allocated:
                label+=" · "+" / ".join(BUSINESS_NAMES.get(a["business_code"],a["business_code"])
                    +": "+fmt(a["amount_toman"]) for a in allocated)
                label+=" · دوره "+str(allocated[0]["period_from"])+" تا "+str(allocated[0]["period_to"])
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

