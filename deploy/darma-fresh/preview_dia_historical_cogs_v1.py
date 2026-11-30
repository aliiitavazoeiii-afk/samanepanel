"""Read-only preview of historical DIA COGS discrepancies.

Never updates inventory, sale rows, payouts, money or customer data.
The output identifies exact sales snapshots that must be reconciled by a
separate, backed-up and reviewed operation. 65000 is the user's rule for
ordinary DIA items, not a generic price for every piece.
"""
import os,sqlite3
from collections import defaultdict

path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
db=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
db.row_factory=sqlite3.Row

def has(table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is not None

def expected(parts):
    # parts = [(code,size,n)...] for one physical sellable pack.
    if not parts or any(int(n)<=0 for _,_,n in parts):
        return None
    size=sum(int(n) for _,_,n in parts)
    return sum(int(n)*(25000 if (code=="DI-W-01" and size==1) or
                      (code=="DI-W-02" and str(label).upper()=="M")
                      else 65000) for code,label,n in parts)

def emit(source,key,day,title,quantity,pieces,recorded,target):
    global n,total_delta
    delta=(target-recorded)*quantity if recorded is not None else None
    if recorded==target:return
    n+=1
    if delta is not None:total_delta+=delta
    print({"source":source,"key":key,"date":day,"title":title[:130],
           "packs":quantity,"pieces_per_pack":pieces,
           "old_cost_per_pack":recorded,"expected_cost_per_pack":target,
           "total_cogs_increase":delta,
           "profit_decrease":delta,
           "status":"REVIEW_ONLY_NOT_APPLIED"})

n=0
total_delta=0
skipped=defaultdict(int)

try:
    print("=== DIA HISTORICAL COGS PREVIEW - READ ONLY ===")
    if has("sales") and has("dk_variant_parts"):
        for r in db.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,
                 s.cost_toman,p.title,p.master_id
           FROM sales s JOIN products p ON p.variant_id=s.variant_id
           WHERE EXISTS(SELECT 1 FROM dk_variant_parts x
               JOIN master_products m ON m.id=x.master_id
               WHERE x.variant_id=s.variant_id AND m.category='شورت زنانه دیا')
           ORDER BY s.sale_date DESC,s.variant_id"""):
            parts=list(db.execute("""SELECT m.category,m.code,m.size,COUNT(*) AS pieces
                FROM dk_variant_parts x JOIN master_products m ON m.id=x.master_id
                WHERE x.variant_id=? GROUP BY m.id ORDER BY m.id""",(r["variant_id"],)))
            if not parts or any(x["category"]!="شورت زنانه دیا" for x in parts):
                skipped["mixed_or_missing_digikala_bundle"]+=1
                continue
            desc=[(x["code"],x["size"],x["pieces"]) for x in parts]
            goal=expected(desc)
            if goal is None:
                skipped["invalid_parts"]+=1
                continue
            emit("digikala",str(r["sale_date"])+"/"+r["source"]+"/"+str(r["variant_id"]),
                r["sale_date"],r["title"],int(r["qty"]),sum(x[2] for x in desc),
                int(r["cost_toman"]) if r["cost_toman"] is not None else None,goal)
    if has("platform_bundle_sales"):
        for r in db.execute("""SELECT s.id,s.sale_date,s.channel,s.packs,s.cogs_toman,
                          s.units,b.title
                 FROM platform_bundle_sales s
                 JOIN platform_bundle_variants v ON s.variant_id=v.id
                 JOIN platform_bundle_models b ON v.bundle_id=b.id
                 WHERE b.category='شورت زنانه دیا'
                 ORDER BY s.sale_date DESC,s.id"""):
            parts=list(db.execute("""SELECT m.category,m.code,m.size,COUNT(*) pieces
               FROM platform_bundle_sale_parts x
               JOIN master_products m ON m.id=x.master_id
               WHERE x.sale_id=? GROUP BY m.id""",(r["id"],)))
            # platform_bundle_sale_parts.units are total items for ALL sold packs.
            if parts:
                parts=list(db.execute("""SELECT m.category,m.code,m.size,
                   SUM(x.units) pieces FROM platform_bundle_sale_parts x
                   JOIN master_products m ON m.id=x.master_id
                   WHERE x.sale_id=? GROUP BY m.id""",(r["id"],)))
            if not parts or any(x["category"]!="شورت زنانه دیا" or x["pieces"]%r["packs"] for x in parts):
                skipped["invalid_bundle_parts"]+=1
                continue
            desc=[(x["code"],x["size"],x["pieces"]//r["packs"]) for x in parts]
            goal=expected(desc)
            if goal is None:continue
            old=(int(r["cogs_toman"])//int(r["packs"])) if r["cogs_toman"] is not None and int(r["cogs_toman"])%int(r["packs"])==0 else None
            emit("platform-bundle",str(r["channel"])+":"+str(r["id"]),r["sale_date"],r["title"],
                 r["packs"],sum(x[2] for x in desc),old,goal)
    if has("dia_aban_manual_backfill"):
        bad=list(db.execute("""SELECT row_key,packs,units,unit_cost_toman
            FROM dia_aban_manual_backfill
            WHERE batch_key='dia-aban-1405-days-01-15-v1'"""))
        mismatch=0
        for r in bad:
            if r["packs"]==0 or r["units"]%r["packs"]:continue
            # Full composition is stored in a JSON map; 1-15 Aban is already
            # consistently valued at 65k per piece, as previewed earlier.
            if r["unit_cost_toman"] != (r["units"]//r["packs"])*65000:
                mismatch+=1
        print("DIA_ABAN_1_TO_15_ROWS",len(bad),"mismatches_vs_confirmed_history",mismatch)
    print("DISCREPANT_POSTED_SALE_ROWS",n)
    print("REVIEWED_COGS_INCREASE_TOMAN",total_delta)
    print("REVIEWED_PROFIT_DECREASE_TOMAN",total_delta)
    print("SKIPPED",dict(skipped))
    print("DIA_COGS_PREVIEW_READONLY_OK")
finally:
    db.close()
