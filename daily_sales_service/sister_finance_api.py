"""Django-embedded sister finance views: platform claims, receipts, payments,
bank accounts and unified sale/cost/commission/profit reporting.
"""
import uuid
from .sister_finance_bankless_v1 import receipt_history,record_receipt,cancel_receipt
from urllib.parse import quote
from fastapi import APIRouter,Depends,Form
from fastapi.responses import RedirectResponse,JSONResponse

from .app import ROOT,conn_dep,e,fmt
from .effective_costs import today
from .master_v2_ui import page_with_style
from .platform_catalog import PLATFORMS
from .engine import ImportErrorDetail
from .sister_finance_logic import (
    overview,platform_balances,sales_report,accounts,parties,movements,
    add_party,add_account,register_movement,cancel_movement,business_sales_report
)

from .sister_outgoings import (EXPENSES,SUPPLIER_SHORTCUTS,record_outgoing,
    cancel_outgoing,outgoing_history,expense_total,unmatched_supplier_total)
from .sister_invoices import settlement as settle_mehr,mehr_open_items,mehr_balance

router=APIRouter()

def nav(active=""):
    tabs=[("finance","مرکز مالی"),("finance/accounts","حساب‌ها"),
          ("invoices/mehr","حساب مه مهر"),
          ("finance/movements?section=receipt","دریافتی‌ها"),
          ("finance/movements?section=payment","پرداختی‌ها"),
          ("finance/sales","گزارش فروش"),
          ("finance/business-cash","صندوق کسب‌وکارها")]
    html='<div class="m2-tabs">'
    for route,label in tabs:
        base=route.split("?")[0]
        active_here=active==route or active==base and "?" not in route
        html+=f'<a class="{("current" if active_here else "")}" href="{ROOT}/{route}">{e(label)}</a>'
    return html+'</div>'

def tiles(cards):
    html='<div class="m2-finance-cards">'
    for title,value,foot in cards:
        html+=('<div class="m2-card m2-finance-tile"><small>'+e(title)+'</small>'
               '<strong class="m2-finance-value">'+fmt(value)+'</strong>'
               '<span class="m2-unit">'+e(foot)+'</span></div>')
    return html+'</div>'

def error_page(exc,back="finance/movements"):
    return page_with_style("عملیات ناموفق",
        f'<h1>عملیات انجام نشد</h1><div class="m2-msg">{e(exc)}</div>'
        f'<p><a class="m2-btn" href="{ROOT}/{back}">بازگشت</a></p>')

def platform_tiles(conn):
    balances=platform_balances(conn)
    return tiles([(r["title"],r["outstanding"],"طلب از پلتفرم · تومان")
                 for key,r in balances.items()])

