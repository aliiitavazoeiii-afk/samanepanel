"""Isolated sister-business financial subledger and unified daily sales.

Receivables are DERIVED from the authoritative sale tables, never double-posted.
A receipt reduces the platform receivable and increases the chosen cash/bank
account. Payments decrease that cash account; they are not sale expenses unless
recorded separately. Cost of goods reduces profit, NOT marketplace receivable.
All money is integer Toman. Legacy Darma/Dia financial DB is not accessed.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from .engine import ImportErrorDetail, money
from .effective_costs import valid_date,today
from .master_engine import now

PARTIES=(("digikala","دیجی‌کالا"),("basalam","باسلام"),
         ("site","سایت"),("mold","قالب‌ها"),("snap","اسنپ"))
PLATFORM_KEYS=("digikala","basalam","site","mold")

SCHEMA="""
CREATE TABLE IF NOT EXISTS sister_finance_parties (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 code TEXT NOT NULL UNIQUE,
 title TEXT NOT NULL UNIQUE,
 is_platform INTEGER NOT NULL DEFAULT 0,
 active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sister_finance_accounts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 title TEXT NOT NULL UNIQUE,
 opening_toman INTEGER NOT NULL DEFAULT 0,
 active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sister_finance_movements (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 kind TEXT NOT NULL CHECK(kind IN ('receipt','payment')),
 party_id INTEGER NOT NULL REFERENCES sister_finance_parties(id),
 account_id INTEGER NOT NULL REFERENCES sister_finance_accounts(id),
 movement_date TEXT NOT NULL,
 amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
 reference TEXT,
 note TEXT NOT NULL DEFAULT '',
 cancelled_at TEXT,
 created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sister_finance_ref
 ON sister_finance_movements(kind,party_id,reference)
 WHERE reference IS NOT NULL AND cancelled_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_sister_finance_movement_date
 ON sister_finance_movements(movement_date,kind);
"""

def ensure_finance_schema(conn):
    conn.executescript(SCHEMA)
    from .sister_outgoings import ensure_schema as ensure_outgoing_schema
    ensure_outgoing_schema(conn)
    from .sister_finance_bankless_v1 import ensure_schema as ensure_bankless_schema
    ensure_bankless_schema(conn)
    from .sister_business_cash_v1 import ensure_schema as ensure_business_cash_schema
    ensure_business_cash_schema(conn)
    for code,title in PARTIES:
        conn.execute("""INSERT OR IGNORE INTO sister_finance_parties
           (code,title,is_platform,created_at) VALUES(?,?,?,?)""",
           (code,title,1 if code in PLATFORM_KEYS else 0,now()))

def commission_for(channel,gross):
    """Known rules only: Basalam 15% total gross; others direct sales 0%.

    DigiKala is never computed here, as its authoritative sale rows already
    snapshot its own exact commission, processing and taxes.
    """
    amount=int(gross)
    if amount<0:raise ImportErrorDetail("مبلغ فروش نامعتبر است.")
    if channel=="basalam":
        return int((Decimal(amount)*Decimal("0.15")).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    if channel in ("site","mold"):return 0
    raise ImportErrorDetail("کارمزد این پلتفرم هنوز تعریف نشده است.")

def effective_fee(channel,gross,stored):
    return commission_for(channel,gross) if stored is None else int(stored)

def _day_bounds(from_date=None,to_date=None):
    start=valid_date(from_date) if from_date else None
    end=valid_date(to_date) if to_date else None
    if start and end and start>end:raise ImportErrorDetail("تاریخ شروع از پایان بزرگ‌تر است.")
    return start,end

BUSINESS_LABELS = {
    "شورت زنانه دیا": "دیا",
    "شورت زنانه دارما": "دارما",
    "زیرپوش دارما": "دارما",
    "بادیگارد": "بادیگارد",
    "قالب": "قالب",
}


def _business_for_category(category):
    return BUSINESS_LABELS.get(str(category or "").strip(), "نامشخص / نیازمند اتصال")


def _digikala_business(conn,variant_id,master_id):
    # Use physical component mappings, never guess from marketplace wording.
    categories={r[0] for r in conn.execute("""
      SELECT DISTINCT m.category FROM dk_variant_parts part
      JOIN master_products m ON m.id=part.master_id
      WHERE part.variant_id=?""",(variant_id,))}
    if not categories and master_id is not None:
        row=conn.execute("SELECT category FROM master_products WHERE id=?",(master_id,)).fetchone()
        if row is not None:
            categories.add(row[0])
    businesses={_business_for_category(value) for value in categories}
    if not businesses:
        return "نامشخص / نیازمند اتصال"
    if len(businesses)>1:
        return "پک ترکیبی / نیازمند تفکیک"
    return next(iter(businesses))


def sale_lines(conn,channel=None,from_date=None,to_date=None,limit=None,include_invoices=True):
    """All three sale sources, COGS snapshots intact, no mutable postings."""
    start,end=_day_bounds(from_date,to_date)
    if channel and channel not in PLATFORM_KEYS:raise ImportErrorDetail("پلتفرم نامعتبر است.")
    lines=[]
    if channel in (None,"digikala"):
        sql="""SELECT s.sale_date,s.source,s.variant_id,s.qty,s.price_toman,
                     s.fee_toman,s.cost_toman,p.title,p.category,p.master_id
               FROM sales s JOIN products p ON p.variant_id=s.variant_id WHERE 1=1"""
        args=[]
        if start:sql+=" AND s.sale_date>=?";args.append(start)
        if end:sql+=" AND s.sale_date<=?";args.append(end)
        for r in conn.execute(sql,args):
            r=dict(r)
            packs=int(r["qty"])
            gross=packs*int(r["price_toman"])
            fee=packs*int(r["fee_toman"])
            cost=packs*int(r["cost_toman"]) if r["cost_toman"] is not None else None
            pack_parts=conn.execute("SELECT COUNT(*) FROM dk_variant_parts WHERE variant_id=?",
                                    (r["variant_id"],)).fetchone()[0]
            lines.append({"source":"digikala","sale_id":str(r["variant_id"])+":"+r["sale_date"]+":"+r["source"],
                 "sale_date":r["sale_date"],"title":r["title"],"packs":packs,
                 "units":packs*max(1,int(pack_parts)),
                 "gross":gross,"fees":fee,"cogs":cost,
                 "net":gross-fee,"profit":gross-fee-cost if cost is not None else None,
                 "kind":"digikala","category":r["category"],
                 "business":_digikala_business(conn,r["variant_id"],r["master_id"])})
    for source,table,query in (
       ("v3","platform_sales","""SELECT s.id,s.channel,s.sale_date,s.packs,s.units,
                              s.gross_toman,s.cogs_toman,s.commission_toman,l.title,m.category
                              FROM platform_sales s JOIN platform_listings l ON l.id=s.listing_id
                              JOIN master_products m ON m.id=l.master_id"""),
       ("v4","platform_bundle_sales","""SELECT s.id,s.channel,s.sale_date,s.packs,s.units,
                              s.gross_toman,s.cogs_toman,s.commission_toman,b.title || ' / ' || v.size AS title,b.category
                              FROM platform_bundle_sales s
                              JOIN platform_bundle_variants v ON v.id=s.variant_id
                              JOIN platform_bundle_models b ON b.id=v.bundle_id""")):
        sql=query+" WHERE 1=1";args=[]
        if channel and channel!="digikala":sql+=" AND s.channel=?";args.append(channel)
        elif channel=="digikala":continue
        if start:sql+=" AND s.sale_date>=?";args.append(start)
        if end:sql+=" AND s.sale_date<=?";args.append(end)
        for row in conn.execute(sql,args):
            r=dict(row)
            gross=int(r["gross_toman"])
            fees=effective_fee(r["channel"],gross,r["commission_toman"])
            cost=int(r["cogs_toman"]) if r["cogs_toman"] is not None else None
            lines.append({"source":r["channel"],"sale_id":source+":"+str(r["id"]),
                 "sale_date":r["sale_date"],"title":r["title"],"packs":int(r["packs"]),
                 "units":int(r["units"]),"gross":gross,"fees":fees,"cogs":cost,
                 "net":gross-fees,"profit":gross-fees-cost if cost is not None else None,
                 "kind":source,"category":r["category"],
                 "business":_business_for_category(r["category"])})
    # Manually reconciled historical DIA DigiKala sales are period totals.
    # Their stock was already physically reconciled: reporting these rows does
    # NOT create marketplace sales rows or deduct inventory a second time.
    if channel in (None,"digikala") and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dia_aban_manual_backfill'"
    ).fetchone():
        sql="""SELECT * FROM dia_aban_manual_backfill WHERE 1=1"""
        args=[]
        if start:sql+=" AND sale_date>=?";args.append(start)
        if end:sql+=" AND sale_date<=?";args.append(end)
        for r in conn.execute(sql,args):
            r=dict(r)
            packs=int(r["packs"])
            price=int(r["unit_price_toman"])
            fee=int(r["unit_fee_toman"])
            cost=r["unit_cost_toman"]
            title=r["title"]
            lines.append({
                "source":"digikala",
                "sale_id":"dia-manual:"+r["batch_key"]+":"+r["row_key"],
                "sale_date":r["sale_date"],"title":title,
                "packs":packs,"units":int(r["units"]),
                "gross":packs*price,"fees":packs*fee,
                "cogs":packs*int(cost) if cost is not None else None,
                "net":packs*(price-fee),
                "profit":packs*(price-fee-int(cost)) if cost is not None else None,
                "kind":"digikala-manual-aggregate" if not r["is_exact_day"] else "digikala-manual-day",
                "category":"شورت زنانه دیا","business":"دیا",
            })
    if include_invoices and channel in (None,"mold"):
        # One recognized sale per dispatched invoice; drafts are not revenue.
        sql="""SELECT i.id,i.invoice_date,c.name,
           COALESCE(SUM(l.qty),0) AS units,
           COALESCE(SUM(l.qty*l.sale_unit),0)+i.shipping_charge_toman AS gross,
           COALESCE(SUM(l.qty*l.purchase_unit),0) AS cogs,
           i.shipping_charge_toman AS shipping_income,
           COALESCE((SELECT d.shipping_toman FROM sister_mold_daily_orders d
                     WHERE d.invoice_id=i.id),0) AS shipping
           FROM sister_invoices i
           JOIN sister_invoice_customers c ON c.id=i.customer_id
           JOIN sister_invoice_lines l ON l.invoice_id=i.id
           WHERE i.status='dispatched' AND i.is_void=0"""
        args=[]
        if start:sql+=" AND i.invoice_date>=?";args.append(start)
        if end:sql+=" AND i.invoice_date<=?";args.append(end)
        sql+=" GROUP BY i.id,i.invoice_date,c.name"
        for r in conn.execute(sql,args):
            gross,cost=int(r["gross"]),int(r["cogs"])
            shipping=int(r["shipping"])
            shipping_income=int(r["shipping_income"])
            lines.append({"source":"mold","sale_id":"invoice:"+str(r["id"]),
                 "sale_date":r["invoice_date"],"title":"فاکتور #"+str(r["id"])+" · "+r["name"],
                 "packs":1,"units":int(r["units"]),"gross":gross,"fees":0,
                 "cogs":cost,"shipping":shipping,"shipping_income":shipping_income,
                 "net":gross,"profit":gross-cost-shipping,
                 "kind":"invoice","category":"قالب","business":"قالب"})
    lines.sort(key=lambda x:(x["sale_date"],x["sale_id"]),reverse=True)
    return lines[:int(limit)] if limit is not None else lines

def sales_report(conn,channel=None,from_date=None,to_date=None,limit=100,include_invoices=True):
    lines=sale_lines(conn,channel,from_date,to_date,include_invoices=include_invoices)
    total={"orders":len(lines),"packs":sum(r["packs"] for r in lines),
           "units":sum(r["units"] for r in lines),
           "gross":sum(r["gross"] for r in lines),
           "fees":sum(r["fees"] for r in lines),
           "net":sum(r["net"] for r in lines),
           "cogs_known":sum((r["cogs"] or 0) for r in lines),
           "shipping":sum(int(r.get("shipping") or 0) for r in lines),
           "shipping_income":sum(int(r.get("shipping_income") or 0) for r in lines),
           "unknown_cost_lines":sum(1 for r in lines if r["cogs"] is None),
           "profit":None,"lines":lines[:limit]}
    if total["unknown_cost_lines"]==0:total["profit"]=total["net"]-total["cogs_known"]-total["shipping"]
    mold=[r for r in lines if "قالب" in str(r.get("category") or "")]
    total["mold_orders"]=len(mold)
    total["mold_gross"]=sum(r["gross"] for r in mold)
    total["mold_net"]=sum(r["net"] for r in mold)
    total["mold_cogs_known"]=sum(r["cogs"] or 0 for r in mold)
    total["mold_shipping"]=sum(int(r.get("shipping") or 0) for r in mold)
    total["mold_shipping_income"]=sum(int(r.get("shipping_income") or 0) for r in mold)
    total["mold_unknown_cost_lines"]=sum(r["cogs"] is None for r in mold)
    total["mold_profit"]=(total["mold_net"]-total["mold_cogs_known"]-total["mold_shipping"]
                          if total["mold_unknown_cost_lines"]==0 else None)
    total["mold_invoice_count"]=sum(r["kind"]=="invoice" for r in mold)
    return total

def business_sales_report(conn,channel=None,from_date=None,to_date=None):
    """Actual sales only, grouped by catalog business; receipts are excluded."""
    result={}
    for line in sale_lines(conn,channel,from_date,to_date,include_invoices=True):
        business=line.get("business") or _business_for_category(line["category"])
        item=result.setdefault(business,{
            "business":business,"orders":0,"packs":0,"units":0,
            "gross":0,"fees":0,"net":0,"cogs_known":0,"shipping":0,"shipping_income":0,
            "unknown_cost_lines":0,"profit":None,"channels":{}
        })
        # DigiKala daily imports aggregate by variant+date; these are sale
        # rows, NOT verified customer order IDs. Keep historical 'orders'
        # for compatibility, expose the correct per-channel row counts.
        key="invoice" if line["kind"]=="invoice" else str(line["source"])
        ch=item["channels"].setdefault(key,{
            "sale_rows":0,"units":0,"gross":0,"fees":0,"cogs_known":0,
            "shipping":0,"unknown_cost_lines":0,"profit":None
        })
        ch["sale_rows"]+=1
        ch["units"]+=int(line["units"])
        ch["gross"]+=int(line["gross"])
        ch["fees"]+=int(line["fees"])
        ch["shipping"]+=int(line.get("shipping") or 0)
        if line["cogs"] is None:ch["unknown_cost_lines"]+=1
        else:ch["cogs_known"]+=int(line["cogs"])
        item["orders"]+=1
        item["packs"]+=int(line["packs"])
        item["units"]+=int(line["units"])
        item["gross"]+=int(line["gross"])
        item["fees"]+=int(line["fees"])
        item["net"]+=int(line["net"])
        item["shipping"]+=int(line.get("shipping") or 0)
        item["shipping_income"]+=int(line.get("shipping_income") or 0)
        if line["cogs"] is None:
            item["unknown_cost_lines"]+=1
        else:
            item["cogs_known"]+=int(line["cogs"])
    for item in result.values():
        if not item["unknown_cost_lines"]:
            item["profit"]=item["net"]-item["cogs_known"]-item["shipping"]
        for channel in item["channels"].values():
            if not channel["unknown_cost_lines"]:
                channel["profit"]=(channel["gross"]-channel["fees"]-
                                   channel["cogs_known"]-channel["shipping"])
    return sorted(result.values(),key=lambda item:(-item["gross"],item["business"]))


def parties(conn):
    return [dict(x) for x in conn.execute(
        "SELECT * FROM sister_finance_parties WHERE active=1 ORDER BY is_platform DESC,id")]

def accounts(conn):
    sql="""SELECT a.*,COALESCE(SUM(CASE WHEN m.id IS NULL THEN 0
              WHEN m.kind='receipt' THEN m.amount_toman
              ELSE -m.amount_toman END),0) AS movement_toman
           FROM sister_finance_accounts a
           LEFT JOIN sister_finance_movements m ON m.account_id=a.id AND m.cancelled_at IS NULL
           GROUP BY a.id ORDER BY a.id"""
    result=[dict(x) for x in conn.execute(sql)]
    for x in result:x["balance"]=int(x["opening_toman"])+int(x["movement_toman"])
    return result

def add_party(conn,title):
    name=str(title or "").strip()
    if len(name)<2 or len(name)>100:raise ImportErrorDetail("نام طرف حساب باید بین ۲ تا ۱۰۰ کاراکتر باشد.")
    if name in {p[1] for p in PARTIES}:raise ImportErrorDetail("این پلتفرم از قبل تعریف شده است.")
    import uuid
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM sister_finance_parties WHERE title=?",(name,)).fetchone():
            raise ImportErrorDetail("این طرف حساب قبلاً تعریف شده است.")
        row=conn.execute("""INSERT INTO sister_finance_parties
           (code,title,is_platform,created_at) VALUES(?,?,0,?)""",
           ("person-"+uuid.uuid4().hex[:16],name,now()))
        conn.execute("COMMIT");return int(row.lastrowid)
    except Exception:
        conn.execute("ROLLBACK");raise

def add_account(conn,title,opening="0"):
    name=str(title or "").strip()
    if len(name)<2 or len(name)>100:raise ImportErrorDetail("نام حساب نامعتبر است.")
    amount=money(opening)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM sister_finance_accounts WHERE title=?",(name,)).fetchone():
            raise ImportErrorDetail("این حساب قبلاً ثبت شده است.")
        row=conn.execute("""INSERT INTO sister_finance_accounts(title,opening_toman,created_at)
            VALUES(?,?,?)""",(name,amount,now()))
        conn.execute("COMMIT");return int(row.lastrowid)
    except Exception:
        conn.execute("ROLLBACK");raise

def movements(conn,kind=None,limit=150):
    sql="""SELECT m.*,p.title party_title,p.code party_code,
                a.title account_title
        FROM sister_finance_movements m
        JOIN sister_finance_parties p ON p.id=m.party_id
        JOIN sister_finance_accounts a ON a.id=m.account_id WHERE 1=1"""
    args=[]
    if kind:
        if kind not in ("receipt","payment"):raise ImportErrorDetail("نوع گردش معتبر نیست.")
        sql+=" AND m.kind=?";args.append(kind)
    sql+=" ORDER BY m.id DESC LIMIT ?";args.append(limit)
    return [dict(x) for x in conn.execute(sql,args)]

def register_movement(conn,kind,party_id,account_id,amount,movement_date,reference="",note=""):
    if kind not in ("receipt","payment"):raise ImportErrorDetail("نوع دریافت یا پرداخت نامعتبر است.")
    val=money(amount)
    if val<=0:raise ImportErrorDetail("مبلغ باید بزرگ‌تر از صفر باشد.")
    date_key=valid_date(movement_date)
    if date_key>today():raise ImportErrorDetail("ثبت دریافت یا پرداخت در آینده مجاز نیست.")
    note=str(note or "").strip()
    ref=str(reference or "").strip() or None
    if len(note)>500 or (ref and len(ref)>100):raise ImportErrorDetail("شرح یا شماره پیگیری خیلی طولانی است.")
    try:pid=int(party_id);aid=int(account_id)
    except (TypeError,ValueError):raise ImportErrorDetail("حساب یا طرف حساب انتخاب‌شده معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        person=conn.execute("SELECT * FROM sister_finance_parties WHERE id=? AND active=1",(pid,)).fetchone()
        bank=conn.execute("SELECT * FROM sister_finance_accounts WHERE id=? AND active=1",(aid,)).fetchone()
        if person is None or bank is None:raise ImportErrorDetail("طرف حساب یا حساب بانکی معتبر نیست.")
        if ref and conn.execute("""SELECT id FROM sister_finance_movements
            WHERE kind=? AND party_id=? AND reference=? AND cancelled_at IS NULL""",
            (kind,pid,ref)).fetchone():
            raise ImportErrorDetail("شماره پیگیری تکراری است؛ گردش دوباره ثبت نشد.")
        row=conn.execute("""INSERT INTO sister_finance_movements
          (kind,party_id,account_id,movement_date,amount_toman,reference,note,created_at)
          VALUES(?,?,?,?,?,?,?,?)""",(kind,pid,aid,date_key,val,ref,note,now()))
        conn.execute("COMMIT")
        return int(row.lastrowid)
    except Exception:
        conn.execute("ROLLBACK");raise

def cancel_movement(conn,identifier):
    try:mid=int(identifier)
    except (TypeError,ValueError):raise ImportErrorDetail("شناسه تراکنش معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        linked=conn.execute("SELECT reference FROM sister_finance_movements WHERE id=? AND cancelled_at IS NULL",(mid,)).fetchone()
        if linked is not None and str(linked["reference"] or "").startswith(("invoice-receipt:","receive-mehr:", "mehr-settlement:","supplier-purchase-payment:")):
            raise ImportErrorDetail("این گردش به فاکتور یا حساب مه هر متصل است؛ ابطال جداگانه باعث مغایرت می‌شود.")
        # Supplier settlement cash movements end with ':bank' and are paired with a Mehr ledger entry.
        if linked is not None and str(linked["reference"] or "").endswith(":bank"):
            pair=str(linked["reference"])[:-5]
            if conn.execute("SELECT 1 FROM sister_mehr_ledger WHERE reference=?",(pair,)).fetchone():
                raise ImportErrorDetail("این گردش به تسویه مه هر متصل است؛ ابطال جداگانه مجاز نیست.")
        row=conn.execute("""UPDATE sister_finance_movements
          SET cancelled_at=? WHERE id=? AND cancelled_at IS NULL""",(now(),mid))
        if not row.rowcount:raise ImportErrorDetail("تراکنش پیدا نشد یا قبلاً ابطال شده است.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK");raise

def platform_balances(conn):
    # Platform payouts must never include direct customer invoices.
    due={key:sales_report(conn,key,include_invoices=False)["net"] for key in PLATFORM_KEYS}
    receipts={r["code"]:int(r["amount"])
              for r in conn.execute("""SELECT p.code,SUM(m.amount_toman) amount
               FROM sister_finance_movements m
               JOIN sister_finance_parties p ON p.id=m.party_id
               WHERE m.cancelled_at IS NULL AND m.kind='receipt'
               GROUP BY p.code""")}
    from .sister_finance_bankless_v1 import received_by_platform
    for code,amount in received_by_platform(conn).items():
        receipts[code]=receipts.get(code,0)+amount
    balances={}
    for code,title in PARTIES:
        if code not in PLATFORM_KEYS:continue
        earned=due[code];settled=receipts.get(code,0)
        balances[code]={"code":code,"title":title,
                         "sales_net":earned,"received":settled,
                         "outstanding":earned-settled}
    return balances

def invoice_claims(conn):
    """Only manually entered invoices become manual customer receivables.

    Older daily mold sales are reconciled in their own history, never
    automatically transformed into new receipts or fabricated settlements.
    """
    items=conn.execute("""SELECT i.status,
      COALESCE((SELECT SUM(l.qty*l.sale_unit) FROM sister_invoice_lines l
         WHERE l.invoice_id=i.id),0)+i.shipping_charge_toman AS gross,
      COALESCE((SELECT SUM(p.amount) FROM sister_invoice_receipts p
         WHERE p.invoice_id=i.id),0) AS paid
      FROM sister_invoices i
      WHERE i.is_void=0 AND NOT EXISTS (
        SELECT 1 FROM sister_mold_daily_orders d WHERE d.invoice_id=i.id
      )""")
    owed=advances=overpayments=0
    for r in items:
        if r["status"]=="dispatched":
            difference=int(r["gross"])-int(r["paid"])
            owed+=max(0,difference)
            overpayments+=max(0,-difference)
        else:
            advances+=int(r["paid"])
    # Excess customer receipts are a separate customer credit,
    # not negative receivables or additional earned profit.
    return {"customer_receivable":owed,
            "customer_advances":advances,
            "customer_overpayments":overpayments}


def overview(conn):
    from .sister_finance_bankless_v1 import received_total
    by_platform=platform_balances(conn)
    cash=accounts(conn)
    total_due=sum(r["outstanding"] for r in by_platform.values())
    all_sales=sales_report(conn)
    from .sister_invoices import mehr_balance
    from .sister_purchases import suppliers
    mehr=mehr_balance(conn)
    claims=invoice_claims(conn)
    other_suppliers=sum(x["due"] for x in suppliers(conn))
    # Keep historical gross ledger amounts for audit/Mehr detail, but finance
    # claim/liability totals include only the SINGLE net exposure to Mehr.
    mehr_net_receivable=max(0,int(mehr["net"]))
    mehr_net_payable=max(0,-int(mehr["net"]))
    return {"platforms":by_platform,"accounts":cash,
            "invoice_receivable":claims["customer_receivable"],
            "customer_advances":claims["customer_advances"],
            "customer_overpayments":claims["customer_overpayments"],
            "mehr_receivable":mehr["credit"],
            "mehr_payable":mehr["debt"],
            "mehr_net_receivable":mehr_net_receivable,
            "mehr_net_payable":mehr_net_payable,
            "supplier_payable":other_suppliers,
            "total_receivables_including_mehr":total_due+claims["customer_receivable"]+mehr_net_receivable,
            "total_liabilities_recorded":mehr_net_payable+other_suppliers+claims["customer_advances"]+claims["customer_overpayments"],
            "total_receivable":total_due,
            "cash_balance":sum(x["balance"] for x in cash),
            "sales":{k:v for k,v in all_sales.items() if k!="lines"},
            "receipts":sum(r["amount_toman"] for r in movements(conn,"receipt",100000)
                           if not r["cancelled_at"]) +
                           received_total(conn),
            "payments":sum(r["amount_toman"] for r in movements(conn,"payment",100000)
                           if not r["cancelled_at"])}

