"""Strict dated DIA singles repricing: design 24 (M/L/XL) and navy M ONLY.

Effective 1405/09/05 = 2026-11-26. Historical sale snapshots,
bundles, other designs/sizes, stock, and category-wide costs are unchanged.
"""
import argparse
import os
import sqlite3
from .engine import ImportErrorDetail
from .master_engine import now
from .effective_costs import dated_cost,valid_date

EFFECTIVE="2026-11-26"
SELL_TOMAN=130000
COST_TOMAN=25000
BATCH="dia-24-all-three-sizes-and-navy-m-1405-09-05-v1"
TARGETS=(("DI-W-01","راه راه مشکی","M","24 / 36-38"),
         ("DI-W-01","راه راه مشکی","L","24 / 38-40"),
         ("DI-W-01","راه راه مشکی","XL","24 / 40-42"),
         ("DI-W-02","سرمه ای","M","navy / 36-38"))
AUDIT_SCHEMA="""
CREATE TABLE IF NOT EXISTS dia_target_price_audit (
 batch_key TEXT NOT NULL,
 master_id INTEGER NOT NULL,
 variant_id INTEGER NOT NULL DEFAULT 0,
 effective_date TEXT NOT NULL,
 sale_price_toman INTEGER NOT NULL,
 cost_toman INTEGER NOT NULL,
 before_price_toman INTEGER,
 before_cost_toman INTEGER,
 recorded_at TEXT NOT NULL,
 PRIMARY KEY(batch_key,master_id,variant_id)
)
"""

def _discover(conn):
    # Require all four and ensure no wrong model, color, or size is targeted.
    master_map={}
    for code,color,size,label in TARGETS:
        rows=list(conn.execute("""SELECT * FROM master_products
            WHERE category='شورت زنانه دیا' AND code=? AND color=?
              AND size=? AND active=1""",(code,color,size)))
        if len(rows)!=1:
            raise ImportErrorDetail("شناسه کالا دقیق و یکتا نیست: "+label+" "+str(len(rows)))
        x=dict(rows[0])
        master_map[int(x["id"])]=x
    if len(master_map)!=4:
        raise ImportErrorDetail("چهار SKU متمایز لازم است.")
    from .digikala_auto_link import parts_for
    variants=[]
    for row in conn.execute("SELECT * FROM products WHERE master_id IS NOT NULL"):
        p=dict(row)
        parts=parts_for(conn,int(p["variant_id"]),int(p["master_id"]))
        if len(parts)!=1 or int(parts[0][1])!=1 or int(parts[0][0]) not in master_map:
            continue # Never change mixed / 2-pack / 3-pack variants.
        if not p["active"]:
            continue # Inactive products retain their prior data.
        vid=int(p["variant_id"])
        variants.append((vid,int(parts[0][0]),p["title"]))
    # Some single-unit linked listings may have an unrelated representative
    # master_id. Find them too but never use title text to guess matching.
    seen={v[0] for v in variants}
    for r in conn.execute("""SELECT DISTINCT p.* FROM products p
        JOIN dk_variant_parts d ON d.variant_id=p.variant_id
        WHERE p.active=1"""):
        p=dict(r)
        vid=int(p["variant_id"])
        if vid in seen:continue
        parts=parts_for(conn,vid,p["master_id"])
        if len(parts)==1 and int(parts[0][1])==1 and int(parts[0][0]) in master_map:
            variants.append((vid,int(parts[0][0]),p["title"]))
            seen.add(vid)
    variants.sort()
    # A size may have a valid physical SKU without a currently linked
    # marketplace listing. Its per-SKU dated price still applies when a
    # matching single-unit listing is connected later.
    # Refuse if conflicting effective price exists on the desired boundary
    # for any single variant; do not erase operator history.
    same_day=conn.execute("""SELECT variant_id,price_toman FROM dk_dated_sale_prices
        WHERE effective_date=?""",(EFFECTIVE,)).fetchall()
    existing={int(r["variant_id"]):int(r["price_toman"]) for r in same_day}
    for vid,_,_ in variants:
        if vid in existing and existing[vid]!=SELL_TOMAN:
            raise ImportErrorDetail(f"کد {vid} در تاریخ اجرا قیمت تاریخ‌دار متفاوت دارد؛ نیازمند بررسی.")
    # Same-day SKU-specific cost conflict is likewise blocked.
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='master_sku_cost_history'").fetchone():
        same_cost={int(r["master_id"]):int(r["cost_toman"]) for r in conn.execute(
          "SELECT master_id,cost_toman FROM master_sku_cost_history WHERE effective_date=?",
          (EFFECTIVE,))}
        for mid in master_map:
            if mid in same_cost and same_cost[mid]!=COST_TOMAN:
                raise ImportErrorDetail(f"SKU {mid} در تاریخ اجرا بهای خرید متفاوت دارد.")
    # Make explicit price dated overrides win on/after 5 Azar, without a
    # future schedule (if any) being silently overwritten.
    return master_map,variants