@router.get(ROOT+"/finance")
def finance_home(conn=Depends(conn_dep)):
    info=overview(conn);sales=info["sales"]
    body='<h1>مالی و حسابداری</h1><p class="m2-hint">طلب پلتفرم‌ها از فروش‌های تأییدشده محاسبه می‌شود؛ دریافت‌های ثبت‌شده فقط طلب را تسویه می‌کنند.</p>'
    if conn.execute("SELECT COUNT(*) FROM sister_purchase_orders").fetchone()[0]:
        body+='<div class="m2-msg">بدهی خرید تأمین‌کنندگان در جمع‌های مالی ثبت‌شده لحاظ می‌شود؛ مانده‌های قدیمی منتقل نشده‌اند و باید تطبیق داده شوند.</div>'
    if conn.execute("SELECT COUNT(*) FROM sister_invoices").fetchone()[0]:
        body+='<div class="m2-msg">سود فاکتورهای ارسال‌شده قالب در فروش کل لحاظ شده است. طلب مشتری و حساب مه مهر هم در کارت‌های مالی هستند؛ برای جزئیات، صفحات مربوط را باز کن.</div>'
    body+=nav("finance")
    body+='<p><a class="m2-btn" href="'+ROOT+'/finance/open-invoices">فاکتورهای باز و مانده‌های پرداخت‌نشده</a></p>'
    body+=tiles([("جمع طلب پلتفرم‌ها",info["total_receivable"],"تومان"),
                 ("طلب مشتریان فاکتورها",info["invoice_receivable"],"تومان"),
                 ("بدهی خالص من به مه مهر",max(0,info["mehr_payable"]-info["mehr_receivable"]),"تومان · پس از کسر وجوه مشتری"),
                 ("طلب خالص من از مه مهر",max(0,info["mehr_receivable"]-info["mehr_payable"]),"تومان · اگر وجوه نزد مه مهر بیشتر از بدهی باشد"),
                 ("بدهی سایر تأمین‌کنندگان",info["supplier_payable"],"تومان"),
                 ("پیش‌دریافت فاکتورهای ارسال‌نشده",info["customer_advances"],"تومان"),
                 ("فروش ثبت‌شده",sales["gross"],"تومان"),
                 ("کارمزدها",sales["fees"],"تومان"),
                 ("بهای تمام‌شده ثبت‌شده",sales["cogs_known"],"تومان · به‌جز موارد نامشخص"),
                 ("سود فروش",sales["profit"],"تومان · پیش از هزینه‌های جاری"),
                 ("سود کل قالب‌ها",sales["mold_profit"],"تومان · فروش قالب و فاکتورهای ارسال‌شده"),
                 ("هزینه‌های ثبت‌شده",expense_total(conn),"تومان · ثبت از پرداختی‌ها، بدون تکرار"),
                 ("سود فروش پس از هزینه‌های جاری",
                  (sales["profit"]-expense_total(conn) if sales["profit"] is not None else None),
                  "تومان · بدون دوباره‌شماری پرداخت خرید کالا")])
    body+='<p class="m2-hint">ریز حساب مه مهر: بدهی خرید '+fmt(info["mehr_payable"])+' تومان، وجوه مشتری نزد مه مهر '+fmt(info["mehr_receivable"])+' تومان؛ کارت طلب فقط مازاد خالص را نشان می‌دهد.</p>'
    from .mehr_document_positions_v1 import summarize_mehr_documents
    mehr_docs=summarize_mehr_documents(mehr_open_items(conn),mehr_balance(conn))
    body+='<section class="m2-card m2-finance-section"><h3>طلب و بدهی من از مه مهر؛ تفکیک سندها</h3>'
    body+='<p class="m2-hint">ممکن است از یک فاکتور طلب داشته باشی ولی کل حساب مه مهر به علت بدهی‌های دیگر، بدهکار باشد. این ارقام سندی هستند و نباید دوباره به جمع طلب خالص افزوده شوند.</p>'
    body+=tiles([("طلب من از مه مهر بابت فاکتورها",mehr_docs["invoice_excess"],"تومان · پیش از تهاتر با بدهی‌های دیگر"),
                 ("بدهی فاکتورها به مه مهر",mehr_docs["invoice_due"],"تومان · پیش از تهاتر"),
                 ("بدهی خریدهای مستقل به مه مهر",mehr_docs["purchases_due"],"تومان · پیش از تهاتر")])
    body+='<p><a class="m2-btn" href="'+ROOT+'/invoices/mehr">مشاهده ریز طلب هر مشتری در حساب مه مهر</a></p></section>'
    if sales["unknown_cost_lines"]:
        body+=f'<div class="m2-msg">{sales["unknown_cost_lines"]} ردیف فاقد بهای تمام‌شده است؛ سود کل قطعی نیست.</div>'
    body+='<p class="m2-hint">سود قالب‌ها شامل فاکتورهای ارسال‌شده و فروش‌های کانال قالب است؛ هر فروش باید فقط یک بار در سیستم ثبت شود. پرداخت خرید کالا دوباره هزینه حساب نمی‌شود. هزینه‌های جاری بدون تعیین بانک فقط در دفتر هزینه ثبت می‌شوند و تا زمان انتساب حساب، از مانده بانک کسر نمی‌شوند.</p>'
    body+='<p><a class="m2-btn" href="'+ROOT+'/invoices/mehr">جزئیات حساب مه مهر و تهاتر</a></p>'
    from .sister_business_cash_ui_v1 import _summaries
    body+=_summaries(conn)
    body+='<h3 class="m2-bundle-label">طلب هر پلتفرم</h3>'+platform_tiles(conn)
    body+='<h3 class="m2-bundle-label">فروش هر کسب‌وکار (از سفارش‌ها، نه واریزی‌ها)</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>جمع فروش</th><th>تعداد کالا</th><th>سود</th></tr></thead><tbody>'
    for x in business_sales_report(conn):
        body+='<tr><th>'+e(x["business"])+'</th><td>'+fmt(x["gross"])+'</td><td>'+fmt(x["units"])+'</td><td>'+fmt(x["profit"])+'</td></tr>'
    body+='</tbody></table></div>'
    body+='<p class="m2-hint">کالاهای بدون اتصال قطعی به کسب‌وکار با عنوان نامشخص نمایش داده می‌شوند؛ مبلغ به صورت حدسی بین کسب‌وکارها تقسیم نمی‌شود.</p>'
    body+=f'<div class="m2-finance-actions"><a class="m2-btn" href="{ROOT}/finance/accounts">حساب‌ها و طلب‌ها</a>'
    body+=f'<a class="m2-btn" href="{ROOT}/finance/movements?section=receipt">ثبت دریافتی</a>'
    body+=f'<a class="m2-btn" href="{ROOT}/finance/movements?section=payment">ثبت پرداختی</a>'
    body+=f'<a class="m2-btn" href="{ROOT}/finance/sales">گزارش تفصیلی فروش</a>'
    body+='<a class="m2-btn" href="/calculator/">محاسبه‌گر</a></div>'
    body+='<p class="m2-hint">دریافت‌ها فقط با مقصد «به من» یا «به مه مهر» ثبت می‌شوند. سوابق بانکی قدیمی برای حفظ تاریخچه باقی مانده‌اند، ولی در ثبت‌های جدید نیازی به نام بانک نیست.</p>'
    return page_with_style("مرکز مالی",body)


