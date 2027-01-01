"""Business-labelled cash subledgers, without guessing legacy allocations.

Cash balance is NOT sales/profit or platform receivables. Business cash is
derived only from (1) tagged, actually received platform payouts, (2) tagged
cash expenses, (3) cash-only funding/owner withdrawals, (4) existing mold
invoice receipts paid to the owner and actual Mehr cash settlements.

Opening is end-of-day cash on the date entered. Transactions after that date
are added. "Available to owner" is reported only after both opening and
reserved working-capital/liability amount are explicitly set.

Never duplicates bank movements; does not book sales, stock or supplier COGS.
"""
from .engine import ImportErrorDetail,money
from .effective_costs import valid_date,today
from .master_engine import now

BUSINESSES=(("dia","دیا"),("darma","دارما"),
            ("bodyguard","بادیگارد"),("mold","قالب / نوبنیان"))
BUSINESS_NAMES=dict(BUSINESSES)
CASH_IN_TYPES=(("owner_capital","آورده مالک"),("refund","برگشت وجه"),
               ("other","سایر دریافت غیر از فروش"))
OPERATIONS=(("deposit","دریافت نقدی متفرقه"),("withdrawal","برداشت مالک"))
SCHEMA="""
CREATE TABLE IF NOT EXISTS sister_business_cash_operations (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_code TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('deposit','withdrawal')),
 purpose TEXT NOT NULL,
 amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
 movement_date TEXT NOT NULL,
 note TEXT NOT NULL DEFAULT '',
 reference TEXT,
 request_key TEXT NOT NULL UNIQUE,
 cancelled_at TEXT,
 created_at TEXT NOT NULL,
 CHECK(business_code IN ('dia','darma','bodyguard','mold'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_business_cash_operation_reference
 ON sister_business_cash_operations(business_code,kind,reference)
 WHERE reference IS NOT NULL AND cancelled_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_business_cash_operation_date
 ON sister_business_cash_operations(business_code,movement_date);
CREATE TABLE IF NOT EXISTS sister_business_cash_settings (
 business_code TEXT PRIMARY KEY CHECK(business_code IN ('dia','darma','bodyguard','mold')),
 opening_date TEXT NOT NULL,
 opening_toman INTEGER NOT NULL CHECK(opening_toman>=0),
 reserve_toman INTEGER CHECK(reserve_toman IS NULL OR reserve_toman>=0),
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sister_business_cash_reclassification_audit (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source TEXT NOT NULL CHECK(source IN ('receipt','outgoing')),
 source_id INTEGER NOT NULL,
 previous_business TEXT,
 assigned_business TEXT NOT NULL,
 request_key TEXT NOT NULL UNIQUE,
 created_at TEXT NOT NULL,
 UNIQUE(source,source_id)
);
CREATE TABLE IF NOT EXISTS sister_business_cash_setting_audit (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_code TEXT NOT NULL,
 old_json TEXT,
 new_json TEXT NOT NULL,
 request_key TEXT NOT NULL UNIQUE,
 created_at TEXT NOT NULL
);
"""

def ensure_schema(conn):
    conn.executescript(SCHEMA)
    for table in ("sister_unallocated_receipts","sister_manual_outgoings"):
        columns={x["name"] for x in conn.execute("PRAGMA table_info("+table+")")}
        if "business_code" not in columns:
            conn.execute("ALTER TABLE "+table+" ADD COLUMN business_code TEXT")

def validate_business(code):
    value=str(code or "").strip()
    if value not in BUSINESS_NAMES:
        raise ImportErrorDetail("ابتدا یکی از کسب‌وکارهای دیا، دارما، بادیگارد یا قالب را انتخاب کن.")
    return value

def _clean(value,maxlen):
    value=str(value or "").strip()
    if len(value)>maxlen:raise ImportErrorDetail("طول متن یا شماره پیگیری بیش از حد مجاز است.")
    return value

