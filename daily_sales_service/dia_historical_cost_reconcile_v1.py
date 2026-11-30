"""Atomic, audited DIA historical COGS correction; NO stock or revenue postings.

Recalculate per actual physical piece with the user-confirmed rules. Update only
immutable sales COGS snapshots with optimistic CAS + an audit trail. Running
again produces no additional changes. For production --apply requires an exact
expected count and aggregate delta, protecting against a changed live ledger.
"""
import argparse
import hashlib
import json
import os
import sqlite3
from datetime import datetime,timezone
from .dia_pack_cost_v1 import dia_piece_cost
from .engine import ImportErrorDetail

BATCH="dia-aban-1405-days-01-15-v1"
CATEGORY="شورت زنانه دیا"
AUDIT_SCHEMA="""
CREATE TABLE IF NOT EXISTS dia_cogs_correction_audit_v1 (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source TEXT NOT NULL,
 record_key TEXT NOT NULL,
 sale_date TEXT NOT NULL,
 packs INTEGER NOT NULL,
 old_unit_cost INTEGER NOT NULL,
 new_unit_cost INTEGER NOT NULL,
 delta_total INTEGER NOT NULL,
 recorded_at TEXT NOT NULL,
 UNIQUE(source,record_key,old_unit_cost,new_unit_cost)
);
"""

