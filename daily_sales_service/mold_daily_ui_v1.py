"""Three-row invoice-style mold day sale screen; uses authoritative invoices."""
import uuid
from urllib.parse import quote
from .app import ROOT,e,fmt
from .effective_costs import today,valid_date
from .engine import ImportErrorDetail
from .master_v2_ui import page_with_style
from .calendar_jalali import label as jlabel
from .sister_finance_logic import sales_report
from .mold_daily_orders_v1 import SIZES,order_history

def daily_mold_page(conn,day=""):
    try:
        selected=valid_date(day) if day else today()
        stats=sales_report(conn,"mold",selected,selected,limit=500)
        orders=order_history(conn,selected,limit=500)
    except (ValueError,ImportErrorDetail) as err:
        return page_with_style("تاریخ نامعتبر",'<div class="m2-msg">'+e(err)+'</div>')
    body='<h1>فروش روزانه قالب</h1>'
    body+='<p class="m2-hint">هر بار ثبت یک فاکتور مستقل است. در یک روز می‌توانی چند سفارش کوچک، متوسط و بزرگ ثبت کنی. مبالغ و تعدادها در گزارش کل و حساب مشتری فقط یک بار محاسبه می‌شوند.</p>'
    body+='<form method="get" action="'+ROOT+'/platforms/mold/sales" class="m2-filters">'
    body+='<div class="m2-fields"><div><label>تاریخ گزارش</label><input type="date" name="day" value="'+e(selected)+'" required></div><div><button class="m2-btn">نمایش روز</button></div></div></form>'
    summary=[
       ("تعداد فروش‌ها",stats["orders"],"فاکتور / سفارش"),
       ("تعداد قالب",stats["units"],"عدد"),
       ("جمع فروش",stats["gross"],"تومان"),
       ("بهای خرید",stats["cogs_known"],"تومان"),
       ("پست دریافتی از مشتری",stats["shipping_income"],"تومان"),
       ("سود فروش",stats["profit"],"تومان · شامل پست دریافتی؛ هزینه پرداختی جدا"),
    ]
    body+='<div class="m2-finance-cards">'
    for title,value,unit in summary:
        body+='<div class="m2-card m2-finance-tile"><small>'+e(title)+'</small><strong class="m2-finance-value">'+fmt(value)+'</strong><span class="m2-unit">'+e(unit)+'</span></div>'
    body+='</div>'
    if stats["unknown_cost_lines"]:
        body+='<div class="m2-msg">'+fmt(stats["unknown_cost_lines"])+' ردیف قدیمی بهای خرید نامشخص دارد؛ سود تجمیعی قطعی نیست.</div>'
    body+='<section class="m2-card m2-finance-section"><h3>ثبت فروش جدید مثل فاکتور</h3>'
    body+='<form method="post" action="'+ROOT+'/platforms/mold/daily/add" id="mold-daily-form" class="m2-finance-form">'
    body+='<input type="hidden" name="request_key" value="'+uuid.uuid4().hex+'">'
    body+='<div class="m2-fields">'
    body+='<div><label>تاریخ فروش</label><input type="date" name="sale_date" value="'+e(selected)+'" required></div>'
    body+='<div><label>نام مشتری (اختیاری)</label><input name="customer_name" list="mold-day-customers" maxlength="120" placeholder="مثلاً فروشگاه کفش"></div>'
    body+='<datalist id="mold-day-customers">'
    for row in conn.execute("SELECT name FROM sister_invoice_customers ORDER BY name LIMIT 250"):
        body+='<option value="'+e(row[0])+'"></option>'
    body+='</datalist></div>'
    body+='<div class="m2-fields" style="margin-top:12px"><div><label>ارسال از کجا؟</label><select name="origin" id="mold-daily-origin">'
    body+='<option value="home">خانه — کسر از موجودی خانه</option>'
    body+='<option value="factory">کارخانه — ثبت خرید و بدهی در حساب مهر؛ بدون کسر موجودی خانه</option>'
    body+='</select></div></div>'
    body+='<div class="m2-table-scroll" style="margin-top:14px"><table class="m2-table"><thead>'
    body+='<tr><th>سایز قالب</th><th>تعداد</th><th>قیمت خرید هر عدد (تومان)</th><th>قیمت فروش هر عدد (تومان)</th><th>جمع فروش ردیف</th></tr></thead><tbody>'
    for size,key in SIZES:
        body+='<tr><th>'+e(size)+'</th>'
        body+='<td><input name="qty_'+key+'" type="number" min="0" max="100000" value="0" required></td>'
        body+='<td><input name="purchase_'+key+'" type="number" min="0" placeholder="بهای خرید"></td>'
        body+='<td><input name="sale_'+key+'" type="number" min="0" placeholder="قیمت فروش"></td>'
        body+='<td><strong data-mold-row="'+key+'">۰</strong> تومان</td></tr>'
    body+='</tbody></table></div>'
    # For home dispatch, bind the exact SKU, never choose a different color
    # when multiple models of one size exist.
    body+='<div class="m2-fields" id="mold-daily-home-skus" style="margin-top:14px">'
    for size,key in SIZES:
        skus=list(conn.execute("""SELECT id,title,color,seller_stock
             FROM master_products WHERE category='قالب' AND size=? AND active=1
             ORDER BY title,color,id""",(size,)))
        body+='<div><label>موجودی خانه: قالب '+e(size)+'</label><select name="master_'+key+'">'
        body+='<option value="">'+("مدل دقیق را انتخاب کن" if skus else "کالای فعالی برای این سایز نیست")+'</option>'
        for s in skus:
            body+='<option value="'+str(s["id"])+'"'+(" selected" if len(skus)==1 else "")+'>'
            body+=e(s["title"])+' / '+e(s["color"])+' · موجودی '+fmt(s["seller_stock"])+'</option>'
        body+='</select></div>'
    body+='</div>'
    body+='<div class="m2-fields" style="margin-top:14px">'
    body+='<div><label>پست دریافتی از مشتری (تومان)</label><input type="number" name="shipping" id="mold-daily-shipping" min="0" value="0" required></div>'
    body+='<div><label>توضیحات (اختیاری)</label><input name="notes" maxlength="350" placeholder="شماره سفارش یا جزئیات ارسال"></div></div>'
    body+='<div class="m2-finance-cards" style="margin-top:14px">'
    for title,element in (("جمع فروش","mold-daily-gross"),("جمع بهای خرید","mold-daily-cost"),("پست دریافتی","mold-daily-post"),("سود فروش شامل پست","mold-daily-profit")):
        body+='<div class="m2-card m2-finance-tile"><small>'+title+'</small><strong id="'+element+'" class="m2-finance-value">۰</strong><span class="m2-unit">تومان</span></div>'
    body+='</div>'
    body+='<details class="m2-card" style="margin-top:14px"><summary style="cursor:pointer">ثبت دریافتی مشتری همراه همین فروش (اختیاری)</summary>'
    body+='<div class="m2-fields" style="margin-top:12px">'
    body+='<div><label>مبلغ دریافت‌شده (تومان)</label><input name="initial_amount" type="number" min="0" value="0"></div>'
    body+='<div><label>دریافت وجه توسط</label><select name="destination"><option value="mine">به من</option><option value="mehr">مستقیم به مهر (تهاتر)</option></select></div>'
    body+='<div><label>تاریخ دریافت</label><input name="paid_on" type="date" value="'+e(selected)+'"></div>'
    body+='</div><p class="m2-hint">دریافت به من در صندوق قالب و دریافت به مهر فقط در حساب مهر منظور می‌شود. ثبت فاکتور فروش را دوباره در دریافتی‌ها وارد نکن.</p></details>'
    body+='<p class="m2-hint">پست این فرم، مبلغ دریافت‌شده از مشتری است و به کل فاکتور اضافه می‌شود. هزینه واقعی پست را فقط یک بار از پرداختی‌ها، گزینه «پست مشترک همه کسب‌وکارها» ثبت کن. خانه: کسر موجودی؛ کارخانه: ثبت بدهی خرید مهر.</p>'
    body+='<div style="margin-top:15px"><button id="mold-daily-submit" class="m2-btn" type="submit">ثبت فروش و محاسبه نهایی</button></div>'
    body+='</form></section>'
    body+=r'''<script>(function(){
       var form=document.getElementById("mold-daily-form");if(!form)return;
       // The Django ERP formats prices as e.g. "120٬000" before our form
       // receives the bubbling input event. Number("120٬000") is NaN.
       // Normalize both Arabic/Persian digits and thousands separators here.
       var moneyRaw=function(value){
          return String(value==null?"":value)
             .replace(/[۰-۹]/g,function(d){return String(d.charCodeAt(0)-1776);})
             .replace(/[٠-٩]/g,function(d){return String(d.charCodeAt(0)-1632);})
             .replace(/[٬,\s\u00a0]/g,"");
       };
       var num=function(key){
          var field=form.elements.namedItem(key);
          var v=Number(moneyRaw(field?field.value:""));
          return Number.isFinite(v)?Math.max(0,v):0;
       };
       var format=function(value){return Math.round(value).toLocaleString("fa-IR")};
       function update(){
          var gross=0,cost=0,count=0;
          ["small","medium","large"].forEach(function(key){
             var qty=num("qty_"+key),price=num("sale_"+key),purchase=num("purchase_"+key);
             var row=qty*price;
             count+=qty;gross+=row;cost+=qty*purchase;
             form.querySelector('[data-mold-row="'+key+'"]').textContent=format(row);
          });
          var shipping=num("shipping");
          ["gross","cost","post","profit"].forEach(function(key){
             var v=key==="gross"?gross+shipping:key==="cost"?cost:key==="post"?shipping:gross+shipping-cost;
             document.getElementById("mold-daily-"+key).textContent=format(v);
          });
          document.getElementById("mold-daily-home-skus").style.display=form.elements.origin.value==="home"?"":"none";
          form.elements.initial_amount.max=String(gross+shipping);
       }
       form.addEventListener("input",update);
       form.addEventListener("change",update);
       form.addEventListener("submit",function(event){
          var sum=0, count=0;
          ["small","medium","large"].forEach(function(key){
             var qty=num("qty_"+key);
             count+=qty;sum+=qty*num("sale_"+key);
             if(qty>0 && form.elements.origin.value==="home" && !form.elements["master_"+key].value){
                event.preventDefault();alert("برای ارسال از خانه، مدل و رنگ دقیق هر سایز را انتخاب کن.");
             }
          });
          if(count===0||sum===0||num("initial_amount")>sum+num("shipping")){
             event.preventDefault();alert("تعداد، قیمت‌ها و دریافتی را بررسی کن.");
          }
          if(!event.defaultPrevented)document.getElementById("mold-daily-submit").disabled=true;
       });
       update();
    })();</script>'''
    body+='<section class="m2-card m2-finance-section"><h3>فروش‌های ثبت‌شده این روز</h3>'
    if orders:
        body+='<div class="m2-table-scroll"><table class="m2-table"><thead><tr><th>فاکتور</th><th>مشتری</th><th>ارسال از</th><th>تعداد</th><th>فروش</th><th>بهای خرید</th><th>پست دریافتی</th><th>سود</th><th>دریافتی</th><th>مانده</th></tr></thead><tbody>'
        for order in orders:
            body+='<tr><td><a href="'+ROOT+'/invoices/'+str(order["invoice_id"])+'">#'+str(order["invoice_id"])+'</a></td>'
            body+='<td>'+e(order["customer"])+'</td><td>'+("خانه" if order["origin"]=="home" else "کارخانه")+'</td>'
            for key in ("units","gross","cost","post_received","profit","paid","balance"):
                body+='<td>'+fmt(order[key])+'</td>'
            body+='</tr>'
        body+='</tbody></table></div>'
    else:
        body+='<p class="m2-hint">در این روز هنوز فروش جدیدی از این فرم ثبت نشده؛ فاکتورهای قبلی در جمع روزانه بالای صفحه لحاظ شده‌اند.</p>'
    body+='</section>'
    body+='<p class="m2-hint"><a href="'+ROOT+'/invoices">فاکتورهای مشتریان و حساب مهر</a> · <a href="'+ROOT+'/finance/sales?channel=mold">گزارش جامع فروش قالب</a></p>'
    return page_with_style("فروش روزانه قالب",body)
