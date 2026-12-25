"""Sister comprehensive capital: connected goods, accounts, receivables, extras.

Stock is from master SKU counts and dated COGS; marketplace claims are derived
from confirmed sales net of fees and receipts. Never count sale profit again.
Unpriced stock remains explicitly unvalued rather than falsely shown as zero.
"""
from fastapi import APIRouter,Depends,Form
from fastapi.responses import JSONResponse,RedirectResponse

from .app import ROOT,conn_dep,e,fmt
from .effective_costs import capital_snapshot,today
from .platform_catalog import PLATFORMS
from .sister_finance_logic import overview,accounts
from .capital_components import TYPES,components,save_component
from .master_v2_ui import page_with_style

router=APIRouter()

def financial_capital(conn,as_of=None):
    stock=capital_snapshot(conn,as_of)
    finance=overview(conn)
    extras=components(conn)
    cash=int(finance["cash_balance"])
    claim=int(finance["total_receivable"])
    customer_claim=int(finance["invoice_receivable"])
    mehr_claim=int(finance["mehr_net_receivable"])
    business_debt=int(finance["total_liabilities_recorded"])
    equipment=sum(int(extras.get(k) or 0) for k in ("raw_materials","equipment","other_assets"))
    liabilities=int(extras.get("other_liabilities") or 0)
    invoice_pending=bool(conn.execute("SELECT COUNT(*) FROM sister_invoices WHERE is_void=0").fetchone()[0])
    purchases_pending=bool(conn.execute("SELECT COUNT(*) FROM sister_purchase_orders").fetchone()[0])
    inventory=stock["total_value"]
    known_total=(int(stock["known_value"])+cash+claim+customer_claim+mehr_claim
                 +equipment-liabilities-business_debt)
    result={**stock,
            "cash_balance":cash,
            "platform_receivables":finance["platforms"],
            "total_receivable":claim,
            "customer_receivable":customer_claim,
            "mehr_receivable":mehr_claim,
            "mehr_payable":int(finance["mehr_net_payable"]),
            "mehr_gross_purchase_debt":int(finance["mehr_payable"]),
            "mehr_customer_funds_held":int(finance["mehr_receivable"]),
            "supplier_payable":int(finance["supplier_payable"]),
            "customer_advances":int(finance["customer_advances"]),
            "customer_overpayments":int(finance["customer_overpayments"]),
            "business_liabilities":business_debt,
            "all_recorded_receivables":claim+customer_claim+mehr_claim,
            "manual_balances":extras,
            "raw_materials":extras.get("raw_materials"),
            "equipment":extras.get("equipment"),
            "other_assets":extras.get("other_assets"),
            "liabilities":extras.get("other_liabilities"),
            "known_components_total":known_total,
            "total_capital":known_total if inventory is not None and not invoice_pending and not purchases_pending else None,
            "invoice_accounting_pending":invoice_pending,
            "supplier_purchase_accounting_pending":purchases_pending,
            "sales_profit":finance["sales"]["profit"],
            "sales_gross":finance["sales"]["gross"],
            "sales_fees":finance["sales"]["fees"],
            "sales_cogs_known":finance["sales"]["cogs_known"],
            "mold_sales_profit":finance["sales"]["mold_profit"],
            "mold_sales_gross":finance["sales"]["mold_gross"],
            "unknown_sold_cost_lines":finance["sales"]["unknown_cost_lines"],
            "historical_stock_reconstructed":False}
    return result

@router.get(ROOT+"/api/sister-capital.json")
def capital_data(as_of:str="",conn=Depends(conn_dep)):
    return JSONResponse(financial_capital(conn,as_of or None))

