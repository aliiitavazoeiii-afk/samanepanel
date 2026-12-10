"""Simple customer invoices and Mehr account screens."""
import uuid
from urllib.parse import quote
from fastapi import APIRouter,Depends,Form,Request
from fastapi.responses import RedirectResponse
from .app import ROOT,conn_dep,e,fmt
from .effective_costs import today
from .engine import ImportErrorDetail
from .master_v2_ui import page_with_style
from .calendar_jalali import label as jal_label
from .sister_invoices import (SIZES,create_invoice,submit_invoice,dispatch_invoice,record_receipt,
    receive_purchase,settlement,mehr_balance,mehr_open_items,invoices,invoice_detail,
    edit_invoice,edit_invoice_date,correct_invoice_origin_to_home,edit_invoice_receipt,delete_invoice_receipt,cancel_invoice,invoice_audit,
    correct_invoice_origins_to_factory)

router=APIRouter()

def form_error(exc,back="invoices"):
    return page_with_style("خطای ثبت",'<h2>عملیات انجام نشد</h2><div class="m2-msg">'+e(exc)+'</div>'+
      '<p><a class="m2-btn" href="'+ROOT+'/'+back+'">بازگشت</a></p>')

def token():
    return uuid.uuid4().hex

def sku_options(conn,size):
    rows=conn.execute("""SELECT id,title,color,seller_stock FROM master_products
     WHERE category='قالب' AND size=? AND active=1 ORDER BY title,color,id""",(size,))
    return '<option value="">انتخاب قالب واقعی</option>'+''.join(
      '<option value="'+str(r["id"])+'">'+e(r["title"])+' / '+e(r["color"])+' — خانه: '+fmt(r["seller_stock"])+'</option>'
      for r in rows)

def page_invoices(conn,query=""):
    from .sister_mehr_invoice_report_v1 import summarize_invoice_report
    report=summarize_invoice_report(conn)
    q=str(query or "").strip().casefold()
    # A daily mold sale keeps an internal backing document for inventory/sales
    # audit, but it is never a manually entered customer invoice.
    daily_ids={int(r[0]) for r in conn.execute(
        "SELECT invoice_id FROM sister_mold_daily_orders")}
    rows=[r for r in report["invoices"]
          if r["id"] not in daily_ids and q in r["name"].casefold()][:200]
    body='<h1>فاکتورهای دستی مشتریان</h1><p class="m2-hint">فقط فاکتورهایی که از همین بخش ثبت شده‌اند. فروش روزانه قالب فقط در گزارش فروش روزانه و آمار فروش می‌آید.</p>'
    body+='<div class="m2-tabs"><a href="'+ROOT+'/invoices/new">+ فاکتور جدید</a><a href="'+ROOT+'/invoices/mehr">حساب مه مهر</a><a href="'+ROOT+'/purchases">خرید کالا</a></div>'
    body+='<form method="get" action="'+ROOT+'/invoices" class="m2-filters"><label>جست‌وجوی مشتری</label><input name="q" value="'+e(query)+'" placeholder="نام مشتری"><button class="m2-btn">جست‌وجو</button></form>'
    body+='<section class="m2-card"><h3>فاکتورهای ثبت‌شده</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr>'
    for heading in ("فاکتور","تاریخ","مبدأ / وضعیت","مبلغ فروش","سود","واریزی به من","واریزی به مه مهر","مانده مشتری","اضافه‌دریافت مشتری","طلب من از مه مهر","بدهی من به مه مهر","مازاد نزد من"):
        body+='<th>'+heading+'</th>'
    body+='</tr></thead><tbody>'
    for inv in rows:
        state="ابطال‌شده" if inv["is_void"] else ("ارسال‌شده" if not inv["draft"] else "پیش‌نویس")
        remaining=inv["remaining"]
        body+='<tr><td><a href="'+ROOT+'/invoices/'+str(inv["id"])+'">#'+str(inv["id"])+' / '+e(inv["name"])+'</a></td>'
        body+='<td>'+jal_label(inv["date"])+'</td>'
        body+='<td>'+("خانه" if inv["origin"]=="home" else "کارخانه")+' / '+state+'</td>'
        body+='<td>'+fmt(inv["sale"])+'</td><td>'+("—" if inv["profit"] is None else fmt(inv["profit"]))+'</td>'
        body+='<td>'+fmt(inv["mine"])+'</td><td>'+fmt(inv["mehr"])+'</td>'
        body+='<td>'+("—" if remaining is None else '<strong style="color:'+("#22a060" if remaining==0 else "#f0a15a")+'">'+fmt(remaining)+'</strong>')+'</td>'
        body+='<td>'+fmt(inv["customer_overpayment"])+'</td>'
        body+='<td>'+fmt(inv["claim"])+'</td><td>'+fmt(inv["debt"])+'</td><td>'+fmt(inv["surplus"])+'</td></tr>'
    if not rows:body+='<tr><td colspan="12">فاکتوری پیدا نشد.</td></tr>'
    body+='</tbody></table></div></section>'
    body+='<p class="m2-hint">برای جزئیات، تاریخچه پرداخت‌ها و ویرایش دریافت روی نام فاکتور کلیک کن.</p>'
    return page_with_style("فاکتور مشتریان",body)

@router.get(ROOT+"/invoices")
def index(q:str="",conn=Depends(conn_dep)):
    return page_invoices(conn,q)


