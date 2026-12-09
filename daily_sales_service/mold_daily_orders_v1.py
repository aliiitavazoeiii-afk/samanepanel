"""Settled daily mold SALES: distinct from manually entered customer invoices.

Existing persisted invoice/line infrastructure remains the stock and revenue
authority for compatibility. The sister_mold_daily_orders tag marks a separate
daily-sale document, never a manual customer invoice. Every NEW daily sale
records one full customer receipt in the same atomic transaction. Historical
daily sales are NOT retroactively given invented receipts or supplier payments.
"""
from .engine import ImportErrorDetail,money
from .effective_costs import valid_date,today
from .master_engine import now

SIZES=(("کوچک","small"),("متوسط","medium"),("بزرگ","large"))
SCHEMA="""
CREATE TABLE IF NOT EXISTS sister_mold_daily_orders (
 invoice_id INTEGER PRIMARY KEY REFERENCES sister_invoices(id),
 shipping_toman INTEGER NOT NULL DEFAULT 0 CHECK(shipping_toman>=0),
 request_key TEXT NOT NULL UNIQUE,
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mold_daily_orders_created
 ON sister_mold_daily_orders(created_at);
"""

def ensure_schema(conn):
    conn.executescript(SCHEMA)

def order_history(conn,day=None,limit=200):
    sql="""SELECT d.invoice_id,d.shipping_toman,i.shipping_charge_toman AS post_received,d.created_at,
         i.invoice_date,i.origin,i.status,i.is_void,c.name AS customer,
         COALESCE((SELECT SUM(l.qty) FROM sister_invoice_lines l WHERE l.invoice_id=i.id),0) units,
         COALESCE((SELECT SUM(l.qty*l.sale_unit) FROM sister_invoice_lines l WHERE l.invoice_id=i.id),0)+i.shipping_charge_toman gross,
         COALESCE((SELECT SUM(l.qty*l.purchase_unit) FROM sister_invoice_lines l WHERE l.invoice_id=i.id),0) cost,
         COALESCE((SELECT SUM(r.amount) FROM sister_invoice_receipts r WHERE r.invoice_id=i.id),0) paid
         FROM sister_mold_daily_orders d
         JOIN sister_invoices i ON i.id=d.invoice_id
         JOIN sister_invoice_customers c ON c.id=i.customer_id
         WHERE i.is_void=0 AND i.status='dispatched'"""
    args=[]
    if day is not None:
        sql+=" AND i.invoice_date=?"
        args.append(valid_date(day))
    sql+=" ORDER BY i.invoice_date DESC,d.invoice_id DESC LIMIT ?"
    args.append(int(limit))
    result=[]
    for r in conn.execute(sql,args):
        value=dict(r)
        value["profit"]=int(value["gross"])-int(value["cost"])-int(value["shipping_toman"])
        value["balance"]=int(value["gross"])-int(value["paid"])
        result.append(value)
    return result

def save_daily_order(conn,sale_date,origin,lines,shipping,request_key,
                     customer_name="",notes="",initial_amount=0,
                     destination="mine",paid_on=""):
    """Book one settled daily sale, stock effect and full customer receipt.

    Backing invoice is an internal technical source document tagged as daily,
    excluded from manual customer-invoice pages. Actual supplier payments are
    NEVER inferred merely from settled customer sales: factory purchases
    retain their Mehr obligation until a real payment/offset is recorded.
    """
    from .sister_invoices import create_invoice,dispatch_invoice,record_receipt
    day=valid_date(sale_date)
    if day>today():raise ImportErrorDetail("تاریخ فروش نمی‌تواند در آینده باشد.")
    if origin not in ("home","factory"):raise ImportErrorDetail("محل ارسال باید خانه یا کارخانه باشد.")
    customer_post=money(shipping or 0)
    amount=money(initial_amount or 0)
    if destination not in ("mine","mehr"):
        raise ImportErrorDetail("مقصد دریافت فقط «به من» یا «به مهر» است.")
    name=str(customer_name or "").strip() or "مشتری فروش روزانه قالب"
    if len(name)>120:raise ImportErrorDetail("نام مشتری بیش از حد طولانی است.")
    if len(name)<2:raise ImportErrorDetail("نام مشتری معتبر نیست.")
    note=str(notes or "").strip()
    if len(note)>350:raise ImportErrorDetail("توضیحات بیش از ۳۵۰ حرف است.")
    key=str(request_key or "").strip()
    if not key or len(key)>100:raise ImportErrorDetail("شناسه ثبت سفارش معتبر نیست.")
    normalized={}
    total=0
    for size,short in SIZES:
        r=dict(lines.get(size) or {})
        qty=money(r.get("qty") or 0)
        cost=money(r.get("purchase") or 0)
        sale=money(r.get("sale") or 0)
        if qty>100000:raise ImportErrorDetail("تعداد قالب "+size+" بیش از حد مجاز است.")
        if qty and (cost<=0 or sale<=0):
            raise ImportErrorDetail("برای سایز "+size+" با تعداد مثبت، قیمت خرید و فروش هر عدد را وارد کن.")
        if qty and origin=="home":
            mid=r.get("master_id")
            if mid in (None,""):
                choices=list(conn.execute(
                    "SELECT id FROM master_products WHERE category='قالب' AND size=? AND active=1",
                    (size,)))
                if len(choices)!=1:
                    raise ImportErrorDetail("برای قالب "+size+"، مدل/رنگ دقیق انبار خانه را انتخاب کن.")
                mid=int(choices[0][0])
            r["master_id"]=mid
        else:
            r["master_id"]=None
        normalized[size]={"qty":qty,"purchase":cost,"sale":sale,
                          "master_id":r["master_id"]}
        total+=qty*sale
    if total<=0:raise ImportErrorDetail("حداقل یکی از سه سایز باید تعداد و قیمت فروش داشته باشد.")
    settled_total=total+customer_post
    if amount not in (0,settled_total):
        raise ImportErrorDetail("فروش روزانه تسویه‌شده است؛ مبلغ دریافتی باید برابر کل فروش شامل پست باشد.")
    if settled_total<=0:
        raise ImportErrorDetail("جمع فروش روزانه باید مثبت باشد.")
    payment_day=valid_date(paid_on or day)
    if payment_day>today():raise ImportErrorDetail("تاریخ دریافت نمی‌تواند در آینده باشد.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        prior=conn.execute("SELECT invoice_id FROM sister_mold_daily_orders WHERE request_key=?",(key,)).fetchone()
        if prior:
            conn.execute("COMMIT")
            return int(prior[0])
        iid=create_invoice(conn,name,"",day,origin,normalized,note,manage_tx=False,shipping_charge=customer_post)
        dispatch_invoice(conn,iid,manage_tx=False)
        # A daily sale means its CUSTOMER has already paid in full.
        # Never create a second receipt via the manual invoice page.
        record_receipt(conn,iid,settled_total,destination,payment_day,
                       "mold-daily-receipt:"+key,
                       notes="دریافت کامل خودکار فروش روزانه قالب",
                       manage_tx=False)
        conn.execute("""INSERT INTO sister_mold_daily_orders
                    (invoice_id,shipping_toman,request_key,created_at)
                    VALUES (?,?,?,?)""",(iid,0,key,now()))
        conn.execute("COMMIT")
        return int(iid)
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
