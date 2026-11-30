"""Read-only DIA cost reconciliation. Never updates sales, stock, or ledgers.

Inspect actual historical posted costs, physical pieces per pack and current/
dated SKU cost rules. The stated 65,000 Toman/piece is an audit reference,
NOT a silently applied historical assumption.
"""
import os,sqlite3,json
path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
db=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
db.row_factory=sqlite3.Row

def heading(text):print("\n=== "+text+" ===")
def rows(query,params=(),limit=120):
    for r in db.execute(query+" LIMIT "+str(int(limit)),params):
        print(dict(r))

def exists(name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None

try:
    heading("DIA PHYSICAL MASTER ITEMS: ONE PIECE PER SKU")
    rows("""SELECT id,code,size,color,cost_toman,active,
                   seller_stock,khorshid_stock
            FROM master_products WHERE category='شورت زنانه دیا'
            ORDER BY size,code""",limit=80)
    if exists("master_cost_history"):
        heading("DIA DATED COST RULES")
        rows("""SELECT category,subtype,size,effective_date,cost_toman
            FROM master_cost_history WHERE category='شورت زنانه دیا'
            ORDER BY effective_date DESC,size""",limit=50)
    if exists("master_sku_cost_history"):
        heading("DIA EXACT SKU COST OVERRIDES")
        rows("""SELECT m.code,m.size,m.color,h.effective_date,h.cost_toman
          FROM master_sku_cost_history h
          JOIN master_products m ON m.id=h.master_id
          WHERE m.category='شورت زنانه دیا'
          ORDER BY h.effective_date DESC,m.code""",limit=80)
    if exists("dia_aban_manual_backfill"):
        heading("DIA 1-15 ABAN HISTORICAL SALES, POSTED COST/PACK")
        for r in db.execute("""SELECT row_key,size,packs,units,unit_cost_toman,
                                      unit_price_toman,components_json
          FROM dia_aban_manual_backfill
          ORDER BY row_key"""):
            x=dict(r)
            n=x["units"]//x["packs"] if x["packs"] and x["units"]%x["packs"]==0 else None
            x["physical_items_per_pack"]=n
            x["cost_if_65000_each"]=65000*n if n is not None else None
            x["gap_vs_65k_piece"]=(
                x["unit_cost_toman"]-65000*n
                if n is not None and x["unit_cost_toman"] is not None else None)
            print(x)
    if exists("sales") and exists("dk_variant_parts"):
        heading("ACTUAL DIGIKALA DIA POSTED PACK COST SNAPSHOTS (LATEST 40)")
        rows("""SELECT s.sale_date,s.variant_id,p.title,s.qty AS packs,
            s.cost_toman AS posted_cost_per_pack,
            COALESCE((SELECT SUM(x.units) FROM dk_variant_parts x
                  JOIN master_products m ON m.id=x.master_id
                  WHERE x.variant_id=s.variant_id AND m.category='شورت زنانه دیا'),0)
              AS dia_pieces_per_pack,
            (SELECT COUNT(DISTINCT m.category) FROM dk_variant_parts x
                  JOIN master_products m ON m.id=x.master_id
                  WHERE x.variant_id=s.variant_id) AS different_categories
            FROM sales s JOIN products p ON p.variant_id=s.variant_id
            WHERE EXISTS (SELECT 1 FROM dk_variant_parts x
                 JOIN master_products m ON m.id=x.master_id
                 WHERE x.variant_id=s.variant_id AND m.category='شورت زنانه دیا')
            ORDER BY s.sale_date DESC,s.variant_id DESC""",limit=40)
    if exists("platform_sales"):
        heading("DIA SITE/BASALAM SINGLE LISTING POSTED COSTS")
        rows("""SELECT s.sale_date,s.channel,s.packs,s.units,s.cogs_toman,
            l.title,m.code,m.size
            FROM platform_sales s
            JOIN platform_listings l ON l.id=s.listing_id
            JOIN master_products m ON m.id=l.master_id
            WHERE m.category='شورت زنانه دیا'
            ORDER BY s.sale_date DESC""",limit=30)
    if exists("platform_bundle_sales"):
        heading("DIA SITE/BASALAM BUNDLE POSTED COSTS")
        rows("""SELECT s.sale_date,s.channel,s.packs,s.units,s.cogs_toman,
            b.title,v.size
            FROM platform_bundle_sales s
            JOIN platform_bundle_variants v ON v.id=s.variant_id
            JOIN platform_bundle_models b ON b.id=v.bundle_id
            WHERE b.category='شورت زنانه دیا'
            ORDER BY s.sale_date DESC""",limit=30)
    print("\nDIA_COST_AUDIT_READONLY_DONE")
    print("NO_FINANCIAL_OR_INVENTORY_DATA_MODIFIED")
finally:db.close()