def _audit_exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dia_target_price_audit'").fetchone())

def plan(conn):
    master_map,variants=_discover(conn)
    if _audit_exists(conn):
        existing=conn.execute("SELECT COUNT(*) FROM dia_target_price_audit WHERE batch_key=?",(BATCH,)).fetchone()[0]
        if existing:
            raise ImportErrorDetail(f"این اصلاح قبلاً ثبت شده: {existing} سطر حسابرسی")
    from .master_engine import _daily_digikala_price
    old=[]
    for vid,mid,title in variants:
        variant=dict(conn.execute("SELECT * FROM products WHERE variant_id=?",(vid,)).fetchone())
        master=master_map[mid]
        old_price,src=_daily_digikala_price(conn,variant,master,"2026-11-25")
        old.append((vid,mid,title,old_price,src))
    return master_map,old

def show(conn):
    master_map,variants=plan(conn)
    print("DIA_TARGETS",EFFECTIVE,"PRICE",SELL_TOMAN,"COST",COST_TOMAN)
    for mid,master in master_map.items():
        print("TARGET_MASTER",mid,master["code"],master["size"],master["color"],
              "COST_ON_4_AZAR",dated_cost(conn,master,"2026-11-25"),
              "COST_ON_5_AZAR_BEFORE",dated_cost(conn,master,EFFECTIVE))
    for vid,mid,title,old_price,src in variants:
        print("TARGET_SINGLE_VARIANT",vid,"SKU",mid,"OLD_PRICE_4_AZAR",old_price,
              "SOURCE",src,"TITLE",title[:105])
    print("SINGLE_VARIANTS_TO_REPRICE",len(variants))
    print("NO_BUNDLES_OR_OTHER_SKUS_TOUCHED")
    return master_map,variants

