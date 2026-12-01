"""Read-only DIA physical stock from FIRST MORNING of 6 Azar 1405.

The supplied count is a real count on 2026-11-27, NOT beginning-of-Aban.
Sales before 2026-11-27 are ALREADY reflected in that physical count.
Only posted sales and purchases whose TRANSACTION DATE is on/after 6 Azar
are applied. Do not reapply old file-import posting timestamps.
Manual absolute stock resets are flagged separately, never added blindly.
"""
import json
import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime,timezone,timedelta

DAY="2026-11-27"
ORDER=("DI-W-04","DI-W-02","DI-W-03","DI-W-01")
NAMES={"DI-W-04":"مشکی","DI-W-02":"سرمه‌ای","DI-W-03":"سفید","DI-W-01":"راه‌راه"}
SIZES=("M","L","XL","XXL")
COUNT={"DI-W-04":(1,8,28,32),"DI-W-02":(125,241,129,121),
       "DI-W-03":(4,0,142,311),"DI-W-01":(49,127,50,0)}
assert sum(sum(x) for x in COUNT.values())==1368

conn=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
conn.row_factory=sqlite3.Row
def table(n):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(n,)).fetchone() is not None

try:
    skus=[dict(x) for x in conn.execute("""SELECT id,code,size,color,seller_stock,
        khorshid_stock,digikala_stock FROM master_products
        WHERE category='شورت زنانه دیا' ORDER BY code,size,id""")]
    by_pair=defaultdict(list)
    for x in skus:by_pair[x["code"],x["size"]].append(x)
    for code in ORDER:
        for size in SIZES:
            if len(by_pair[code,size])!=1:
                raise RuntimeError("DIA SKU is missing/ambiguous: "+code+" "+size)
    by_id={x["id"]:x for x in skus}
    impact=defaultdict(lambda:defaultdict(int))
    itemized=defaultdict(list)
    unresolved=[]
    def add(mid,kind,qty,where):
        if mid not in by_id:return
        impact[mid][kind]+=int(qty)
        itemized[mid].append((kind,int(qty),where))

    if table("sales"):
        for s in conn.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,
            p.master_id,p.title,p.category AS product_category FROM sales s
            JOIN products p ON p.variant_id=s.variant_id
            WHERE s.sale_date>=? ORDER BY s.sale_date,s.source,s.variant_id""",(DAY,)):
            parts=[]
            if table("dk_variant_parts"):
                parts=[dict(x) for x in conn.execute("""SELECT master_id,COUNT(*) n
                    FROM dk_variant_parts WHERE variant_id=? GROUP BY master_id""",
                    (s["variant_id"],))]
            if not parts and s["master_id"] is not None:
                title=str(s["title"] or "")
                if "مجموعه" in title and ("عددی" in title or "تایی" in title):
                    unresolved.append("DIA_PACK_PARTS_UNVERIFIED "+str(tuple(s)))
                    continue
                parts=[{"master_id":s["master_id"],"n":1}]
            if not parts:
                if "دیا" in str(s["title"] or "") or "دیا" in str(s["product_category"] or ""):
                    unresolved.append("DIA_SALE_WITHOUT_SKU "+str(tuple(s)))
                continue
            if any(p["master_id"] in by_id for p in parts) and any(p["master_id"] not in by_id for p in parts):
                unresolved.append("MIXED_BRAND_PACK "+str(tuple(s)))
            for p in parts:
                add(p["master_id"],"digikala", -int(s["qty"])*int(p["n"]),
                    str(s["sale_date"])+"/"+str(s["source"])+"/variant:"+str(s["variant_id"]))

    if table("platform_sales") and table("platform_listings"):
        for r in conn.execute("""SELECT s.id,s.sale_date,s.channel,s.units,l.master_id
            FROM platform_sales s JOIN platform_listings l ON l.id=s.listing_id
            WHERE s.sale_date>=?""",(DAY,)):
            add(r["master_id"],"other_sales",-r["units"],
                str(r["sale_date"])+"/"+str(r["channel"])+"/single:"+str(r["id"]))

    if table("platform_bundle_sales") and table("platform_bundle_sale_parts"):
        for r in conn.execute("""SELECT s.id,s.sale_date,s.channel,p.master_id,p.units
            FROM platform_bundle_sales s JOIN platform_bundle_sale_parts p ON p.sale_id=s.id
            WHERE s.sale_date>=?""",(DAY,)):
            add(r["master_id"],"other_sales",-r["units"],
                str(r["sale_date"])+"/"+str(r["channel"])+"/bundle:"+str(r["id"]))

    if table("sister_purchase_orders") and table("sister_purchase_lines"):
        for r in conn.execute("""SELECT p.id,p.purchase_date,p.warehouse,l.master_id,l.quantity
            FROM sister_purchase_orders p JOIN sister_purchase_lines l ON l.purchase_id=p.id
            WHERE p.purchase_date>=?""",(DAY,)):
            add(r["master_id"],"purchases",r["quantity"],
                str(r["purchase_date"])+"/"+str(r["warehouse"])+"/purchase:"+str(r["id"]))

    manual=[];other=[]
    if table("master_stock_events"):
        iran=timezone(timedelta(hours=3,minutes=30))
        for e in conn.execute("""SELECT id,occurred_at,master_id,source,delta,reference
            FROM master_stock_events WHERE master_id IN ("""+
            ",".join("?" for _ in by_id)+""") ORDER BY id""",list(by_id)):
            try:
                stamp=datetime.fromisoformat(str(e["occurred_at"]).replace("Z","+00:00"))
                if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
                if stamp.astimezone(iran).date().isoformat()<DAY:continue
            except ValueError:
                other.append("UNREADABLE_EVENT_TIMESTAMP "+str(dict(e)));continue
            ref=str(e["reference"] or "")
            row={"id":e["id"],"sku":by_id[e["master_id"]]["code"]+"/"+by_id[e["master_id"]]["size"],
                 "source":e["source"],"delta":e["delta"],"ref":ref}
            if ref.startswith(("manual:","adjust:")):
                manual.append(row)
            elif not ref.startswith(("digikala:","daily-sale:","platform:","platform-v4:",
                 "supplier-purchase:","purchase:","transfer:","bulk-transfer:")):
                other.append(row)

    print("DIA_SNAPSHOT=6_AZAR_1405_EARLY_MORNING / "+DAY)
    print("PHYSICAL_COUNT=1368; OLD_ABAN_SALES_ALREADY_INCLUDED")
    print("ASSUMPTION=count covers home + khorshid + digikala stock; confirm location before change")
    print("COLOR | SIZE | COUNT_6_AZAR | DIGIKALA_DELTA | OTHER_SALES_DELTA | PURCHASES_DELTA | CALCULATED_TODAY | ERP_ALL_LOCATIONS | DIFFERENCE")
    result=[]
    for code in ORDER:
        for i,size in enumerate(SIZES):
            sku=by_pair[code,size][0];mid=sku["id"]
            start=COUNT[code][i]
            a=impact[mid];d=a["digikala"];o=a["other_sales"];p=a["purchases"]
            predicted=start+d+o+p
            recorded=sum(int(sku[k] or 0) for k in ("seller_stock","khorshid_stock","digikala_stock"))
            result.append((start,d,o,p,predicted,recorded,predicted-recorded))
            print(f"{NAMES[code]} | {size} | {start} | {d} | {o} | {p} | {predicted} | {recorded} | {predicted-recorded}")
            print(f"  ERP_WAREHOUSES home={sku['seller_stock']} khorshid={sku['khorshid_stock']} digikala={sku['digikala_stock']}")
    print("TOTALS",json.dumps({label:sum(row[i] for row in result) for i,label in enumerate(
          ("snapshot_6_azar","digikala_delta","other_sales_delta","purchases_delta",
           "calculated_today","erp_current_all_locations","difference"))},ensure_ascii=False))
    print("DETAILS_START")
    for code in ORDER:
        for size in SIZES:
            for kind,n,ref in itemized[by_pair[code,size][0]["id"]]:
                print(f"{code}/{size} {kind} {n:+d} {ref}")
    print("DETAILS_END")
    print("MANUAL_STOCK_RESETS_NOT_AUTOMATICALLY_ADDED",json.dumps(manual,ensure_ascii=False))
    print("UNCLASSIFIED_LEDGER_EVENTS",json.dumps(other,ensure_ascii=False))
    print("UNMAPPED_SALES",json.dumps(unresolved,ensure_ascii=False))
    print("WARNING: manual resets, backdated entries, physical count location and returns can affect exact stock")
    print("DIA_6_AZAR_STOCK_RECONCILIATION_READ_ONLY_OK")
finally:
    conn.close()
