"""Inspect sales of 11 and 12 Azar 1405 for unshipped DigiKala items.

User says BLK-WH L: two not delivered; BLK-NVU-WH L: all not
delivered; 669 jade 3XL: two registered, only one delivered.
Only read-only inspections. Do not guess day, product alias, or SKU.
"""
import os,re,sqlite3,unicodedata
DAYS=("2026-12-02","2026-12-03")
DB=os.environ.get("SALES_DB_PATH","/data/sales.sqlite3")
def norm(s):
    t=unicodedata.normalize("NFKC",str(s or "")).casefold().replace("ي","ی").replace("ك","ک").replace("‌","").replace(" ","").replace("_","").replace("-","")
    return t.replace("ۀ","ه").replace("ة","ه")
def components(c,vid,mid):
    parts=[dict(r) for r in c.execute("""SELECT p.master_id,COUNT(*) per_pack,m.code,m.title,m.size,m.color
       FROM dk_variant_parts p JOIN master_products m ON m.id=p.master_id
       WHERE p.variant_id=? GROUP BY p.master_id ORDER BY p.master_id""",(vid,))]
    if parts:return parts
    if mid is None:return []
    return [dict(r) for r in c.execute("""SELECT id master_id,1 per_pack,code,title,size,color
             FROM master_products WHERE id=?""",(mid,))]
def matches(s,parts):
    a=norm(" ".join(str(s.get(k) or "") for k in
          ("title","category","code","master_title","color","size")))
    a+=" "+" ".join(norm(" ".join(str(p.get(k) or "") for k in
                 ("code","title","size","color"))) for p in parts)
    is_669=("669" in a and any(x in a for x in ("3xl","xxxl","3ایکس","۳xl")))
    is_wh=("blkwh" in a or "blackwhite" in a or "bwwh" in a)
    is_nvu=("blknvuwh" in a or "blknvywh" in a or "blknavywhite" in a or "blknvwh" in a)
    return is_669,is_wh,is_nvu
def run(c):
    print("11_12_AZAR_DIGIKALA_UNSHIPPED_AUDIT_START")
    print("DATES",DAYS,"EXPECTED_USER_CORRECTIONS",{"BLK-WH L":2,"BLK-NVU-WH L":"all confirmed","669 jade 3XL":1})
    for d in DAYS:
        rows=[dict(r) for r in c.execute("""SELECT s.sale_date,s.source,s.variant_id,s.qty,
             s.price_toman,s.fee_toman,s.cost_toman,p.title,p.category,p.master_id,
             m.code,m.title master_title,m.size,m.color
             FROM sales s JOIN products p ON p.variant_id=s.variant_id
             LEFT JOIN master_products m ON m.id=p.master_id
             WHERE s.sale_date=? ORDER BY s.source,s.variant_id""",(d,))]
        print("DATE",d,"SALE_ROWS",len(rows),"SALE_PACKS",sum(int(x["qty"]) for x in rows))
        for s in rows:
            parts=components(c,s["variant_id"],s["master_id"])
            tags=matches(s,parts)
            summary=" | ".join([str(s["title"] or ""),str(s["code"] or ""),str(s["size"] or ""),str(s["color"] or "")])
            compact={
              "variant":s["variant_id"],"source":s["source"],"packs":s["qty"],
              "product":summary,"units_price":s["price_toman"],"unit_fee":s["fee_toman"],
              "gross":s["qty"]*s["price_toman"],
              "parts":parts
            }
            if any(tags):
                print("MATCH_669_3XL_BLKWH_BLKNVUWH",tuple(bool(x) for x in tags),compact)
            else:
                print("DAY_ROW",s["variant_id"],s["source"],s["qty"],summary[:200])
    print("RELATED_CATALOG_IDENTITIES")
    seen=set()
    for r in c.execute("""SELECT p.variant_id,p.title,p.master_id,m.code,m.size,m.color
            FROM products p LEFT JOIN master_products m ON m.id=p.master_id ORDER BY p.variant_id"""):
        s=dict(r);parts=components(c,s["variant_id"],s["master_id"])
        tags=matches(s,parts)
        if any(tags):
            seen.add(s["variant_id"])
            print("CATALOG_MATCH",tags,{"variant_id":s["variant_id"],"title":s["title"],
                                      "master_code":s["code"],"size":s["size"],
                                      "color":s["color"],"parts":parts})
    print("RELATED_CATALOG_MATCHES",len(seen))
    print("READ_ONLY_NO_ACCOUNTING_OR_STOCK_MUTATION_OK")
if __name__=="__main__":
    db=sqlite3.connect("file:"+DB+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    try:run(db)
    finally:db.close()