@router.get(ROOT+"/finance/open-invoices")
def open_invoice_balances(conn=Depends(conn_dep)):
    from .sister_invoices import open_customer_invoices,mehr_balance
    from .sister_purchases import suppliers
    from .calendar_jalali import label as jal_label
    rows=open_customer_invoices(conn)
    # Historical daily-sale source documents are not manual customer invoices.
    # Old partial entries have not been retroactively marked paid; retain a
    # visible audit/reconciliation warning rather than inventing receipts.
    daily_old=conn.execute("""SELECT COUNT(*),
      COALESCE(SUM(MAX(0,
        (SELECT COALESCE(SUM(l.qty*l.sale_unit),0)
         FROM sister_invoice_lines l WHERE l.invoice_id=i.id)
        + i.shipping_charge_toman
        - (SELECT COALESCE(SUM(r.amount),0)
           FROM sister_invoice_receipts r WHERE r.invoice_id=i.id))),0)
      FROM sister_invoices i
      JOIN sister_mold_daily_orders d ON d.invoice_id=i.id
      WHERE i.is_void=0 AND i.status='dispatched'""").fetchone()
    supplier_rows=[x for x in suppliers(conn) if int(x["due"])>0]
    mehr=mehr_balance(conn)
    unallocated=conn.execute("""SELECT COALESCE(SUM(amount),0),COUNT(*)
        FROM sister_invoice_receipts WHERE destination='mine' AND account_id IS NULL""").fetchone()
    body='<h1>فاکتورهای باز و مانده طرف‌حساب‌ها</h1>'
    body+='<p class="m2-hint">دریافت‌های «به من» از وجه نزد مه مهر جدا هستند. برای هیچ‌کدام شماره حساب لازم نیست. پرداخت‌های فاکتور را دوباره در مالی ثبت نکن.</p>'
    body+=nav("finance")
    body+=tiles([("مانده مشتریان",sum(int(x["gross"])-int(x["paid"]) for x in rows),"تومان · فاکتورهای ارسال‌شده"),
                 ("دریافت‌های ثبت‌شده به من",int(unallocated[0]),"تومان · "+str(int(unallocated[1]))+" دریافت بدون تعیین حساب بانکی"),
                 ("بدهی خالص من به مه مهر",max(0,-mehr["net"]),"تومان · پس از کسر وجوه مشتری"),
                 ("طلب خالص من از مه مهر",max(0,mehr["net"]),"تومان · در صورت مازاد نزد مه مهر"),
                 ("بدهی سایر تأمین‌کنندگان",sum(int(x["due"]) for x in supplier_rows),"تومان")])
    body+='<p class="m2-hint">ریز حساب مه مهر: کل بدهی خرید '+fmt(mehr["debt"])+' تومان؛ وجوه مشتری نزد مه مهر '+fmt(mehr["credit"])+' تومان. این دو مبلغ برای محاسبه مانده خالص فقط یک‌بار در مقابل هم قرار می‌گیرند.</p>'
    if int(daily_old[1]):
        body+='<div class="m2-msg">فروش‌های روزانه قدیمی، خارج از فاکتورهای دستی، '+fmt(int(daily_old[1]))+' تومان مانده ثبت‌شده دارند. این مبلغ نیازمند تطبیق سوابق است؛ خودکار دریافت یا پرداخت جدید ساخته نشده است.</div>'
    body+='<section class="m2-card"><h3>فاکتورهای باز دستی مشتریان</h3>'
    if rows:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>شماره</th><th>مشتری</th><th>تاریخ</th><th>جمع</th><th>دریافتی</th><th>مانده</th></tr></thead><tbody>'
        for r in rows[:200]:
            body+='<tr><td><a href="'+ROOT+'/invoices/'+str(r["id"])+'">#'+str(r["id"])+'</a></td><td>'+e(r["name"])+'</td><td>'+jal_label(r["invoice_date"])+'</td><td>'+fmt(r["gross"])+'</td><td>'+fmt(r["paid"])+'</td><td>'+fmt(r["gross"]-r["paid"])+'</td></tr>'
        body+='</tbody></table></div>'
    else:body+='<p class="m2-hint">فاکتور ارسال‌شدهٔ تسویه‌نشده‌ای ثبت نشده است.</p>'
    body+='</section>'
    body+='<section class="m2-card"><h3>بدهی باز تأمین‌کنندگان</h3>'
    if supplier_rows:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تأمین‌کننده</th><th>خرید</th><th>پرداخت</th><th>مانده بدهی</th></tr></thead><tbody>'
        for r in supplier_rows:
            body+='<tr><td>'+e(r["name"])+'</td><td>'+fmt(r["purchased"])+'</td><td>'+fmt(r["paid"])+'</td><td>'+fmt(r["due"])+'</td></tr>'
        body+='</tbody></table></div>'
    else:body+='<p class="m2-hint">بدهی ثبت‌شدهٔ بازی برای تأمین‌کنندگان دیگر وجود ندارد.</p>'
    body+='</section>'
    body+='<p class="m2-hint">بدهی مه مهر در دفتر جداگانه اوست و جزئیات پرداخت و تهاتر را از <a href="'+ROOT+'/invoices/mehr">حساب مه مهر</a> ثبت کن. مانده‌های افتتاحیه قدیمی هنوز تطبیق نهایی نشده‌اند.</p>'
    return page_with_style("فاکتورهای باز",body)

