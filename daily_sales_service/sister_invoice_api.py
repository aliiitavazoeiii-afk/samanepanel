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
    edit_invoice,edit_invoice_date,correct_invoice_origin_to_home,edit_invoice_receipt,cancel_invoice,invoice_audit,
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
    rows=invoices(conn,query)
    body='<h1>فاکتور مشتریان</h1><p class="m2-hint">فاکتور ابتدا پیش‌نویس است؛ فقط هنگام تأیید ارسال، موجودی و حساب مه هر تغییر می‌کند.</p>'
    body+='<div class="m2-tabs"><a href="'+ROOT+'/invoices/new">+ فاکتور جدید</a><a href="'+ROOT+'/invoices/mehr">حساب مه هر</a><a href="'+ROOT+'/purchases">خرید کالا</a></div>'
    body+='<form method="get" action="'+ROOT+'/invoices" class="m2-filters"><label>جست‌وجوی مشتری با نام</label><input name="q" value="'+e(query)+'" placeholder="نام مشتری"><button class="m2-btn">جست‌وجو</button></form>'

    body+='<section class="m2-card"><h3>فاکتورهای ثبت‌شده</h3><div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>شماره</th><th>مشتری</th><th>تاریخ</th><th>مبدأ</th><th>وضعیت فاکتور</th><th>جمع فاکتور</th><th>دریافتی</th><th>مانده</th><th>وضعیت تسویه</th></tr></thead><tbody>'
    for r in rows:
        body+='<tr><td><div class="m2-invoice-actions"><a href="/invoices/'+str(r["id"])+'/">مشاهده فاکتور #'+str(r["id"])+'</a>'
        body+='</div></td><td>'+e(r["name"])+'</td><td>'+jal_label(r["invoice_date"])+'</td><td>'+("خانه" if r["origin"]=="home" else "کارخانه")+'</td><td>'+("ابطال‌شده" if r["is_void"] else ("ارسال‌شده" if r["status"]=="dispatched" else "پیش‌نویس"))+'</td><td>'+fmt(r["gross"])+'</td><td>'+fmt(r["paid"])+'</td><td>'+fmt(r["gross"]-r["paid"])+'</td><td>'+("ابطال‌شده" if r["is_void"] else ("تسویه‌شده" if r["paid"]>=r["gross"] else "باز / تسویه‌نشده"))+'</td></tr>'
    body+='</tbody></table></div></section>'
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
    body+='<p class="m2-hint">فقط فاکتورهایی را انتخاب کن که واقعاً از کارخانه برای مشتری ارسال شدند. پیش‌نمایش: مقدار کسرشده از موجودی خانه به همان انبار برمی‌گردد و بهای خرید کالا فقط یک بار به بدهی مهر افزوده می‌شود. مبلغ فروش، دریافت‌های مشتری و سود تغییر نمی‌کنند.</p>'
    if rows:
        body+='<form method="post" action="'+ROOT+'/invoices/origins/convert">'
        body+='<input type="hidden" name="request_key" value="'+token()+'">'
        body+='<section class="m2-card"><div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>اصلاح</th><th>فاکتور</th><th>مشتری</th><th>تاریخ</th><th>وضعیت</th><th>جمع فروش</th><th>بهای خریدی که به مهر اضافه می‌شود</th><th>دریافت ثبت‌شده</th></tr></thead><tbody>'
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
        body+='<button class="m2-btn" onclick="return confirm(\'آیا تأیید می‌کنی که فقط فاکتورهای انتخاب‌شده از کارخانه بوده‌اند؟ این کار موجودی خانه و بدهی مهر را اصلاح می‌کند.\')">تأیید اصلاح مبدأ فاکتورهای انتخاب‌شده</button></section></form>'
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
    body+='<p>بهای خرید قابل انتقال به بدهی مهر: <strong>'+fmt(cost if inv["status"]=="dispatched" else 0)+'</strong> تومان</p>'
    body+='<p class="m2-hint">اگر ارسال‌شده باشد، کسر موجودی خانه فقط پس از تطبیق رویدادهای قبلی برگردانده می‌شود. هیچ دریافت جدیدی ایجاد نمی‌شود. مانده مهر پس از این اصلاح ممکن است تغییر کند.</p>'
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
        return form_error(ImportErrorDetail("فاکتور تسویه اختصاصی مهر دارد؛ اول باید تسویه آن تطبیق شود."),"invoices/"+str(invoice_id))
    cost=sum(int(x["qty"])*int(x["purchase_unit"]) for x in lines)
    mehr_paid=sum(int(x["amount"]) for x in receipts if x["destination"] in ("mehr","check_mehr"))
    body='<h1>اصلاح مبدأ فاکتور #'+str(invoice_id)+' از کارخانه به خانه</h1>'
    body+='<div class="m2-msg">پیش‌نمایش: فروش و دریافتی مشتری ثابت می‌ماند؛ بهای خرید کارخانه '+fmt(cost)+' تومان از بدهی مهر برگشت داده می‌شود و اگر فاکتور ارسال‌شده باشد، کالا دقیقاً از موجودی خانه کسر می‌شود.</div>'
    if mehr_paid:
        body+='<p class="m2-hint">وجه واقعی مشتری نزد مهر: '+fmt(mehr_paid)+' تومان. این وجه با تغییر مبدأ پاک نمی‌شود و طلب تو از مهر باقی می‌ماند.</p>'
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
    body+='<div><label>محل کسر کالا / ارسال (فقط یک‌بار)</label><select name="origin" id="invoice-origin"><option value="factory" selected>کارخانه (خرید مستقیم از مه هر، بدون کسر از خانه)</option><option value="home">خانه (کسر از موجودی خانه)</option></select></div>'
    body+='</div></section>'
    body+='<section class="m2-card"><h3>اقلام فاکتور</h3>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>سایز</th><th>تعداد</th><th>قیمت خرید هر عدد از مه هر</th><th>قیمت فروش هر عدد</th><th>جمع ردیف</th></tr></thead><tbody>'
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
    body+='<div><label>دریافت‌شده توسط</label><select name="destination" id="invoice-destination"><option value="mine">به من</option><option value="mehr">به مهر</option><option value="check_mehr">چک به مهر</option></select></div>'
    body+='<div><label>تاریخ پرداخت</label><input type="date" name="paid_on" value="'+today()+'"></div>'
    body+='<div id="invoice-check-date-wrap" style="display:none"><label>تاریخ چک</label><input type="date" name="check_date"></div>'
    body+='<div><label>شرح دریافت / شماره پیگیری (اختیاری)</label><input name="receipt_notes" maxlength="350"></div></div>'
    body+='<p class="m2-hint">فقط مشخص کن وجه به تو رسیده یا به مهر؛ شماره حساب و نام بانک لازم نیست. واریزی به مهر در حساب مهر منظور می‌شود و دریافت به تو در ریز فاکتور ثبت می‌شود.</p>'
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
    form.elements["initial_amount"].max=String(sum);
    var home=form.elements["origin"].value==="home";
    form.querySelectorAll(".invoice-sku-ambiguous").forEach(function(x){x.style.display=home?"":"none";});
    document.getElementById("invoice-check-date-wrap").style.display=form.elements["destination"].value==="check_mehr"?"":"none";
  }
  form.addEventListener("input",refresh);form.addEventListener("change",refresh);
  form.addEventListener("submit",function(ev){
    var grand=0;
    for(var i=0;i<qty.length;i++)grand+=(Number(qty[i].value)||0)*(monetary(sales[i].value));
    grand+=number("shipping_charge");
    if(grand<=0||number("initial_amount")>grand){ev.preventDefault();alert("جمع فاکتور و مبلغ دریافتی را بررسی کن.");return;}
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
    body+='<p class="m2-hint">اگر فقط تاریخ اشتباه است، از این فرم استفاده کن؛ مبلغ فروش، اقلام، رسید مشتری، بدهی و طلب مهر و موجودی انبار تغییر نمی‌کنند. پس از ذخیره، داشبورد فروش را در ماه صحیح نشان می‌دهد.</p>'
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
    body+='<p class="m2-hint">جمع دریافتی ثبت‌شده: '+fmt(sum(x["amount"] for x in receipts))+' تومان. جمع فروش اصلاح‌شده نباید کمتر از این عدد باشد.</p>'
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


@router.get(ROOT+"/invoices/mehr")
def supplier(conn=Depends(conn_dep)):
    b=mehr_balance(conn)
    body='<h1>حساب مه هر</h1><p class="m2-hint">واریزی مشتری به حساب مهر، پولی برای تسویه بدهی خرید از مهر است؛ تا وقتی بدهی بیشتر باشد، تو از مهر طلب خالص نداری. ثبت تهاتر عملیاتی جداگانه است.</p>'
    body+='<div class="m2-msg">مانده قدیمی مه هر هنوز با دفتر جدید تطبیق داده نشده است؛ عدد فعلی، مانده قطعی همه سال‌ها نیست.</div>'
    checks=list(conn.execute("""SELECT i.id AS invoice_id,c.name,i.origin,
        COALESCE((SELECT SUM(qty*sale_unit) FROM sister_invoice_lines
            WHERE invoice_id=i.id),0)+i.shipping_charge_toman AS sale_total,
        COALESCE((SELECT SUM(amount) FROM sister_invoice_receipts
            WHERE invoice_id=i.id),0) AS received_total,
        COALESCE((SELECT SUM(amount) FROM sister_invoice_receipts
            WHERE invoice_id=i.id AND destination IN ('mehr','check_mehr')),0) AS receipt_mehr,
        COALESCE((SELECT SUM(credit_delta) FROM sister_mehr_ledger l
            JOIN sister_invoice_receipts r ON l.reference='invoice-receipt:'||r.id
            WHERE r.invoice_id=i.id AND l.kind='customer_to_mehr'),0) AS ledger_mehr
        FROM sister_invoices i JOIN sister_invoice_customers c ON c.id=i.customer_id
        WHERE i.is_void=0 ORDER BY i.id DESC"""))
    problems=[]
    for item in checks:
        reasons=[]
        if item["received_total"]>item["sale_total"]:
            reasons.append("دریافتی ثبت‌شده از کل فاکتور بیشتر است")
        if item["ledger_mehr"]!=item["receipt_mehr"]:
            reasons.append("مبلغ دفتر مهر با رسیدهای فاکتور یکسان نیست")
        if item["origin"]=="home" and item["receipt_mehr"]>0:
            reasons.append("وجه نزد مهر ثبت شده، اما مبدأ فاکتور خانه است؛ ارسال واقعی را بررسی کن")
        if reasons:problems.append((item,reasons))
    if problems:
        body+='<section class="m2-card"><h3>مغایرت‌هایی که قبل از اعتماد به مانده مهر باید بررسی شوند</h3>'
        body+='<p class="m2-hint">عدد خالص مهر تا زمان اصلاح مبالغ رسیدها و مبدأ ارسال فاکتورهای اشتباه قابل اتکا نیست. تغییرات به‌صورت خودکار روی سندها انجام نمی‌شود.</p>'
        for item,reasons in problems:
            body+='<p><a href="/invoices/'+str(item["invoice_id"])+'/">فاکتور #'+str(item["invoice_id"])+' / '+e(item["name"])+'</a>: '+e("؛ ".join(reasons))+' — کل فروش '+fmt(item["sale_total"])+'، دریافت '+fmt(item["received_total"])+'، سند مهر '+fmt(item["ledger_mehr"])+' تومان</p>'
        body+='</section>'
    body+='<div class="m2-finance-cards"><div class="m2-card"><small>بدهی خالص من به مه هر</small><strong>'+fmt(max(0,-b["net"]))+'</strong><span class="m2-unit">تومان</span></div>'
    body+='<div class="m2-card"><small>طلب خالص من از مه هر</small><strong>'+fmt(max(0,b["net"]))+'</strong><span class="m2-unit">تومان</span></div>'
    body+='</div>'
    body+='<p class="m2-hint">ریز محاسبه: بدهی خرید '+fmt(b["debt"])+' تومان، وجوه مشتری نزد مهر '+fmt(b["credit"])+' تومان. مانده‌های بالا خالص این دو مبلغ‌اند.</p>'
    open_items=mehr_open_items(conn)
    from .mehr_document_positions_v1 import summarize_mehr_documents
    doc_positions=summarize_mehr_documents(open_items,b)
    body+='<section class="m2-card"><h3>طلب من از مهر به تفکیک فاکتور</h3>'
    body+='<p class="m2-hint">مبالغ زیر مازاد وجه مشتری نزد مهر پس از کسر بهای خرید و پرداخت اختصاصی هر سند است. این طلب‌های سندی در مانده خالص کل مهر قبلاً منظور شده‌اند؛ جمع آن‌ها را دوباره به طلب کل اضافه نکن.</p>'
    body+='<div class="m2-finance-cards"><div class="m2-card"><small>جمع طلب‌های فاکتوری من از مهر</small><strong>'+fmt(doc_positions["invoice_excess"])+'</strong><span class="m2-unit">تومان · قبل از تهاتر با سایر بدهی‌ها</span></div>'
    body+='<div class="m2-card"><small>جمع بدهی‌های باز فاکتور به مهر</small><strong>'+fmt(doc_positions["invoice_due"])+'</strong><span class="m2-unit">تومان · قبل از تهاتر</span></div>'
    body+='<div class="m2-card"><small>بدهی باز خرید مستقل به مهر</small><strong>'+fmt(doc_positions["purchases_due"])+'</strong><span class="m2-unit">تومان · قبل از تهاتر</span></div></div>'
    body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>فاکتور</th><th>بهای خرید از مهر</th><th>وجه مشتری نزد مهر</th><th>پرداخت من بابت سند</th><th>طلب من از مهر بابت این سند</th><th>بدهی من به مهر بابت این سند</th></tr></thead><tbody>'
    for p in doc_positions["invoices"]:
        body+='<tr><td><a href="/invoices/'+str(p["id"])+'/">'+e(p["label"])+'</a></td><td>'+fmt(p["gross"])+'</td><td>'+fmt(p["customer"])+'</td><td>'+fmt(p["assigned"])+'</td><td>'+fmt(p["excess"])+'</td><td>'+fmt(p["due"])+'</td></tr>'
    body+='</tbody></table></div>'
    body+='<p class="m2-hint">طلب خالص واقعی کل دفتر پس از کسر بدهی‌ها: '+fmt(doc_positions["net_claim"])+' تومان؛ بدهی خالص واقعی کل دفتر: '+fmt(doc_positions["net_payable"])+' تومان. اختلاف بین جمع مانده سندها و دفتر کل (مانند تسویه‌های تخصیص‌نیافته یا تهاترهای قدیمی): '+fmt(doc_positions["unallocated_difference"])+' تومان. اختلاف غیرصفر نیازمند تطبیق است، نه ثبت مجدد پول.</p>'
    body+='</section>'
    body+='<section class="m2-card"><h3>بدهی‌های باز مهر به تفکیک فاکتور و خرید</h3>'
    if open_items:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>سند</th><th>تاریخ</th><th>بهای خرید</th><th>واریزی مشتری نزد مهر</th><th>پرداخت اختصاص‌یافته</th><th>مانده سند</th></tr></thead><tbody>'
        for item in open_items:
            title='<a href="'+ROOT+'/invoices/'+str(item["id"])+'">'+e(item["label"])+'</a>' if item["kind"]=="invoice" else e(item["label"])
            body+='<tr><td>'+title+'</td><td>'+jal_label(item["date"])+'</td><td>'+fmt(item["gross"])+'</td><td>'+fmt(item["credit"])+'</td><td>'+fmt(item["paid"])+'</td><td>'+fmt(item["remaining"])+'</td></tr>'
        body+='</tbody></table></div>'
    else:body+='<p class="m2-hint">فعلاً فاکتور یا خرید باز ثبت نشده است.</p>'
    body+='</section>'
    body+='<div class="m2-tabs"><a href="'+ROOT+'/invoices">فاکتورها</a><a href="'+ROOT+'/purchases">ثبت خرید کالا</a></div>'
    body+='<section class="m2-card"><h3>ثبت تسویه یا تهاتر</h3>'
    body+='<form method="post" action="'+ROOT+'/invoices/mehr/settle"><input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
    body+='<div><label>نوع عملیات</label><select name="kind" id="mehr-action"><option value="paid_to_mehr">پرداخت من به مه هر</option><option value="offset">تهاتر وجوه مشتری با بدهی خرید</option><option value="received_from_mehr">واریز مه هر به من</option></select></div>'
    body+='<div id="mehr-target-wrap"><label>انتخاب فاکتور یا خرید بابت پرداخت</label><select name="target" id="mehr-target"><option value="">انتخاب سند</option>'
    for item in open_items:
        if item["remaining"]>0:
            body+='<option value="'+e(item["target"])+'">'+e(item["label"])+' · مانده '+fmt(item["remaining"])+' تومان</option>'
    body+='</select></div>'
    body+='<div><label>مبلغ (تومان)</label><input type="text" inputmode="numeric" dir="ltr" name="amount" placeholder="مثلاً 18000000" required></div>'
    body+='<div><label>تاریخ ثبت</label><input type="date" name="day" value="'+today()+'" required></div>'
    body+='<p class="m2-hint">تسویه با مهر فقط با مبلغ، تاریخ و سند ثبت می‌شود؛ نام بانک لازم نیست. واریزی مشتری به مهر قبلاً در طلب/بدهی لحاظ شده و با تسویه دوم دوباره به‌عنوان دریافت ثبت نمی‌شود.</p>'
    body+='<div><label>توضیحات</label><input name="notes" maxlength="350"></div>'
    body+='</div><button class="m2-btn">ثبت تسویه</button></form>'
    body+='<script>(function(){var a=document.getElementById("mehr-action"),w=document.getElementById("mehr-target-wrap"),t=document.getElementById("mehr-target");if(!a)return;function update(){var pay=a.value==="paid_to_mehr";w.style.display=pay?"":"none";t.required=pay;}a.addEventListener("change",update);update();})();</script>'
    body+='</section>'
    body+='<section class="m2-card"><h3>گردش حساب مه هر</h3><div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>تاریخ</th><th>نوع</th><th>تغییر بدهی خرید</th><th>تغییر وجه مشتری نزد مهر</th><th>توضیحات</th></tr></thead><tbody>'
    labels={"purchase_general":"خرید کالا","purchase":"خرید خانه","factory_invoice":"ارسال کارخانه","customer_to_mehr":"واریز/چک مشتری","offset":"تهاتر","paid_to_mehr":"پرداخت به مه هر","received_from_mehr":"دریافت از مه هر"}
    for r in conn.execute("SELECT * FROM sister_mehr_ledger ORDER BY id DESC LIMIT 200"):
        body+='<tr><td>'+jal_label(r["occurred_on"])+'</td><td>'+e(labels.get(r["kind"],r["kind"]))+'</td><td>'+fmt(r["debt_delta"])+'</td><td>'+fmt(r["credit_delta"])+'</td><td>'+e(r["notes"])+'</td></tr>'
    body+='</tbody></table></div></section>'
    return page_with_style("حساب مه هر",body)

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
    body='<h1>فاکتور شماره '+str(invoice_id)+'</h1><div class="m2-tabs"><a href="'+ROOT+'/invoices">فاکتورها</a><a href="'+ROOT+'/invoices/mehr">حساب مه هر</a>'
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
    body+='<div class="m2-card"><small>مانده مشتری</small><strong>'+fmt(total-paid)+'</strong></div></div><p>'+e(inv["notes"])+'</p>'
    if inv["origin"]=="factory" and inv["status"]=="dispatched":
        item=next((r for r in mehr_open_items(conn) if r["kind"]=="invoice" and r["id"]==invoice_id),None)
        if item:
            body+='<p class="m2-hint">حساب تأمین‌کننده این فاکتور: بهای خرید '+fmt(item["gross"])+' تومان، وجوه مشتری نزد مهر '+fmt(item["credit"])+' تومان، پرداخت من به مهر '+fmt(item["paid"])+' تومان، <strong>مانده پرداخت این فاکتور به مهر: '+fmt(item["remaining"])+' تومان</strong>. این مبلغ با مانده مشتری فرق دارد.</p>'
            linked=list(conn.execute("""SELECT l.occurred_on,l.debt_delta,l.notes
                FROM sister_mehr_settlement_links a
                JOIN sister_mehr_ledger l ON l.reference=a.reference
                WHERE a.target_type='invoice' AND a.target_id=? AND l.kind='paid_to_mehr'
                ORDER BY l.id DESC""",(invoice_id,)))
            if linked:
                body+='<h3>تاریخچه تسویه من با مهر برای این فاکتور</h3>'
                for payment in linked:
                    body+='<p>'+jal_label(payment["occurred_on"])+' — '+fmt(-payment["debt_delta"])+' تومان — '+e(payment["notes"])+'</p>'
    if inv["status"]=="draft" and not inv["is_void"]:
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/dispatch"><button class="m2-btn" onclick="return confirm(\'ارسال قطعی شود؟ این عملیات بر موجودی یا بدهی مه هر اثر می‌گذارد.\')">تأیید ارسال قطعی</button></form>'
    body+='</section>'
    body+='<section class="m2-card"><h3>پرداخت‌های مشتری</h3>'
    for r in receipts:
        label={"mine":"به حساب من","mehr":"به حساب مه هر","check_mehr":"چک تحویل مه هر"}[r["destination"]]
        body+='<p>'+jal_label(r["paid_on"])+' — '+e(label)+' — '+fmt(r["amount"])+' تومان'+(' — تاریخ چک '+jal_label(r["check_date"]) if r["check_date"] else '')+' — '+e(r["notes"])+'</p>'
        if not inv["is_void"]:
            body+='<details><summary>ویرایش این دریافتی</summary><form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/receipts/'+str(r["id"])+'/edit">'
            body+='<input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
            body+='<div><label>مبلغ صحیح (تومان)</label><input type="number" name="amount" min="1" value="'+str(r["amount"])+'" required></div>'
            body+='<div><label>دریافت‌کننده واقعی وجه</label><select name="destination">'
            for code,desc in (("mine","به من"),("mehr","به مهر"),("check_mehr","چک به مهر")):
                body+='<option value="'+code+'"'+(" selected" if r["destination"]==code else "")+'>'+desc+'</option>'
            body+='</select></div>'
            body+='<div><label>تاریخ دریافت</label><input type="date" name="paid_on" value="'+e(r["paid_on"])+'" required></div>'
            body+='<div><label>توضیح</label><input name="notes" maxlength="350" value="'+e(r["notes"])+'"></div>'
            body+='<p class="m2-hint">مبلغ و دریافت‌کننده را با رسید واقعی تطبیق بده؛ اصلاح، دریافت جدید ایجاد نمی‌کند. قبل از ذخیره با رسید واقعی مطابقت بده.</p>'
            if r["destination"]=="check_mehr":
                body+='<div><label>تاریخ چک</label><input type="date" name="check_date" value="'+e(r["check_date"])+'" required></div>'
            body+='</div><button class="m2-btn" onclick="return confirm(\'اصلاح مبلغ دریافت ثبت شود؟\')">ذخیره اصلاح دریافتی</button></form></details>'
    if total>paid and not inv["is_void"]:
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/receipt"><input type="hidden" name="request_key" value="'+token()+'"><div class="m2-fields">'
        body+='<div><label>مبلغ (تومان)</label><input type="number" min="1" max="'+str(total-paid)+'" name="amount" required></div>'
        body+='<div><label>وجه به چه کسی رسیده؟</label><select name="destination"><option value="mine">به من</option><option value="mehr">به مهر</option><option value="check_mehr">چک به مهر</option></select></div>'
        body+='<p class="m2-hint">فقط دریافت‌کننده واقعی وجه مهم است؛ شماره حساب و نام بانک ثبت نمی‌شود.</p>'
        body+='<div><label>تاریخ پرداخت</label><input type="date" name="paid_on" value="'+today()+'" required></div>'
        body+='<div><label>تاریخ چک (در صورت چک)</label><input type="date" name="check_date"></div>'
        body+='<div><label>توضیحات</label><input name="notes" maxlength="350"></div>'
        body+='</div><button class="m2-btn">ثبت پرداخت مشتری</button></form>'
    body+='</section>'
    if not inv["is_void"]:
        body+='<section class="m2-card" id="invoice-cancel"><h3>حذف / ابطال فاکتور</h3>'
        body+='<p class="m2-hint">ابطال فقط وقتی مجاز است که هیچ دریافت مشتری و هیچ تسویه لینک‌شده مهر وجود نداشته باشد. موجودی یا بدهی ثبت‌شده با سند اصلاحی برگردانده می‌شود و سابقه باقی می‌ماند.</p>'
        body+='<form method="post" action="'+ROOT+'/invoices/'+str(invoice_id)+'/cancel">'
        body+='<input type="hidden" name="request_key" value="'+token()+'"><input type="hidden" name="version" value="'+str(inv["version"])+'">'
        body+='<button class="m2-btn" style="background:#803640;color:#fff!important" onclick="return confirm(\'فاکتور ابطال شود؟ این کار اثر موجودی یا بدهی آن را اصلاح می‌کند و قابل بازگشت خودکار نیست.\')">حذف / ابطال فاکتور</button></form></section>'
    history=invoice_audit(conn,invoice_id)
    if history:
        body+='<section class="m2-card"><h3>تاریخچه اصلاحات</h3>'
        for entry in history:
            body+='<p>'+e(entry["created_at"])+' — '+e({"edit":"ویرایش فاکتور","cancel":"ابطال فاکتور","receipt_edit":"اصلاح دریافتی"}.get(entry["action"],entry["action"]))+'</p>'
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