def apply(conn):
    master_map,variants=plan(conn)
    stamp=now()
    from .effective_costs import SCHEMA as COST_SCHEMA
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Recheck duplicate / nonmatching mappings within lock, then write.
        fresh_master,fresh_vars=plan(conn)
        if set(fresh_master)!=set(master_map) or fresh_vars!=variants:
            raise ImportErrorDetail("موجودی کدها یا نرخ‌ها بعد از پیش‌نمایش تغییر کرده است.")
        conn.execute("""CREATE TABLE IF NOT EXISTS master_sku_cost_history (
            master_id INTEGER NOT NULL REFERENCES master_products(id),
            effective_date TEXT NOT NULL,
            cost_toman INTEGER NOT NULL CHECK(cost_toman>=0),
            recorded_at TEXT NOT NULL,
            PRIMARY KEY(master_id,effective_date))""")
        conn.execute(AUDIT_SCHEMA)
        conn.execute("""CREATE TABLE IF NOT EXISTS master_sku_sale_price_history (
            master_id INTEGER NOT NULL REFERENCES master_products(id),
            effective_date TEXT NOT NULL,
            price_toman INTEGER NOT NULL CHECK(price_toman>0),
            recorded_at TEXT NOT NULL,
            PRIMARY KEY(master_id,effective_date))""")
        for mid,master in master_map.items():
            old_cost=dated_cost(conn,master,"2026-11-25")
            conn.execute("""INSERT INTO master_sku_cost_history
              (master_id,effective_date,cost_toman,recorded_at)
              VALUES (?,?,?,?)
              ON CONFLICT(master_id,effective_date) DO UPDATE SET
              cost_toman=excluded.cost_toman, recorded_at=excluded.recorded_at""",
              (mid,EFFECTIVE,COST_TOMAN,stamp))
            conn.execute("""INSERT INTO master_sku_sale_price_history
              (master_id,effective_date,price_toman,recorded_at)
              VALUES (?,?,?,?)
              ON CONFLICT(master_id,effective_date) DO UPDATE SET
                price_toman=excluded.price_toman,recorded_at=excluded.recorded_at""",
              (mid,EFFECTIVE,SELL_TOMAN,stamp))
            conn.execute("""INSERT INTO dia_target_price_audit
                (batch_key,master_id,variant_id,effective_date,sale_price_toman,cost_toman,
                 before_price_toman,before_cost_toman,recorded_at)
                 VALUES (?,?,?,?,?,?,?,?,?)""",
                 (BATCH,mid,0,EFFECTIVE,SELL_TOMAN,COST_TOMAN,None,old_cost,stamp))
        for vid,mid,title,old_price,src in variants:
            conn.execute("""INSERT INTO dk_dated_sale_prices
              (variant_id,effective_date,price_toman,recorded_at)
              VALUES (?,?,?,?)
              ON CONFLICT(variant_id,effective_date) DO UPDATE SET
                price_toman=excluded.price_toman,recorded_at=excluded.recorded_at""",
              (vid,EFFECTIVE,SELL_TOMAN,stamp))
            conn.execute("""INSERT INTO dia_target_price_audit
                (batch_key,master_id,variant_id,effective_date,sale_price_toman,cost_toman,
                 before_price_toman,before_cost_toman,recorded_at)
                 VALUES (?,?,?,?,?,?,?,?,?)""",
                 (BATCH,mid,vid,EFFECTIVE,SELL_TOMAN,COST_TOMAN,old_price,None,stamp))
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
    print("DIA_24_AND_NAVY_M_PRICES_APPLIED_OK",len(master_map),"SKUS",len(variants),"SINGLE_VARIANTS")

def verify(conn):
    from .master_engine import _daily_digikala_price
    from .effective_costs import dated_cost
    from .digikala_auto_link import parts_for
    if not _audit_exists(conn):
        raise ImportErrorDetail("سند حسابرسی قیمت یافت نشد.")
    master_map,variants=_discover(conn)
    for mid,sku in master_map.items():
        assert dated_cost(conn,sku,EFFECTIVE)==COST_TOMAN,(mid,dated_cost(conn,sku,EFFECTIVE))
    for vid,mid,title in variants:
        product=dict(conn.execute("SELECT * FROM products WHERE variant_id=?",(vid,)).fetchone())
        master=master_map[mid]
        after,src=_daily_digikala_price(conn,product,master,EFFECTIVE)
        assert after==SELL_TOMAN,(vid,after,src)
    count=conn.execute("SELECT COUNT(*) FROM dia_target_price_audit WHERE batch_key=?",(BATCH,)).fetchone()[0]
    assert count==len(master_map)+len(variants),count
    print("DIA_24_AND_NAVY_M_VERIFIED_OK",len(master_map),"SKUS",len(variants),"SINGLE_VARIANTS")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--verify",action="store_true")
    opts=parser.parse_args()
    if opts.apply and opts.verify:
        parser.error("Choose --apply OR --verify")
    conn=sqlite3.connect(os.getenv("SALES_DB_PATH","/data/sales.sqlite3"),
                         timeout=30,isolation_level=None)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        if opts.verify:verify(conn)
        elif opts.apply:apply(conn)
        else:show(conn)
    finally:
        conn.close()

if __name__=="__main__":main()