@router.get(ROOT+"/finance/accounts")
def finance_accounts(conn=Depends(conn_dep)):
    positions=platform_balances(conn)
    banks=accounts(conn)
    body='<h1>حساب‌ها و مطالبات</h1><p class="m2-hint">مانده طلب = فروش ثبت‌شده منهای کارمزد پلتفرم منهای دریافتی ثبت‌شده.</p>'+nav("finance/accounts")
    body+=platform_tiles(conn)
    body+='<section class="m2-card m2-finance-section"><h3>ریز تسویه هر پلتفرم</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>طرف حساب</th><th>خالص فروش پس از کارمزد</th><th>واریزی‌های ثبت‌شده</th><th>طلب فعلی</th></tr></thead><tbody>'
    for x in positions.values():
        body+=f'<tr><th>{e(x["title"])}</th><td>{fmt(x["sales_net"])}</td><td>{fmt(x["received"])}</td><td>{fmt(x["outstanding"])}</td></tr>'
    body+='</tbody></table></div></section>'
    body+='<section class="m2-card m2-finance-section"><h3>دریافت به من یا مه مهر</h3>'
    body+='<p class="m2-hint">از این پس مقصد دریافتی را فقط در فرم همان فاکتور مشخص کن: «به من»، «به مه مهر»، یا «چک به مه مهر». در این صفحه نیازی به تعریف حساب بانکی نیست. ثبت‌های قدیمی بانکی حذف نشده‌اند.</p></section>'
    body+='<p class="m2-hint">بهای کالای فروخته‌شده از سود کم می‌شود، نه از طلب پلتفرم. دریافت وجه هم فروش تازه ایجاد نمی‌کند.</p>'
    return page_with_style("حساب‌ها",body)