@router.get(ROOT+"/invoices/origins")
def origin_correction_form(conn=Depends(conn_dep)):
    rows=list(conn.execute("""SELECT i.id,i.invoice_date,i.status,i.version,
          c.name,COALESCE(SUM(l.qty*l.purchase_unit),0) AS cost,
          COALESCE(SUM(l.qty*l.sale_unit),0)+i.shipping_charge_toman AS gross,
          COALESCE((SELECT SUM(r.amount) FROM sister_invoice_receipts r
             WHERE r.invoice_id=i.id),0) AS paid
        FROM sister_invoices i
        JOIN sister_invoice_customers c ON c.id=i.customer_id
        JOIN sister_invoice_lines l ON l.invoice_id=i.id
        WHERE i.origin='home' AND i.is_void=0
        GROUP BY i.id ORDER BY i.id DESC LIMIT 100"""))
    body='<h1>اصلاح مبدأ فاکتور از خانه به کارخانه</h1>'
    body+='<p class="m2-hint">فقط فاکتورهایی را انتخاب کن که واقعاً از کارخانه برای مشتری ارسال شدند. پیش‌نمایش: مقدار کسرشده از موجودی خانه به همان انبار برمی‌گردد و بهای خرید کالا فقط یک بار به بدهی مه مهر افزوده می‌شود. مبلغ فروش، دریافت‌های مشتری و سود تغییر نمی‌کنند.</p>'
    if rows:
        body+='<form method="post" action="'+ROOT+'/invoices/origins/convert">'
        body+='<input type="hidden" name="request_key" value="'+token()+'">'
        body+='<section class="m2-card"><div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>اصلاح</th><th>فاکتور</th><th>مشتری</th><th>تاریخ</th><th>وضعیت</th><th>جمع فروش</th><th>بهای خریدی که به مه مهر اضافه می‌شود</th><th>دریافت ثبت‌شده</th></tr></thead><tbody>'
        for r in rows:
            body+='<tr><td><input type="checkbox" name="invoice_ids" value="'+str(r["id"])+'"></td>'
            body+='<td><a href="/invoices/'+str(r["id"])+'/">#'+str(r["id"])+'</a></td>'
            body+='<td>'+e(r["name"])+'</td><td>'+jal_label(r["invoice_date"])+'</td>'
            body+='<td>'+("ارسال‌شده" if r["status"]=="dispatched" else "پیش‌نویس")+'</td>'
            body+='<td>'+fmt(r["gross"])+'</td><td>'+fmt(r["cost"] if r["status"]=="dispatched" else 0)+'</td>'
            body+='<td>'+fmt(r["paid"])+'</td></tr>'
            body+='<input type="hidden" name="version_'+str(r["id"])+'" value="'+str(r["version"])+'">'
        body+='</tbody></table></div>'
        body+='<p class="m2-hint">اصلاح انتخاب‌شده‌ها یک‌جا و تراکنشی انجام می‌شود. اگر حتی یک سند موجودی یا نسخه فاکتور تطبیق نداشته باشد، هیچ تغییری ثبت نخواهد شد.</p>'
        body+='<button class="m2-btn" onclick="return confirm(\'آیا تأیید می‌کنی که فقط فاکتورهای انتخاب‌شده از کارخانه بوده‌اند؟ این کار موجودی خانه و بدهی مه مهر را اصلاح می‌کند.\')">تأیید اصلاح مبدأ فاکتورهای انتخاب‌شده</button></section></form>'
    else:
        body+='<section class="m2-card"><p>فاکتور فعالی با مبدأ «خانه» پیدا نشد.</p></section>'
    body+='<p><a class="m2-btn" href="/invoices/">بازگشت به فاکتورها</a></p>'
    return page_with_style("اصلاح مبدأ فاکتورها",body)


@router.get(ROOT+"/invoices/{invoice_id}/origin")
def invoice_origin_confirm(invoice_id:int,conn=Depends(conn_dep)):
    try:inv,lines,receipts=invoice_detail(conn,invoice_id)
    except ImportErrorDetail as exc:return form_error(exc)
    if inv["is_void"]:return form_error(ImportErrorDetail("این فاکتور ابطال شده است."))
    if inv["origin"]!="home":
        return page_with_style("مبدأ فاکتور",'<h2>مبدأ این فاکتور از قبل کارخانه است.</h2><p><a href="/invoices/'+str(invoice_id)+'/">بازگشت</a></p>')
    cost=sum(x["qty"]*x["purchase_unit"] for x in lines)
    body='<h1>اصلاح مبدأ فاکتور #'+str(invoice_id)+'</h1>'
    body+='<div class="m2-msg">فقط اگر این سفارش واقعاً مستقیماً از کارخانه ارسال شده تأیید کن. این عملیات مبلغ فروش و دریافت‌های مشتری را تغییر نمی‌دهد.</div>'
    body+='<section class="m2-card"><h3>'+e(inv["name"])+'</h3>'
    body+='<p>مبدأ ثبت‌شده: خانه ← مبدأ صحیح: کارخانه</p>'
    body+='<p>بهای خرید قابل انتقال به بدهی مه مهر: <strong>'+fmt(cost if inv["status"]=="dispatched" else 0)+'</strong> تومان</p>'
    body+='<p class="m2-hint">اگر ارسال‌شده باشد، کسر موجودی خانه فقط پس از تطبیق رویدادهای قبلی برگردانده می‌شود. هیچ دریافت جدیدی ایجاد نمی‌شود. مانده مه مهر پس از این اصلاح ممکن است تغییر کند.</p>'
    body+='<form method="post" action="'+ROOT+'/invoices/origins/convert">'
    body+='<input type="hidden" name="invoice_ids" value="'+str(invoice_id)+'">'
    body+='<input type="hidden" name="version_'+str(invoice_id)+'" value="'+str(inv["version"])+'">'
    body+='<input type="hidden" name="request_key" value="'+token()+'">'
    body+='<button class="m2-btn" onclick="return confirm(\'تأیید می‌کنی فاکتور #'+str(invoice_id)+' از کارخانه ارسال شده؟\')">ثبت اصلاح مبدأ همین فاکتور</button></form>'
    body+='<p><a href="/invoices/'+str(invoice_id)+'/">انصراف</a></p></section>'
    return page_with_style("اصلاح مبدأ فاکتور",body)


@router.get(ROOT+"/invoices/{invoice_id}/origin-home")
def origin_home_form(invoice_id:int,conn=Depends(conn_dep)):
    try:inv,lines,receipts=invoice_detail(conn,invoice_id)
    except ImportErrorDetail as exc:return form_error(exc)
    if inv["is_void"] or inv["origin"]!="factory":
        return form_error(ImportErrorDetail("فقط فاکتور فعال با مبدأ کارخانه قابل اصلاح به خانه است."),"invoices/"+str(invoice_id))
    if conn.execute("""SELECT 1 FROM sister_mehr_settlement_links
                      WHERE target_type='invoice' AND target_id=?""",(invoice_id,)).fetchone():
        return form_error(ImportErrorDetail("فاکتور تسویه اختصاصی مه مهر دارد؛ اول باید تسویه آن تطبیق شود."),"invoices/"+str(invoice_id))
    cost=sum(int(x["qty"])*int(x["purchase_unit"]) for x in lines)
    mehr_paid=sum(int(x["amount"]) for x in receipts if x["destination"] in ("mehr","check_mehr"))
    body='<h1>اصلاح مبدأ فاکتور #'+str(invoice_id)+' از کارخانه به خانه</h1>'
    body+='<div class="m2-msg">پیش‌نمایش: فروش و دریافتی مشتری ثابت می‌ماند؛ بهای خرید کارخانه '+fmt(cost)+' تومان از بدهی مه مهر برگشت داده می‌شود و اگر فاکتور ارسال‌شده باشد، کالا دقیقاً از موجودی خانه کسر می‌شود.</div>'
    if mehr_paid:
        body+='<p class="m2-hint">وجه واقعی مشتری نزد مه مهر: '+fmt(mehr_paid)+' تومان. این وجه با تغییر مبدأ پاک نمی‌شود و طلب تو از مه مهر باقی می‌ماند.</p>'
    body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/origin-home">'
    body+='<input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
    body+='<section class="m2-card"><h3>انتخاب کالای واقعی انبار خانه</h3><div class="m2-fields">'
    for line in lines:
        size=line["size"]
        body+='<div><label>قالب '+e(size)+' · '+fmt(line["qty"])+' عدد</label><select required name="master_'+size+'"><option value="">انتخاب کالای دقیق</option>'
        choices=conn.execute("""SELECT id,title,color,seller_stock FROM master_products
            WHERE category='قالب' AND size=? AND active=1 ORDER BY title,color,id""",(size,))
        for sku in choices:
            body+='<option value="'+str(sku["id"])+'">'+e(sku["title"])+' / '+e(sku["color"])+' · موجودی '+fmt(sku["seller_stock"])+'</option>'
        body+='</select></div>'
    body+='</div><p class="m2-hint">موجودی منفی در این سیستم مجاز است. فقط کالایی را انتخاب کن که واقعاً از خانه تحویل شده است.</p>'
    body+='<button class="m2-btn" onclick="return confirm(\'فاکتور از کارخانه به خانه تبدیل شود و موجودی خانه دقیقاً کسر شود؟\')">تأیید اصلاح مبدأ به خانه</button>'
    body+='</section></form>'
    return page_with_style("اصلاح مبدأ به خانه",body)