def _day(value):
    day=valid_date(value)
    if day>today():raise ImportErrorDetail("تاریخ آینده مجاز نیست.")
    return day

def _rows(conn,code,opening_date=None,until=None):
    """Yield (date, signed_amount, purpose, source_id) one time per real cash flow."""
    cut=opening_date or "0001-01-01"
    top=until or today()
    # New bankless platform receipts explicitly labelled by business.
    for r in conn.execute("""SELECT id,movement_date,amount_toman FROM
       sister_unallocated_receipts WHERE business_code=?
       AND cancelled_at IS NULL AND movement_date>? AND movement_date<=?""",
       (code,cut,top)):
        yield (r["movement_date"],int(r["amount_toman"]),"واریزی پلتفرم","platform:"+str(r["id"]))
    # Auto-allocated DigiKala payouts: one receipt, one proportional share
    # per business, never counted again via a single-business receipt code.
    for r in conn.execute("""SELECT r.id,r.movement_date,a.amount_toman
        FROM sister_platform_receipt_allocations a
        JOIN sister_unallocated_receipts r ON r.id=a.receipt_id
        WHERE a.business_code=? AND r.cancelled_at IS NULL
          AND r.movement_date>? AND r.movement_date<=?""",(code,cut,top)):
        if int(r["amount_toman"])>0:
            yield (r["movement_date"],int(r["amount_toman"]),
                   "دریافتی دیجی‌کالا طبق سهم فروش دوره",
                   "auto-platform:"+str(r["id"])+":"+code)
    # Operating costs and supplier settlements: one outgoing document, one
    # cash movement. These must NOT be re-subtracted from profit as COGS.
    for r in conn.execute("""SELECT id,kind,category,paid_on,amount_toman FROM
       sister_manual_outgoings WHERE business_code=?
       AND cancelled_at IS NULL AND paid_on>? AND paid_on<=?""",
       (code,cut,top)):
        yield (r["paid_on"],-int(r["amount_toman"]),
               "هزینه جاری" if r["kind"]=="expense" else "تسویه تأمین‌کننده",
               "outgoing:"+str(r["id"]))
    # Shared three-business expenses are one outgoing with three exact
    # allocated portions. Historical shared postage remains unallocated.
    for r in conn.execute("""SELECT o.id,o.paid_on,a.amount_toman
       FROM sister_outgoing_split_allocations a
       JOIN sister_manual_outgoings o ON o.id=a.outgoing_id
       WHERE a.business_code=? AND o.kind='expense'
         AND o.cancelled_at IS NULL AND o.paid_on>? AND o.paid_on<=?""",
       (code,cut,top)):
        if int(r["amount_toman"])>0:
            yield (r["paid_on"],-int(r["amount_toman"]),
                   "سهم هزینه جاری سه کسب‌وکار","shared-expense:"+str(r["id"])+":"+code)
    for r in conn.execute("""SELECT * FROM sister_business_cash_operations
       WHERE business_code=? AND cancelled_at IS NULL
       AND movement_date>? AND movement_date<=?""",(code,cut,top)):
        signed=int(r["amount_toman"])*(1 if r["kind"]=="deposit" else -1)
        yield (r["movement_date"],signed,
               "آورده / برگشت وجه" if r["kind"]=="deposit" else "برداشت مالک",
               "manual:"+str(r["id"]))
    if code=="mold":
        # Preserve historical per-invoice postage actually booked as a cost.
        # NEW orders set shipping_toman=0: their customer postage is recorded
        # separately on the invoice, and real post expense in shared outgoings.
        for r in conn.execute("""SELECT d.invoice_id,i.invoice_date,d.shipping_toman
          FROM sister_mold_daily_orders d
          JOIN sister_invoices i ON i.id=d.invoice_id
          WHERE i.is_void=0 AND i.status='dispatched'
            AND d.shipping_toman>0 AND i.invoice_date>? AND i.invoice_date<=?""",
            (cut,top)):
            yield (r["invoice_date"],-int(r["shipping_toman"]),
                   "هزینه پست سفارش قدیمی قالب","mold-shipping:"+str(r["invoice_id"]))
        # Cash actually received by owner for mold invoices. Invoice payments
        # to Mehr are never counted as owner cash. The linked legacy bank
        # movement is not counted again.
        for r in conn.execute("""SELECT r.id,r.paid_on,r.amount FROM sister_invoice_receipts r
             JOIN sister_invoices i ON i.id=r.invoice_id
             WHERE i.is_void=0 AND r.destination='mine'
               AND r.paid_on>? AND r.paid_on<=?""",(cut,top)):
            yield (r["paid_on"],int(r["amount"]),"دریافت فاکتور قالب",
                   "invoice-receipt:"+str(r["id"]))
        # Physical Mehr cash settlements are already registered in a separate
        # trusted ledger; offset is not cash and must be excluded.
        for r in conn.execute("""SELECT id,kind,occurred_on,debt_delta,credit_delta
          FROM sister_mehr_ledger
          WHERE kind IN ('paid_to_mehr','received_from_mehr')
            AND occurred_on>? AND occurred_on<=?""",(cut,top)):
            # paid_to_mehr is a negative debt delta and actual outflow;
            # received_from_mehr is negative credit delta, an actual inflow.
            signed=(int(r["debt_delta"]) if r["kind"]=="paid_to_mehr"
                    else -int(r["credit_delta"]))
            if signed:
                yield (r["occurred_on"],signed,
                       "پرداخت به مهر" if signed<0 else "دریافت از مهر",
                       "mehr-ledger:"+str(r["id"]))

