"""Exact audited 11 Azar 1405 unshipped returns, no cross-day corrections.

DIA: four full listing rows, 12 packages / 33 individual pieces.
BODYGUARD: 669 green (user calls yashmi) 3XL, variant 33509802:
           2 registered, ONE handed over, ONE NOT handed over.
           Update sold qty from 2 to 1, restore just one physical piece.

Run with NO flags for strict read-only preview. --apply requires exact
unchanged qty, title, physical components and positive platform claim.
Backup + audit + all stock and sales changes are transactional.
"""
import argparse
import json
import os
import sqlite3
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
DAY="2026-12-02"
SOURCE="seller"
DB=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
BATCH="unshipped:11-azar-1405:dia-four-plus-bg669:v2"
# Variant, registered qty, NOT delivered qty, type, title marker, physical colors.
TARGETS=(
 (67312039,7,7,"dia","BLK-WH-NVY",("مشکی","سفید","سرمه ای")),
 (67254461,1,1,"dia","BK-WH",("مشکی","سفید")),
 (67255155,2,2,"dia","BLK-WH-NVY",("مشکی","سفید","سرمه ای")),
 (67254485,2,2,"dia","BK-WH",("مشکی","سفید")),
 (33509802,2,1,"bodyguard","669",("سبز",)),
)
EXPECTED_REMOVED=13
EXPECTED_RETURNED_PIECES=34

def connect(ro):
 c=sqlite3.connect("file:"+DB+"?mode=ro" if ro else DB,uri=ro,timeout=20,isolation_level=None)
 c.row_factory=sqlite3.Row
 c.execute("PRAGMA busy_timeout=20000")
 c.execute("PRAGMA foreign_keys=ON")
 return c

def table_exists(c,name):
 return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def summary(c):
 from daily_sales_service.digikala_auto_link import normal_color
 from daily_sales_service.sister_finance_logic import platform_balances
 if table_exists(c,"unshipped_digikala_adjustments"):
  if c.execute("SELECT 1 FROM unshipped_digikala_adjustments WHERE batch=?",(BATCH,)).fetchone():
   raise RuntimeError("STOP_ALREADY_APPLIED: do not double-correct")
 # Refuse applying this revision after the older DIA-only batch, if ever applied.
 if table_exists(c,"dia_unshipped_corrections"):
  if c.execute("SELECT 1 FROM dia_unshipped_corrections WHERE batch=?",
               ("dia-unshipped-2026-12-02-four-variants-v1",)).fetchone():
   raise RuntimeError("STOP_OLDER_DIA_CORRECTION_ALREADY_APPLIED")
 stock=defaultdict(int)
 rows=[]
 gross=fees=claim=0
 for vid,expected,remove,kind,token,colors in TARGETS:
  row=c.execute("""SELECT s.*,p.title,p.category,p.master_id
      FROM sales s JOIN products p ON p.variant_id=s.variant_id
      WHERE s.sale_date=? AND s.source=? AND s.variant_id=?""",
      (DAY,SOURCE,vid)).fetchone()
  if row is None:raise RuntimeError("STOP_TARGET_MISSING: "+str(vid))
  sale=dict(row)
  if int(sale["qty"])!=expected or not 0<remove<=expected:
   raise RuntimeError("STOP_QTY_CHANGED: "+repr((vid,sale["qty"],expected)))
  if token not in sale["title"]:
   raise RuntimeError("STOP_TITLE_MISMATCH: "+repr((vid,sale["title"])))
  if kind=="dia":
   if "دیا" not in sale["title"] or "زنانه" not in sale["category"]:
    raise RuntimeError("STOP_NOT_DIA: "+str(vid))
  else:
   if (vid!=33509802 or "669" not in sale["title"]
       or "3XL" not in sale["title"] or "سبز" not in sale["title"]
       or "مردانه" not in sale["category"]):
    raise RuntimeError("STOP_WRONG_669_3XL: "+repr(sale["title"]))
  parts=[dict(x) for x in c.execute("""SELECT d.master_id, COUNT(*) AS units,
                m.code,m.category,m.size,m.color
         FROM dk_variant_parts d JOIN master_products m ON m.id=d.master_id
         WHERE d.variant_id=? GROUP BY d.master_id ORDER BY d.master_id""",(vid,))]
  if kind=="bodyguard" and not parts and sale["master_id"] is not None:
   fallback=c.execute("""SELECT id AS master_id,1 AS units,code,category,size,color
       FROM master_products WHERE id=?""",(sale["master_id"],)).fetchone()
   if fallback:parts=[dict(fallback)]
  physical=[]
  for p in parts:
   if kind=="dia":
    good=p["category"]=="شورت زنانه دیا" and p["size"]=="L"
   else:
    good=p["category"]=="بادیگارد" and p["size"]=="3XL" and p["code"]=="BG-SL-02"
   if not good or int(p["units"])<1:
    raise RuntimeError("STOP_INVALID_STOCK_LINK: "+repr((vid,p)))
   stock[int(p["master_id"])]+=remove*int(p["units"])
   physical.extend([normal_color(p["color"])]*int(p["units"]))
  if sorted(physical)!=sorted(normal_color(x) for x in colors):
   raise RuntimeError("STOP_UNVERIFIED_PACK_COMPOSITION: "+repr((vid,physical,colors)))
  unit_price=int(sale["price_toman"])
  unit_fee=int(sale["fee_toman"])
  if unit_price<=unit_fee or unit_fee<0:
   raise RuntimeError("STOP_BAD_SALE_OR_FEE: "+str(vid))
  net=remove*(unit_price-unit_fee)
  gross+=remove*unit_price
  fees+=remove*unit_fee
  claim+=net
  rows.append({"sale":sale,"components":parts,
      "remove":remove,"remaining":expected-remove,
      "physical_units":len(physical)*remove,"net_claim_removed":net})
 if sum(x["remove"] for x in rows)!=EXPECTED_REMOVED:
  raise RuntimeError("STOP_REMOVED_LISTINGS_TOTAL")
 if sum(stock.values())!=EXPECTED_RETURNED_PIECES:
  raise RuntimeError("STOP_PHYSICAL_UNITS_TOTAL")
 restores=[]
 for mid,qty in sorted(stock.items()):
  m=c.execute("SELECT id,code,size,color,seller_stock FROM master_products WHERE id=?",(mid,)).fetchone()
  if m is None:raise RuntimeError("STOP_MISSING_PHYSICAL_MASTER: "+str(mid))
  restores.append({**dict(m),"qty_restore":qty,"new_stock":int(m["seller_stock"])+qty})
 balances=platform_balances(c)
 claim_before=int(balances["digikala"]["outstanding"])
 if claim_before<claim:
  raise RuntimeError("STOP_DIGIKALA_RECEIPTS_EXCEED_REVISED_EARNINGS: "+
                     repr((claim_before,claim)))
 return {"rows":rows,"stock":restores,"gross":gross,"fees":fees,"claim":claim,
         "old_claim":claim_before,"new_claim":claim_before-claim}