@router.post(ROOT+"/invoices/{invoice_id}/origin-home")
def origin_home_post(invoice_id:int,version:int=Form(...),request_key:str=Form(...),
                     master_small:str=Form("",alias="master_کوچک"),
                     master_medium:str=Form("",alias="master_متوسط"),
                     master_large:str=Form("",alias="master_بزرگ"),
                     conn=Depends(conn_dep)):
    try:
        correct_invoice_origin_to_home(conn,invoice_id,version,request_key,{
            "کوچک":master_small,"متوسط":master_medium,"بزرگ":master_large})
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id)+"/origin-home")
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.post(ROOT+"/invoices/origins/convert")
async def origin_correction_post(request:Request,conn=Depends(conn_dep)):
    form=await request.form()
    ids=form.getlist("invoice_ids")
    try:
        versions=[(int(i),form.get("version_"+i)) for i in ids]
        correct_invoice_origins_to_factory(conn,versions,form.get("request_key"))
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/origins")
    if len(ids)==1:
        return RedirectResponse(ROOT+"/invoices/"+str(ids[0]),status_code=303)
    return RedirectResponse(ROOT+"/invoices/origins",status_code=303)


@router.get(ROOT+"/invoices/new")
def new_invoice(conn=Depends(conn_dep)):
    body='<h1>فاکتور جدید</h1><p class="m2-hint">همه اطلاعات، جمع فاکتور و دریافت اولیه را همین‌جا ثبت کن. با ثبت نهایی، فاکتور قطعی و موجودی دقیقاً یک بار اصلاح می‌شود.</p>'
    body+='<form id="sister-one-invoice" action="'+ROOT+'/invoices/create" method="post">'
    body+='<input type="hidden" name="request_key" value="'+token()+'">'
    body+='<section class="m2-card"><h3>مشخصات و محل ارسال</h3><div class="m2-fields">'
    body+='<div><label>نام مشتری</label><input name="customer_name" list="sister-customer-list" required maxlength="120"></div>'
    body+='<datalist id="sister-customer-list">'+''.join('<option value="'+e(x[0])+'"></option>' for x in conn.execute("SELECT name FROM sister_invoice_customers ORDER BY name"))+'</datalist>'
    body+='<div><label>شماره تماس</label><input name="phone" maxlength="40"></div>'
    body+='<div><label>تاریخ فاکتور</label><input type="date" name="invoice_date" value="'+today()+'" required></div>'
    body+='<div><label>محل کسر کالا / ارسال (فقط یک‌بار)</label><select name="origin" id="invoice-origin"><option value="factory" selected>کارخانه (خرید مستقیم از مه مهر، بدون کسر از خانه)</option><option value="home">خانه (کسر از موجودی خانه)</option></select></div>'
    body+='</div></section>'
    body+='<section class="m2-card"><h3>اقلام فاکتور</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>سایز</th><th>تعداد</th><th>قیمت خرید هر عدد از مه مهر</th><th>قیمت فروش هر عدد</th><th>جمع ردیف</th></tr></thead><tbody>'
    for size,key in (("کوچک","small"),("متوسط","medium"),("بزرگ","large")):
        body+='<tr><th>'+size+'</th><td><input type="number" min="0" max="100000" name="qty_'+key+'" value="0" required data-invoice-qty></td>'
        body+='<td><input type="number" min="0" name="purchase_'+key+'" placeholder="تومان"></td>'
        body+='<td><input type="number" min="0" name="sale_'+key+'" placeholder="تومان" data-invoice-sale></td>'
        body+='<td><strong data-invoice-row>۰</strong> تومان</td></tr>'
    body+='</tbody></table></div>'
    # A physical SKU must be unambiguous; show a selector only for sizes with multiple active SKUs.
    for size,key in (("کوچک","small"),("متوسط","medium"),("بزرگ","large")):
        choices=list(conn.execute("""SELECT id,title,color,seller_stock FROM master_products
            WHERE category='قالب' AND size=? AND active=1 ORDER BY title,color,id""",(size,)))
        if len(choices)>1:
            body+='<div class="m2-fields invoice-sku-ambiguous"><div><label>مدل / رنگ قالب '+size+' (فقط در صورت ارسال از خانه و ثبت تعداد)</label>'
            body+='<select name="master_'+key+'"><option value="">انتخاب مدل دقیق</option>'
            body+=''.join('<option value="'+str(r["id"])+'">'+e(r["title"])+' / '+e(r["color"])+' · موجودی '+fmt(r["seller_stock"])+'</option>' for r in choices)
            body+='</select></div></div>'
        elif len(choices)==1:
            body+='<input type="hidden" name="master_'+key+'" value="'+str(choices[0]["id"])+'">'
    body+='<div class="m2-fields"><div><label>پست دریافتی از مشتری (تومان)</label><input name="shipping_charge" id="invoice-post-received" type="number" min="0" value="0"></div><div><label>توضیحات فاکتور</label><textarea name="notes" maxlength="350"></textarea></div></div></section>'
    body+='<section class="m2-card"><h3>جمع فاکتور و دریافتی</h3>'
    body+='<div class="m2-finance-cards">'
    body+='<div class="m2-card"><small>جمع کل فاکتور</small><strong id="invoice-grand-total">۰</strong><span class="m2-unit">تومان</span></div>'
    body+='<div class="m2-card"><small>سود ناخالص فاکتور</small><strong id="invoice-gross-profit">۰</strong><span class="m2-unit">تومان · فروش منهای بهای خرید</span></div>'
    body+='<div class="m2-card"><small>دریافت اولیه</small><strong id="invoice-paid-total">۰</strong><span class="m2-unit">تومان</span></div>'
    body+='<div class="m2-card"><small>مانده مشتری</small><strong id="invoice-remaining">۰</strong><span class="m2-unit">تومان</span></div></div>'
    body+='<div class="m2-fields"><div><label>مبلغ دریافتی هنگام ثبت (تومان؛ اختیاری)</label><input type="number" min="0" value="0" name="initial_amount" id="invoice-initial-amount"></div>'
    body+='<div><label>دریافت‌شده توسط</label><select name="destination" id="invoice-destination"><option value="mine">به من</option><option value="mehr">به مه مهر</option><option value="check_mehr">چک به مه مهر</option></select></div>'
    body+='<div><label>تاریخ پرداخت</label><input type="date" name="paid_on" value="'+today()+'"></div>'
    body+='<div id="invoice-check-date-wrap" style="display:none"><label>تاریخ چک</label><input type="date" name="check_date"></div>'
    body+='<div><label>شرح دریافت / شماره پیگیری (اختیاری)</label><input name="receipt_notes" maxlength="350"></div></div>'
    body+='<p class="m2-hint">فقط مشخص کن وجه به تو رسیده یا به مه مهر؛ شماره حساب و نام بانک لازم نیست. واریزی به مه مهر در حساب مه مهر منظور می‌شود و دریافت به تو در ریز فاکتور ثبت می‌شود.</p>'
    body+='<button class="m2-btn" type="submit" id="invoice-save-button">ثبت نهایی فاکتور و دریافتی</button>'
    body+='</section></form>'
    body+=r'''<script>
(function(){
  var form=document.getElementById("sister-one-invoice");
  if(!form)return;
  var fmt=function(n){return new Intl.NumberFormat("fa-IR").format(n);};
  var monetary=function(value){var s=String(value||"").replace(/[۰-۹]/g,function(x){return String(x.charCodeAt(0)-1776);}).replace(/[٠-٩]/g,function(x){return String(x.charCodeAt(0)-1632);}).replace(/[٬,\s]/g,"");return Number(s)||0;};
  var number=function(name){var x=form.elements[name];return x?Math.max(0,monetary(x.value)):0;};
  var qty=form.querySelectorAll("[data-invoice-qty]"),sales=form.querySelectorAll("[data-invoice-sale]");
  var total=document.getElementById("invoice-grand-total"),profit=document.getElementById("invoice-gross-profit"),paid=document.getElementById("invoice-paid-total"),balance=document.getElementById("invoice-remaining");
  function refresh(){
    var sum=0,cost=0;
    for(var i=0;i<qty.length;i++){
      var line=(Number(qty[i].value)||0)*(monetary(sales[i].value));
      var purchase=qty[i].closest("tr").querySelector('input[name^="purchase_"]');
      cost+=(Number(qty[i].value)||0)*(monetary(purchase.value));
      qty[i].closest("tr").querySelector("[data-invoice-row]").textContent=fmt(line);
      sum+=line;
    }
    sum+=number("shipping_charge");
    var amount=number("initial_amount");
    total.textContent=fmt(sum);profit.textContent=fmt(sum-cost);paid.textContent=fmt(amount);balance.textContent=fmt(sum-amount);
    // A verified customer deposit can exceed the corrected sale total.
    // Preserve the difference as customer credit; do not cap receipts.
    var home=form.elements["origin"].value==="home";
    form.querySelectorAll(".invoice-sku-ambiguous").forEach(function(x){x.style.display=home?"":"none";});
    document.getElementById("invoice-check-date-wrap").style.display=form.elements["destination"].value==="check_mehr"?"":"none";
  }
  form.addEventListener("input",refresh);form.addEventListener("change",refresh);
  form.addEventListener("submit",function(ev){
    var grand=0;
    for(var i=0;i<qty.length;i++)grand+=(Number(qty[i].value)||0)*(monetary(sales[i].value));
    grand+=number("shipping_charge");
    if(grand<=0){ev.preventDefault();alert("جمع فروش فاکتور باید مثبت باشد.");return;}
    document.getElementById("invoice-save-button").disabled=true;
  });
  refresh();
})();
</script>'''
    return page_with_style("فاکتور جدید",body)

