"""Read-only inspection of DigiKala sales claimed unfulfilled on 11 Azar 1405.

Never changes sales, stock or finance. Prints exact variants and physical
master items so a subsequent targeted correction does not confuse lookalikes.
"""
import os,re,sqlite3
from collections import defaultdict

DAY="2026-12-02"
DB=os.environ.get("SALES_DB_PATH","/data/sales.sqlite3")

def norm(s):
    return str(s or "").lower().replace("ي","ی").replace("ك","ک").replace("_","-")

def show(conn):
    cur=conn.execute("""SELECT s.*,p.title,p.category,p.master_id,
             m.code,m.title AS master_title,m.size,m.color
             FROM sales s JOIN products p ON p.variant_id=s.variant_id
             LEFT JOIN master_products m ON m.id=p.master_id
             WHERE s.sale_date=?
             ORDER BY s.source,s.variant_id""",(DAY,))
    rows=[dict(x) for x in cur]
    print("DIGIKALA_UNDELIVERED_AUDIT_READ_ONLY_START",DAY)
    print("REGISTERED_SALE_ROWS",len(rows),"PACKS",sum(x["qty"] for x in rows))
    print("SELECTED_CANDIDATES_AND_NEAR_MATCHES:")
    selected=0
    for s in rows:
        var=int(s["variant_id"])
        parts=[dict(x) for x in conn.execute("""SELECT d.master_id,COUNT(*) AS per_pack,
             m.code,m.title AS physical_title,m.size,m.color
             FROM dk_variant_parts d
             JOIN master_products m ON m.id=d.master_id
             WHERE d.variant_id=? GROUP BY d.master_id""",(var,))]
        if not parts and s["master_id"] is not None:
            m=conn.execute("SELECT id AS master_id,code,title AS physical_title,size,color FROM master_products WHERE id=?",(s["master_id"],)).fetchone()
            if m:parts=[{**dict(m),"per_pack":1}]
        summary=" ".join([str(s[x] or "") for x in ("title","category","code","master_title","color","size")]+[str(p.get(x) or "") for p in parts for x in ("code","physical_title","color","size")])
        txt=norm(summary)
        if not any(t in txt for t in ("b-w","bw-","b w","669","یشمی","ياشمي")):
            continue
        selected+=1
        print("ROW",{"date":s["sale_date"],"source":s["source"],"variant_id":var,
            "qty_packs":s["qty"],"title":s["title"],"category":s["category"],
            "master_code":s["code"],"master_size":s["size"],"master_color":s["color"],
            "price_per_pack":s["price_toman"],"fee_per_pack":s["fee_toman"],
            "physical_parts":parts})
    print("POSSIBLE_ROWS",selected)
    print("ALL_L_SIZE_RELATED_ROWS:")
    for s in rows:
        master_size=norm(s["size"])
        txt=norm(s["title"])+" "+norm(s["code"])+" "+norm(s["master_title"])
        if master_size=="l" and any(x in txt for x in ("body","b-w","bw","بادی","بادیگارد")):
            print("L",s["source"],s["variant_id"],s["qty"],s["code"],s["color"],s["title"])
    print("READ_ONLY_NO_CHANGE_OK")
    
def main():
    db=sqlite3.connect("file:"+DB+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    try:show(db)
    finally:db.close()

if __name__=="__main__":
    main()
