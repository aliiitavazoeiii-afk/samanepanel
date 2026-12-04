"""Correct ONLY four explicitly unshipped DIA DigiKala rows on 11 Azar 1405.

Rows are selected by exact date (2026-12-02), source (seller), variant ID,
expected quantities and product title. The four listings are 12 packs = 33
physical items ONLY if their actual mapping confirms the pack composition.

Default: read-only assessment. --apply: online backup + atomic, audited
correction. The separate disputed men's 669 / yashmi 3XL is excluded.
Never re-run an already applied batch.
"""
import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

DAY = "2026-12-02"
SOURCE = "seller"
DB = os.getenv("SALES_DB_PATH", "/data/sales.sqlite3")
BATCH = "dia-unshipped-2026-12-02-four-variants-v1"

# variant, entire recorded pack count to reverse, required name, physical colors
TARGETS = (
    (67312039, 7, "BLK-WH-NVY", ("مشکی", "سفید", "سرمه ای")),
    (67254461, 1, "BK-WH", ("مشکی", "سفید")),
    (67255155, 2, "BLK-WH-NVY", ("مشکی", "سفید", "سرمه ای")),
    (67254485, 2, "BK-WH", ("مشکی", "سفید")),
)
EXPECTED_PACKS = 12
EXPECTED_PHYSICAL_UNITS = 33