@router.post(ROOT+"/invoices/create")
async def create(request:Request,conn=Depends(conn_dep)):
    f=await request.form()
    lines={}
    for size,key in (("کوچک","small"),("متوسط","medium"),("بزرگ","large")):
        lines[size]={"qty":f.get("qty_"+key),"purchase":f.get("purchase_"+key),
                     "sale":f.get("sale_"+key),"master_id":f.get("master_"+key)}
    try:
        iid=submit_invoice(conn,f.get("customer_name"),f.get("phone"),f.get("invoice_date"),
                           f.get("origin"),lines,f.get("notes"),f.get("request_key"),
                           f.get("initial_amount","0"),f.get("destination","mine"),
                           f.get("paid_on",""),f.get("check_date",""),f.get("receipt_notes",""),
                           shipping_charge=f.get("shipping_charge","0"))
    except (ImportErrorDetail,ValueError,TypeError) as ex:return form_error(ex,"invoices/new")
    return RedirectResponse(ROOT+"/invoices/"+str(iid),status_code=303)


@router.get(ROOT+"/invoices/{invoice_id}/edit")
def edit_form(invoice_id:int,conn=Depends(conn_dep)):
    try:inv,lines,receipts=invoice_detail(conn,invoice_id)
    except ImportErrorDetail as exc:return form_error(exc)
    if inv["is_void"]:return form_error(ImportErrorDetail("فاکتور ابطال‌شده قابل ویرایش نیست."))
    by_size={r["size"]:r for r in lines}
    body='<h1>ویرایش فاکتور #'+str(invoice_id)+'</h1>'
    body+='<section class="m2-card"><h3>فقط اصلاح تاریخ فاکتور</h3>'
    body+='<p class="m2-hint">اگر فقط تاریخ اشتباه است، از این فرم استفاده کن؛ مبلغ فروش، اقلام، رسید مشتری، بدهی و طلب مه مهر و موجودی انبار تغییر نمی‌کنند. پس از ذخیره، داشبورد فروش را در ماه صحیح نشان می‌دهد.</p>'
    body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/date"><input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
    body+='<div class="m2-fields"><div><label>تاریخ واقعی فاکتور</label><input type="date" name="invoice_date" value="'+e(inv["invoice_date"])+'" required></div><div><button class="m2-btn" onclick="return confirm(\'فقط تاریخ فاکتور اصلاح شود؟\')">ذخیره فقط تاریخ</button></div></div></form></section>'
    body+='<p class="m2-hint">فرم زیر برای اصلاح قیمت و تعداد است. برای تغییر صرفاً تاریخ، از فرم بالا استفاده کن.</p>'
    body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/edit" id="invoice-edit-form">'
    body+='<input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
    body+='<section class="m2-card"><div class="m2-fields">'
    body+='<div><label>نام مشتری</label><input name="customer_name" value="'+e(inv["name"])+'" required maxlength="120"></div>'
    body+='<div><label>شماره تماس</label><input name="phone" value="'+e(inv["phone"])+'" maxlength="40"></div>'
    body+='<div><label>تاریخ</label><input name="invoice_date" type="date" value="'+e(inv["invoice_date"])+'" required></div>'
    body+='<div><label>محل ارسال (غیرقابل تغییر)</label><input readonly value="'+("خانه" if inv["origin"]=="home" else "کارخانه")+'"></div></div>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>سایز</th><th>تعداد</th><th>خرید هر عدد</th><th>فروش هر عدد</th><th>جمع ردیف</th></tr></thead><tbody>'
    for size,key in (("کوچک","small"),("متوسط","medium"),("بزرگ","large")):
        line=by_size.get(size,{})
        body+='<tr><th>'+size+'</th><td><input name="qty_'+key+'" type="number" min="0" max="100000" value="'+str(line.get("qty",0))+'" data-edit-qty></td>'
        body+='<td><input name="purchase_'+key+'" type="number" min="0" value="'+str(line.get("purchase_unit",0))+'" data-edit-cost></td>'
        body+='<td><input name="sale_'+key+'" type="number" min="0" value="'+str(line.get("sale_unit",0))+'" data-edit-sale></td>'
        body+='<td><strong data-edit-row>۰</strong> تومان</td></tr>'
        if inv["origin"]=="home":
            choices=list(conn.execute("""SELECT id,title,color FROM master_products
               WHERE category='قالب' AND size=? AND (active=1 OR id=?) ORDER BY title,id""",
               (size,line.get("master_id"))))
            body+='<tr><td colspan="5"><label>کالای انبار سایز '+size+'</label><select name="master_'+key+'"><option value="">انتخاب کالای فیزیکی</option>'
            for sku in choices:
                chosen=' selected' if sku["id"]==line.get("master_id") else ''
                body+='<option value="'+str(sku["id"])+'"'+chosen+'>'+e(sku["title"])+' / '+e(sku["color"])+'</option>'
            body+='</select></td></tr>'
    body+='</tbody></table></div>'
    body+='<div class="m2-fields"><div><label>پست دریافتی از مشتری (تومان)</label><input name="shipping_charge" type="number" min="0" value="'+str(inv["shipping_charge_toman"])+'"></div><div><label>توضیحات</label><textarea name="notes" maxlength="350">'+e(inv["notes"])+'</textarea></div></div>'
    body+='<div class="m2-finance-cards"><div class="m2-card"><small>جمع فروش جدید</small><strong id="edit-total">۰</strong></div>'
    body+='<div class="m2-card"><small>سود ناخالص جدید</small><strong id="edit-profit">۰</strong></div></div>'
    body+='<p class="m2-hint">جمع دریافتی ثبت‌شده: '+fmt(sum(x["amount"] for x in receipts))+' تومان. اصلاح فروش محدود به دریافتی نیست؛ در صورت بیشتر بودن دریافتی، اختلاف به عنوان اضافه‌دریافت مشتری نشان داده می‌شود.</p>'
    body+='<button class="m2-btn" type="submit" onclick="return confirm(\'تغییرات فاکتور و اثر آن بر حساب و انبار ثبت شود؟\')">ذخیره اصلاح فاکتور</button> '
    body+='<a class="m2-btn" href="/invoices/'+str(invoice_id)+'/">انصراف</a></section></form>'
    body+=r'''<script>(function(){var f=document.getElementById("invoice-edit-form");if(!f)return;
    var q=f.querySelectorAll("[data-edit-qty]"),c=f.querySelectorAll("[data-edit-cost]"),s=f.querySelectorAll("[data-edit-sale]");
    function refresh(){var total=0,cost=0;for(var i=0;i<q.length;i++){
    var qty=Number(q[i].value)||0,amount=qty*(Number(String(s[i].value).replace(/[٬,\s]/g,""))||0);
    cost+=qty*(Number(String(c[i].value).replace(/[٬,\s]/g,""))||0);total+=amount;
    q[i].closest("tr").querySelector("[data-edit-row]").textContent=new Intl.NumberFormat("fa-IR").format(amount);}
    var postage=Number(String(f.elements.shipping_charge.value||0).replace(/[٬,\s]/g,""))||0;
    total+=postage;
    document.getElementById("edit-total").textContent=new Intl.NumberFormat("fa-IR").format(total);
    document.getElementById("edit-profit").textContent=new Intl.NumberFormat("fa-IR").format(total-cost);}
    f.addEventListener("input",refresh);refresh();})();</script>'''
    return page_with_style("ویرایش فاکتور",body)


