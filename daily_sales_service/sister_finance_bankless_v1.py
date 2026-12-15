"""Bank-unallocated receipts from marketplaces; no fabricated bank movements.

Receipts reduce the corresponding platform claim, never sales or profit.
The original bank-linked movements and invoice/Mehr settlements stay untouched.
"""
from .engine import ImportErrorDetail,money
from .effective_costs import valid_date,today
from .master_engine import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS sister_unallocated_receipts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 party_id INTEGER NOT NULL REFERENCES sister_finance_parties(id),
 amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
 movement_date TEXT NOT NULL,
 reference TEXT,
 note TEXT NOT NULL DEFAULT '',
 request_key TEXT NOT NULL UNIQUE,
 cancelled_at TEXT,
 created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_unallocated_receipts_reference
 ON sister_unallocated_receipts(party_id,reference)
 WHERE reference IS NOT NULL AND cancelled_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_unallocated_receipts_party_date
 ON sister_unallocated_receipts(party_id,movement_date);
CREATE TABLE IF NOT EXISTS sister_platform_receipt_allocations (
 receipt_id INTEGER NOT NULL REFERENCES sister_unallocated_receipts(id),
 business_code TEXT NOT NULL CHECK(business_code IN ('dia','darma','bodyguard','mold')),
 amount_toman INTEGER NOT NULL CHECK(amount_toman>=0),
 period_from TEXT NOT NULL,
 period_to TEXT NOT NULL,
 net_sales_basis_toman INTEGER NOT NULL CHECK(net_sales_basis_toman>=0),
 PRIMARY KEY(receipt_id,business_code)
);
CREATE INDEX IF NOT EXISTS idx_platform_allocation_business
 ON sister_platform_receipt_allocations(business_code,receipt_id);
"""

def ensure_schema(conn):
    conn.executescript(SCHEMA)

def receipt_history(conn,limit=150):
    return [dict(row) for row in conn.execute("""
       SELECT r.*,p.code AS party_code,p.title AS party_title
       FROM sister_unallocated_receipts r
       JOIN sister_finance_parties p ON p.id=r.party_id
       ORDER BY r.id DESC LIMIT ?""",(int(limit),))]

def received_by_platform(conn):
    return {r["code"]:int(r["total"]) for r in conn.execute("""
       SELECT p.code, SUM(r.amount_toman) AS total
       FROM sister_unallocated_receipts r
       JOIN sister_finance_parties p ON p.id=r.party_id
       WHERE r.cancelled_at IS NULL
       GROUP BY p.code""")}

def received_total(conn):
    return int(conn.execute("""
        SELECT COALESCE(SUM(amount_toman),0)
        FROM sister_unallocated_receipts WHERE cancelled_at IS NULL""").fetchone()[0])

def record_receipt(conn,party_id,amount,paid_on,request_key,reference="",note="",business_code="",period_from="",period_to=""):
    from .sister_finance_logic import PLATFORM_KEYS,platform_balances
    from .sister_business_cash_v1 import validate_business
    # A payout can come from a known platform while covering multiple
    # businesses. Keep it as an explicit, unallocated business share until
    # a documented business breakdown exists. Never divide it by guesswork.
    business_code=(str(business_code).strip()
                   if str(business_code).strip() in ("all_businesses","auto_sales")
                   else validate_business(business_code))
    if business_code=="auto_sales" and (not period_from or not period_to):
        raise ImportErrorDetail("برای تقسیم خودکار، ابتدا بازه فروش تسویه دیجی‌کالا را وارد کن.")
    val=money(amount)
    if val<=0:
        raise ImportErrorDetail("مبلغ دریافتی باید بزرگ‌تر از صفر باشد.")
    day=valid_date(paid_on)
    if day>today():
        raise ImportErrorDetail("تاریخ دریافتی نمی‌تواند در آینده باشد.")
    key=str(request_key or "").strip()
    reference=str(reference or "").strip() or None
    note=str(note or "").strip()
    if not key or len(key)>100:
        raise ImportErrorDetail("شناسه ثبت دریافتی نامعتبر است.")
    if (reference and len(reference)>100) or len(note)>500:
        raise ImportErrorDetail("شماره پیگیری یا توضیحات بیش از حد طولانی است.")
    try:
        pid=int(party_id)
    except (TypeError,ValueError):
        raise ImportErrorDetail("پلتفرم معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        party=conn.execute("SELECT code,title FROM sister_finance_parties WHERE id=? AND active=1",
                           (pid,)).fetchone()
        if party is None or party["code"] not in PLATFORM_KEYS:
            raise ImportErrorDetail("این فرم فقط برای دریافتی از پلتفرم فروش است.")
        if conn.execute("SELECT 1 FROM sister_unallocated_receipts WHERE request_key=?",
                        (key,)).fetchone():
            raise ImportErrorDetail("این دریافتی قبلاً ثبت شده است.")
        if reference:
            if conn.execute("""SELECT 1 FROM sister_unallocated_receipts
               WHERE party_id=? AND reference=? AND cancelled_at IS NULL""",
               (pid,reference)).fetchone() or conn.execute("""
               SELECT 1 FROM sister_finance_movements WHERE party_id=?
               AND kind='receipt' AND reference=? AND cancelled_at IS NULL""",
               (pid,reference)).fetchone():
                raise ImportErrorDetail("شماره پیگیری تکراری است؛ دریافتی دوباره ثبت نشد.")
        if business_code=="auto_sales" and party["code"]!="digikala":
            raise ImportErrorDetail("تقسیم خودکار فعلاً فقط برای فروش‌های دیجی‌کالا فعال است.")
        from .sister_platform_receipt_allocation_v1 import allocation_plan
        plan=(allocation_plan(conn,party["code"],val,period_from,period_to,pid)
              if business_code=="auto_sales" else None)
        balance=platform_balances(conn)[party["code"]]["outstanding"]
        if val>balance:
            raise ImportErrorDetail(
                "مبلغ دریافتی بیشتر از مانده طلب است. مانده: "+
                f"{int(balance):,}"+" تومان.")
        row=conn.execute("""INSERT INTO sister_unallocated_receipts
           (party_id,amount_toman,movement_date,reference,note,request_key,created_at,business_code)
           VALUES(?,?,?,?,?,?,?,?)""",(pid,val,day,reference,note,key,now(),business_code))
        if plan is not None:
            for code,share in plan["shares"].items():
                if not share:
                    continue
                conn.execute("""INSERT INTO sister_platform_receipt_allocations
                    (receipt_id,business_code,amount_toman,period_from,period_to,net_sales_basis_toman)
                    VALUES(?,?,?,?,?,?)""",
                    (int(row.lastrowid),code,share,plan["from"],plan["to"],plan["net_sales"][code]))
        conn.execute("COMMIT")
        return int(row.lastrowid)
    except Exception:
        conn.execute("ROLLBACK")
        raise

def cancel_receipt(conn,receipt_id):
    try:
        item_id=int(receipt_id)
    except (ValueError,TypeError):
        raise ImportErrorDetail("شناسه دریافتی معتبر نیست.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("""UPDATE sister_unallocated_receipts SET cancelled_at=?
              WHERE id=? AND cancelled_at IS NULL""",(now(),item_id))
        if not row.rowcount:
            raise ImportErrorDetail("دریافتی پیدا نشد یا قبلاً ابطال شده است.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
