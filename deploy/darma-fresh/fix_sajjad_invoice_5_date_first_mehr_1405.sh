#!/usr/bin/env bash
# Date-only correction: Sajjad customer invoice #5 -> 1 Mehr 1405 (2026-09-23).
# No new invoice, inventory adjustment, payment, receipt, or supplier entry.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong git branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted local changes"; exit 1; }
docker compose -f compose.fresh.yml config --quiet
git pull --ff-only origin dia-darma-fresh
DC="docker compose -f compose.fresh.yml"
CID="$($DC ps -q sister-digikala)"
test -n "$CID" && test "$(docker inspect -f '{{.State.Running}}' "$CID")" = true

# Back up the live SQLite database consistently, before the date edit.
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
dest="/opt/dia-darma-fresh/backups/sajjad-invoice-5-date-$stamp"
mkdir -p "$dest"
$DC exec -T sister-digikala python - "$stamp" <<'PY'
import os,sqlite3,sys
path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
source=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
target=sqlite3.connect("/data/sajjad-invoice-5-before-"+sys.argv[1]+".sqlite3")
try:source.backup(target)
finally:source.close();target.close()
PY
docker cp "$CID:/data/sajjad-invoice-5-before-$stamp.sqlite3" "$dest/before.sqlite3"
test -s "$dest/before.sqlite3"
echo "INVOICE_5_BACKUP_READY=$dest/before.sqlite3"

$DC exec -T sister-digikala python - <<'PY'
import os,sqlite3,uuid
from daily_sales_service.sister_invoices import edit_invoice_date

target="2026-09-23" # 1405-07-01
path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
conn=sqlite3.connect(path,timeout=30,isolation_level=None)
conn.row_factory=sqlite3.Row
conn.execute("PRAGMA busy_timeout=30000")
try:
    row=conn.execute("""SELECT i.id,i.invoice_date,i.version,i.origin,i.status,i.is_void,
      c.name AS customer
      FROM sister_invoices i JOIN sister_invoice_customers c ON c.id=i.customer_id
      WHERE i.id=5""").fetchone()
    if row is None:raise RuntimeError("STOP: فاکتور شماره ۵ یافت نشد.")
    old=dict(row)
    print("INVOICE_5_BEFORE",old,flush=True)
    customer=str(old["customer"]).replace("ي","ی").replace("ك","ک").replace(" ","")
    if "سجاد" not in customer:
        raise RuntimeError("STOP: فاکتور ۵ به سجاد تعلق ندارد؛ هیچ تغییری انجام نشد.")
    if old["is_void"] or old["status"]!="dispatched":
        raise RuntimeError("STOP: فاکتور فعال و ارسال‌شده نیست؛ هیچ تغییری انجام نشد.")
    amounts=conn.execute("""SELECT COALESCE(SUM(qty*sale_unit),0) gross,
      COALESCE(SUM(qty*purchase_unit),0) cost FROM sister_invoice_lines
      WHERE invoice_id=5""").fetchone()
    gross,cost=int(amounts["gross"]),int(amounts["cost"])
    print("INVOICE_5_GROSS_TOMAN",gross,"PURCHASE_COST_TOMAN",cost,flush=True)
    if (gross,cost)!=(787000000,583000000):
        raise RuntimeError("STOP: مبلغ یا بهای خرید با فاکتور سجاد مطابقت ندارد؛ هیچ تغییری انجام نشد.")
    if old["invoice_date"]==target:
        print("SAJJAD_INVOICE_5_ALREADY_FIRST_MEHR_OK; no change made",flush=True)
    else:
        # Check date-only invariants. edit_invoice_date writes audited 'edit'
        # and uses optimistic version control in a single transaction.
        before_lines=[tuple(x) for x in conn.execute(
            "SELECT * FROM sister_invoice_lines WHERE invoice_id=5 ORDER BY size")]
        before_receipts=[tuple(x) for x in conn.execute(
            "SELECT * FROM sister_invoice_receipts WHERE invoice_id=5 ORDER BY id")]
        before_stock=[tuple(x) for x in conn.execute(
            "SELECT id,seller_stock,digikala_stock,khorshid_stock FROM master_products ORDER BY id")]
        before_events=conn.execute("SELECT COUNT(*) FROM master_stock_events").fetchone()[0]
        before_ledger=conn.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0]
        audit_before=conn.execute("SELECT COUNT(*) FROM sister_invoice_audit WHERE invoice_id=5").fetchone()[0]
        edit_invoice_date(conn,5,target,old["version"],
            "sajjad-invoice-5-date-first-mehr-1405-"+uuid.uuid4().hex)
        updated=dict(conn.execute("SELECT * FROM sister_invoices WHERE id=5").fetchone())
        assert updated["invoice_date"]==target
        assert updated["version"]==int(old["version"])+1
        assert [tuple(x) for x in conn.execute(
            "SELECT * FROM sister_invoice_lines WHERE invoice_id=5 ORDER BY size")]==before_lines
        assert [tuple(x) for x in conn.execute(
            "SELECT * FROM sister_invoice_receipts WHERE invoice_id=5 ORDER BY id")]==before_receipts
        assert [tuple(x) for x in conn.execute(
            "SELECT id,seller_stock,digikala_stock,khorshid_stock FROM master_products ORDER BY id")]==before_stock
        assert conn.execute("SELECT COUNT(*) FROM master_stock_events").fetchone()[0]==before_events
        assert conn.execute("SELECT COUNT(*) FROM sister_mehr_ledger").fetchone()[0]==before_ledger
        assert conn.execute("SELECT COUNT(*) FROM sister_invoice_audit WHERE invoice_id=5").fetchone()[0]==audit_before+1
        print("SAJJAD_INVOICE_5_DATE_ONLY_CHANGED_OK",old["invoice_date"],
              "->",target, "VERSION",updated["version"],flush=True)
    final=conn.execute("""SELECT i.invoice_date,c.name,
       COALESCE(SUM(l.qty*l.sale_unit),0) gross,
       COALESCE(SUM(l.qty*l.purchase_unit),0) cost
       FROM sister_invoices i
       JOIN sister_invoice_customers c ON c.id=i.customer_id
       JOIN sister_invoice_lines l ON l.invoice_id=i.id
       WHERE i.id=5 GROUP BY i.id""").fetchone()
    assert final["invoice_date"]==target
    assert (final["gross"],final["cost"])==(787000000,583000000)
    print("SAJJAD_INVOICE_5_FIRST_MEHR_VERIFIED_OK",dict(final),flush=True)
finally:conn.close()
PY
echo "SAJJAD_INVOICE_5_FIRST_MEHR_DEPLOYED_OK"
echo "BACKUP=$dest/before.sqlite3"