def business_snapshot(conn,as_of=None):
    until=_day(as_of or today())
    settings={r["business_code"]:dict(r) for r in
              conn.execute("SELECT * FROM sister_business_cash_settings")}
    result=[]
    for code,label in BUSINESSES:
        item=settings.get(code)
        opening_day=item["opening_date"] if item else None
        if opening_day and opening_day>until:
            # Before the explicitly entered opening date, the book balance
            # is unverified; don't infer earlier cash from the new opening.
            opening_day=None
            item=None
        events=list(_rows(conn,code,opening_day,until))
        total_in=sum(amount for _,amount,_,_ in events if amount>0)
        total_out=-sum(amount for _,amount,_,_ in events if amount<0)
        flow=total_in-total_out
        cash=int(item["opening_toman"])+flow if item else None
        reserve=int(item["reserve_toman"]) if item and item["reserve_toman"] is not None else None
        # Reserve cannot be treated as automatic settlement of creditor debt.
        available=max(0,cash-reserve) if cash is not None and reserve is not None else None
        result.append({"code":code,"label":label,"opening_date":opening_day,
          "opening_toman":int(item["opening_toman"]) if item else None,
          "reserve_toman":reserve,
          "inflow":total_in,"outflow":total_out,"known_net":flow,
          "cash_toman":cash,"available_toman":available,"count":len(events)})
    return result

def unallocated_summary(conn):
    """Never guess an old platform payout or operating cost's business."""
    r=conn.execute("""SELECT COUNT(*),COALESCE(SUM(amount_toman),0)
        FROM sister_unallocated_receipts
        WHERE (business_code IS NULL OR business_code='all_businesses')
          AND cancelled_at IS NULL""").fetchone()
    out=conn.execute("""SELECT COUNT(*),COALESCE(SUM(amount_toman),0)
        FROM sister_manual_outgoings WHERE business_code IS NULL
          AND NOT (kind='expense' AND category='post' AND item_description LIKE '[مشترک]%')
          AND NOT EXISTS (SELECT 1 FROM sister_outgoing_split_allocations a WHERE a.outgoing_id=sister_manual_outgoings.id)
          AND cancelled_at IS NULL""").fetchone()
    return {"receipts_count":int(r[0]),"receipts_toman":int(r[1]),
            "outgoings_count":int(out[0]),"outgoings_toman":int(out[1])}

