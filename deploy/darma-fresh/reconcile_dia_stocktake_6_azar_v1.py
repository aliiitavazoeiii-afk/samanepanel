"""Reconcile confirmed whole-DIA 6 Azar 1405 *morning* physical stocktake.

Dry-run unless --apply. Called only against a verified online backup of the
live /data/sales.sqlite3. Keeps historical sales, prices, finances and other
brands intact. Signed balances are intentional for not-yet-recorded purchases.
"""
import argparse
import hashlib
import json
import os
import sqlite3
from collections import Counter,defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

START="2026-11-27"
BATCH="dia-stocktake:2026-11-27:v1:"
SIZES=("M","L","XL","XXL")
BASE={
 "DI-W-04":(1,8,28,32),
 "DI-W-02":(125,241,129,121),
 "DI-W-03":(4,0,142,311),
 "DI-W-01":(49,127,50,0)
}
COLORS={"DI-W-04":"مشکی","DI-W-02":"سرمه‌ای","DI-W-03":"سفید","DI-W-01":"راه‌راه"}
COL="seller_stock"
DB=os.environ.get("SALES_DB_PATH","/data/sales.sqlite3")
EXPECTED_NET_DELTA=-331
# Lock production adjustment to the exact preview explicitly reviewed by user.
EXPECTED_SOURCE_DIGEST="757ce9b554c039e1b1463ef8dcb9a9c54b61c92cb9041917591216cf4a94d7e2"

def connect(readonly=False):
    path=("file:"+DB+"?mode=ro") if readonly else DB
    c=sqlite3.connect(path,uri=readonly,timeout=15,isolation_level=None)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA busy_timeout=15000")
    return c

def records(c,sql,args=()):
    return [dict(r) for r in c.execute(sql,args)]