@router.post(ROOT+"/invoices/{invoice_id}/date")
def edit_date_post(invoice_id:int,invoice_date:str=Form(...),version:int=Form(...),
                   request_key:str=Form(...),conn=Depends(conn_dep)):
    try:
        edit_invoice_date(conn,invoice_id,invoice_date,version,request_key)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id)+"/edit")
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.post(ROOT+"/invoices/{invoice_id}/edit")
async def edit_post(invoice_id:int,request:Request,conn=Depends(conn_dep)):
    f=await request.form()
    lines={}
    for size,key in (("کوچک","small"),("متوسط","medium"),("بزرگ","large")):
        lines[size]={"qty":f.get("qty_"+key),"purchase":f.get("purchase_"+key),
                     "sale":f.get("sale_"+key),"master_id":f.get("master_"+key)}
    try:edit_invoice(conn,invoice_id,f.get("customer_name"),f.get("phone"),
                     f.get("invoice_date"),lines,f.get("notes"),
                     f.get("version"),f.get("request_key"),shipping_charge=f.get("shipping_charge"))
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id)+"/edit")
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.post(ROOT+"/invoices/{invoice_id}/cancel")
def cancel_post(invoice_id:int,request_key:str=Form(...),version:int=Form(...),conn=Depends(conn_dep)):
    try:cancel_invoice(conn,invoice_id,request_key,version)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id))
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.post(ROOT+"/invoices/{invoice_id}/receipts/{receipt_id}/edit")
def receipt_edit_post(invoice_id:int,receipt_id:int,amount:str=Form(...),paid_on:str=Form(...),
                      notes:str=Form(""),check_date:str=Form(""),request_key:str=Form(...),
                      destination:str=Form(""),conn=Depends(conn_dep)):
    try:edit_invoice_receipt(conn,invoice_id,receipt_id,amount,paid_on,notes,check_date,request_key,destination=destination)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id))
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.post(ROOT+"/invoices/{invoice_id}/receipts/{receipt_id}/delete")
def receipt_delete_post(invoice_id:int,receipt_id:int,
                        request_key:str=Form(...),version:int=Form(...),
                        reason:str=Form(...),conn=Depends(conn_dep)):
    try:
        delete_invoice_receipt(conn,invoice_id,receipt_id,version,request_key,reason)
    except (ImportErrorDetail,ValueError,TypeError) as exc:
        return form_error(exc,"invoices/"+str(invoice_id))
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)