def show(state):
 print("READ_ONLY_PREVIEW_11_AZAR_1405")
 for x in state["rows"]:
  r=x["sale"]
  print("ROW",{"variant":r["variant_id"],"title":r["title"],
               "registered":r["qty"],"not_delivered":x["remove"],
               "new_registered":x["remaining"],
               "returned_physical":x["physical_units"],
               "removed_claim_toman":x["net_claim_removed"]})
 for item in state["stock"]:print("RETURN_TO_SELLER_STOCK",item)
 print("LISTINGS_NOT_DELIVERED",sum(x["remove"] for x in state["rows"]))
 print("PHYSICAL_PIECES_TO_RESTORE",sum(x["qty_restore"] for x in state["stock"]))
 print("GROSS_SALES_REMOVED_TOMAN",state["gross"])
 print("DIGIKALA_FEES_REMOVED_TOMAN",state["fees"])
 print("DIGIKALA_RECEIVABLE_REMOVED_TOMAN",state["claim"])
 print("DIGIKALA_RECEIVABLE_AFTER_TOMAN",state["new_claim"])
 print("669_3XL_VARIANT_33509802_REMAINS_SOLD_1")
 print("ALL_12_AZAR_AND_OTHER_SKUS_UNCHANGED")

def backup(c):
 root=Path("/data/backups/unshipped-11-azar-five-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
 root.mkdir(parents=True,mode=0o700,exist_ok=False)
 out=root/"before.sqlite3"
 dst=sqlite3.connect(str(out))
 try:c.backup(dst,pages=250,sleep=0.02)
 finally:dst.close()
 out.chmod(0o600)
 print("ONLINE_BACKUP_OK",str(out))

def apply(c,before):
 c.execute("BEGIN IMMEDIATE")
 try:
  fresh=summary(c)
  for field in ("rows","stock","old_claim","new_claim","gross","fees"):
   if fresh[field]!=before[field]:
    raise RuntimeError("STOP_STATE_CHANGED_SINCE_PREVIEW: "+field)
  c.execute("""CREATE TABLE IF NOT EXISTS unshipped_digikala_adjustments(
    id INTEGER PRIMARY KEY, batch TEXT NOT NULL UNIQUE,
    corrected_at TEXT NOT NULL,
    sales_before_json TEXT NOT NULL,
    restored_stock_json TEXT NOT NULL,
    financial_delta_json TEXT NOT NULL)""")
  c.execute("""INSERT INTO unshipped_digikala_adjustments
     (batch,corrected_at,sales_before_json,restored_stock_json,financial_delta_json)
     VALUES (?,?,?,?,?)""",(
    BATCH,datetime.now(timezone.utc).isoformat(),
    json.dumps([x["sale"] for x in fresh["rows"]],ensure_ascii=False,sort_keys=True),
    json.dumps(fresh["stock"],ensure_ascii=False,sort_keys=True),
    json.dumps({k:fresh[k] for k in ("gross","fees","claim","old_claim","new_claim")},sort_keys=True)))
  timestamp=datetime.now(timezone.utc).isoformat()
  for m in fresh["stock"]:
   mid=int(m["id"])
   changed=c.execute("""UPDATE master_products SET seller_stock=?,updated_at=?
         WHERE id=? AND seller_stock=?""",
         (m["new_stock"],timestamp,mid,m["seller_stock"])).rowcount
   if changed!=1:raise RuntimeError("STOP_STOCK_CHANGED: "+str(mid))
   c.execute("""INSERT INTO master_stock_events
     (occurred_at,master_id,source,delta,balance_after,reference)
     VALUES(?,?,?,?,?,?)""",
     (timestamp,mid,SOURCE,m["qty_restore"],m["new_stock"],BATCH+":"+str(mid)))
  for x in fresh["rows"]:
   vid=int(x["sale"]["variant_id"])
   previous=int(x["sale"]["qty"])
   current=int(x["remaining"])
   if current:
    count=c.execute("""UPDATE sales SET qty=?
        WHERE sale_date=? AND source=? AND variant_id=? AND qty=?""",
        (current,DAY,SOURCE,vid,previous)).rowcount
   else:
    count=c.execute("""DELETE FROM sales
        WHERE sale_date=? AND source=? AND variant_id=? AND qty=?""",
        (DAY,SOURCE,vid,previous)).rowcount
   if count!=1:raise RuntimeError("STOP_SALE_CHANGED: "+str(vid))
  # Re-uploading a cached whole-day preview would silently reintroduce rows.
  if table_exists(c,"previews"):
   for r in c.execute("SELECT token,payload FROM previews").fetchall():
    try:payload=json.loads(r["payload"])
    except (TypeError,ValueError):continue
    if payload.get("sale_date")==DAY and payload.get("source")==SOURCE:
     c.execute("DELETE FROM previews WHERE token=?",(r["token"],))
  from daily_sales_service.sister_finance_logic import platform_balances
  net_after=int(platform_balances(c)["digikala"]["outstanding"])
  if net_after!=fresh["new_claim"]:
   raise RuntimeError("STOP_FINANCE_RECONCILIATION: "+repr((net_after,fresh["new_claim"])))
  row=c.execute("""SELECT qty FROM sales WHERE sale_date=? AND source=? AND variant_id=33509802""",
                (DAY,SOURCE)).fetchone()
  if row is None or int(row["qty"])!=1:
   raise RuntimeError("STOP_669_MUST_REMAIN_ONE_REGISTERED")
  c.execute("COMMIT")
  print("FIVE_11_AZAR_ROWS_CORRECTED_OK")
  print("RESTORED_PHYSICAL_PIECES",EXPECTED_RETURNED_PIECES)
  print("669_REGISTERED_AFTER 1")
  print("FINANCIAL_RECONCILIATION_OK")
 except BaseException:
  if c.in_transaction:c.execute("ROLLBACK")
  raise

def main():
 p=argparse.ArgumentParser()
 p.add_argument("--apply",action="store_true")
 args=p.parse_args()
 c=connect(ro=not args.apply)
 try:
  before=summary(c)
  show(before)
  if args.apply:
   backup(c)
   apply(c,before)
  else:print("DRY_RUN_NO_DATABASE_CHANGES")
 finally:c.close()

if __name__=="__main__":main()