@router.post(ROOT+"/finance/accounts/add")
def post_account(title:str=Form(...),opening:str=Form("0"),conn=Depends(conn_dep)):
    try:add_account(conn,title,opening)
    except (ImportErrorDetail,ValueError) as exc:return error_page(exc,"finance/accounts")
    return RedirectResponse(ROOT+"/finance/accounts",status_code=303)

def outgoing_payment_page(conn):
    from .sister_business_cash_ui_v1 import page_payments
    return page_payments(conn)

@router.post(ROOT+"/finance/outgoings/add")
def add_outgoing(purpose:str=Form(...),amount:str=Form(...),paid_on:str=Form(...),
                 request_key:str=Form(...),notes:str=Form(""),other_supplier:str=Form(""),
                 mehr_target:str=Form(""),business_code:str=Form(""),
                 item_description:str=Form(""),conn=Depends(conn_dep)):
    try:
        if purpose in ("supplier:mehr","supplier:holder"):
            raise ImportErrorDetail("تسویه مه مهر فقط در صفحه اختصاصی حساب مه مهر ثبت می‌شود.")
        record_outgoing(conn,purpose,amount,paid_on,request_key,notes,other_supplier,
                            business_code=business_code,item_description=item_description)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return error_page(exc,"finance/movements?section=payment")
    return RedirectResponse(ROOT+"/finance/movements?section=payment",status_code=303)

@router.post(ROOT+"/finance/outgoings/cancel")
def void_outgoing(outgoing_id:str=Form(...),conn=Depends(conn_dep)):
    try:cancel_outgoing(conn,outgoing_id)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return error_page(exc,"finance/movements?section=payment")
    return RedirectResponse(ROOT+"/finance/movements?section=payment",status_code=303)

@router.get(ROOT+"/finance/movements")
def finance_movements(section:str="receipt",conn=Depends(conn_dep)):
    kind=section if section in ("receipt","payment") else "receipt"
    if kind=="payment":
        return outgoing_payment_page(conn)
    from .sister_business_cash_ui_v1 import page_receipts
    return page_receipts(conn)


@router.post(ROOT+"/finance/receipts/add")
def post_bankless_receipt(party_id:str=Form(...),amount:str=Form(...),
                           paid_on:str=Form(...),request_key:str=Form(...),
                           reference:str=Form(""),note:str=Form(""),
                           business_code:str=Form(""),
                           period_from:str=Form(""),period_to:str=Form(""),
                           conn=Depends(conn_dep)):
    try:
        record_receipt(conn,party_id,amount,paid_on,request_key,reference,note,
                       business_code,period_from,period_to)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return error_page(exc,"finance/movements?section=receipt")
    return RedirectResponse(ROOT+"/finance/movements?section=receipt",status_code=303)


@router.post(ROOT+"/finance/receipts/cancel")
def post_bankless_receipt_cancel(receipt_id:str=Form(...),conn=Depends(conn_dep)):
    try:
        cancel_receipt(conn,receipt_id)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return error_page(exc,"finance/movements?section=receipt")
    return RedirectResponse(ROOT+"/finance/movements?section=receipt",status_code=303)