@router.get(ROOT+"/invoices/mehr")
def supplier(conn=Depends(conn_dep)):
    """Single compact report; invoice details are listed at /invoices."""
    from .sister_mehr_invoice_report_v1 import summarize_invoice_report
    report=summarize_invoice_report(conn)
    body='<h1>حساب من و مه مهر</h1><p class="m2-hint">تسویه فاکتور به فاکتور، فقط از پول وصول‌شده مشتری؛ خرید کالا برای خودم جدا حساب می‌شود.</p>'
    # The external, agreed reference is a read-only historical comparison.
    # It never replaces the official ledger, purchases or customer receipts.
    from .mehr_agreed_reference_v1 import agreed_reference_snapshot
    agreed=agreed_reference_snapshot(conn)
    if agreed["valid"]:
        body+='<section class="m2-card"><h3>مانده توافق‌شده با مه مهر (بدون سه فاکتور باز)</h3>'
        body+='<strong class="m2-amount">'+fmt(agreed["agreed_base"])+'</strong><span class="m2-unit"> تومان · مرجع تطبیق ۱۸ آذر ۱۴۰۵</span>'
        body+='<p class="m2-hint">این مبلغ براساس حسابی است که با مه مهر تطبیق داده‌ای؛ در دفتر کل دوباره ثبت نشده است.</p>'
        body+='<div class="m2-finance-cards">'
        body+='<div class="m2-card"><small>سهم مه مهر از پول سه فاکتور باز که نزد من است</small><strong>'+fmt(agreed["cash_at_owner_for_mehr"])+'</strong><span class="m2-unit">تومان · پیش از پرداخت جدید</span></div>'
        body+='<div class="m2-card"><small>جمع مرجع و پول قابل تسویه بررسی‌شده</small><strong>'+fmt(agreed["illustrative_settlement_now"])+'</strong><span class="m2-unit">تومان · سناریوی محاسباتی، نه بدهی رسمی</span></div>'
        body+='<div class="m2-card"><small>مانده فروش سه مشتری که هنوز وصول نشده</small><strong>'+fmt(agreed["customer_unreceived"])+'</strong><span class="m2-unit">تومان · پرداخت نشده</span></div>'
        body+='<div class="m2-card"><small>پس از واریز مستقیم تمام مانده سه مشتری به مهر</small><strong>'+fmt(agreed["illustrative_after_direct_customer_collection"])+'</strong><span class="m2-unit">تومان · سناریوی آینده، نه واریزی انجام‌شده</span></div></div>'
        body+='<p class="m2-hint">واش‌ماش ۲، تک ۲ و شرعی ۱ در سامانه ثبت شده‌اند، اما در صورت‌حساب مرجع مه مهر نیستند. ثبت‌ها و مانده رسمی دفتر کل بدون تغییر باقی می‌مانند.</p></section>'
    else:
        body+='<section class="m2-card"><h3>مانده توافقی تاریخی مه مهر</h3><p>۵۰٬۹۶۰٬۰۰۰ تومان · مرجع ۱۸ آذر ۱۴۰۵، بدون سه فاکتور باز</p>'
        body+='<p class="m2-hint">بعد از تغییر حساب یا فاکتورها، این مرجع قدیمی دیگر برای محاسبه مانده قابل پرداخت به‌روز نیست؛ ابتدا تطبیق مجدد لازم است. دفتر کل دست‌نخورده مانده است.</p></section>'
    body+='<section class="m2-card"><h3>الان از پول مشتری چقدر باید به مه مهر بدهم؟</h3>'
    if report["cash_due_now_verified"]:
        body+='<strong class="m2-amount">'+fmt(report["cash_due_now_before_unlinked_settlement"])+'</strong><span class="m2-unit"> تومان، براساس دریافتی مشتری و تسویه‌های متصل به هر فاکتور</span>'
    else:
        body+='<strong>نیاز به تطبیق تسویه‌های قبلی</strong><p class="m2-hint">مبلغ '+fmt(report["cash_due_now_before_unlinked_settlement"])+' تومان فقط سهم محاسبه‌شده از دریافتی مشتری‌ها، پیش از تطبیق پرداخت‌های بدون اتصال به فاکتور است؛ آن را بدهی قطعی حساب نکن.</p>'
    body+='</section>'
    body+='<details class="m2-card"><summary><strong>جزئیات حساب و خریدهای مستقل</strong></summary>'
    body+='<p>بدهی خرید کالا برای خودم (مستقل از فاکتور مشتری): <strong>'+fmt(report["purchases_due"])+' تومان</strong></p>'
    body+='<p>سهم مه مهر از مبالغی که مشتری هنوز پرداخت نکرده: <strong>'+fmt(report["customer_funded_later"])+' تومان</strong> (قابل تسویه از پول وصول‌نشده نیست)</p>'
    body+='<p>طلب تسویه‌نشده من نزد مه مهر: <strong>'+fmt(report["claim"])+' تومان</strong></p>'
    body+='<p>بدهی خالص کل دفتر مه مهر (شامل تعهدهای باز): <strong>'+fmt(max(0,-report["ledger_net"]))+' تومان</strong></p>'
    if report["unlinked_paid_to_mehr"]:
        body+='<p>پرداخت‌های ثبت‌شده به مه مهر که به فاکتور یا خرید وصل نیستند: <strong>'+fmt(report["unlinked_paid_to_mehr"])+' تومان</strong>؛ برای عدد دقیق قابل پرداخت باید تخصیص آن‌ها مشخص شود.</p>'
    body+='</details>'
    if report["unallocated_difference"]:
        body+='<div class="m2-msg">هشدار تطبیق: اختلاف دفتر کل و تخصیص سندها '+fmt(abs(report["unallocated_difference"]))+' تومان است. مانده قطعی تا بررسی تسویه‌های تخصیص‌نیافته مشخص نیست؛ سندی خودکار تغییر نمی‌کند.</div>'
    body+='<div class="m2-tabs"><a href="'+ROOT+'/invoices">دیدن همه فاکتورها و جزئیات</a><a href="'+ROOT+'/purchases">خرید کالا</a></div>'
    open_items=mehr_open_items(conn)
    body+='<details class="m2-card"><summary><strong>ثبت پرداخت و تهاتر با مه مهر</strong></summary>'
    body+='<form method="post" action="'+ROOT+'/invoices/mehr/settle"><input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
    body+='<div><label>نوع عملیات</label><select name="kind" id="mehr-action"><option value="paid_to_mehr">پرداخت من به مه مهر</option><option value="offset">تهاتر وجوه مشتری با بدهی خرید</option><option value="received_from_mehr">دریافت من از مه مهر</option></select></div>'
    body+='<div id="mehr-target-wrap"><label>فاکتور یا خرید</label><select name="target" id="mehr-target"><option value="">انتخاب سند</option>'
    for item in open_items:
        if item["remaining"]>0:
            body+='<option value="'+e(item["target"])+'">'+e(item["label"])+' · '+fmt(item["remaining"])+' تومان</option>'
    body+='</select></div>'
    body+='<div><label>مبلغ (تومان)</label><input type="text" inputmode="numeric" dir="ltr" name="amount" required></div>'
    body+='<div><label>تاریخ ثبت</label><input type="date" name="day" value="'+today()+'" required></div>'
    body+='<div><label>توضیحات</label><input name="notes" maxlength="350"></div>'
    body+='</div><button class="m2-btn">ثبت تسویه</button></form>'
    body+='<script>(function(){var a=document.getElementById("mehr-action"),w=document.getElementById("mehr-target-wrap"),t=document.getElementById("mehr-target");if(!a)return;function update(){var pay=a.value==="paid_to_mehr";w.style.display=pay?"":"none";t.required=pay;}a.addEventListener("change",update);update();})();</script>'
    body+='</details>'
    body+='<details class="m2-card"><summary><strong>گردش حساب مه مهر</strong></summary><div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>نوع</th><th>تغییر بدهی خرید</th><th>تغییر وجه مشتری نزد مه مهر</th><th>توضیحات</th></tr></thead><tbody>'
    labels={"purchase_general":"خرید کالا","purchase":"خرید خانه","factory_invoice":"ارسال کارخانه","customer_to_mehr":"واریز/چک مشتری","offset":"تهاتر","paid_to_mehr":"پرداخت به مه مهر","received_from_mehr":"دریافت از مه مهر"}
    for entry in conn.execute("SELECT * FROM sister_mehr_ledger ORDER BY id DESC LIMIT 200"):
        body+='<tr><td>'+jal_label(entry["occurred_on"])+'</td><td>'+e(labels.get(entry["kind"],entry["kind"]))+'</td><td>'+fmt(entry["debt_delta"])+'</td><td>'+fmt(entry["credit_delta"])+'</td><td>'+e(entry["notes"])+'</td></tr>'
    body+='</tbody></table></div></details>'
    return page_with_style("حساب مه مهر",body)

