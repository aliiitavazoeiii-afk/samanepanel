#!/usr/bin/env bash
# Install business-specific receipt/payment pages and cashbox reporting safely.
# Does NOT post a receipt, outgoing, opening balance, or owner withdrawal.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted local changes"; exit 1; }
docker compose -f compose.fresh.yml config --quiet
git pull --ff-only origin dia-darma-fresh
DC="docker compose -f compose.fresh.yml"
CID="$($DC ps -q sister-digikala)"
test -n "$CID" && test "$(docker inspect -f '{{.State.Running}}' "$CID")" = true
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
backup="/opt/dia-darma-fresh/backups/business-cash-ledger-$stamp"
mkdir -p "$backup/daily_sales_service"
echo "=== Online financial database backup ==="
$DC exec -T sister-digikala python - "$stamp" <<'PY'
import os,sqlite3,sys
path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
source=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
target=sqlite3.connect("/data/business-cash-before-"+sys.argv[1]+".sqlite3")
try:source.backup(target)
finally:source.close();target.close()
PY
docker cp "$CID:/data/business-cash-before-$stamp.sqlite3" "$backup/before.sqlite3"
test -s "$backup/before.sqlite3"
FILES="daily_sales_service/sister_business_cash_v1.py daily_sales_service/sister_business_cash_ui_v1.py daily_sales_service/sister_finance_logic.py daily_sales_service/sister_finance_api.py daily_sales_service/sister_finance_bankless_v1.py daily_sales_service/sister_outgoings.py daily_sales_service/master_v2_api.py daily_sales_service/capital_api.py tests/test_sister_business_cash_v1.py"
for file in $FILES; do test -s "$file" || { echo "STOP: missing source $file"; exit 1; }; done
for file in sister_finance_logic.py sister_finance_api.py sister_finance_bankless_v1.py sister_outgoings.py master_v2_api.py capital_api.py; do
 docker cp "$CID:/app/daily_sales_service/$file" "$backup/daily_sales_service/$file"
done
echo "CASHBOX_BACKUP_READY=$backup/before.sqlite3"

stage=0
restarted=0
on_failure(){
 rc=$?
 trap - ERR INT TERM
 if [ "$stage" -eq 1 ] && [ "$restarted" -eq 0 ]; then
  for file in sister_finance_logic.py sister_finance_api.py sister_finance_bankless_v1.py sister_outgoings.py master_v2_api.py capital_api.py; do
   docker cp "$backup/daily_sales_service/$file" "$CID:/app/daily_sales_service/$file" || true
  done
  docker exec "$CID" rm -f /app/daily_sales_service/sister_business_cash_v1.py /app/daily_sales_service/sister_business_cash_ui_v1.py /app/tests/test_sister_business_cash_v1.py || true
  echo "FILES_ROLLED_BACK_BEFORE_RESTART" >&2
 else
  echo "CHECK_SERVICE: restart began; compare code and backup=$backup" >&2
 fi
 exit "$rc"
}
trap on_failure ERR INT TERM

stage=1
for file in $FILES; do
 docker cp "$file" "$CID:/app/$file"
 docker exec "$CID" python -m py_compile "/app/$file"
done

echo "=== Isolated tests: no live receipts/payments/stock changes ==="
$DC exec -T sister-digikala python -m unittest discover -s tests -p test_sister_business_cash_v1.py -v
echo "=== Validate production data can support the new business cashbox ==="
$DC exec -T sister-digikala python - <<'PY'
import sqlite3,os
conn=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
try:
 for name in ("sister_unallocated_receipts","sister_manual_outgoings",
              "sister_invoices","sister_invoice_receipts","sister_mehr_ledger"):
  if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone():
   raise RuntimeError("MISSING_CRITICAL_TABLE "+name)
 print("EXISTING_INVOICE_MEHR_SALES_TABLES_PRESENT")
finally:conn.close()
PY

echo "=== Restart sister Digikala app; startup creates only dedicated ledger tables/nullable tags ==="
restarted=1
$DC restart sister-digikala
echo "=== Live read-only smoke test ==="
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.engine import dbconnect
from daily_sales_service.app import DB,app
from daily_sales_service.sister_business_cash_v1 import (
    business_snapshot,unallocated_summary)
from daily_sales_service.sister_business_cash_ui_v1 import (
    page_payments,page_receipts,page_cashbox)
conn=dbconnect(DB)
try:
 columns=lambda table:{r["name"] for r in conn.execute("PRAGMA table_info("+table+")")}
 assert "business_code" in columns("sister_unallocated_receipts")
 assert "business_code" in columns("sister_manual_outgoings")
 assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='sister_business_cash_operations'").fetchone()
 assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='sister_business_cash_settings'").fetchone()
 assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='sister_business_cash_reclassification_audit'").fetchone()
 positions=business_snapshot(conn)
 assert len(positions)==4 and all(x["code"] in ("dia","darma","bodyguard","mold") for x in positions)
 for page in (page_payments,page_receipts,page_cashbox):
  output=page(conn).body.decode("utf-8")
  assert "دیا" in output and "بادیگارد" in output
 routes={getattr(r,"path","") for r in app.routes}
 assert "/daily-sales/finance/business-cash" in routes
 assert "/daily-sales/finance/business-cash/classify" in routes
 print("BUSINESS_CASH_LEDGER_PAGES_AND_SCHEMA_VERIFIED_OK")
 for entry in positions:
  print("BUSINESS",entry["code"],"CASH",entry["cash_toman"],
        "AVAILABLE",entry["available_toman"],"KNOWN_NET",entry["known_net"])
 print("UNALLOCATED_LEGACY",unallocated_summary(conn))
 print("NO_LIVE_CASH_OR_SALES_POSTED_BY_DEPLOY")
finally:conn.close()
PY
trap - ERR INT TERM
echo "BUSINESS_FINANCE_REDESIGN_DEPLOYED_OK"
echo "BACKUP=$backup/before.sqlite3"
echo "NOTE: service runtime patched; future Docker image rebuild must include these GitHub changes."
