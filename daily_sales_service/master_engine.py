"""Single SKU master and stock ledger for the isolated sister business.

DigiKala variants are external identifiers; master_products are physical SKUs.
Every committed sale adjusts master stock, never the legacy DigiKala catalog stock.
Existing tables/sales remain intact. SQLite writes use BEGIN IMMEDIATE.
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import hashlib
import json
import uuid

from .engine import (ImportErrorDetail, fee_unit, money, normalize,
                     parse_sales_xlsx, settings_for)

CATEGORIES = (
    "زیرپوش دارما", "شورت زنانه دارما", "شورت زنانه دیا",
    "بادیگارد", "قالب",
)

MASTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS master_products (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 category TEXT NOT NULL,
 code TEXT NOT NULL,
 title TEXT NOT NULL,
 size TEXT NOT NULL DEFAULT '-',
 color TEXT NOT NULL DEFAULT '-',
 sale_price_toman INTEGER NOT NULL DEFAULT 0 CHECK(sale_price_toman>=0),
 cost_toman INTEGER CHECK(cost_toman>=0),
 seller_stock INTEGER NOT NULL DEFAULT 0,
 digikala_stock INTEGER NOT NULL DEFAULT 0,
 active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 UNIQUE(category,code,size,color)
);
CREATE INDEX IF NOT EXISTS idx_master_category ON master_products(category);
CREATE TABLE IF NOT EXISTS master_stock_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 occurred_at TEXT NOT NULL,
 master_id INTEGER NOT NULL REFERENCES master_products(id),
 source TEXT NOT NULL,
 delta INTEGER NOT NULL,
 balance_after INTEGER NOT NULL,
 reference TEXT NOT NULL
);
"""

def now():
    return datetime.now(timezone.utc).isoformat()

def ensure_schema(conn):
    conn.executescript(MASTER_SCHEMA)
    fields = {x["name"] for x in conn.execute("PRAGMA table_info(products)")}
    if "master_id" not in fields:
        conn.execute("ALTER TABLE products ADD COLUMN master_id INTEGER REFERENCES master_products(id)")
    if "sale_price_toman" not in fields:
        conn.execute("ALTER TABLE products ADD COLUMN sale_price_toman INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dk_master_id ON products(master_id)")
    from .master_v2_logic import ensure_v2
    ensure_v2(conn)
    # Existing SQLite CHECK(stock>=0) clauses must be removed atomically,
    # otherwise even validated sales cannot persist signed inventory balances.
    from .signed_stock_migration import ensure_signed_master_stock
    ensure_signed_master_stock(conn)