@router.post(ROOT+"/invoices/mehr/settle")
def settle(kind:str=Form(...),amount:str=Form(...),day:str=Form(...),request_key:str=Form(...),
           notes:str=Form(""),target:str=Form(""),conn=Depends(conn_dep)):
    try:
        if kind=="paid_to_mehr" and not target:
            raise ImportErrorDetail("فاکتور یا خرید مورد تسویه را انتخاب کن.")
        settlement(conn,kind,amount,day,request_key,account_id=None,notes=notes,target=target)
    except (ImportErrorDetail,ValueError) as ex:return form_error(ex,"invoices/mehr")
    return RedirectResponse(ROOT+"/invoices/mehr",status_code=303)

@router.get(ROOT+"/invoices/purchases")
def purchases(conn=Depends(conn_dep)):
    # One source of truth for NEW purchases. Old purchasing database rows and
    # legacy POST endpoint remain intact for audit/compatibility.
    return RedirectResponse(ROOT+"/purchases",status_code=303)

@router.post(ROOT+"/invoices/purchases/add")
def purchase_add(master_id:int=Form(...),qty:str=Form(...),cost:str=Form(...),day:str=Form(...),
                 request_key:str=Form(...),notes:str=Form(""),conn=Depends(conn_dep)):
    try:receive_purchase(conn,master_id,qty,cost,day,request_key,notes)
    except (ImportErrorDetail,ValueError) as ex:return form_error(ex,"invoices/purchases")
    return RedirectResponse(ROOT+"/invoices/mehr",status_code=303)

