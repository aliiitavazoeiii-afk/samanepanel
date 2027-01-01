"""Bank-unallocated operating expenses and supplier settlements for sister panel.

The user chooses a purpose and amount, not a bank. Do not fabricate cash
movements or count a supplier settlement as new COGS. All amounts are Toman.
"""
from .engine import ImportErrorDetail, money
from .effective_costs import valid_date, today
from .master_engine import now

EXPENSES = (
    ("post", "هزینه پست / ارسال"),
    ("snap", "هزینه اسنپ / پیک"),
    ("carton", "هزینه کارتن / بسته‌بندی"),
    ("supplies", "خرید ملزومات مصرفی"),
    ("current", "هزینه جاری"),
    ("other", "سایر هزینه‌ها"),
)
SUPPLIER_SHORTCUTS = (
    ("dia", "دیا"),
    ("darma", "دارما"),
    ("bodyguard", "بادیگارد"),
    ("holder", "هولدر"),
)
EXPENSE_LABELS = dict(EXPENSES)
SUPPLIER_LABELS = dict(SUPPLIER_SHORTCUTS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sister_manual_outgoings (
 id INTEGER PRIMARY KEY,
 kind TEXT NOT NULL CHECK(kind IN ('expense','supplier')),
 category TEXT NOT NULL,
 party_title TEXT NOT NULL DEFAULT '',
 linked_supplier_id INTEGER REFERENCES sister_purchase_suppliers(id),
 amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
 paid_on TEXT NOT NULL,
 item_description TEXT NOT NULL DEFAULT '',
 notes TEXT NOT NULL DEFAULT '',
 request_key TEXT NOT NULL UNIQUE,
 cancelled_at TEXT,
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sister_manual_outgoings_date
  ON sister_manual_outgoings(paid_on,id);
CREATE INDEX IF NOT EXISTS idx_sister_manual_outgoings_supplier
  ON sister_manual_outgoings(linked_supplier_id,cancelled_at);
CREATE TABLE IF NOT EXISTS sister_outgoing_split_allocations (
 outgoing_id INTEGER NOT NULL REFERENCES sister_manual_outgoings(id),
 business_code TEXT NOT NULL CHECK(business_code IN ('dia','darma','bodyguard','mold')),
 amount_toman INTEGER NOT NULL CHECK(amount_toman>=0),
 PRIMARY KEY(outgoing_id,business_code)
);
CREATE INDEX IF NOT EXISTS idx_sister_split_outgoing_business
 ON sister_outgoing_split_allocations(business_code,outgoing_id);
"""

def ensure_schema(conn):
    conn.executescript(SCHEMA)
    columns={r["name"] for r in conn.execute("PRAGMA table_info(sister_manual_outgoings)")}
    if "item_description" not in columns:
        conn.execute("ALTER TABLE sister_manual_outgoings ADD COLUMN item_description TEXT NOT NULL DEFAULT ''")
    _allow_dia_split_allocations(conn)


def _allow_dia_split_allocations(conn):
    """Expand the SQLite CHECK for future DIA shares; preserve old Darma splits.

    Existing records and historical business assignments are copied byte-for-byte.
    The table swap is atomic and idempotent; no outgoing or amount is modified.
    """
    row=conn.execute("""SELECT sql FROM sqlite_master
        WHERE type='table' AND name='sister_outgoing_split_allocations'""").fetchone()
    if row is None or not row[0]:
        raise ImportErrorDetail("جدول تقسیم هزینه مشترک پیدا نشد.")
    ddl="".join(str(row[0]).lower().split())
    if "'dia'" in ddl:
        return
    if "check(business_codein('darma','bodyguard','mold'))" not in ddl:
        raise ImportErrorDetail("ساختار تقسیم هزینه مشترک ناشناخته است؛ هیچ تغییری انجام نشد.")
    if conn.in_transaction:
        raise ImportErrorDetail("تغییر ساختار هزینه نیاز به تراکنش مستقل دارد.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        original=tuple(conn.execute("""SELECT COUNT(*),
            COALESCE(SUM(amount_toman),0) FROM sister_outgoing_split_allocations""").fetchone())
        conn.execute("""CREATE TABLE sister_outgoing_split_allocations_next (
            outgoing_id INTEGER NOT NULL REFERENCES sister_manual_outgoings(id),
            business_code TEXT NOT NULL
              CHECK(business_code IN ('dia','darma','bodyguard','mold')),
            amount_toman INTEGER NOT NULL CHECK(amount_toman>=0),
            PRIMARY KEY(outgoing_id,business_code)
        )""")
        conn.execute("""INSERT INTO sister_outgoing_split_allocations_next
            (outgoing_id,business_code,amount_toman)
            SELECT outgoing_id,business_code,amount_toman
            FROM sister_outgoing_split_allocations""")
        copied=tuple(conn.execute("""SELECT COUNT(*),
            COALESCE(SUM(amount_toman),0) FROM sister_outgoing_split_allocations_next""").fetchone())
        if original != copied:
            raise ImportErrorDetail("کنترل تعداد و جمع سهم هزینه‌ها موفق نبود.")
        conn.execute("DROP TABLE sister_outgoing_split_allocations")
        conn.execute("""ALTER TABLE sister_outgoing_split_allocations_next
            RENAME TO sister_outgoing_split_allocations""")
        conn.execute("""CREATE INDEX IF NOT EXISTS idx_sister_split_outgoing_business
            ON sister_outgoing_split_allocations(business_code,outgoing_id)""")
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _clean(value,limit=350):
    result=str(value or "").strip()
    if len(result)>limit:
        raise ImportErrorDetail("متن بیش از حد مجاز است.")
    return result

def record_outgoing(conn,purpose,amount,paid_on,request_key,notes="",other_supplier="",business_code="",item_description=""):
    """Purpose is expense:post or supplier:dia etc. No bank is guessed.

    Existing recorded supplier debt is reduced only for an unambiguous exact
    supplier match with enough unpaid purchase debt. Otherwise the payment
    remains an explicit unmatched supplier advance, never silently settled.
    """
    from .sister_business_cash_v1 import validate_business
    requested_business=str(business_code or "").strip()
    # Historical shared postage stays unallocated; the new three-way option
    # splits ANY operating expense, but never supplier debt settlements.
    shared_post=requested_business=="shared"
    split_three=requested_business in ("three_post","three")
    if split_three:
        if not str(purpose).strip().startswith("expense:"):
            raise ImportErrorDetail("هر سه بیزینس فقط برای هزینه‌های جاری قابل انتخاب است.")
        business_code=None
    elif shared_post:
        if str(purpose).strip()!="expense:post":
            raise ImportErrorDetail("پرداخت مشترک قدیمی فقط برای پست مجاز است.")
        business_code=None
    else:
        business_code=validate_business(business_code)
    value=money(amount)
    if value<1:raise ImportErrorDetail("مبلغ پرداخت باید مثبت باشد.")
    day=valid_date(paid_on)
    if day>today():raise ImportErrorDetail("تاریخ پرداخت نمی‌تواند در آینده باشد.")
    key=_clean(request_key,100)
    if not key:raise ImportErrorDetail("شناسه ثبت پرداخت لازم است.")
    note=_clean(notes)
    item=_clean(item_description,220)
    if shared_post:
        item=("[مشترک] "+item)[:220]
    purpose=_clean(purpose,100)
    kind,sep,category=purpose.partition(":")
    if not sep:raise ImportErrorDetail("نوع هزینه یا طرف حساب نامعتبر است.")
    if kind=="expense" and category in EXPENSE_LABELS:
        title=EXPENSE_LABELS[category]
    elif kind=="supplier" and category in SUPPLIER_LABELS:
        title=SUPPLIER_LABELS[category]
    elif kind=="supplier" and category=="other":
        title=_clean(other_supplier,120)
        if len(title)<2:raise ImportErrorDetail("نام تأمین‌کننده را وارد کن.")
        if "".join(title.split()).replace("ي","ی").replace("ك","ک")=="مهر":
            raise ImportErrorDetail("پرداخت به مهر را از گزینه اختصاصی «مهر» ثبت کن.")
    else:
        raise ImportErrorDetail("نوع هزینه یا تأمین‌کننده معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        old=conn.execute("SELECT id FROM sister_manual_outgoings WHERE request_key=?",(key,)).fetchone()
        if old:raise ImportErrorDetail("این پرداخت قبلاً ثبت شده است.")
        linked=None
        if kind=="supplier":
            # Find ONE exact-name supplier only. Do not infer from unrelated SKUs.
            matches=list(conn.execute("""SELECT id,name FROM sister_purchase_suppliers
                WHERE TRIM(name)=?""",(title,)))
            if len(matches)==1:
                sid=int(matches[0]["id"])
                from .sister_purchases import supplier_totals
                if supplier_totals(conn,sid)["due"]>=value:
                    linked=sid
        cur=conn.execute("""INSERT INTO sister_manual_outgoings
          (kind,category,party_title,linked_supplier_id,amount_toman,paid_on,item_description,notes,request_key,created_at,business_code)
          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
          (kind,category,title,linked,value,day,item,note,key,now(),business_code))
        if split_three:
            # One expense document, three per-business shares; never three
            # outgoing documents or a duplicate global expense.
            base,extra=divmod(value,3)
            for idx,code in enumerate(("dia","bodyguard","mold")):
                conn.execute("""INSERT INTO sister_outgoing_split_allocations
                    (outgoing_id,business_code,amount_toman) VALUES (?,?,?)""",
                    (int(cur.lastrowid),code,base+(1 if idx<extra else 0)))
        conn.execute("COMMIT")
        return int(cur.lastrowid)
    except Exception:
        conn.execute("ROLLBACK")
        raise

def cancel_outgoing(conn,identifier):
    try:item_id=int(identifier)
    except (TypeError,ValueError):raise ImportErrorDetail("شناسه پرداخت معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("UPDATE sister_manual_outgoings SET cancelled_at=? WHERE id=? AND cancelled_at IS NULL",
                         (now(),item_id))
        if not row.rowcount:raise ImportErrorDetail("پرداخت پیدا نشد یا قبلاً ابطال شده.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

def outgoing_history(conn,limit=150):
    return [dict(row) for row in conn.execute("""SELECT * FROM sister_manual_outgoings
        ORDER BY id DESC LIMIT ?""",(int(limit),))]

def split_expenses_by_business(conn,start=None,end=None):
    """Active three-business operating expense allocations, inclusive dates."""
    condition=""
    args=[]
    if start is not None:
        condition+=" AND o.paid_on>=?"
        args.append(start)
    if end is not None:
        condition+=" AND o.paid_on<=?"
        args.append(end)
    return {r["business_code"]:int(r["amount"]) for r in conn.execute("""
        SELECT a.business_code,COALESCE(SUM(a.amount_toman),0) AS amount
        FROM sister_outgoing_split_allocations a
        JOIN sister_manual_outgoings o ON o.id=a.outgoing_id
        WHERE o.kind='expense'
          AND o.cancelled_at IS NULL""" +condition+"""
        GROUP BY a.business_code""",args)}


# Backward compatibility for older read-only reports.
split_post_expenses_by_business=split_expenses_by_business


def expense_total(conn):
    return int(conn.execute("""SELECT COALESCE(SUM(amount_toman),0)
        FROM sister_manual_outgoings
        WHERE kind='expense' AND cancelled_at IS NULL""").fetchone()[0])

def unmatched_supplier_total(conn):
    return int(conn.execute("""SELECT COALESCE(SUM(amount_toman),0)
        FROM sister_manual_outgoings
        WHERE kind='supplier' AND linked_supplier_id IS NULL AND cancelled_at IS NULL""").fetchone()[0])
