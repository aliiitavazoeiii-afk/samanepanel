"""Patch ONLY active finance route and cashbox iterator in a cloned image.

No unrelated source files (expense changes, old invoice behavior) are deployed.
Fails closed if unexpected source differs from the audited anchors.
"""
from pathlib import Path
fin=Path("/app/daily_sales_service/sister_finance_api.py")
s=fin.read_text(encoding="utf-8")
before='''                           business_code:str=Form(""),conn=Depends(conn_dep)):
    try:
        record_receipt(conn,party_id,amount,paid_on,request_key,reference,note,business_code)'''
after='''                           business_code:str=Form(""),
                           period_from:str=Form(""),period_to:str=Form(""),
                           conn=Depends(conn_dep)):
    try:
        record_receipt(conn,party_id,amount,paid_on,request_key,reference,note,
                       business_code,period_from,period_to)'''
if before in s:
    if s.count(before)!=1:raise SystemExit("STOP_AMBIGUOUS_RECEIPT_ROUTE")
    fin.write_text(s.replace(before,after,1),encoding="utf-8")
elif after not in s:raise SystemExit("STOP_RECEIPT_ROUTE_SOURCE_CHANGED")

cash=Path("/app/daily_sales_service/sister_business_cash_v1.py")
s=cash.read_text(encoding="utf-8")
anchor='    # Operating costs and supplier settlements: one outgoing document, one'
patch='''    # A DigiKala receipt is entered once; its verified sales-period portions
    # are represented as cash inflows in the respective business only.
    for r in conn.execute("""SELECT r.id,r.movement_date,a.amount_toman
        FROM sister_platform_receipt_allocations a
        JOIN sister_unallocated_receipts r ON r.id=a.receipt_id
        WHERE a.business_code=? AND r.cancelled_at IS NULL
          AND r.movement_date>? AND r.movement_date<=?""",(code,cut,top)):
        if int(r["amount_toman"])>0:
            yield (r["movement_date"],int(r["amount_toman"]),
                   "دریافتی دیجی‌کالا طبق سهم فروش دوره",
                   "auto-platform:"+str(r["id"])+":"+code)
'''
if patch in s:
    pass
elif s.count(anchor)==1:
    cash.write_text(s.replace(anchor,patch+anchor,1),encoding="utf-8")
else:
    raise SystemExit("STOP_BUSINESS_CASH_SOURCE_CHANGED")
print("AUTO_DIGIKALA_RUNTIME_PATCHED_OK")