@router.get(ROOT+"/invoices/{invoice_id}")
def detail(invoice_id:int,conn=Depends(conn_dep)):
    try:inv,lines,receipts=invoice_detail(conn,invoice_id)
    except ImportErrorDetail as ex:return form_error(ex)
    total=sum(r["qty"]*r["sale_unit"] for r in lines)+int(inv["shipping_charge_toman"])
    cost=sum(r["qty"]*r["purchase_unit"] for r in lines)
    paid=sum(r["amount"] for r in receipts)
    body='<h1>فاکتور شماره '+str(invoice_id)+'</h1><div class="m2-tabs"><a href="'+ROOT+'/invoices">فاکتورها</a><a href="'+ROOT+'/invoices/mehr">حساب مه مهر</a>'
    if not inv["is_void"]:
        body+='<a class="m2-invoice-edit" href="/invoices/'+str(invoice_id)+'/edit/">✎ ویرایش فاکتور</a>'
        if inv["origin"]=="home":
            body+='<a class="m2-invoice-edit" href="/invoices/'+str(invoice_id)+'/origin/">اصلاح مبدأ به کارخانه</a>'
        else:
            body+='<a class="m2-invoice-edit" href="/invoices/'+str(invoice_id)+'/origin-home/">اصلاح مبدأ به خانه</a>'
    body+='</div>'
    if inv["is_void"]:
        body+='<div class="m2-msg">این فاکتور ابطال شده و در فروش، سود و حساب‌های باز منظور نمی‌شود. سابقه همچنان قابل مشاهده است.</div>'
    body+='<section class="m2-card"><h3>'+e(inv["name"])+'</h3><p>'+e(inv["phone"])+' · '+jal_label(inv["invoice_date"])+' · '+("خانه" if inv["origin"]=="home" else "کارخانه")+' · '+("ارسال‌شده" if inv["status"]=="dispatched" else "پیش‌نویس")+'</p>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>سایز</th><th>تعداد</th><th>خرید هر عدد</th><th>فروش هر عدد</th><th>جمع فروش</th></tr></thead><tbody>'
    for r in lines:
        body+='<tr><td>'+e(r["size"])+'</td><td>'+fmt(r["qty"])+'</td><td>'+fmt(r["purchase_unit"])+'</td><td>'+fmt(r["sale_unit"])+'</td><td>'+fmt(r["qty"]*r["sale_unit"])+'</td></tr>'
    body+='</tbody></table></div><p class="m2-hint">پست دریافتی از مشتری: '+fmt(inv["shipping_charge_toman"])+' تومان؛ هزینه واقعی پست فقط از پرداختی‌های مشترک ثبت می‌شود.</p><div class="m2-finance-cards"><div class="m2-card"><small>کل فاکتور</small><strong>'+fmt(total)+'</strong></div>'
    body+='<div class="m2-card"><small>بهای کالا</small><strong>'+fmt(cost)+'</strong></div>'
    body+='<div class="m2-card"><small>سود ناخالص</small><strong>'+fmt(total-cost)+'</strong></div>'
    body+='<div class="m2-card"><small>دریافتی مشتری</small><strong>'+fmt(paid)+'</strong></div>'
    body+='<div class="m2-card"><small>مانده مشتری</small><strong>'+fmt(max(0,total-paid))+'</strong></div>'
    body+='<div class="m2-card"><small>اضافه‌دریافت مشتری</small><strong>'+fmt(max(0,paid-total))+'</strong></div></div><p>'+e(inv["notes"])+'</p>'
    if inv["origin"]=="factory" and inv["status"]=="dispatched":
        item=next((r for r in mehr_open_items(conn) if r["kind"]=="invoice" and r["id"]==invoice_id),None)
        if item:
            body+='<p class="m2-hint">حساب تأمین‌کننده این فاکتور: بهای خرید '+fmt(item["gross"])+' تومان، وجوه مشتری نزد مه مهر '+fmt(item["credit"])+' تومان، پرداخت من به مه مهر '+fmt(item["paid"])+' تومان، <strong>مانده پرداخت این فاکتور به مه مهر: '+fmt(item["remaining"])+' تومان</strong>. این مبلغ با مانده مشتری فرق دارد.</p>'
            linked=list(conn.execute("""SELECT l.occurred_on,l.debt_delta,l.notes
                FROM sister_mehr_settlement_links a
                JOIN sister_mehr_ledger l ON l.reference=a.reference
                WHERE a.target_type='invoice' AND a.target_id=? AND l.kind='paid_to_mehr'
                ORDER BY l.id DESC""",(invoice_id,)))
            if linked:
                body+='<h3>تاریخچه تسویه من با مه مهر برای این فاکتور</h3>'
                for payment in linked:
                    body+='<p>'+jal_label(payment["occurred_on"])+' — '+fmt(-payment["debt_delta"])+' تومان — '+e(payment["notes"])+'</p>'
    if inv["status"]=="draft" and not inv["is_void"]:
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/dispatch"><button class="m2-btn" onclick="return confirm(\'ارسال قطعی شود؟ این عملیات بر موجودی یا بدهی مه مهر اثر می‌گذارد.\')">تأیید ارسال قطعی</button></form>'
    body+='</section>'
    body+='<section class="m2-card"><h3>پرداخت‌های مشتری</h3>'
    for r in receipts:
        label={"mine":"به حساب من","mehr":"به حساب مه مهر","check_mehr":"چک تحویل مه مهر"}[r["destination"]]
        body+='<p>'+jal_label(r["paid_on"])+' — '+e(label)+' — '+fmt(r["amount"])+' تومان'+(' — تاریخ چک '+jal_label(r["check_date"]) if r["check_date"] else '')+' — '+e(r["notes"])+'</p>'
        if not inv["is_void"]:
            body+='<details><summary>ویرایش این دریافتی</summary><form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/receipts/'+str(r["id"])+'/edit">'
            body+='<input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
            body+='<div><label>مبلغ صحیح (تومان)</label><input type="number" name="amount" min="1" value="'+str(r["amount"])+'" required></div>'
            body+='<div><label>دریافت‌کننده واقعی وجه</label><select name="destination">'
            for code,desc in (("mine","به من"),("mehr","به مه مهر"),("check_mehr","چک به مه مهر")):
                body+='<option value="'+code+'"'+(" selected" if r["destination"]==code else "")+'>'+desc+'</option>'
            body+='</select></div>'
            body+='<div><label>تاریخ دریافت</label><input type="date" name="paid_on" value="'+e(r["paid_on"])+'" required></div>'
            body+='<div><label>توضیح</label><input name="notes" maxlength="350" value="'+e(r["notes"])+'"></div>'
            body+='<p class="m2-hint">مبلغ و دریافت‌کننده را با رسید واقعی تطبیق بده؛ اصلاح، دریافت جدید ایجاد نمی‌کند. قبل از ذخیره با رسید واقعی مطابقت بده.</p>'
            if r["destination"]=="check_mehr":
                body+='<div><label>تاریخ چک</label><input type="date" name="check_date" value="'+e(r["check_date"])+'" required></div>'
            body+='</div><button class="m2-btn" onclick="return confirm(\'اصلاح مبلغ دریافت ثبت شود؟\')">ذخیره اصلاح دریافتی</button></form></details>'
            body+='<details><summary>حذف این واریزی اشتباه</summary><form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/receipts/'+str(r["id"])+'/delete">'
            body+='<input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
            body+='<p class="m2-hint">فقط وقتی این دریافت اشتباه ثبت شده و در واقع پولی دریافت نشده، حذفش کن. مبلغ '+fmt(r["amount"])+' تومان از دریافتی این فاکتور کم می‌شود؛ اثر مه مهر یا بانک نیز همراه با سابقه اصلاح می‌شود.</p>'
            body+='<div><label>دلیل حذف</label><input name="reason" maxlength="350" minlength="3" required placeholder="مثلاً ثبت تکراری واریزی"></div>'
            body+='<button class="m2-btn" style="background:#803640;color:#fff!important" onclick="return confirm(\'این واریزی اشتباه از حساب فاکتور حذف شود؟ اثر مالی ثبت‌شده هم اصلاح خواهد شد.\')">تأیید حذف واریزی</button></form></details>'
    if not inv["is_void"]:
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/receipt"><input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
        body+='<div><label>مبلغ (تومان)</label><input type="number" min="1" name="amount" required></div>'
        body+='<div><label>وجه به چه کسی رسیده؟</label><select name="destination"><option value="mine">به من</option><option value="mehr">به مه مهر</option><option value="check_mehr">چک به مه مهر</option></select></div>'
        body+='<p class="m2-hint">فقط دریافت‌کننده واقعی وجه مهم است؛ شماره حساب و نام بانک ثبت نمی‌شود. مبلغ بیشتر از مانده فاکتور به صورت اضافه‌دریافت مشتری ثبت خواهد شد، نه سود اضافی.</p>'
        body+='<div><label>تاریخ پرداخت</label><input type="date" name="paid_on" value="'+today()+'" required></div>'
        body+='<div><label>تاریخ چک (در صورت چک)</label><input type="date" name="check_date"></div>'
        body+='<div><label>توضیحات</label><input name="notes" maxlength="350"></div>'
        body+='</div><button class="m2-btn">ثبت پرداخت مشتری</button></form>'
    body+='</section>'
    if not inv["is_void"]:
        body+='<section class="m2-card" id="invoice-cancel"><h3>حذف / ابطال فاکتور</h3>'
        body+='<p class="m2-hint">ابطال فقط وقتی مجاز است که هیچ دریافت مشتری و هیچ تسویه لینک‌شده مه مهر وجود نداشته باشد. موجودی یا بدهی ثبت‌شده با سند اصلاحی برگردانده می‌شود و سابقه باقی می‌ماند.</p>'
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/cancel">'
        body+='<input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
        body+='<button class="m2-btn" style="background:#803640;color:#fff!important" onclick="return confirm(\'فاکتور ابطال شود؟ این کار اثر موجودی یا بدهی آن را اصلاح می‌کند و قابل بازگشت خودکار نیست.\')">حذف / ابطال فاکتور</button></form></section>'
    history=invoice_audit(conn,invoice_id)
    if history:
        body+='<section class="m2-card"><h3>تاریخچه اصلاحات</h3>'
        for entry in history:
            body+='<p>'+e(entry["created_at"])+' — '+e({"edit":"ویرایش فاکتور","cancel":"ابطال فاکتور","receipt_edit":"اصلاح دریافتی","receipt_delete":"حذف واریزی اشتباه"}.get(entry["action"],entry["action"]))+'</p>'
        body+='</section>'
    return page_with_style("جزئیات فاکتور",body)

@router.post(ROOT+"/invoices/{invoice_id}/dispatch")
def dispatch(invoice_id:int,conn=Depends(conn_dep)):
    try:dispatch_invoice(conn,invoice_id)
    except (ImportErrorDetail,ValueError) as ex:return form_error(ex,"invoices/"+str(invoice_id))
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)

@router.post(ROOT+"/invoices/{invoice_id}/receipt")
def receipt(invoice_id:int,amount:str=Form(...),destination:str=Form(...),paid_on:str=Form(...),
            request_key:str=Form(...),check_date:str=Form(""),
            notes:str=Form(""),conn=Depends(conn_dep)):
    try:record_receipt(conn,invoice_id,amount,destination,paid_on,request_key,None,check_date,notes)
    except (ImportErrorDetail,ValueError) as ex:return form_error(ex,"invoices/"+str(invoice_id))
    return RedirectResponse(ROOT+"/invoices/"+str(invoice_id),status_code=303)
