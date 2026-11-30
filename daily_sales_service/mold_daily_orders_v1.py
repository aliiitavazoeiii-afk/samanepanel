"""Daily multi-line mold orders use the existing authoritative customer invoices.

A quick daily entry is ONE dispatched invoice with small/medium/large lines,
optional customer receipt and a separate shipping-cost row. It is never
re-entered into marketplace sales. Atomic and idempotent across all side effects.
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
    sql="""SELECT d.invoice_id,d.shipping_toman,d.created_at,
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
        value["post_received"]=int(value["shipping_toman"])
        value["profit"]=int(value["gross"])-int(value["cost"])
        value["balance"]=int(value["gross"])-int(value["paid"])
        result.append(value)
    return result

def save_daily_order(conn,sale_date,origin,lines,shipping,request_key,
                     customer_name="",notes="",initial_amount=0,
                     destination="mine",paid_on=""):
    """Book exactly one invoice, stock/supplier movement and optional receipt.

    'home' deducts exact selected physical SKU(s); 'factory' creates exactly
    one Mehr purchase debt and never touches home stock. Shipping is recorded
    once in a distinct linked row, as customer shipping revenue, not a cost. Actual postage is a shared payment.
    """
    from .sister_invoices import create_invoice,dispatch_invoice,record_receipt
    day=valid_date(sale_date)
    if day>today():raise ImportErrorDetail("تاریخ فروش نمی‌تواند در آینده باشد.")
    if origin not in ("home","factory"):raise ImportErrorDetail("محل ارسال باید خانه یا کارخانه باشد.")
    customer_post=money(shipping or 0)
    amount=money(initial_amount or 0)
    if amount and destination not in ("mine","mehr"):
        raise ImportErrorDetail("دریافت پول فقط «به من» یا «به مهر» است.")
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
    if amount>total+customer_post:raise ImportErrorDetail("مبلغ دریافتی نمی‌تواند از جمع فاکتور شامل پست بیشتر باشد.")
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
        if amount:
            record_receipt(conn,iid,amount,destination,payment_day,
                           "mold-daily-receipt:"+key,manage_tx=False)
        conn.execute("""INSERT INTO sister_mold_daily_orders
                    (invoice_id,shipping_toman,request_key,created_at)
                    VALUES (?,?,?,?)""",(iid,customer_post,key,now()))
        conn.execute("COMMIT")
        return int(iid)
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
