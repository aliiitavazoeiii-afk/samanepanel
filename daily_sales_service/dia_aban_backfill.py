"""Audited manual DIA sales reconstruction for 1–15 Aban 1405.

Known 5 Aban quantities are individually dated; every other entry is a
PERIOD TOTAL, bucketed at 15 Aban for monthly reporting only. Neither its
title nor records claim that those sales happened on 15 Aban.

Stock is NOT deducted: historical physical counts were subsequently adjusted,
and repeating stock movements without reconciliation could double-deplete it.
"""
import argparse
import json
import os
import sqlite3
from collections import Counter
from .engine import fee_unit,settings_for,ImportErrorDetail
from .effective_costs import dated_cost
from .master_engine import now

BATCH="dia-aban-1405-days-01-15-v1"
START="2026-10-23"
DAY5="2026-10-27"
END="2026-11-06"

# (row_key, size, packages, unit price toman, colors per physical pack, known_day5)
# The 11 three-packs on 5 Aban are already INCLUDED in the 96 three-packs.
# Therefore remove 4/4/3 from 47/24/25 before recording the other period totals.
DETAILS=(
 ("triple_L_day5","L",4,350000,("black","white","navy"),True),
 ("triple_XL_day5","XL",4,355000,("black","white","navy"),True),
 ("triple_XXL_day5","XXL",3,360000,("black","white","navy"),True),
 ("triple_L_period","L",43,350000,("black","white","navy"),False),
 ("triple_XL_period","XL",20,360000,("black","white","navy"),False),
 ("triple_XXL_period","XXL",22,370000,("black","white","navy"),False),
 ("navy_M","M",2,180000,("navy",),False),
 ("navy_XL","XL",2,180000,("navy",),False),
 ("black_XL","XL",2,180000,("black",),False),
 ("black_XXL","XXL",2,180000,("black",),False),
 ("blackblack_XXL","XXL",3,300000,("black","black"),False),
 ("blackstripe_L","L",1,300000,("black","stripe"),False),
 ("blackstripe_XL","XL",2,300000,("black","stripe"),False),
 ("whitestripe_L","L",2,300000,("white","stripe"),False),
 ("whitestripe_XL","XL",2,300000,("white","stripe"),False),
 ("bwstripe_L","L",2,350000,("black","white","stripe"),False),
 ("bwstripe_XL","XL",2,360000,("black","white","stripe"),False),
 ("navynavy_M","M",2,300000,("navy","navy"),False),
 ("navynavy_XL","XL",2,300000,("navy","navy"),False),
 ("blackwhite_L","L",3,300000,("black","white"),False),
 ("blackwhite_XL","XL",1,300000,("black","white"),False),
)
COLORS={"black":("DI-W-04","مشکی"),
        "white":("DI-W-03","سفید"),
        "navy":("DI-W-02","سرمه ای"),
        "stripe":("DI-W-01","راه راه مشکی")}
SCHEMA="""
CREATE TABLE IF NOT EXISTS dia_aban_manual_backfill (
 batch_key TEXT NOT NULL,
 row_key TEXT NOT NULL,
 sale_date TEXT NOT NULL,
 period_start TEXT NOT NULL,
 period_end TEXT NOT NULL,
 is_exact_day INTEGER NOT NULL CHECK(is_exact_day IN (0,1)),
 title TEXT NOT NULL,
 size TEXT NOT NULL,
 packs INTEGER NOT NULL CHECK(packs>0),
 units INTEGER NOT NULL CHECK(units>0),
 unit_price_toman INTEGER NOT NULL CHECK(unit_price_toman>0),
 unit_fee_toman INTEGER NOT NULL CHECK(unit_fee_toman>=0),
 unit_cost_toman INTEGER,
 components_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 PRIMARY KEY(batch_key,row_key)
);
CREATE INDEX IF NOT EXISTS idx_dia_aban_manual_date
 ON dia_aban_manual_backfill(sale_date,batch_key);
"""

def exists(conn):
    return conn.execute("""SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='dia_aban_manual_backfill'""").fetchone() is not None