def add_master(conn, category, code, title, size="-", color="-", sale_price=0, cost=None):
    category = str(category or "").strip()
    code = str(code or "").strip()
    title = str(title or "").strip()
    size = str(size or "-").strip() or "-"
    color = str(color or "-").strip() or "-"
    if category not in CATEGORIES:
        raise ImportErrorDetail("دسته‌بندی محصول نامعتبر است.")
    if not code or not title or len(code)>90 or len(title)>220 or len(size)>60 or len(color)>60:
        raise ImportErrorDetail("کد، عنوان، رنگ یا سایز محصول نامعتبر است.")
    price = money(sale_price)
    unit_cost = None if cost in (None, "") else money(cost)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """INSERT INTO master_products(category,code,title,size,color,sale_price_toman,cost_toman,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (category, code, title, size, color, price, unit_cost, now(), now()),
        )
        conn.execute("COMMIT")
        return row.lastrowid
    except Exception as exc:
        if conn.in_transaction: conn.execute("ROLLBACK")
        if "UNIQUE constraint failed" in str(exc):
            raise ImportErrorDetail("این کد با همین دسته، رنگ و سایز قبلاً ثبت شده است.") from exc
        raise

def update_master(conn, master_id, title, price, cost, active=True):
    title = str(title or "").strip()
    if not title or len(title)>220: raise ImportErrorDetail("عنوان نامعتبر است.")
    price = money(price)
    cost = None if cost in (None, "") else money(cost)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("UPDATE master_products SET title=?,sale_price_toman=?,cost_toman=?,active=?,updated_at=? WHERE id=?",
            (title, price, cost, 1 if active else 0, now(), master_id))
        if not row.rowcount: raise ImportErrorDetail("محصول پیدا نشد.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK"); raise

def adjust_master_stock(conn, master_id, source, new_stock, reason):
    if source not in ("seller", "digikala"):
        raise ImportErrorDetail("محل موجودی نامعتبر است.")
    stock = money(new_stock)
    reason = str(reason or "").strip()
    if len(reason)<3: raise ImportErrorDetail("علت اصلاح موجودی باید مشخص باشد.")
    column = "seller_stock" if source=="seller" else "digikala_stock"
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = conn.execute(f"SELECT {column} FROM master_products WHERE id=?", (master_id,)).fetchone()
        if old is None: raise ImportErrorDetail("محصول تعریف نشده است.")
        delta = stock-int(old[0])
        conn.execute(f"UPDATE master_products SET {column}=?,updated_at=? WHERE id=?",(stock,now(),master_id))
        conn.execute("""INSERT INTO master_stock_events(occurred_at,master_id,source,delta,balance_after,reference)
                         VALUES (?,?,?,?,?,?)""", (now(),master_id,source,delta,stock,"manual:"+reason[:200]))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK");raise
    return delta

def map_variant(conn, variant_id, master_id, sale_price):
    price = None if sale_price in ("",None) else money(sale_price)
    conn.execute("BEGIN IMMEDIATE")
    try:
        variant = conn.execute("SELECT master_id,title FROM products WHERE variant_id=?", (variant_id,)).fetchone()
        master = conn.execute("SELECT id,active FROM master_products WHERE id=?", (master_id,)).fetchone()
        if not variant: raise ImportErrorDetail("کد تنوع دیجی‌کالا پیدا نشد.")
        if not master or not master["active"]: raise ImportErrorDetail("محصول اصلی تعریف نشده یا غیرفعال است.")
        from .digikala_auto_link import pack_count
        # The legacy one-SKU manual mapper is not allowed to silently treat a
        # multi-item pack as one physical unit. Use precise component mapping.
        if variant["master_id"] is None and (pack_count(variant["title"]) or 1)>1:
            raise ImportErrorDetail("برای پک چندعددی، اتصال تک‌رنگ دستی کافی نیست؛ ترکیب دقیق رنگ‌های داخل پک باید مشخص باشد.")
        existing = conn.execute("SELECT 1 FROM sales WHERE variant_id=? LIMIT 1", (variant_id,)).fetchone()
        if existing and variant["master_id"]!=master_id:
            raise ImportErrorDetail("این تنوع فروش ثبت‌شده دارد؛ برای تغییر اتصال، ابتدا سوابق فروش و موجودی باید تطبیق داده شوند.")
        # A manual reassignment without historical sales must not retain old
        # automatic color-slot parts for a different physical SKU.
        if variant["master_id"] != master_id:
            conn.execute("DELETE FROM dk_variant_parts WHERE variant_id=?",(variant_id,))
        conn.execute("UPDATE products SET master_id=?,sale_price_toman=? WHERE variant_id=?",
                     (master_id,price,variant_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK");raise

def _daily_digikala_price(conn, variant, master, as_of=None):
    """Price of ONE DigiKala listing/pack, never the sum of physical SKU prices.

    Sources are ordered by explicit operator configuration, then the existing
    imported marketplace catalog. Historical sales keep their frozen price.
    """
    from .dk_dated_prices import effective_price
    dated=effective_price(conn,variant["variant_id"],as_of)
    if dated is not None:
        return dated[0],"قیمت تاریخ‌دار دیجی‌کالا از "+dated[1]
    pref=conn.execute(
        "SELECT display_price_toman FROM dk_catalog_preferences WHERE variant_id=?",
        (int(variant["variant_id"]),)).fetchone()
    override=pref["display_price_toman"] if pref else None
    if override is not None and int(override)>0:
        return int(override),"قیمت ثبت‌شده در کاتالوگ دیجی‌کالا"
    listed=variant["sale_price_toman"]
    if listed is not None and int(listed)>0:
        return int(listed),"قیمت فروش اختصاصی کد تنوع"
    # Master prices are per physical item and may not price a multi-item pack.
    from .digikala_auto_link import parts_for
    physical_count=(sum(q for _,q in parts_for(conn,variant["variant_id"],master["id"]))
                    if master is not None else 0)
    if master is not None and physical_count==1:
        # Explicit, narrow SKU-level dated price for DIA singles. Only read
        # if no variant-specific dated price / catalog price was configured.
        # Bundles never use per-piece prices for an entire pack.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='master_sku_sale_price_history'").fetchone():
            dated_sku=conn.execute("""SELECT price_toman FROM master_sku_sale_price_history
                WHERE master_id=? AND effective_date<=?
                ORDER BY effective_date DESC LIMIT 1""",
                (int(master["id"]),as_of or date.today().isoformat())).fetchone()
            if dated_sku is not None:
                return int(dated_sku[0]),"قیمت تاریخ‌دار کالای تکی"
        if int(master["sale_price_toman"] or 0)>0:
            return int(master["sale_price_toman"]),"قیمت تعریف‌شده کالای تکی"
    for field,label in (
        ("promotion_price_rial","قیمت تخفیفی فهرست دیجی‌کالا"),
        ("list_price_rial","قیمت فهرست دیجی‌کالا"),
    ):
        rial=int(variant[field] or 0)
        if rial>0 and rial%10==0:
            return rial//10,label
    return None,"قیمت معتبر تعریف نشده"


def strict_preview(conn,sale_date,source,files):
    try: date.fromisoformat(sale_date)
    except ValueError: raise ImportErrorDetail("تاریخ باید YYYY-MM-DD باشد.")
    if source not in ("seller","digikala","khorshid"): raise ImportErrorDetail("مبدأ موجودی نامعتبر است.")
    variants={int(r["variant_id"]):r for r in conn.execute("SELECT * FROM products")}
    masters={int(r["id"]):r for r in conn.execute("SELECT * FROM master_products")}
    by_title=defaultdict(list)
    for v in variants.values(): by_title[v["title_key"]].append(v)
    entries={}; price_sources={}; errors=[]; ignored=0; fallback=0
    inactive_codes=set()
    sha=hashlib.sha256()
    for filename,data in files:
        sha.update(filename.encode()); sha.update(data)
        parsed,skipped=parse_sales_xlsx(data);ignored+=skipped
        for row in parsed:
            var=None
            if row["variant_id"]:
                try: var=variants.get(int(row["variant_id"]))
                except ValueError: pass
            elif row["title"]:
                hits=by_title[normalize(row["title"])]
                if len(hits)==1: var=hits[0]
            if var is None:
                errors.append(f"{filename} ردیف {row['row']}: کد تنوع ناشناخته یا عنوان مبهم است.")
                continue
            mid=var["master_id"]
            master=masters.get(int(mid)) if mid is not None else None
            if master is None or not master["active"]:
                errors.append(f"کد تنوع {var['variant_id']} هنوز به یک محصول فعال در «تعریف محصولات» متصل نیست.")
                continue
            # A DigiKala delivery report can contain a genuine historical sale
            # of a listing which is now inactive in the copied catalog.
            # Keep its catalog status unchanged, but make it visible in preview.
            if not var["active"]:inactive_codes.add(int(var["variant_id"]))
            price=row["price"]
            price_source="قیمت داخل فایل اکسل"
            if price is None:
                price,price_source=_daily_digikala_price(conn,var,master,sale_date)
                fallback+=1
            if price is None or price<=0:
                errors.append(f"کد {var['variant_id']}: قیمت فروش معتبر در پنل یا کاتالوگ دیجی‌کالا وجود ندارد.")
                continue
            key=(int(var["variant_id"]),price)
            entries[key]=entries.get(key,0)+row["qty"]
            price_sources[key]=price_source
    if errors:return {"errors":errors,"rows":[],"ignored":ignored,"fallback_prices":fallback}
    by_variant=defaultdict(list)
    for (vid,p),qty in entries.items():by_variant[vid].append((p,qty))
    if any(len(v)>1 for v in by_variant.values()):
        return {"errors":["یک کد تنوع با چند قیمت در فایل وارد شده است."],"rows":[],"ignored":ignored,"fallback_prices":fallback}
    existing={r["variant_id"]:r for r in conn.execute("SELECT * FROM sales WHERE sale_date=? AND source=?",(sale_date,source))}
    cfg=settings_for(conn);prepared=[]
    from .master_v2_logic import cost_for
    from .dia_pack_cost_v1 import physical_piece_cost
    from .digikala_auto_link import parts_for,signature
    for vid,items in sorted(by_variant.items()):
        price,qty=items[0];master=masters[int(variants[vid]["master_id"])]
        parts=parts_for(conn,vid,master["id"])
        if not parts or any(mid not in masters or not masters[mid]["active"] for mid,_ in parts):
            errors.append(f"کد تنوع {vid} ترکیب موجودی معتبر و فعال ندارد.")
            continue
        cost=0
        count=sum(n for _,n in parts)
        for mid,units_per_listing in parts:
            part_cost=physical_piece_cost(conn,dict(masters[mid]),count,sale_date)
            if part_cost is None:
                cost=None
                break
            cost+=part_cost*units_per_listing
        # DigiKala commission follows the original marketplace category,
        # not the internal label «بادیگارد» (which omits «مردانه»).
        fee=fee_unit(price,variants[vid]["category"],cfg,sale_date=sale_date)
        prepared.append({"variant_id":vid,"master_id":master["id"],
                         "parts_signature":signature(parts),
                         "title":variants[vid]["title"],
                         "category":master["category"],"qty":qty,"price":price,
                         "price_source":price_sources.get((vid,price),"قیمت داخل فایل اکسل"),
                         "cost":cost,**fee})
    old_per=defaultdict(int);new_per=defaultdict(int)
    for vid,old in existing.items():
        variant=variants.get(vid)
        if not variant or variant["master_id"] is None:
            errors.append(f"فروش قبلی کد {vid} بدون اتصال محصول است؛ اصلاح خودکار موجودی امن نیست.")
            continue
        for mid,units in parts_for(conn,vid,variant["master_id"]):
            old_per[mid]+=int(old["qty"])*units
    for item in prepared:
        for mid,units in parts_for(conn,item["variant_id"],item["master_id"]):
            new_per[mid]+=int(item["qty"])*units
    col={"seller":"seller_stock","khorshid":"khorshid_stock","digikala":"digikala_stock"}[source]
    changes=[]
    for mid in set(old_per)|set(new_per):
        master=masters.get(mid)
        if master is None:
            errors.append(f"محصول اصلی {mid} پیدا نشد.");continue
        remaining=int(master[col])+old_per[mid]-new_per[mid]
        # An already-sold item is still a real sale. A signed shortage is
        # visible in preview and inventory, not a reason to reject the ledger.
        changes.append({"master_id":mid,"delta":old_per[mid]-new_per[mid],"stock_after":remaining,
                        "shortage":max(0,-remaining),"code":master["code"],
                        "color":master["color"],"size":master["size"]})
    return {"errors":errors,"rows":prepared,"sale_date":sale_date,"source":source,
            "ignored":ignored,"fallback_prices":fallback,
            "inactive_codes":sorted(inactive_codes),"files_count":len(files),
            "files_sha256":sha.hexdigest(),
            "known_cost_count":sum(1 for r in prepared if r["cost"] is not None),
            "stock_changes":changes}

def strict_commit(conn,token):
    conn.execute("BEGIN IMMEDIATE")
    try:
        found=conn.execute("SELECT * FROM previews WHERE token=?",(token,)).fetchone()
        if found is None:raise ImportErrorDetail("پیش‌نمایش پیدا نشد یا قبلاً ثبت شده است.")
        created=datetime.fromisoformat(found["created_at"])
        if (datetime.now(timezone.utc)-created).total_seconds()>1800:
            raise ImportErrorDetail("اعتبار پیش‌نمایش تمام شده؛ دوباره بارگذاری کن.")
        p=json.loads(found["payload"])
        if p.get("errors"):raise ImportErrorDetail("پیش‌نمایش معتبر نیست.")
        day,source=p["sale_date"],p["source"]
        if source not in ("seller","digikala","khorshid"):raise ImportErrorDetail("مبدأ نامعتبر است.")
        old={r["variant_id"]:r for r in conn.execute("SELECT * FROM sales WHERE sale_date=? AND source=?",(day,source))}
        new={r["variant_id"]:r for r in p["rows"]}
        old_per=defaultdict(int);new_per=defaultdict(int)
        all_variants=set(old)|set(new)
        from .digikala_auto_link import parts_for,signature
        for vid in all_variants:
            link=conn.execute("SELECT master_id FROM products WHERE variant_id=?",(vid,)).fetchone()
            if link is None or link["master_id"] is None:
                raise ImportErrorDetail(f"کد {vid} به محصول اصلی متصل نیست.")
            master_id=int(link["master_id"])
            parts=parts_for(conn,vid,master_id)
            if vid in new:
                current_signature=signature(parts)
                if int(new[vid]["master_id"])!=master_id or (
                    new[vid].get("parts_signature") != current_signature
                ):
                    raise ImportErrorDetail(f"ترکیب کالا یا اتصال کد {vid} پس از پیش‌نمایش تغییر کرده است؛ پیش‌نمایش جدید بگیر.")
            if vid in old:
                for mid,multiplier in parts:
                    old_per[mid]+=int(old[vid]["qty"])*multiplier
            if vid in new:
                for mid,multiplier in parts:
                    new_per[mid]+=int(new[vid]["qty"])*multiplier
        col={"seller":"seller_stock","khorshid":"khorshid_stock","digikala":"digikala_stock"}[source]
        adjustments={}
        for mid in set(old_per)|set(new_per):
            row=conn.execute(f"SELECT {col} FROM master_products WHERE id=?",(mid,)).fetchone()
            delta=old_per[mid]-new_per[mid]
            if row is None:
                raise ImportErrorDetail("کالای اصلی حذف شده؛ پیش‌نمایش جدید بگیر.")
            # Reconcile against current stock, including existing shortages.
            # Reuploads calculate old-new delta so no double deduction occurs.
            adjustments[mid]=(delta,int(row[0])+delta)
        for mid,(delta,balance) in adjustments.items():
            if not delta:continue
            conn.execute(f"UPDATE master_products SET {col}=?,updated_at=? WHERE id=?",
                         (balance,now(),mid))
            conn.execute("""INSERT INTO master_stock_events(occurred_at,master_id,source,delta,balance_after,reference)
                VALUES (?,?,?,?,?,?)""", (now(),mid,source,delta,balance,f"digikala:{day}:{source}:{token}"))
        conn.execute("DELETE FROM sales WHERE sale_date=? AND source=?",(day,source))
        for x in p["rows"]:
            conn.execute("""INSERT INTO sales(sale_date,source,variant_id,qty,price_toman,commission_toman,processing_toman,vat_toman,fee_toman,cost_toman)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (day,source,x["variant_id"],x["qty"],x["price"],x["commission"],x["processing"],x["vat"],x["fee"],x["cost"]))
        conn.execute("""INSERT INTO import_audit(committed_at,sale_date,source,file_sha256,item_count,line_count)
            VALUES (?,?,?,?,?,?)""",
            (now(),day,source,p["files_sha256"],sum(x["qty"] for x in p["rows"]),len(p["rows"])))
        conn.execute("DELETE FROM previews WHERE token=?",(token,))
        conn.execute("COMMIT")
        return {"date":day,"source":source,"units":sum(x["qty"] for x in p["rows"]),"lines":len(p["rows"])}
    except Exception:
        if conn.in_transaction: conn.execute("ROLLBACK")
        raise