def connect(ro):
    db = sqlite3.connect("file:" + DB + "?mode=ro" if ro else DB,
                         uri=ro, timeout=20, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=20000")
    db.execute("PRAGMA foreign_keys=ON")
    return db

def exists(db, table):
    return bool(db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone())

def snapshot(db):
    from daily_sales_service.digikala_auto_link import normal_color
    from daily_sales_service.sister_finance_logic import platform_balances
    if exists(db,"dia_unshipped_corrections"):
        if db.execute("SELECT 1 FROM dia_unshipped_corrections WHERE batch=?", (BATCH,)).fetchone():
            raise RuntimeError("STOP_ALREADY_APPLIED: correction must not be posted twice")
    rows=[]
    restoration=defaultdict(int)
    gross=fees=cogs=claim=0
    for variant, expected_qty, keyword, expected_colors in TARGETS:
        sale=db.execute("""SELECT s.*,p.title,p.category,p.master_id
            FROM sales s JOIN products p ON p.variant_id=s.variant_id
            WHERE s.sale_date=? AND s.source=? AND s.variant_id=?""",
            (DAY,SOURCE,variant)).fetchone()
        if sale is None:
            raise RuntimeError("STOP_MISSING_SALE_OR_WRONG_SOURCE "+str(variant))
        sale=dict(sale)
        if int(sale["qty"])!=expected_qty:
            raise RuntimeError("STOP_CHANGED_QTY "+repr((variant,sale["qty"],expected_qty)))
        if keyword not in str(sale["title"]) or "دیا" not in str(sale["title"]):
            raise RuntimeError("STOP_WRONG_PRODUCT_TITLE "+repr((variant,sale["title"])))
        if "زنانه" not in str(sale["category"]):
            raise RuntimeError("STOP_WRONG_CATEGORY "+repr((variant,sale["category"])))
        # Required: multi-item mapping; never assume an L 3-pack is three black
        # items simply because the variants table has one black master_id.
        components=[dict(r) for r in db.execute(
            """SELECT d.master_id,COUNT(*) units,m.code,m.category,m.size,
                      m.color,m.seller_stock
               FROM dk_variant_parts d
               JOIN master_products m ON m.id=d.master_id
               WHERE d.variant_id=?
               GROUP BY d.master_id
               ORDER BY d.master_id""",(variant,))]
        actual_colors=[]
        for part in components:
            if (part["category"]!="شورت زنانه دیا" or part["size"]!="L"
                or int(part["units"])<1):
                raise RuntimeError("STOP_BAD_PHYSICAL_MAPPING "+repr((variant,part)))
            actual_colors.extend([normal_color(part["color"])]*int(part["units"]))
            restoration[int(part["master_id"])]+=expected_qty*int(part["units"])
        if sorted(actual_colors)!=sorted(normal_color(x) for x in expected_colors):
            raise RuntimeError(
                "STOP_UNVERIFIED_PACK_CONTENT "+repr((variant,actual_colors,expected_colors)))
        if sale["price_toman"] is None or sale["fee_toman"] is None:
            raise RuntimeError("STOP_MISSING_SALE_AMOUNT "+str(variant))
        net_unit=int(sale["price_toman"])-int(sale["fee_toman"])
        if net_unit<=0:
            raise RuntimeError("STOP_INVALID_SALE_NET "+str(variant))
        gross+=expected_qty*int(sale["price_toman"])
        fees+=expected_qty*int(sale["fee_toman"])
        cogs+=expected_qty*int(sale["cost_toman"] or 0)
        claim+=expected_qty*net_unit
        rows.append({"sale":sale,"parts":components,"packs":expected_qty,
                     "pieces":len(actual_colors)*expected_qty,
                     "claim_removed":expected_qty*net_unit})
    if sum(x["packs"] for x in rows)!=EXPECTED_PACKS:
        raise RuntimeError("STOP_WRONG_PACK_TOTAL")
    if sum(x["pieces"] for x in rows)!=EXPECTED_PHYSICAL_UNITS:
        raise RuntimeError("STOP_WRONG_PHYSICAL_TOTAL")
    position=[]
    for mid,units in sorted(restoration.items()):
        master=db.execute("""SELECT id,code,color,size,seller_stock
             FROM master_products WHERE id=?""",(mid,)).fetchone()
        if master is None:
            raise RuntimeError("STOP_MISSING_MASTER "+str(mid))
        master=dict(master)
        position.append({"master_id":mid,"code":master["code"],
                         "color":master["color"],"size":master["size"],
                         "restore":units,"before":int(master["seller_stock"]),
                         "after":int(master["seller_stock"])+units})
    outstanding=int(platform_balances(db)["digikala"]["outstanding"])
    if outstanding<claim:
        raise RuntimeError("STOP_DIGIKALA_ALREADY_SETTLED_OR_INSUFFICIENT_CLAIM "+
                           repr((outstanding,claim)))
    return {"rows":rows,"stocks":position,"gross":gross,"fees":fees,"cogs":cogs,
            "claim":claim,"old_outstanding":outstanding,
            "new_outstanding":outstanding-claim}

def display(info):
    print("READ_ONLY_PREVIEW_FOR_11_AZAR_1405")
    for x in info["rows"]:
        r=x["sale"]
        print("REMOVE",{"variant":r["variant_id"],"title":r["title"],
             "day":r["sale_date"],"source":r["source"],"packages":x["packs"],
             "pieces_restored":x["pieces"],"claim_removed_toman":x["claim_removed"]})
    for x in info["stocks"]:print("STOCK_TO_RESTORE",x)
    print("TOTAL_PACKS_TO_REMOVE",sum(x["packs"] for x in info["rows"]))
    print("TOTAL_PIECES_TO_RESTORE",sum(x["restore"] for x in info["stocks"]))
    print("GROSS_SALES_TO_REMOVE_TOMAN",info["gross"])
    print("DIGIKALA_FEES_TO_REMOVE_TOMAN",info["fees"])
    print("DIGIKALA_CLAIM_TO_REMOVE_TOMAN",info["claim"])
    print("DIGIKALA_CLAIM_AFTER_CORRECTION_TOMAN",info["new_outstanding"])
    print("MODEL_669_NOT_INCLUDED")
    print("ALL_12_AZAR_SALES_UNCHANGED")

def online_backup(db):
    dest_dir=Path("/data/backups/dia-unshipped-11-azar-"+datetime.now(
        timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    dest_dir.mkdir(mode=0o700,parents=True,exist_ok=False)
    filepath=dest_dir/"before.sqlite3"
    copy=sqlite3.connect(filepath)
    try:db.backup(copy,pages=250,sleep=0.01)
    finally:copy.close()
    filepath.chmod(0o600)
    print("PRE_CORRECTION_BACKUP",filepath)

def apply(db,prior):
    db.execute("BEGIN IMMEDIATE")
    try:
        current=snapshot(db)
        if ([(x["sale"],x["parts"]) for x in prior["rows"]] !=
            [(x["sale"],x["parts"]) for x in current["rows"]] or
            prior["stocks"]!=current["stocks"] or
            prior["old_outstanding"]!=current["old_outstanding"]):
            raise RuntimeError("STOP_DATA_CHANGED_SINCE_PREVIEW")
        db.execute("""CREATE TABLE IF NOT EXISTS dia_unshipped_corrections(
          id INTEGER PRIMARY KEY, batch TEXT UNIQUE NOT NULL,
          corrected_at TEXT NOT NULL, original_sales_json TEXT NOT NULL,
          stock_changes_json TEXT NOT NULL, finance_delta_json TEXT NOT NULL)""")
        db.execute("""INSERT INTO dia_unshipped_corrections
          (batch,corrected_at,original_sales_json,stock_changes_json,finance_delta_json)
          VALUES(?,?,?,?,?)""",(
          BATCH,datetime.now(timezone.utc).isoformat(),
          json.dumps([x["sale"] for x in current["rows"]],ensure_ascii=False,sort_keys=True),
          json.dumps(current["stocks"],ensure_ascii=False,sort_keys=True),
          json.dumps({k:current[k] for k in
                ("gross","fees","cogs","claim","old_outstanding","new_outstanding")},
                sort_keys=True)))
        from daily_sales_service.master_engine import now
        for pos in current["stocks"]:
            mid=pos["master_id"]
            db.execute("""UPDATE master_products SET seller_stock=?,updated_at=? WHERE id=?""",
                (pos["after"],now(),mid))
            db.execute("""INSERT INTO master_stock_events
                (occurred_at,master_id,source,delta,balance_after,reference)
                VALUES(?,?,?,?,?,?)""",
                (now(),mid,SOURCE,pos["restore"],pos["after"],BATCH+":"+str(mid)))
        for target in current["rows"]:
            r=target["sale"]
            count=db.execute(
               """DELETE FROM sales WHERE sale_date=? AND source=? AND variant_id=? AND qty=?""",
               (DAY,SOURCE,r["variant_id"],r["qty"])).rowcount
            if count!=1:raise RuntimeError("STOP_CONCURRENT_SALE_CHANGE "+str(r["variant_id"]))
        # Prevent an older import-preview of this day/source from re-posting.
        if exists(db,"previews"):
            for r in db.execute("SELECT token,payload FROM previews").fetchall():
                try:item=json.loads(r["payload"])
                except (ValueError,TypeError):continue
                if item.get("sale_date")==DAY and item.get("source")==SOURCE:
                    db.execute("DELETE FROM previews WHERE token=?",(r["token"],))
        after=snapshot_after(db)
        if after!=current["new_outstanding"]:
            raise RuntimeError("STOP_CLAIM_RECONCILIATION "+repr((after,current["new_outstanding"])))
        db.execute("COMMIT")
        print("DIA_11_AZAR_FOUR_UNSHIPPED_ROWS_CORRECTED_OK")
        print("STOCK_RESTORED_PHYSICAL_PIECES",EXPECTED_PHYSICAL_UNITS)
        print("DIGIKALA_CLAIM_REDUCED_TOMAN",current["claim"])
        print("OTHER_DATES_AND_669_UNCHANGED")
    except BaseException:
        if db.in_transaction:db.execute("ROLLBACK")
        raise

def snapshot_after(db):
    from daily_sales_service.sister_finance_logic import platform_balances
    return int(platform_balances(db)["digikala"]["outstanding"])

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    db=connect(ro=not args.apply)
    try:
        info=snapshot(db)
        display(info)
        if args.apply:
            online_backup(db)
            apply(db,info)
        else:
            print("DRY_RUN_ONLY_NO_DATABASE_CHANGE")
    finally:
        db.close()

if __name__=="__main__":
    main()