def _table(conn,name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def _pack_cost(parts):
    count=sum(int(p["pieces"]) for p in parts)
    if count<1 or any(int(p["pieces"])<1 for p in parts):
        raise ImportErrorDetail("Invalid DIA physical piece composition")
    if any(p["category"]!=CATEGORY for p in parts):return None
    return sum(dia_piece_cost(dict(p),count)*int(p["pieces"]) for p in parts)

def _record(source,key,day,packs,old,target,details=""):
    if old is None:
        raise ImportErrorDetail("DIA posted COGS is missing for "+source+":"+key)
    if int(packs)<=0 or int(old)<0 or int(target)<0:
        raise ImportErrorDetail("DIA sale quantity / COGS invalid for "+source+":"+key)
    if int(old)==int(target):return None
    return {"source":source,"key":key,"date":day,"packs":int(packs),
            "old":int(old),"new":int(target),
            "delta":(int(target)-int(old))*int(packs),
            "details":details}

def build_plan(conn):
    """Only DIA sales with complete verified physical components are eligible."""
    changes=[]
    if _table(conn,"sales") and _table(conn,"dk_variant_parts"):
        cur=conn.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,s.cost_toman,p.title
         FROM sales s JOIN products p ON p.variant_id=s.variant_id
         WHERE EXISTS (SELECT 1 FROM dk_variant_parts x
           JOIN master_products m ON m.id=x.master_id
           WHERE x.variant_id=s.variant_id AND m.category=?)
         ORDER BY s.sale_date,s.source,s.variant_id""",(CATEGORY,))
        for r in cur:
            parts=[dict(x) for x in conn.execute("""SELECT m.id,m.category,m.code,m.size,
                 COUNT(*) pieces FROM dk_variant_parts x
                 JOIN master_products m ON m.id=x.master_id
                 WHERE x.variant_id=? GROUP BY m.id ORDER BY m.id""",(r["variant_id"],))]
            goal=_pack_cost(parts)
            if goal is None:continue
            change=_record("digikala",
                 str(r["sale_date"])+"/"+str(r["source"])+"/"+str(r["variant_id"]),
                 r["sale_date"],r["qty"],r["cost_toman"],goal,r["title"])
            if change:changes.append(change)
    if _table(conn,"platform_bundle_sales") and _table(conn,"platform_bundle_sale_parts"):
        cur=conn.execute("""SELECT s.id,s.sale_date,s.channel,s.packs,s.cogs_toman,b.pack_qty,b.title
         FROM platform_bundle_sales s
         JOIN platform_bundle_variants v ON v.id=s.variant_id
         JOIN platform_bundle_models b ON b.id=v.bundle_id
         WHERE b.category=? ORDER BY s.id""",(CATEGORY,))
        for r in cur:
            qty=int(r["packs"])
            if qty<=0:raise ImportErrorDetail("DIA platform pack quantity invalid")
            summed=[dict(x) for x in conn.execute("""SELECT m.id,m.category,m.code,m.size,
               SUM(p.units) pieces FROM platform_bundle_sale_parts p
               JOIN master_products m ON m.id=p.master_id
               WHERE p.sale_id=? GROUP BY m.id ORDER BY m.id""",(r["id"],))]
            if not summed or any(int(x["pieces"])%qty for x in summed):
                raise ImportErrorDetail("Inconsistent DIA bundle sale part quantities: "+str(r["id"]))
            parts=[{**x,"pieces":int(x["pieces"])//qty} for x in summed]
            if sum(x["pieces"] for x in parts)!=int(r["pack_qty"]):
                raise ImportErrorDetail("DIA platform pack size changed: "+str(r["id"]))
            goal=_pack_cost(parts)
            if goal is None:continue
            if r["cogs_toman"] is None:
                raise ImportErrorDetail("Missing DIA bundle COGS: "+str(r["id"]))
            old_total=int(r["cogs_toman"])
            if old_total%qty:
                raise ImportErrorDetail("DIA bundle COGS not divisible by packs: "+str(r["id"]))
            change=_record("platform-bundle",
                str(r["channel"])+":"+str(r["id"]),r["sale_date"],qty,
                old_total//qty,goal,r["title"])
            if change:changes.append(change)
    if _table(conn,"dia_aban_manual_backfill"):
        cur=conn.execute("""SELECT batch_key,row_key,sale_date,packs,units,size,
           unit_cost_toman,components_json,title FROM dia_aban_manual_backfill
           WHERE batch_key=? ORDER BY row_key""",(BATCH,))
        for r in cur:
            try:
                comps=json.loads(r["components_json"])
                if not isinstance(comps,dict) or not comps:raise ValueError("empty parts")
                normalized={int(mid):int(n) for mid,n in comps.items()}
                if any(v<1 for v in normalized.values()):raise ValueError("negative part")
            except (ValueError,TypeError):
                raise ImportErrorDetail("Invalid historical DIA component map: "+r["row_key"])
            placeholders=",".join("?" for _ in normalized)
            products=[dict(x) for x in conn.execute(
                "SELECT id,category,code,size FROM master_products WHERE id IN ("+placeholders+")",
                list(normalized))]
            if len(products)!=len(normalized):
                raise ImportErrorDetail("Historical DIA SKU missing for "+r["row_key"])
            parts=[{**x,"pieces":normalized[x["id"]]} for x in products]
            if sum(int(x["pieces"]) for x in parts)*int(r["packs"])!=int(r["units"]):
                raise ImportErrorDetail("Historical DIA unit count mismatch for "+r["row_key"])
            if any(x["size"]!=r["size"] for x in parts):
                raise ImportErrorDetail("Historical DIA size mismatch for "+r["row_key"])
            goal=_pack_cost(parts)
            if goal is None:continue
            change=_record("dia-aban",
               r["batch_key"]+":"+r["row_key"],r["sale_date"],r["packs"],
               r["unit_cost_toman"],goal,r["title"])
            if change:changes.append(change)
    return sorted(changes,key=lambda x:(x["source"],x["date"],x["key"]))

def signature(changes):
    body=json.dumps(changes,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()

def totals(changes):
    return {"rows":len(changes),"total_cogs_delta":sum(x["delta"] for x in changes),
            "total_profit_delta":-sum(x["delta"] for x in changes),
            "digest":signature(changes)}

def _update(conn,x):
    src=x["source"]
    if src=="digikala":
        day,origin,variant=x["key"].split("/")
        changed=conn.execute("""UPDATE sales SET cost_toman=?
          WHERE sale_date=? AND source=? AND variant_id=? AND qty=? AND cost_toman=?""",
          (x["new"],day,origin,int(variant),x["packs"],x["old"])).rowcount
    elif src=="platform-bundle":
        channel,identifier=x["key"].split(":")
        changed=conn.execute("""UPDATE platform_bundle_sales SET cogs_toman=?
          WHERE id=? AND channel=? AND packs=? AND cogs_toman=?""",
          (x["new"]*x["packs"],int(identifier),channel,x["packs"],x["old"]*x["packs"])).rowcount
    elif src=="dia-aban":
        batch,key=x["key"].split(":",1)
        changed=conn.execute("""UPDATE dia_aban_manual_backfill SET unit_cost_toman=?
          WHERE batch_key=? AND row_key=? AND packs=? AND unit_cost_toman=?""",
          (x["new"],batch,key,x["packs"],x["old"])).rowcount
    else:raise ImportErrorDetail("Unknown DIA reconciliation source")
    if changed!=1:
        raise ImportErrorDetail("A DIA sale changed during reconciliation; rollback "+src+":"+x["key"])

def apply(conn,expected_rows,expected_delta,expected_digest=None):
    if expected_rows is None or expected_delta is None or not expected_digest:
        raise ImportErrorDetail("Exact correction row count, total delta and preview digest are required")
    conn.execute("BEGIN IMMEDIATE")
    try:
        changes=build_plan(conn)
        stats=totals(changes)
        if (stats["rows"]!=int(expected_rows) or
            stats["total_cogs_delta"]!=int(expected_delta) or
            stats["digest"]!=expected_digest):
            raise ImportErrorDetail("Live DIA corrections differ from reviewed preview: "+str(stats))
        # No executescript here: sqlite3.executescript implicitly COMMITs an
        # open transaction. Keep all updates and audit rows truly atomic.
        conn.execute("""CREATE TABLE IF NOT EXISTS dia_cogs_correction_audit_v1 (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source TEXT NOT NULL,
 record_key TEXT NOT NULL,
 sale_date TEXT NOT NULL,
 packs INTEGER NOT NULL,
 old_unit_cost INTEGER NOT NULL,
 new_unit_cost INTEGER NOT NULL,
 delta_total INTEGER NOT NULL,
 recorded_at TEXT NOT NULL,
 UNIQUE(source,record_key,old_unit_cost,new_unit_cost))""")
        stamp=datetime.now(timezone.utc).isoformat()
        for x in changes:
            _update(conn,x)
            conn.execute("""INSERT INTO dia_cogs_correction_audit_v1
               (source,record_key,sale_date,packs,old_unit_cost,new_unit_cost,delta_total,recorded_at)
               VALUES(?,?,?,?,?,?,?,?)""",
               (x["source"],x["key"],x["date"],x["packs"],x["old"],x["new"],x["delta"],stamp))
        # Recompute under lock to prove all planned mismatches are resolved.
        remaining=build_plan(conn)
        if remaining:
            raise ImportErrorDetail("DIA post-update audit mismatch; rollback")
        conn.execute("COMMIT")
        return stats
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise

def cli():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--expect-rows",type=int)
    parser.add_argument("--expect-delta",type=int)
    parser.add_argument("--expect-digest")
    args=parser.parse_args()
    # Never let a preview silently modify a live SQLite connection.
    from .app import DB
    if args.apply:
        from .engine import dbconnect
        conn=dbconnect(DB)
    else:
        conn=sqlite3.connect("file:"+str(DB)+"?mode=ro",uri=True)
        conn.row_factory=sqlite3.Row
    try:
        changes=build_plan(conn)
        stats=totals(changes)
        print("DIA_COGS_CORRECTIONS_PREVIEW")
        for x in changes:
            print(json.dumps(x,ensure_ascii=False,sort_keys=True))
        print(json.dumps(stats,ensure_ascii=False,sort_keys=True))
        if args.apply:
            applied=apply(conn,args.expect_rows,args.expect_delta,args.expect_digest)
            print("DIA_COGS_SNAPSHOT_CORRECTION_APPLIED_OK",json.dumps(applied,sort_keys=True))
            print("NO_STOCK_OR_SALE_QTY_OR_SALE_PRICE_OR_FEES_CHANGED")
        else:
            print("DIA_COGS_PREVIEW_READ_ONLY_OK")
    finally:conn.close()
if __name__=="__main__":cli()
