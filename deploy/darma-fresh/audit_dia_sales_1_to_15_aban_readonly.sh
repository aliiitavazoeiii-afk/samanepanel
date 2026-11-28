#!/usr/bin/env bash
# Read-only DIA women's underwear sales verification for 1-15 Aban 1405.
# No sale/inventory/pricing/cost write. 1 Aban = 2026-10-23, 15 Aban = 2026-11-06.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
docker compose -f compose.fresh.yml exec -T sister-digikala python - <<'PY'
import sqlite3,os
from collections import defaultdict
p=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
db=sqlite3.connect("file:"+p+"?mode=ro",uri=True)
db.row_factory=sqlite3.Row
db.execute("PRAGMA query_only=ON")
start,end="2026-10-23","2026-11-06"
day5="2026-10-27"
date5azar="2026-11-26"
print("PERIOD_1405_08_01_TO_1405_08_15",start,end)
rows=list(db.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,s.price_toman,
   s.fee_toman,s.cost_toman,p.title,p.master_id
 FROM sales s JOIN products p ON p.variant_id=s.variant_id
 WHERE s.sale_date BETWEEN ? AND ? ORDER BY s.sale_date,s.variant_id""",(start,end)))
dia=[]
for r in rows:
 v=dict(r)
 parts=list(db.execute("""SELECT m.category,m.size,m.color,COUNT(x.master_id) units
 FROM dk_variant_parts x JOIN master_products m ON m.id=x.master_id
 WHERE x.variant_id=? GROUP BY m.category,m.size,m.color""",(v["variant_id"],)))
 if not parts and v["master_id"] is not None:
  parts=list(db.execute("""SELECT category,size,color,1 units FROM master_products WHERE id=?""",(v["master_id"],)))
 is_dia=bool(parts) and all(x["category"]=="شورت زنانه دیا" for x in parts)
 if not parts and "دیا" in v["title"] and "دارما" not in v["title"]:
  is_dia=True
 if not is_dia:continue
 v["parts"]=[dict(x) for x in parts]
 v["units"]=int(v["qty"])*sum(x["units"] for x in parts) if parts else None
 v["gross"]=int(v["qty"])*int(v["price_toman"])
 dia.append(v)
tot_packs=sum(x["qty"] for x in dia)
tot_known_units=sum(x["units"] or 0 for x in dia)
tot_revenue=sum(x["gross"] for x in dia)
print("DIA_DIGIKALA_1_TO_15_ABAN_PACKS",tot_packs)
print("DIA_DIGIKALA_GROSS_TOMAN",tot_revenue)
print("DIA_DIGIKALA_KNOWN_PHYSICAL_UNITS",tot_known_units)
print("DIA_DIGIKALA_LINES",len(dia))
for r in dia:
 print("DIA_SALE",r["sale_date"],"SOURCE",r["source"],"VID",r["variant_id"],
       "PACKS",r["qty"],"UNIT_PRICE",r["price_toman"],"GROSS",r["gross"],
       "SIZE_COLOR",[f'{x["size"]}:{x["color"]}x{x["units"]}' for x in r["parts"]],
       "TITLE",r["title"][:105])
print("=== FIVE ABAN DIA THREE-PACKS ===")
day3=[]
for r in dia:
 if r["sale_date"]!=day5:continue
 if sum(x["units"] for x in r["parts"])!=3:continue
 day3.append(r)
for r in day3:
 print("FIVE_ABAN_3PACK",r["variant_id"],"PACKS",r["qty"],
       "PRICE",r["price_toman"],"GROSS",r["gross"],"TITLE",r["title"][:90])
print("FIVE_ABAN_3PACK_TOTAL",sum(r["qty"] for r in day3),
      "GROSS",sum(r["gross"] for r in day3))
print("=== OTHER DIA CHANNEL ENTRIES (MAY BE DISTINCT, NOT COMBINED WITH DK) ===")
tables={r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
for t in ("platform_sales","platform_bundle_sales"):
 if t not in tables:continue
 if t=="platform_sales":
  query="""SELECT s.sale_date,s.channel,s.packs,s.units,s.gross_toman,
       l.title,m.category
       FROM platform_sales s
       JOIN platform_listings l ON l.id=s.listing_id
       JOIN master_products m ON m.id=l.master_id
       WHERE s.sale_date BETWEEN ? AND ? AND m.category='شورت زنانه دیا'"""
 else:
  query="""SELECT s.sale_date,s.channel,s.packs,s.units,s.gross_toman,
       b.title||' / '||v.size title,b.category
       FROM platform_bundle_sales s
       JOIN platform_bundle_variants v ON v.id=s.variant_id
       JOIN platform_bundle_models b ON b.id=v.bundle_id
       WHERE s.sale_date BETWEEN ? AND ? AND b.category='شورت زنانه دیا'"""
 try:entries=list(db.execute(query,(start,end)))
 except sqlite3.OperationalError as exc:
  print("CHANNEL_REPORT_UNAVAILABLE",t,str(exc));continue
 for r in entries:print("DIA_OTHER_CHANNEL",t,dict(r))
 print("DIA_OTHER_CHANNEL_TOTAL",t,sum(r["packs"] for r in entries),sum(r["gross_toman"] for r in entries))
print("=== M NAVY AND STRIPE SKU SETTINGS; NO CHANGE ===")
for r in db.execute("""SELECT id,code,title,size,color,cost_toman,
 seller_stock,khorshid_stock
 FROM master_products WHERE category='شورت زنانه دیا' AND size='M'
 AND (color LIKE '%سرمه%' OR color LIKE '%راه%' OR code IN ('DI-W-01','DI-W-02'))
 ORDER BY code,color,id"""):
 print("DIA_M_SKU",dict(r))
if "master_cost_history" in tables:
 for r in db.execute("""SELECT category,size,effective_date,cost_toman FROM master_cost_history
 WHERE category='شورت زنانه دیا' ORDER BY effective_date DESC LIMIT 8"""):
  print("CATEGORY_WIDE_COST_RULE",dict(r))
print("REQUESTED_M_SPECIAL_FROM",date5azar,"SELLING_PRICE_TOMAN",130000,"PURCHASE_COST_TOMAN",25000)
db.close()
print("READ_ONLY_DIA_AUDIT_DONE")
PY