@router.post(ROOT+"/finance/parties/add")
def post_party(title:str=Form(...),return_kind:str=Form("receipt"),conn=Depends(conn_dep)):
    try:add_party(conn,title)
    except (ImportErrorDetail,ValueError) as exc:return error_page(exc,"finance/movements")
    kind=return_kind if return_kind in ("receipt","payment") else "receipt"
    return RedirectResponse(ROOT+"/finance/movements?section="+kind,status_code=303)

@router.post(ROOT+"/finance/movements/add")
def post_movement(kind:str=Form(...),party_id:str=Form(...),account_id:str=Form(...),
                  amount:str=Form(...),movement_date:str=Form(...),
                  reference:str=Form(""),note:str=Form(""),conn=Depends(conn_dep)):
    try:register_movement(conn,kind,party_id,account_id,amount,movement_date,reference,note)
    except (ImportErrorDetail,ValueError) as exc:return error_page(exc,"finance/movements")
    return RedirectResponse(ROOT+"/finance/movements?section="+quote(kind),status_code=303)

@router.post(ROOT+"/finance/movements/cancel")
def post_cancel(movement_id:str=Form(...),return_kind:str=Form("receipt"),conn=Depends(conn_dep)):
    try:cancel_movement(conn,movement_id)
    except (ImportErrorDetail,ValueError) as exc:return error_page(exc,"finance/movements")
    kind=return_kind if return_kind in ("receipt","payment") else "receipt"
    return RedirectResponse(ROOT+"/finance/movements?section="+kind,status_code=303)

@router.get(ROOT+"/finance/sales")
def all_sales(channel:str="",from_date:str="",to_date:str="",conn=Depends(conn_dep)):
    if channel not in PLATFORMS:channel=""
    try:report=sales_report(conn,channel or None,from_date or None,to_date or None)
    except (ImportErrorDetail,ValueError) as exc:return error_page(exc,"finance/sales")
    body='<h1>گزارش جامع فروش</h1><p class="m2-hint">آمار واقعی فروش ثبت‌شده در تمام پلتفرم‌ها؛ بهای تمام‌شده و کارمزدها جدا محاسبه شده‌اند.</p>'
    body+=nav("finance/sales")
    body+=f'<section class="m2-filters"><form action="{ROOT}/finance/sales" method="get">'
    body+='<div><label>پلتفرم</label><select name="channel"><option value="">همه پلتفرم‌ها</option>'
    body+=''.join(f'<option value="{c}"'+(" selected" if channel==c else "")+f'>{e(t)}</option>' for c,t in PLATFORMS.items())+'</select></div>'
    body+=f'<div><label>از تاریخ</label><input type="date" name="from_date" value="{e(from_date)}"></div>'
    body+=f'<div><label>تا تاریخ</label><input type="date" name="to_date" value="{e(to_date)}"></div>'
    body+='<div><button class="m2-btn" type="submit">نمایش گزارش</button></div></form></section>'
    body+=tiles([("سود کل قالب‌ها",report["mold_profit"],"تومان · جمع فروش قالب و فاکتورها"),
                 ("سفارش ثبت‌شده",report["orders"],"ردیف"),
                 ("تعداد بسته",report["packs"],"بسته"),
                 ("فروش ناخالص",report["gross"],"تومان"),
                 ("هزینه پلتفرم",report["fees"],"تومان"),
                 ("خالص قابل دریافت",report["net"],"تومان"),
                 ("بهای تمام‌شده",report["cogs_known"],"تومان · ثبت‌شده"),
                 ("سود فروش",report["profit"],"تومان · قبل از هزینه‌های جاری")])
    if report["unknown_cost_lines"]:body+=f'<div class="m2-msg">{report["unknown_cost_lines"]} ردیف فاقد بهای تمام‌شده است؛ سود کل نامشخص است.</div>'
    business_rows=business_sales_report(conn,channel or None,from_date or None,to_date or None)
    body+='<section class="m2-card m2-finance-section"><h3>تفکیک فروش کسب‌وکارها</h3>'
    body+='<p class="m2-hint">فروش هر کسب‌وکار از نوع کالای فروخته‌شده تعیین می‌شود؛ واریزی پلتفرم فروش تازه نیست. کالاهای نامشخص یا ترکیبی حدسی تقسیم نمی‌شوند.</p>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>تعداد بسته</th><th>تعداد کالا</th><th>فروش</th><th>کارمزد</th><th>بهای کالا</th><th>سود</th></tr></thead><tbody>'
    for x in business_rows:
        body+=f'<tr><th>{e(x["business"])}</th><td>{fmt(x["packs"])}</td><td>{fmt(x["units"])}</td><td>{fmt(x["gross"])}</td><td>{fmt(x["fees"])}</td>'
        body+=f'<td>{fmt(x["cogs_known"]) if not x["unknown_cost_lines"] else "ناقص"}</td><td>{fmt(x["profit"])}</td></tr>'
    if not business_rows:
        body+='<tr><td colspan="7">فروشی در این بازه ثبت نشده است.</td></tr>'
    body+='</tbody></table></div></section>'

    body+='<p class="m2-hint">فاکتورهای ارسال‌شده قالب در جمع فروش و سود لحاظ می‌شوند؛ ریز فاکتور و مشتری فقط در صفحه فاکتورهاست. دریافت مشتری فروش تازه نیست.</p>'
    body+='<section class="m2-card m2-finance-section"><h3>ریز فروش‌ها</h3>'
    if report["lines"]:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>پلتفرم</th><th>محصول</th><th>بسته</th><th>عدد کالا</th><th>فروش</th><th>هزینه پلتفرم</th><th>بهای کالا</th><th>طلب ایجادشده</th><th>سود</th></tr></thead><tbody>'
        for r in report["lines"]:
            if r["kind"]=="invoice":
                continue  # Customer/Mehr detail remains on its own invoice pages.
            body+=f'<tr><th>{e(r["sale_date"])}</th><td>{e(PLATFORMS.get(r["source"],r["source"]))}</td><td>{e(r["title"])}</td>'
            body+=f'<td>{fmt(r["packs"])}</td><td>{fmt(r["units"])}</td><td>{fmt(r["gross"])}</td><td>{fmt(r["fees"])}</td><td>{fmt(r["cogs"])}</td><td>{fmt(r["net"])}</td><td>{fmt(r["profit"])}</td></tr>'
        body+='</tbody></table></div>'
    else:body+='<p class="m2-hint">در این بازه فروشی ثبت نشده است.</p>'
    body+='</section>'
    return page_with_style("گزارش جامع فروش",body)