def exists(c,name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def assess(c):
    if not exists(c,"master_stock_events") or not exists(c,"dk_variant_parts"):
        raise RuntimeError("Missing stock ledger or DigiKala pack component table")
    all_dia=records(c,"""SELECT id,code,size,color,seller_stock,khorshid_stock,digikala_stock
        FROM master_products WHERE category='شورت زنانه دیا' ORDER BY id""")
    skus={}
    for s in all_dia:
        key=(s["code"],s["size"])
        if key in skus:raise RuntimeError("Duplicate physical DIA product: "+repr(key))
        skus[key]=s
    expected_keys={(code,size) for code in BASE for size in SIZES}
    if set(skus)!=expected_keys or len(all_dia)!=16:
        raise RuntimeError("Physical DIA stock list differs from counted 16 items: "+repr(sorted(set(skus)^expected_keys)))
    ids={s["id"]:s for s in all_dia}
    if any(int(s["digikala_stock"] or 0)!=0 or int(s["khorshid_stock"] or 0)!=0 for s in all_dia):
        raise RuntimeError("Non-home DIA warehouse balances exist; do not silently shift stock between warehouses")
    existing=int(c.execute("SELECT COUNT(*) FROM master_stock_events WHERE reference LIKE ?",(BATCH+"%",)).fetchone()[0])
    if existing:
        raise RuntimeError("6 Azar physical stocktake already applied ("+str(existing)+" event rows); refuse duplicate")

    movements=defaultdict(Counter)
    evidence=[]
    unresolved=[]
    for s in records(c,"""SELECT s.sale_date,s.source,s.variant_id,s.qty,p.master_id,p.title,p.category
          FROM sales s JOIN products p ON p.variant_id=s.variant_id
          WHERE s.sale_date>=? ORDER BY s.sale_date,s.variant_id,s.source""",(START,)):
        parts=records(c,"SELECT master_id,COUNT(*) AS units FROM dk_variant_parts WHERE variant_id=? GROUP BY master_id",(s["variant_id"],))
        if not parts and s["master_id"] is not None:
            if "مجموعه" in str(s["title"] or "") and ("عددی" in str(s["title"]) or "تایی" in str(s["title"])):
                unresolved.append("Unverified multi-pack: "+str(s))
                continue
            parts=[{"master_id":s["master_id"],"units":1}]
        if not parts:
            if "دیا" in str(s["category"]) or "دیا" in str(s["title"]):
                unresolved.append("DIA sale has no physical mapping: "+str(s))
            continue
        if not any(p["master_id"] in ids for p in parts):continue
        if s["source"]!="seller":
            unresolved.append("DIA sale uses non-home source: "+str(s))
            continue
        for p in parts:
            if p["master_id"] not in ids:
                unresolved.append("Mixed-brand DIA pack: "+str(s))
                continue
            units=int(s["qty"])*int(p["units"])
            if units<=0:raise RuntimeError("Non-positive sale units in "+str(s))
            movements[p["master_id"]]["digikala_sale"]-=units
            evidence.append(("sale",s["sale_date"],s["source"],s["variant_id"],p["master_id"],units))

    if exists(c,"platform_sales"):
        for x in records(c,"""SELECT s.id,s.sale_date,s.channel,s.warehouse,s.units,l.master_id
         FROM platform_sales s JOIN platform_listings l ON l.id=s.listing_id
         WHERE s.sale_date>=?""",(START,)):
            if x["master_id"] not in ids:continue
            if x["warehouse"]!="home":
                unresolved.append("Other platform sale used non-home source: "+str(x))
                continue
            movements[x["master_id"]]["platform_sale"]-=int(x["units"])
            evidence.append(("platform-sale",x["sale_date"],x["channel"],x["id"],x["master_id"],int(x["units"])))

    if exists(c,"platform_bundle_sales"):
        for x in records(c,"""SELECT s.id,s.sale_date,s.channel,s.warehouse,p.master_id,p.units
          FROM platform_bundle_sales s JOIN platform_bundle_sale_parts p ON p.sale_id=s.id
          WHERE s.sale_date>=?""",(START,)):
            if x["master_id"] not in ids:continue
            if x["warehouse"]!="home":
                unresolved.append("Other platform pack used non-home source: "+str(x))
                continue
            movements[x["master_id"]]["platform_sale"]-=int(x["units"])
            evidence.append(("bundle-sale",x["sale_date"],x["channel"],x["id"],x["master_id"],int(x["units"])))

    if exists(c,"sister_purchase_orders"):
        for x in records(c,"""SELECT p.id,p.purchase_date,p.warehouse,l.master_id,l.quantity
          FROM sister_purchase_orders p JOIN sister_purchase_lines l ON l.purchase_id=p.id
          WHERE p.purchase_date>=?""",(START,)):
            if x["master_id"] not in ids:continue
            if x["warehouse"]!="home":
                unresolved.append("Purchase added to different warehouse: "+str(x))
                continue
            movements[x["master_id"]]["purchase"]+=int(x["quantity"])
            evidence.append(("purchase",x["purchase_date"],x["warehouse"],x["id"],x["master_id"],int(x["quantity"])))

    # No post-count physical reset/correction may be silently discarded.
    # Check *all* DIA ledger events (not just the last 5000 rows).
    tehran=timezone(timedelta(hours=3,minutes=30))
    unusual=[]
    for e in records(c,"""SELECT occurred_at,master_id,source,delta,reference
         FROM master_stock_events WHERE master_id IN ("""+",".join("?"*len(ids))+") ORDER BY id",tuple(ids)):
        try:
            t=datetime.fromisoformat(str(e["occurred_at"]).replace("Z","+00:00"))
            if t.tzinfo is None:t=t.replace(tzinfo=timezone.utc)
            local_day=t.astimezone(tehran).date().isoformat()
        except ValueError:
            unresolved.append("Unparsable stock event date: "+str(e))
            continue
        if local_day<START:continue
        ref=str(e["reference"] or "")
        if ref.startswith(("manual:","adjust:","void-digikala:","sister-invoice:","factory-invoice:")):
            unusual.append(e)
        elif not ref.startswith(("digikala:","daily-sale:","platform:","platform-v4:",
              "supplier-purchase:","purchase:","transfer:","bulk-transfer:")):
            unusual.append(e)
    if unusual:unresolved.extend("Unexpected stock event after count: "+str(e) for e in unusual)
    if unresolved:raise RuntimeError("Cannot reconcile safely: "+"; ".join(unresolved[:12]))

    result=[]
    for code in BASE:
        for i,size in enumerate(SIZES):
            s=skus[code,size]
            start=BASE[code][i]
            moves=movements[s["id"]]
            target=start+sum(moves.values())
            current=int(s[COL])
            result.append({
              "id":int(s["id"]),"code":code,"color":COLORS[code],"size":size,
              "start_6_azar":start,"sale_digikala":int(moves["digikala_sale"]),
              "other_sale":int(moves["platform_sale"]),
              "purchases_posted":int(moves["purchase"]),
              "before":current,"target":target,"delta":target-current,
              "other_warehouse_balances":[int(s["khorshid_stock"]),int(s["digikala_stock"])]
            })
    totals={key:sum(x[key] for x in result)
            for key in ("start_6_azar","sale_digikala","other_sale","purchases_posted","before","target","delta")}
    if totals["start_6_azar"]!=1368:
        raise RuntimeError("6 Azar physical total differs from confirmed 1368")
    if totals["delta"]!=EXPECTED_NET_DELTA:
        raise RuntimeError("Live net stock mismatch changed from reviewed -331; stop for a fresh audit: "+repr(totals))
    # Hash both the intended physical result and the contributing live records.
    evidence.sort(key=repr)
    canonical=json.dumps({"rows":result,"evidence":evidence},
        ensure_ascii=False,sort_keys=True,separators=(",",":"))
    digest=hashlib.sha256(canonical.encode()).hexdigest()
    return result,totals,digest

def display(rows,totals,digest):
    print("DIA_6_AZAR_STOCKTAKE_RECONCILIATION_PREVIEW")
    print("6 Azar physical count includes all DIA stock; old Aban sales not deducted again")
    print("COLOR|SIZE|COUNT_6_AZAR|DIGIKALA_DELTA|OTHER_SALES|PURCHASES|CURRENT_ERP|PROPOSED|CHANGE")
    for x in rows:
        print("{color}|{size}|{start_6_azar}|{sale_digikala}|{other_sale}|{purchases_posted}|{before}|{target}|{delta}".format(**x))
    print("TOTALS="+json.dumps(totals,ensure_ascii=False,sort_keys=True))
    print("SOURCE_DIGEST="+digest)
    print("NEGATIVE_VALUES_RETAINED="+json.dumps(
        [x["code"]+"/"+x["size"]+":"+str(x["target"]) for x in rows if x["target"]<0],
        ensure_ascii=False))
    print("NO_SALES_OR_FINANCIAL_RECORDS_REWRITTEN_BY_PREVIEW")

def sha_rows(c,sql):
    h=hashlib.sha256()
    for r in c.execute(sql):
        h.update(repr(tuple(r)).encode())
        h.update(b"\\n")
    return h.hexdigest()

def apply(rows,totals,digest):
    if DB!="/data/sales.sqlite3":
        raise RuntimeError("Refuse unexpected database path: "+DB)
    backup=Path("/dia-stocktake-backup/sales-before-dia-stocktake.sqlite3")
    if not backup.parent.exists():raise RuntimeError("Mounted backup directory missing")
    if backup.exists():raise RuntimeError("Refuse existing backup path")
    src=connect(readonly=True)
    dst=sqlite3.connect(str(backup))
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise RuntimeError("SQLite backup integrity check failed")
        dst.row_factory=sqlite3.Row
        br,bt,bd=assess(dst)
        if (br,bt,bd)!=(rows,totals,digest):
            raise RuntimeError("Online backup differs from reviewed live data")
        print("ONLINE_SQLITE_BACKUP_VERIFIED_OK",str(backup))
    finally:
        dst.close()
        src.close()

    db=connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        updated,check_totals,check_digest=assess(db)
        if check_digest!=digest or updated!=rows or check_totals!=totals:
            raise RuntimeError("Stock/sales changed since backup; rollback without adjustment")
        sales_before=sha_rows(db,"SELECT * FROM sales ORDER BY sale_date,source,variant_id")
        other_before=sha_rows(db,"SELECT * FROM master_products WHERE category<>'شورت زنانه دیا' ORDER BY id")
        finance_before=sha_rows(db,"SELECT * FROM sister_finance_movements ORDER BY id") if exists(db,"sister_finance_movements") else ""
        stamp=datetime.now(timezone.utc).isoformat()
        for r in rows:
            db.execute("UPDATE master_products SET seller_stock=?,updated_at=? WHERE id=? AND seller_stock=?",
                       (r["target"],stamp,r["id"],r["before"]))
            if db.execute("SELECT changes()").fetchone()[0]!=1:
                raise RuntimeError("Concurrent DIA balance change: "+r["code"]+"/"+r["size"])
            db.execute("""INSERT INTO master_stock_events
                  (occurred_at,master_id,source,delta,balance_after,reference)
                  VALUES(?,?,?,?,?,?)""",
                (stamp,r["id"],"home",r["delta"],r["target"],
                 BATCH+r["code"]+":"+r["size"]+":physically-counted-1368"))
        if sha_rows(db,"SELECT * FROM sales ORDER BY sale_date,source,variant_id")!=sales_before:
            raise RuntimeError("Sales unexpectedly modified; rollback")
        if sha_rows(db,"SELECT * FROM master_products WHERE category<>'شورت زنانه دیا' ORDER BY id")!=other_before:
            raise RuntimeError("Other business balances modified; rollback")
        if finance_before and sha_rows(db,"SELECT * FROM sister_finance_movements ORDER BY id")!=finance_before:
            raise RuntimeError("Financial movements modified; rollback")
        for r in rows:
            actual=db.execute("SELECT seller_stock FROM master_products WHERE id=?",(r["id"],)).fetchone()[0]
            if actual!=r["target"]:raise RuntimeError("Post-update mismatch "+str(r))
        db.execute("COMMIT")
        print("DIA_6_AZAR_STOCKTAKE_APPLIED_OK")
        print("UNITS_ADJUSTED="+str(totals["delta"]))
        print("ALL_16_DIA_SKUS_CORRECTED_WITH_AUDIT_EVENTS_OK")
        print("OTHER_BUSINESSES_SALES_FINANCES_UNCHANGED_OK")
        print("ONLINE_BACKUP="+str(backup))
    except BaseException:
        if db.in_transaction:db.execute("ROLLBACK")
        raise
    finally:
        db.close()

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--apply",action="store_true")
    args=a.parse_args()
    if DB!="/data/sales.sqlite3":
        raise RuntimeError("Refuse unexpected database path: "+DB)
    db=connect(readonly=True)
    try: rows,totals,digest=assess(db)
    finally:db.close()
    display(rows,totals,digest)
    if digest!=EXPECTED_SOURCE_DIGEST:
        raise RuntimeError("STOP_REVIEWED_PREVIEW_CHANGED: DIA sales or stock has changed since the approved 6 Azar preview; do not apply.")
    if args.apply:apply(rows,totals,digest)
    else:print("DRY_RUN_ONLY_NO_DATABASE_CHANGE_OK")

if __name__=="__main__":
    main()
