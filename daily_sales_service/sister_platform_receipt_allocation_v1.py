"""Auditable, proportional allocation of a REAL platform payout.

Weights are recorded net marketplace sales (gross minus recorded platform
fees) from an EXPLICIT settlement sales period, not gross sales, COGS,
customer-invoice payments, or the cash receipt date.  No receivable or
payment is created by calculating these weights.
"""
from .effective_costs import valid_date,today
from .engine import ImportErrorDetail

BUSINESS_CODES={"دیا":"dia","دارما":"darma","بادیگارد":"bodyguard","قالب":"mold"}
ALLOCATION_ORDER=("dia","darma","bodyguard","mold")

def allocation_plan(conn,platform_code,amount,period_start,period_end,party_id=None):
    from .sister_finance_logic import sale_lines
    start,end=valid_date(period_start),valid_date(period_end)
    if start>end or end>today():
        raise ImportErrorDetail("بازه فروش مربوط به تسویه نامعتبر است.")
    net_by_code={code:0 for code in ALLOCATION_ORDER}
    eligible=0
    for x in sale_lines(conn,channel=platform_code,from_date=start,to_date=end,
                        include_invoices=False):
        net=int(x["net"])
        if net<0:
            raise ImportErrorDetail("فروش با مبلغ خالص منفی در این بازه وجود دارد؛ ابتدا تسویه را تطبیق بده.")
        if net==0:
            continue
        code=BUSINESS_CODES.get(x.get("business"))
        if not code:
            raise ImportErrorDetail(
                "برخی فروش‌های این بازه به کسب‌وکار مشخص وصل نیستند؛ "
                "ابتدا اتصال محصول و پک‌های ترکیبی را بررسی کن، سپس تقسیم خودکار را انجام بده.")
        net_by_code[code]+=net
        eligible+=1
    total=sum(net_by_code.values())
    if total<=0 or not eligible:
        raise ImportErrorDetail("برای این پلتفرم در بازه انتخابی فروش خالص قابل تخصیص پیدا نشد.")
    if party_id is None:
        used={}
    else:
        # Never apply the same sales to overlapping, differently described
        # settlement periods. Exact same period can have multiple payouts.
        overlap=conn.execute("""
            SELECT 1 FROM sister_platform_receipt_allocations a
            JOIN sister_unallocated_receipts r ON r.id=a.receipt_id
            WHERE r.party_id=? AND r.cancelled_at IS NULL
              AND a.period_from<=? AND a.period_to>=?
              AND (a.period_from<>? OR a.period_to<>?)
            LIMIT 1""",(party_id,end,start,start,end)).fetchone()
        if overlap:
            raise ImportErrorDetail(
                "این بازه با یک تسویه تقسیم‌شده قبلی هم‌پوشانی دارد؛ "
                "برای جلوگیری از دوباره‌حساب‌کردن فروش‌ها، بازه‌ها را تطبیق بده.")
        used={r["business_code"]:int(r["amount"]) for r in conn.execute("""
            SELECT a.business_code,SUM(a.amount_toman) AS amount
            FROM sister_platform_receipt_allocations a
            JOIN sister_unallocated_receipts r ON r.id=a.receipt_id
            WHERE r.party_id=? AND r.cancelled_at IS NULL
              AND a.period_from=? AND a.period_to=?
            GROUP BY a.business_code""",(party_id,start,end))}
    remaining={code:net_by_code[code]-used.get(code,0) for code in ALLOCATION_ORDER}
    if any(v<0 for v in remaining.values()):
        raise ImportErrorDetail("سهم ثبت‌شده این دوره از فروش خالص آن بیشتر است؛ تطبیق لازم است.")
    available=sum(remaining.values())
    value=int(amount)
    if value<=0 or value>available:
        raise ImportErrorDetail(
            "مبلغ واریزی برای این بازه از فروش خالص تخصیص‌نیافته بیشتر است؛ "
            "مانده دوره: "+f"{available:,}"+" تومان.")
    # Largest-remainder apportionment avoids missing/extra toman while
    # preserving a stable ordering for exact ties.
    shares={code:(value*remaining[code])//available for code in ALLOCATION_ORDER}
    missing=value-sum(shares.values())
    priorities=sorted(ALLOCATION_ORDER,
          key=lambda code:(-((value*remaining[code])%available),ALLOCATION_ORDER.index(code)))
    for code in priorities[:missing]:
        shares[code]+=1
    assert sum(shares.values())==value
    return {"from":start,"to":end,"total_net_sales":total,
            "net_sales":net_by_code,"shares":shares,"eligible_rows":eligible,
            "remaining_before":remaining}