def operations_history(conn,limit=120):
    return [dict(r) for r in conn.execute("""SELECT * FROM sister_business_cash_operations
       ORDER BY id DESC LIMIT ?""",(int(limit),))]

def record_cash_operation(conn,business_code,kind,purpose,amount,movement_date,
                          request_key,note="",reference=""):
    code=validate_business(business_code)
    if kind not in ("deposit","withdrawal"):
        raise ImportErrorDetail("نوع گردش نقدی نامعتبر است.")
    if kind=="deposit" and purpose not in dict(CASH_IN_TYPES):
        raise ImportErrorDetail("دلیل دریافت متفرقه معتبر نیست.")
    if kind=="withdrawal" and purpose!="owner":
        raise ImportErrorDetail("برداشت شخصی باید به نام مالک ثبت شود.")
    value=money(amount)
    if value<=0:raise ImportErrorDetail("مبلغ باید مثبت باشد.")
    day=_day(movement_date)
    key=_clean(request_key,100)
    ref=_clean(reference,100) or None
    desc=_clean(note,500)
    if not key:raise ImportErrorDetail("شناسه ثبت لازم است.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM sister_business_cash_operations WHERE request_key=?",(key,)).fetchone():
            raise ImportErrorDetail("این دریافت یا برداشت قبلاً ثبت شده است.")
        if ref and conn.execute("""SELECT 1 FROM sister_business_cash_operations
             WHERE business_code=? AND kind=? AND reference=? AND cancelled_at IS NULL""",
             (code,kind,ref)).fetchone():
            raise ImportErrorDetail("شماره پیگیری در این صندوق تکراری است.")
        if kind=="withdrawal":
            position=next(x for x in business_snapshot(conn)
                          if x["code"]==code)
            if position["available_toman"] is None:
                raise ImportErrorDetail("برای برداشت، ابتدا مانده افتتاحیه و ذخیره تعهدات صندوق را ثبت کن.")
            if position["available_toman"]<value:
                raise ImportErrorDetail("برداشت بیشتر از مبلغ قابل برداشت تأییدشده است.")
            if position["opening_date"] and day<=position["opening_date"]:
                raise ImportErrorDetail("تاریخ برداشت باید بعد از تاریخ مانده افتتاحیه باشد.")
        cur=conn.execute("""INSERT INTO sister_business_cash_operations
          (business_code,kind,purpose,amount_toman,movement_date,note,reference,request_key,created_at)
          VALUES (?,?,?,?,?,?,?,?,?)""",
          (code,kind,purpose,value,day,desc,ref,key,now()))
        conn.execute("COMMIT")
        return int(cur.lastrowid)
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise

def cancel_cash_operation(conn,identifier):
    try:iid=int(identifier)
    except (ValueError,TypeError):raise ImportErrorDetail("شناسه گردش معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        old=conn.execute("""SELECT * FROM sister_business_cash_operations
            WHERE id=? AND cancelled_at IS NULL""",(iid,)).fetchone()
        if not old:raise ImportErrorDetail("سند وجود ندارد یا قبلاً ابطال شده.")
        # Cancelling an earlier owner contribution can produce a negative
        # business cash position. Refuse destructive reversals of credits if
        # the opening has already been reconciled and spent.
        if old["kind"]=="deposit":
            cash=next(x for x in business_snapshot(conn)
                      if x["code"]==old["business_code"])
            if cash["cash_toman"] is not None and cash["cash_toman"]<int(old["amount_toman"]):
                raise ImportErrorDetail("این دریافتی خرج شده است؛ ابتدا گردش‌های بعدی را تطبیق بده.")
        conn.execute("UPDATE sister_business_cash_operations SET cancelled_at=? WHERE id=?",(now(),iid))
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise

def set_business_opening(conn,business_code,opening_date,opening,reserve,request_key):
    """One-time, explicit end-of-day baseline (never silently overwrite history)."""
    code=validate_business(business_code)
    day=_day(opening_date)
    amount=money(opening)
    if reserve is None or str(reserve).strip()=="":
        reserve_value=None
    else:reserve_value=money(reserve)
    key=_clean(request_key,100)
    if not key:raise ImportErrorDetail("شناسه ثبت موجودی اولیه لازم است.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM sister_business_cash_settings WHERE business_code=?",(code,)).fetchone():
            raise ImportErrorDetail("مانده افتتاحیه این کسب‌وکار قبلاً ثبت شده؛ برای اصلاح نیاز به تطبیق سند است.")
        import json
        entry={"opening_date":day,"opening_toman":amount,"reserve_toman":reserve_value}
        conn.execute("""INSERT INTO sister_business_cash_settings
            (business_code,opening_date,opening_toman,reserve_toman,created_at,updated_at)
            VALUES (?,?,?,?,?,?)""",(code,day,amount,reserve_value,now(),now()))
        conn.execute("""INSERT INTO sister_business_cash_setting_audit
           (business_code,old_json,new_json,request_key,created_at)
           VALUES (?,?,?,?,?)""",
           (code,None,json.dumps(entry,ensure_ascii=False),key,now()))
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise

def set_business_reserve(conn,business_code,amount,request_key):
    """Change non-spendable cash reserve with an audit record."""
    code=validate_business(business_code)
    value=money(amount)
    key=_clean(request_key,100)
    if not key:raise ImportErrorDetail("شناسه درخواست لازم است.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        old=conn.execute("SELECT * FROM sister_business_cash_settings WHERE business_code=?",(code,)).fetchone()
        if old is None:
            raise ImportErrorDetail("ابتدا مانده افتتاحیه این کسب‌وکار را ثبت کن.")
        import json
        new=dict(old)
        new["reserve_toman"]=value
        conn.execute("""UPDATE sister_business_cash_settings
                        SET reserve_toman=?,updated_at=? WHERE business_code=?""",
                     (value,now(),code))
        conn.execute("""INSERT INTO sister_business_cash_setting_audit
            (business_code,old_json,new_json,request_key,created_at)
            VALUES (?,?,?,?,?)""",
            (code,json.dumps(dict(old),ensure_ascii=False),
             json.dumps(new,ensure_ascii=False),key,now()))
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise

def classify_legacy_transaction(conn,source,source_id,business_code,request_key):
    """Assign old bankless payment/receipt to exactly one business; no cash repost."""
    code=validate_business(business_code)
    if source not in ("receipt","outgoing"):
        raise ImportErrorDetail("نوع سند قدیمی نامعتبر است.")
    try:identifier=int(source_id)
    except (TypeError,ValueError):raise ImportErrorDetail("شناسه سند نامعتبر است.")
    key=_clean(request_key,100)
    if not key:raise ImportErrorDetail("شناسه درخواست لازم است.")
    table=("sister_unallocated_receipts" if source=="receipt"
           else "sister_manual_outgoings")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("SELECT * FROM "+table+" WHERE id=? AND cancelled_at IS NULL",
                         (identifier,)).fetchone()
        if not row:raise ImportErrorDetail("سند فعال برای تخصیص پیدا نشد.")
        if row["business_code"] is not None:
            raise ImportErrorDetail("این سند قبلاً به کسب‌وکار تخصیص یافته است.")
        if conn.execute("""SELECT 1 FROM sister_business_cash_reclassification_audit
             WHERE source=? AND source_id=?""",(source,identifier)).fetchone():
            raise ImportErrorDetail("این سند قبلاً تخصیص داده شده است.")
        conn.execute("UPDATE "+table+" SET business_code=? WHERE id=? AND business_code IS NULL",
                     (code,identifier))
        conn.execute("""INSERT INTO sister_business_cash_reclassification_audit
          (source,source_id,previous_business,assigned_business,request_key,created_at)
          VALUES (?,?,NULL,?,?,?)""",(source,identifier,code,key,now()))
        conn.execute("COMMIT")
        return identifier
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