@router.get(ROOT+"/capital-report")
def capital_report(as_of:str="",saved:str="",conn=Depends(conn_dep)):
    try:stat=financial_capital(conn,as_of or None)
    except ValueError as exc:
        return page_with_style("تاریخ نامعتبر",f'<div class="m2-msg">{e(exc)}</div>')
    from .consolidated_cash_report_v1 import dashboard_snapshot
    view=dashboard_snapshot(conn)
    body='<h1>صندوق و سرمایه کسب‌وکارها</h1>'
    body+='<p class="m2-hint">نمای یکپارچه چهار کسب‌وکار؛ اعداد صندوق تا امروز، فروش و سود از ابتدای ثبت در همین پنل. بازه‌های تکراری ماهانه اینجا نمایش داده نمی‌شوند.</p>'
    body+=f'<p><a class="m2-btn" href="{ROOT}/finance/sales">گزارش جامع فروش؛ تفکیک برند، ماهانه، شش‌ماهه و سالانه</a></p>'
    body+='<section class="m2-card m2-finance-section" id="unified-cashbox"><h2>صندوق‌های چهار کسب‌وکار</h2>'
    body+='<p class="m2-hint">سؤال اصلی: الان در هر صندوق چقدر پول داریم و چه مقدار از آن با رعایت ذخیره تعهدات قابل برداشت است؟ فروش، طلب پلتفرم و سود حسابداری را با پول نقد اشتباه نکن.</p>'
    body+='<div class="m2-finance-cards" id="four-business-cashbox-cards">'
    for row in view["boxes"]:
        cash=fmt(row["cash_toman"]) if row["cash_toman"] is not None else "هنوز مشخص نیست"
        available=fmt(row["available_toman"]) if row["available_toman"] is not None else "هنوز قابل تأیید نیست"
        body+='<div class="m2-card m2-finance-tile">'
        body+='<h3>'+e(row["label"])+'</h3>'
        body+='<small>موجودی صندوق از گردش واقعی ثبت‌شده</small>'
        body+='<strong class="m2-finance-value">'+cash+'</strong>'
        body+='<p class="m2-hint">سود فروش پس از هزینه‌های مستقیم ثبت‌شده</p>'
        if row["unknown_cost_lines"] or row["profit_after_known_expenses"] is None:
            body+='<strong class="m2-finance-value">نیازمند تکمیل بهای تمام‌شده</strong>'
        else:
            body+='<strong class="m2-finance-value">'+fmt(row["profit_after_known_expenses"])+'</strong>'
        body+='<p class="m2-hint">قابل برداشت طبق مانده و ذخیره ثبت‌شده</p>'
        body+='<strong class="m2-finance-value">'+available+'</strong>'
        if row["cash_toman"] is None:
            body+='<p class="m2-hint">برای محاسبه، مانده واقعی شروع دوره این صندوق ثبت نشده است.</p>'
        elif row["available_toman"] is None:
            body+='<p class="m2-hint">ذخیره بدهی‌ها و سرمایه در گردش این صندوق هنوز تعیین نشده است.</p>'
        body+='</div>'
    body+='</div>'
    body+='<p class="m2-hint">«قابل برداشت» فقط برآورد بر اساس مانده و ذخیره ثبت‌شده است؛ تا تطبیق واریزی‌ها، پرداخت‌ها و تعهدات ناقص، سود نقدی قطعی نیست.</p>'
    body+='<p><a class="m2-btn" href="'+ROOT+'/finance/business-cash">تطبیق مانده صندوق‌ها و ذخیره تعهدات</a></p>'
    body+='<details class="m2-card"><summary><strong>جزئیات فروش، سود محاسبه‌شده و گردش هر صندوق</strong></summary>'
    body+='<p class="m2-hint">خالص گردش ثبت‌شده = واریزی ثبت‌شده منهای خروجی ثبت‌شده؛ این عدد موجودی صندوق یا سود قابل برداشت نیست.</p>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>فروش ثبت‌شده</th><th>دریافتی ثبت‌شده</th><th>پرداختی ثبت‌شده</th><th>خالص گردش ثبت‌شده</th><th>سود پس از هزینه‌های معلوم</th></tr></thead><tbody>'
    for row in view["boxes"]:
        profit=(fmt(row["profit_after_known_expenses"])
                if row["profit_after_known_expenses"] is not None and not row["unknown_cost_lines"]
                else "نامشخص؛ بهای کالا/هزینه‌ها نیازمند بررسی")
        body+=('<tr><th>'+e(row["label"])+'</th><td>'+fmt(row["gross_sales"])+'</td>'
               +'<td>'+fmt(row["inflow"])+'</td><td>'+fmt(row["outflow"])+'</td>'
               +'<td>'+fmt(row["net_recorded_cash_flow"])+'</td><td>'+profit+'</td></tr>')
    body+='</tbody></table></div>'
    body+='<p class="m2-hint">سود فروش بر اساس بهای کالا، کارمزد و هزینه‌های ثبت‌شده حساب می‌شود؛ با مانده صندوق یا مبلغ قابل برداشت یکی نیست.</p></details></section>'
    body+='<section class="m2-card m2-finance-section"><h2>تفکیک سود، وصول و طلب در مسیرهای فروش</h2>'
    body+='<p class="m2-hint">فروش دیجی‌کالا، سایت، باسلام و فاکتورهای قالب در سود همان کسب‌وکار محاسبه می‌شوند؛ دریافت‌های بانکی سود جدید نیستند. وجه تسویه‌نشده پلتفرم در صندوق نقدی منظور نمی‌شود.</p>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>کسب‌وکار</th><th>مسیر فروش</th><th>فروش</th><th>کارمزد</th><th>بهای کالا</th><th>سود مسیر پیش از هزینه‌های جاری</th></tr></thead><tbody>'
    channel_labels={"digikala":"دیجی‌کالا","site":"سایت","basalam":"باسلام","mold":"فروش قالب","invoice":"فاکتور مشتری"}
    for b in view["boxes"]:
        for channel_key,channel_row in sorted(b["sales_channels"].items()):
            profit=(fmt(channel_row["profit"])
                    if channel_row["profit"] is not None and not channel_row["unknown_cost_lines"]
                    else "نامشخص؛ بهای کالا ناقص")
            body+=('<tr><td>'+e(b["label"])+'</td><td>'+e(channel_labels.get(channel_key,channel_key))+'</td>'
                   '<td>'+fmt(channel_row["gross"])+'</td><td>'+fmt(channel_row["fees"])+'</td>'
                   '<td>'+fmt(channel_row["cogs_known"])+'</td><td>'+profit+'</td></tr>')
    body+='</tbody></table></div></section>'
    m=view["mehr"]
    body+='<section class="m2-card m2-finance-section"><h2>فاکتورهای قالب؛ تعهدات جدا از پول وصول‌شده</h2>'
    body+='<p class="m2-hint">در فاکتور باز، تعهد تأمین‌کننده باقی می‌ماند اما بخش وابسته به وصول آینده مشتری به‌عنوان بدهی نقدی فوری نمایش داده نمی‌شود.</p>'
    body+='<div class="m2-finance-cards">'
    for label,val,foot in [
        ("مانده مطالبات مشتریان فاکتورهای دستی",m["open_manual_customer_claim"],"طلب وصول‌نشده؛ جزو موجودی صندوق نیست"),
        ("سهم اولیه بهای خرید از وجوه نزد من",m["owner_receipts_earmarked_before_settlement"],"قبل از پرداخت‌های بعدی؛ بدهی پرداخت‌نشده نیست"),
        ("سهم پس از تسویه‌های متصل به سند",m["owner_supplier_share_after_linked_settlement"],"سندی و قبل از تخصیص تهاترهای کلی"),
        ("تعهد منتظر دریافت از مشتری",m["supplier_commitment_awaiting_customer"],"تعهد خرید؛ نه وجه موجود و نه بدهی نقدی فوری"),
        ("مانده خریدهای مستقل از مه مهر",m["independent_purchases_due"],"جدا از فاکتور مشتریان"),
    ]:
        body+=('<div class="m2-card m2-finance-tile"><small>'+e(label)+'</small>'
               '<strong class="m2-finance-value">'+fmt(val)+'</strong>'
               '<span class="m2-unit">تومان · '+e(foot)+'</span></div>')
    if m["customer_funded_supplier_cash_verified"]:
        body+='<p class="m2-hint">سهم تأمین‌شده از وجوه مشتری نزد من پس از پرداخت‌های متصل: '+fmt(m["customer_funded_supplier_cash_before_unlinked"])+' تومان؛ برای برداشت باید با ذخیره صندوق هم تطبیق شود.</p>'
    else:
        body+='<div class="m2-msg">مبلغ قطعی قابل تسویه نقدی اکنون نامشخص است: تهاتر کلی '+fmt(m["global_offset_total"])+' تومان یا تخصیص‌های تاریخی باید سندبه‌سند بررسی شوند. از صندوق به‌صورت خودکار کم یا به سود اضافه نمی‌شوند.</div>'
    body+='</div></section>'
    body+='<details class="m2-card m2-finance-section"><summary style="cursor:pointer;font-weight:800">حساب مهر و تعهدات نقدی</summary>'
    body+='<div class="m2-finance-cards">'
    for label,val,desc in [
       ("بدهی خالص من به مهر",m["net_payable"],"بعد از تهاتر؛ از پول صندوق دوباره کسر نشده"),
       ("طلب خالص من از مهر",m["net_receivable"],"پس از کسر همه بدهی‌های دفتر مهر"),
       ("طلب من از مهر بابت فاکتورها",m["invoice_excess_before_net"],"سندی؛ قبل از تهاتر سایر بدهی‌ها؛ دوباره جمع نکن"),
       ("سهم بهای خرید مهر از پول مشتری نزد من",m["owner_receipts_earmarked_before_settlement"],"قبل از تسویه‌های بعدی؛ مانده نقدی تعهد قطعی نیست"),
       ("پیش‌دریافت نزد من برای سفارش ارسال‌نشده",m["customer_advances_draft_at_owner"],"هنوز سود قطعی محسوب نمی‌شود"),
    ]:
        body+=('<div class="m2-card m2-finance-tile"><small>'+e(label)+'</small>'
             +'<strong class="m2-finance-value">'+fmt(val)+'</strong>'
             +'<span class="m2-unit">تومان · '+e(desc)+'</span></div>')
    body+='</div><p class="m2-hint">مبالغ سهم مهر، طلب فاکتوری و بدهی خالص همپوشانی دارند و نباید از هم کم یا به هم اضافه شوند. تسویه‌های قدیمی هنوز برای همه فاکتورها تطبیق داده نشده‌اند.</p></details>'
    missing=view["unallocated_cash"]
    if missing["receipts_count"] or missing["outgoings_count"]:
        body+='<div class="m2-msg">دریافت‌های تخصیص‌نیافته: '+fmt(missing["receipts_toman"])+' تومان ('+fmt(missing["receipts_count"])+' سند)؛ پرداخت‌های تخصیص‌نیافته: '+fmt(missing["outgoings_toman"])+' تومان ('+fmt(missing["outgoings_count"])+' سند). تا انتساب مستند، در هیچ صندوقی حساب نمی‌شوند.</div>'
    body+='<p class="m2-hint">هزینه پست مشترک ثبت‌شده برای همه کسب‌وکارها: '+fmt(view["shared_post"])+' تومان؛ تنها یک بار در محاسبه سود کل لحاظ می‌شود، نه در صندوق یک برند.</p>'
    body+='<details class="m2-card m2-finance-section"><summary style="cursor:pointer;font-weight:800">جزئیات سرمایه، موجودی کالا، مطالبات و حساب‌ها</summary><div style="margin-top:16px">'
    body+='<p class="m2-hint">جزئیات حسابداری در ادامه فقط برای بررسی است؛ صندوق‌های بالا را به سرمایه و مطالبات دوباره اضافه نکن.</p>'
    if stat["supplier_purchase_accounting_pending"]:
        body+='<div class="m2-msg">بدهی خریدهای ثبت‌شده تأمین‌کنندگان در جمع اقلام شناخته‌شده لحاظ می‌شود، اما مانده افتتاحیه و اختلاف بهای ارزش‌گذاری موجودی هنوز تطبیق نشده است؛ سرمایه کل قطعی نیست.</div>'
    if stat["invoice_accounting_pending"]:
        body+='<div class="m2-msg">سود فاکتورهای ارسال‌شده قالب، طلب مشتری و طلب/بدهی ثبت‌شده مه هر در گزارش لحاظ شده‌اند؛ مانده‌های افتتاحیه تاریخی هنوز تطبیق نشده و سرمایه کل قطعی نیست.</div>'
    if saved=="1":body+='<div class="m2-dk-success">مانده دارایی یا بدهی تکمیلی ذخیره شد.</div>'
    if stat["unknown_units"]:
        body+=f'<div class="m2-msg"><strong>ارزش کل موجودی هنوز کامل نیست.</strong> {fmt(stat["unknown_units"])} عدد کالا بهای تمام‌شده ندارد. رقم «جمع اقلام ارزش‌گذاری‌شده» فقط قسمت قابل محاسبه را نشان می‌دهد و سرمایه کل قطعی نیست. <a href="{ROOT}/pricing/cost">تکمیل بهای تمام‌شده</a></div>'
    card_total=stat["total_capital"] if stat["total_capital"] is not None else stat["known_components_total"]
    total_title="سرمایه کل ثبت‌شده" if stat["total_capital"] is not None else "جمع اقلام ارزش‌گذاری‌شده (ناقص)"
    cards=[
      (total_title,card_total,"تومان · دارایی‌ها منهای بدهی‌ها"),
      ("کالای آماده",stat["total_value"] if stat["total_value"] is not None else stat["known_value"],
       "تومان · "+fmt(stat["units"])+" عدد کالا"+(" · ارزش ناقص" if stat["unknown_units"] else "")),
      ("حساب‌های بانکی دفتر قدیمی",stat["cash_balance"],"تومان · مستقل از صندوق‌های تفکیکی؛ جمع مجدد ممنوع"),
      ("طلب از پلتفرم‌ها",stat["total_receivable"],"تومان · پس از کارمزد و دریافتی‌ها"),
      ("طلب از مشتریان فاکتورها",stat["customer_receivable"],"تومان · مانده فاکتورهای ارسال‌شده"),
      ("طلب خالص از مه هر",stat["mehr_receivable"],"تومان · فقط مازاد وجوه نزد مهر نسبت به بدهی"),
      ("بدهی خالص به مه هر",stat["mehr_payable"],"تومان · پس از کسر وجوه مشتری"),
      ("بدهی به سایر تأمین‌کنندگان",stat["supplier_payable"],"تومان · خریدهای این پنل"),
      ("پیش‌دریافت مشتریان",stat["customer_advances"],"تومان · فاکتورهای هنوز ارسال‌نشده"),
      ("اضافه‌دریافت مشتریان",stat["customer_overpayments"],"تومان · مبالغ بیش از فاکتور ارسال‌شده؛ تعهد به مشتری، نه سود"),
      ("مواد اولیه",stat["raw_materials"],"تومان · مانده ثبت‌شده مستقل"),
      ("اموال و تجهیزات",stat["equipment"],"تومان · دارایی سرمایه‌ای"),
      ("سایر دارایی‌ها",stat["other_assets"],"تومان · مانده ثبت‌شده"),
      ("بدهی‌ها",stat["liabilities"],"تومان · صرفاً بدهی‌های همین پنل"),
    ]
    body+='<p class="m2-hint">صندوق‌های تفکیک‌شده بالای صفحه دفتر داخلی تخصیص وجه هستند؛ برای جلوگیری از دوباره‌شماری به جمع سرمایه اضافه نمی‌شوند.</p>'
    body+='<p class="m2-hint">ریز حساب مهر (فقط جهت اطلاع): بدهی خرید ثبت‌شده '+fmt(stat["mehr_gross_purchase_debt"])+' تومان، وجوه مشتری نزد مهر '+fmt(stat["mehr_customer_funds_held"])+' تومان. در جمع سرمایه فقط مانده خالص مهر یک بار حساب می‌شود.</p>'
    body+='<div class="m2-finance-cards">'
    for title,value,subtitle in cards:
        display=fmt(value) if value is not None else "ثبت نشده"
        body+='<div class="m2-card m2-finance-tile"><small>'+e(title)+'</small>'
        body+='<strong class="m2-finance-value">'+display+'</strong>'
        body+='<span class="m2-unit">'+e(subtitle)+'</span></div>'
    body+='</div>'
    body+='<div class="m2-card m2-finance-section"><h3>فروش و سود</h3>'
    body+='<div class="m2-finance-cards" style="margin-bottom:0">'
    for title,key in (("فروش کل ثبت‌شده","sales_gross"),
                      ("هزینه پلتفرم‌ها","sales_fees"),
                      ("سود فروش تحقق‌یافته","sales_profit"),
                      ("سود کل قالب‌ها","mold_sales_profit")):
        value=stat[key]
        body+='<div class="m2-card m2-finance-tile"><small>'+e(title)+'</small>'
        body+='<strong class="m2-finance-value">'+(fmt(value) if value is not None else "نامشخص")+'</strong></div>'
    body+='</div><p class="m2-hint">سود از فروش، پس از هزینه پلتفرم و بهای کالا محاسبه می‌شود و دوباره به ارزش سرمایه اضافه نمی‌شود.</p></div>'
    if stat["unknown_sold_cost_lines"]:
        body+=f'<div class="m2-msg">{fmt(stat["unknown_sold_cost_lines"])} ردیف فروش بهای تمام‌شده ثبت‌شده ندارد؛ سود فروش قطعی نیست. طلب از پلتفرم همچنان از فروش و کارمزد واقعی محاسبه می‌شود.</div>'
    body+='<div class="m2-card m2-finance-section"><h3>طلب پلتفرم‌های فروش</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>پلتفرم</th><th>فروش خالص پس از هزینه</th><th>دریافتی</th><th>طلب مانده</th></tr></thead><tbody>'
    for code,row in stat["platform_receivables"].items():
        body+=(f'<tr><th>{e(PLATFORMS.get(code,row["title"]))}</th><td>{fmt(row["sales_net"])}</td>'
               f'<td>{fmt(row["received"])}</td><td>{fmt(row["outstanding"])}</td></tr>')
    body+='</tbody></table></div></div>'
    active_accounts=accounts(conn)
    body+='<div class="m2-card m2-finance-section"><h3>حساب‌ها و صندوق</h3>'
    if active_accounts:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>حساب</th><th>مانده (تومان)</th></tr></thead><tbody>'
        for bank in active_accounts:
            body+=f'<tr><th>{e(bank["title"])}</th><td>{fmt(bank["balance"])}</td></tr>'
        body+='</tbody></table></div>'
    else:
        body+=f'<p class="m2-hint">هنوز حسابی ثبت نشده است. <a href="{ROOT}/finance/accounts">تعریف حساب و مانده اولیه</a></p>'
    body+='</div>'
    body+='<details class="m2-card m2-finance-section"><summary style="cursor:pointer;font-weight:800">ثبت یا اصلاح مواد اولیه، تجهیزات و سایر دارایی‌ها/بدهی‌ها</summary>'
    body+='<p class="m2-hint">فقط مبالغی را وارد کن که در موجودی کالای آماده، حساب‌های بانکی یا طلب پلتفرم‌ها حساب نشده‌اند. ثبت تکراری، سرمایه را بیش از واقعیت نشان می‌دهد.</p>'
    for key,label in TYPES.items():
        existing=stat["manual_balances"][key]
        body+=f'<form method="post" action="{ROOT}/capital-report/component/save" class="m2-fields" style="margin:12px 0">'
        body+=f'<input type="hidden" name="kind" value="{e(key)}">'
        body+=f'<div><label>{e(label)} (تومان)</label><input type="number" name="amount" min="0" value="{e(existing if existing is not None else "")}" required></div>'
        body+='<div><button class="m2-btn" type="submit">ثبت مبلغ</button></div></form>'
    body+='</details>'
    body+='<details class="m2-card m2-finance-section"><summary style="cursor:pointer">نحوه محاسبه و تاریخ ارزش‌گذاری</summary>'
    body+='<p class="m2-hint">سرمایه = موجودی کالا + حساب‌ها + طلب پلتفرم‌ها + طلب مشتریان + طلب از مه هر + سایر دارایی‌ها − بدهی مه هر − بدهی تأمین‌کنندگان − پیش‌دریافت و اضافه‌دریافت مشتریان − سایر بدهی‌ها. فروش‌ها به میزان سود سرمایه را افزایش می‌دهند، اما سود جداگانه به دارایی اضافه نمی‌شود.</p>'
    body+=f'<form action="{ROOT}/capital-report" method="get" class="m2-fields"><div><label>تاریخ نرخ بهای تمام‌شده</label><input type="date" name="as_of" value="{e(stat["as_of"])}"></div><div><button class="m2-btn">محاسبه</button></div></form>'
    if stat["as_of"]!=today():
        body+='<p class="m2-msg">تاریخ گذشته فقط نرخ بهای تمام‌شده موجودی فعلی را تغییر می‌دهد؛ گردش موجودی و حساب در آن تاریخ بازسازی نشده است.</p>'
    body+='</details>'
    body+='</div></details>'
    return page_with_style("صندوق و سرمایه کسب‌وکارها",body)

@router.post(ROOT+"/capital-report/component/save")
def save_capital_component(kind:str=Form(...),amount:str=Form(...),conn=Depends(conn_dep)):
    from .app import fail
    from .engine import ImportErrorDetail
    try:save_component(conn,kind,amount)
    except (ValueError,ImportErrorDetail) as exc:return fail(exc)
    return RedirectResponse(ROOT+"/capital-report?saved=1",status_code=303)