def _master(conn,color,size):
    code,label=COLORS[color]
    candidates=list(conn.execute("""SELECT * FROM master_products
       WHERE category='شورت زنانه دیا' AND code=? AND size=? AND active=1""",
       (code,size)))
    if len(candidates)!=1:
        raise ImportErrorDetail("محصول فیزیکی DIA برای "+label+" / "+size+" یکتا و فعال نیست.")
    sku=dict(candidates[0])
    if sku["color"]!=label:
        raise ImportErrorDetail("رنگ SKU دیا با تعریف تأییدشده مغایرت دارد: "+code+" / "+size)
    return sku

def _plan(conn):
    if exists(conn):
        used=conn.execute("""SELECT COUNT(*) FROM dia_aban_manual_backfill
            WHERE batch_key=?""",(BATCH,)).fetchone()[0]
        if used:
            raise ImportErrorDetail("این بسته فروش تاریخی قبلاً ثبت شده؛ تکرار مسدود است. "+str(used)+" ردیف")
    # A previously recorded DIA sale in the period needs manual reconciliation,
    # not an additional financial posting.
    previous=list(conn.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,p.title
      FROM sales s JOIN products p ON p.variant_id=s.variant_id
      WHERE s.sale_date BETWEEN ? AND ? AND
      (EXISTS (SELECT 1 FROM dk_variant_parts x
               JOIN master_products m ON m.id=x.master_id
               WHERE x.variant_id=s.variant_id AND m.category='شورت زنانه دیا')
       OR EXISTS (SELECT 1 FROM master_products m
                 WHERE m.id=p.master_id AND m.category='شورت زنانه دیا'))
      LIMIT 5""",(START,END)))
    if previous:
        raise ImportErrorDetail("فروش DIA قبلی در ۱–۱۵ آبان وجود دارد؛ ابتدا تطبیق بده: "+
                                str([tuple(row) for row in previous]))
    for table in ("platform_sales","platform_bundle_sales"):
        found=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
        if not found:continue
        if table=="platform_sales":
            query="""SELECT 1 FROM platform_sales s
               JOIN platform_listings l ON l.id=s.listing_id
               JOIN master_products m ON m.id=l.master_id
               WHERE s.sale_date BETWEEN ? AND ? AND m.category='شورت زنانه دیا' LIMIT 1"""
        else:
            query="""SELECT 1 FROM platform_bundle_sales s
               JOIN platform_bundle_variants v ON v.id=s.variant_id
               JOIN platform_bundle_models b ON b.id=v.bundle_id
               WHERE s.sale_date BETWEEN ? AND ? AND b.category='شورت زنانه دیا' LIMIT 1"""
        if conn.execute(query,(START,END)).fetchone():
            raise ImportErrorDetail("فروش DIA در "+table+" قبلاً وجود دارد؛ ثبت تجمیعی مسدود است.")
    settings=settings_for(conn)
    result=[]
    for key,size,packs,price,colors,exact in DETAILS:
        components=Counter()
        unit_cost=0
        cost_known=True
        for color in colors:
            sku=_master(conn,color,size)
            mid=int(sku["id"])
            components[mid]+=1
            cost=dated_cost(conn,sku,DAY5 if exact else END)
            if cost is None:
                cost_known=False
            elif cost_known:
                unit_cost+=int(cost)
        fee=fee_unit(price,"شورت زنانه",settings)
        title=key.replace("_"," ")+" / DIA / "+size
        if not exact:title+=" / تجمیعی ۱ تا ۱۵ آبان، روز دقیق نامشخص"
        result.append(dict(batch_key=BATCH,row_key=key,
          sale_date=DAY5 if exact else END,
          period_start=START,period_end=END,is_exact_day=int(exact),
          title=title,size=size,packs=packs,units=packs*len(colors),
          unit_price_toman=price,unit_fee_toman=int(fee["fee"]),
          unit_cost_toman=unit_cost if cost_known else None,
          components_json=json.dumps(dict(sorted(components.items()))),
          created_at=now()))
    assert sum(x["packs"] for x in result)==126
    assert sum(x["units"] for x in result)==344
    assert sum(x["packs"] for x in result if x["is_exact_day"])==11
    assert sum(x["packs"] for x in result if x["row_key"].startswith("triple_"))==96
    return result

def run(conn,apply=False):
    # The spoken breakdown contains three lines without explicit quantities.
    # Previously drafted defaults (L black+stripe 1, M navy+navy 2,
    # XL black+white 1) are NOT confirmed facts. Do not ever apply them.
    if apply:
        raise ImportErrorDetail(
            "ثبت مسدود است: تعداد BLK-24 سایز L، N-NVY سایز M، "
            "و BLK-WH سایز XL صریحاً مشخص نشده است. "
            "همچنین تاریخ دقیق سایر فروش‌ها را نمی‌توان به روز ۱۵ آبان نسبت داد.")
    print("UNCONFIRMED_COUNTS: BLK-24 L; N-NVY M; BLK-WH XL")
    print("PREVIEW_ESTIMATES_ONLY_NOT_APPROVED_FOR_POSTING")
    # Must validate and compute previews before writing.
    plan=_plan(conn)
    gross=sum(x["packs"]*x["unit_price_toman"] for x in plan)
    fees=sum(x["packs"]*x["unit_fee_toman"] for x in plan)
    cost=sum(x["packs"]*x["unit_cost_toman"] for x in plan if x["unit_cost_toman"] is not None)
    missing=[x["row_key"] for x in plan if x["unit_cost_toman"] is None]
    print("DIA_BACKFILL_PREVIEW_BATCH",BATCH)
    print("PERIOD",START,"through",END,"EXACT_DATE_ONLY",DAY5)
    print("TOTAL_PACKS",sum(x["packs"] for x in plan),"PHYSICAL_PIECES",sum(x["units"] for x in plan),
          "TOTAL_LINES",len(plan))
    print("TOTAL_GROSS_TOMAN",gross,"FEES_TOMAN",fees,"KNOWN_COST_TOMAN",cost,
          "UNKNOWN_COST_LINES",missing)
    for r in plan:
        print("LINE",r["row_key"],"DATE_BUCKET",r["sale_date"],
              "ACTUAL_DAY_KNOWN",bool(r["is_exact_day"]),"PACKS",r["packs"],
              "PRICE",r["unit_price_toman"],"PIECES",r["units"],
              "MASTER_PARTS",r["components_json"])
    print("STOCK_AND_MASTER_VARIANT_MAPPINGS_WILL_REMAIN_UNCHANGED")
    print("AGGREGATED_PERIOD_LINES_ARE_BUCKETED_AT_NOV_06_FOR_MONTHLY_REPORTING_ONLY")
    if not apply:
        print("DIA_BACKFILL_DRY_RUN_OK; nothing saved")
        return
    # Preflight every requested line; duplicates are blocked in one write lock.
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executescript(SCHEMA)  # NB executescript auto commits: schema creation before lock required.
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
    try:
        if conn.execute("SELECT COUNT(*) FROM dia_aban_manual_backfill WHERE batch_key=?",(BATCH,)).fetchone()[0]:
            raise ImportErrorDetail("تکرار ثبت؛ این دسته قبلاً ثبت شده است.")
        conn.executemany("""INSERT INTO dia_aban_manual_backfill
           (batch_key,row_key,sale_date,period_start,period_end,is_exact_day,title,size,
            packs,units,unit_price_toman,unit_fee_toman,unit_cost_toman,components_json,created_at)
           VALUES (:batch_key,:row_key,:sale_date,:period_start,:period_end,:is_exact_day,:title,:size,
                   :packs,:units,:unit_price_toman,:unit_fee_toman,:unit_cost_toman,:components_json,:created_at)""",plan)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:conn.execute("ROLLBACK")
        raise
    print("DIA_ABAN_BACKFILL_SAVED_OK",len(plan),"packs",sum(x["packs"] for x in plan))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true",help="Write only after reviewed backup + preview")
    options=parser.parse_args()
    dbpath=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
    conn=sqlite3.connect(dbpath,timeout=30,isolation_level=None)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    try:run(conn,options.apply)
    finally:conn.close()

if __name__=="__main__":main()
