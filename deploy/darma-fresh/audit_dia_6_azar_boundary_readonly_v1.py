"""Read-only boundary audit of DIA 6 Azar 1405 physical stocktake.

One physical count was supplied for each DIA color/size at the START of
2026-11-27 (6 Azar). Compare with dated sale-component movements by day;
show implied ERP 6 Azar opening stock and transactions that could explain
implausible negatives. This file never alters the accounting database.
"""
import os,sqlite3
from collections import defaultdict,Counter
from datetime import datetime,timezone,timedelta

START="2026-11-27"
SIZES=("M","L","XL","XXL")
BASE={
  "DI-W-04":(1,8,28,32),
  "DI-W-02":(125,241,129,121),
  "DI-W-03":(4,0,142,311),
  "DI-W-01":(49,127,50,0)
}
LABELS={"DI-W-04":"black","DI-W-02":"navy","DI-W-03":"white","DI-W-01":"stripe"}
path=os.environ.get("SALES_DB_PATH","/data/sales.sqlite3")
db=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
db.row_factory=sqlite3.Row

def exists(table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is not None

try:
    skus={}
    for row in db.execute("""SELECT id,code,size,seller_stock,digikala_stock,khorshid_stock
      FROM master_products WHERE category='شورت زنانه دیا'"""):
        key=(row["code"],row["size"])
        if key in skus:raise RuntimeError("DUPLICATE_DIA_SKU: "+str(key))
        skus[key]=dict(row)
    if any((code,size) not in skus for code in BASE for size in SIZES):
        raise RuntimeError("MISSING_DIA_COLOR_SIZE")
    ids={v["id"]:(k,v) for k,v in skus.items()}
    by_day=defaultdict(Counter)
    by_component=defaultdict(Counter)
    dubious=[]
    if exists("sales"):
        for s in db.execute("""SELECT s.sale_date,s.variant_id,s.qty,s.source,
           p.master_id,p.title FROM sales s JOIN products p
           ON p.variant_id=s.variant_id WHERE s.sale_date>=?
           ORDER BY s.sale_date,s.variant_id""",(START,)):
            parts=[]
            if exists("dk_variant_parts"):
                parts=[dict(p) for p in db.execute("""SELECT master_id,COUNT(*) AS n
                  FROM dk_variant_parts WHERE variant_id=? GROUP BY master_id""",(s["variant_id"],))]
            if not parts and s["master_id"] is not None:
                if "مجموعه" in str(s["title"] or ""):
                    dubious.append("UNVERIFIED_PACK "+str(dict(s)))
                    continue
                parts=[{"master_id":s["master_id"],"n":1}]
            for part in parts:
                mid=part["master_id"]
                if mid not in ids:continue
                key=ids[mid][0]
                amount=int(s["qty"])*int(part["n"])
                by_day[key][s["sale_date"]]+=amount
                by_component[key][str(s["variant_id"])]+=amount
    all_dates=sorted({day for days in by_day.values() for day in days})
    print("DIA_6_AZAR_BOUNDARY_AUDIT_START")
    print("DATES",",".join(all_dates))
    grand=Counter()
    print("SKU | START_COUNT | SALE_ON_6_AZAR | SALE_AFTER_6_AZAR | EXPECTED_NOW | ERP_NOW | ERP_IMPLIED_OPENING | ORIGINAL_COUNT_MINUS_ERP_OPENING")
    for code in BASE:
        for i,size in enumerate(SIZES):
            key=(code,size)
            sku=skus[key]
            start=BASE[code][i]
            first=by_day[key][START]
            later=sum(n for day,n in by_day[key].items() if day>START)
            sold=first+later
            expected=start-sold
            erp=sum(int(sku[x] or 0) for x in ("seller_stock","digikala_stock","khorshid_stock"))
            opening=erp+sold
            diff=start-opening
            grand.update({"starting":start,"sales":sold,"calculated":expected,"erp":erp,"difference":diff})
            print(f"{LABELS[code]}/{size} | {start} | {first} | {later} | {expected} | {erp} | {opening} | {diff}")
            if expected<0:
                print("  NEGATIVE_SHORTAGE needs_at_least",abs(expected),
                      "extra units or corrected 6-Azar opening count")
                print("  SALES_BY_DAY",dict(sorted(by_day[key].items())))
                print("  TOP_VARIANTS",by_component[key].most_common(8))
    print("TOTALS",dict(grand))
    print("TIMESTAMP_WARNING date-of-sale may differ from date-a-sale-was-entered-in-ERP")
    if exists("master_stock_events"):
        iran=timezone(timedelta(hours=3,minutes=30))
        print("RECENT_DIA_STOCK_EVENTS_NOT_AUTOMATICALLY_INCLUDED_IN_SALES")
        events=[]
        for e in db.execute("""SELECT id,occurred_at,master_id,source,delta,reference
          FROM master_stock_events ORDER BY id DESC LIMIT 5000"""):
            mid=e["master_id"]
            if mid not in ids:continue
            stamp=str(e["occurred_at"] or "")
            try:
                at=datetime.fromisoformat(stamp.replace("Z","+00:00"))
                if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
                when=at.astimezone(iran).date().isoformat()
            except ValueError:
                when="UNREADABLE"
            if when<START:continue
            ref=str(e["reference"] or "")
            if not ref.startswith(("digikala:","daily-sale:","platform:","platform-v4:",
                   "supplier-purchase:","transfer:","bulk-transfer:","void-digikala:")):
                code,size=ids[mid][0]
                events.append((e["id"],when,code+"/"+size,e["source"],e["delta"],ref))
        for e in sorted(events):
            print("  STOCK_EVENT",e)
        print("UNEXPLAINED_STOCK_EVENT_COUNT",len(events))
    if dubious:
        for x in dubious[:30]:print("UNRESOLVED",x)
    print("DIA_6_AZAR_BOUNDARY_AUDIT_READ_ONLY_OK")
finally:
    db.close()