def business_report_snapshot(conn,start,end):
    """One read-only reconciliation view: same source as sales, cash and invoices.

    Financial sales and cash are deliberately different. Business cash has
    unknown position until its opening balance is reconciled; unknown payouts
    and mixed SKU mappings are never assigned to a business speculatively.
    """
    from .effective_costs import valid_date
    from .sister_business_cash_v1 import BUSINESSES,business_snapshot,unallocated_summary
    start,end=valid_date(start),valid_date(end)
    if start>end:raise ImportErrorDetail("شروع بازه بعد از پایان است.")
    by_label={x["business"]:x for x in business_sales_report(conn,from_date=start,to_date=end)}
    cash_by_code={x["code"]:x for x in business_snapshot(conn)}
    expense_rows=conn.execute("""SELECT business_code,COUNT(*) AS count,
         COALESCE(SUM(amount_toman),0) AS amount
         FROM sister_manual_outgoings
         WHERE kind='expense' AND cancelled_at IS NULL
           AND business_code IS NOT NULL AND paid_on>=? AND paid_on<=?
         GROUP BY business_code""",(start,end))
    expenses={r["business_code"]:dict(r) for r in expense_rows}
    from .sister_outgoings import split_post_expenses_by_business
    split_post=split_post_expenses_by_business(conn,start,end)
    # Legacy shared postage remains unallocated to any brand;
    # report its real cost once at company level (and never in unknown bucket).
    shared_post=conn.execute("""SELECT COUNT(*) AS documents,
         COALESCE(SUM(amount_toman),0) AS amount
         FROM sister_manual_outgoings WHERE kind='expense' AND category='post'
         AND business_code IS NULL AND item_description LIKE '[مشترک]%'
         AND cancelled_at IS NULL AND paid_on>=? AND paid_on<=?""",(start,end)).fetchone()
    known_labels={"mold":"قالب","dia":"دیا","darma":"دارما","bodyguard":"بادیگارد"}
    results=[]
    for code,label in BUSINESSES:
        record=by_label.get(known_labels[code])
        position=cash_by_code[code]
        other_expense=int(expenses.get(code,{}).get("amount",0))+split_post.get(code,0)
        profit=record["profit"] if record else 0
        results.append({
            "code":code,"label":label,
            "orders":int(record["orders"]) if record else 0,
            "packs":int(record["packs"]) if record else 0,
            "units":int(record["units"]) if record else 0,
            "gross":int(record["gross"]) if record else 0,
            "fees":int(record["fees"]) if record else 0,
            "cogs_known":int(record["cogs_known"]) if record else 0,
            "shipping":int(record["shipping"]) if record else 0,
            "unknown_cost_lines":int(record["unknown_cost_lines"]) if record else 0,
            "sales_profit":profit,
            "channels":record.get("channels",{}) if record else {},
            "sale_row_count":int(record["orders"]) if record else 0,
            "other_expenses":other_expense,
            "profit_after_expenses":(profit-other_expense if profit is not None else None),
            "cash_inflow":position["inflow"],
            "cash_outflow":position["outflow"],
            "cash_balance":position["cash_toman"],
            "cash_reserve":position["reserve_toman"],
            "cash_available":position["available_toman"],
            "opening_date":position["opening_date"],
        })
    extra=[x for x in by_label.values() if x["business"] not in set(known_labels.values())]
    missing=unallocated_summary(conn)
    from .sister_invoices import mehr_balance, mehr_open_items
    from .mehr_document_positions_v1 import (
        summarize_mehr_documents, owner_receipts_earmarked_for_mehr
    )
    mehr=mehr_balance(conn)
    docs=summarize_mehr_documents(
        mehr_open_items(conn),
        mehr
    )
    owner_share=owner_receipts_earmarked_for_mehr(conn)
    mehr_panel={
        "net_payable":max(0,-int(mehr["net"])),
        "net_receivable":max(0,int(mehr["net"])),
        "invoice_claim_before_other_debts":int(docs["invoice_excess"]),
        "customer_advance_draft":int(owner_share["draft_customer_advances_at_owner"]),
        "owner_receipts_supplier_share_before_settlement":int(owner_share["supplier_share_before_settlement"]),
        "owner_receipts_supplier_share_invoice_count":int(owner_share["invoices_with_supplier_share"]),
        "owner_receipts_supplier_share_details":owner_share["details"],
    }
    return {"from_date":start,"to_date":end,"cash_as_of":today(),
            "mehr_summary":mehr_panel,
            "businesses":results,
            "unmapped_sales":[{"label":x["business"],"gross":x["gross"],
                               "units":x["units"],"orders":x["orders"]}
                              for x in extra],
            "unallocated_receipts_count":missing["receipts_count"],
            "unallocated_receipts_toman":missing["receipts_toman"],
            "unallocated_outgoings_count":missing["outgoings_count"],
            "unallocated_outgoings_toman":missing["outgoings_toman"],
            "shared_post_count":int(shared_post["documents"]),
            "shared_post_toman":int(shared_post["amount"]),
            "sum_business_profit_after_expenses":(
                sum(x["profit_after_expenses"] for x in results)
                if all(x["profit_after_expenses"] is not None for x in results)
                and not extra else None),
            "net_profit_after_shared_post":(
                sum(x["profit_after_expenses"] for x in results)-int(shared_post["amount"])
                if all(x["profit_after_expenses"] is not None for x in results)
                and not extra else None)}

@router.get(ROOT+"/api/business-report.json")
def business_report_api(start:str,end:str,conn=Depends(conn_dep)):
    from fastapi import HTTPException
    try:
        return JSONResponse(business_report_snapshot(conn,start,end))
    except (ImportErrorDetail,ValueError) as exc:
        raise HTTPException(status_code=400,detail=str(exc))

@router.get(ROOT+"/api/sister-finance.json")
def finance_json(conn=Depends(conn_dep)):
    return JSONResponse(overview(conn))
