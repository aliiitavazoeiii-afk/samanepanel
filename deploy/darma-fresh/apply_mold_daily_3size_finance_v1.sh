#!/usr/bin/env bash
# Deploy the invoice-linked, three-size daily mold sales page at /sales/ghaleb/.
# Back up the SQLite data and application source; never post any test sales live.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted changes"; exit 1; }
DC="docker compose -f compose.fresh.yml"
$DC config --quiet
git pull --ff-only origin dia-darma-fresh
SIS="$($DC ps -q sister-digikala)"
WEB="$($DC ps -q web)"
for cid in "$SIS" "$WEB"; do
 test -n "$cid" && test "$(docker inspect -f '{{.State.Running}}' "$cid")" = true ||
 { echo "STOP: required service is not running"; exit 1; }
done
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
backup="/opt/dia-darma-fresh/backups/mold-daily-sales-$stamp"
mkdir -p "$backup/sister" "$backup/web"
echo "=== SQLite consistent backup, read-only from original ==="
$DC exec -T sister-digikala python - "$stamp" <<'PY'
import os,sqlite3,sys
source=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
target=sqlite3.connect("/data/mold-daily-before-"+sys.argv[1]+".sqlite3")
try:source.backup(target)
finally:source.close();target.close()
PY
docker cp "$SIS:/data/mold-daily-before-$stamp.sqlite3" "$backup/finance-before.sqlite3"
test -s "$backup/finance-before.sqlite3"
echo "MOLD_DAILY_BACKUP_READY=$backup/finance-before.sqlite3"
SISTER_FILES="daily_sales_service/mold_daily_orders_v1.py daily_sales_service/mold_daily_ui_v1.py daily_sales_service/sister_invoices.py daily_sales_service/sister_finance_logic.py daily_sales_service/sister_business_cash_v1.py daily_sales_service/platform_packs_ui.py daily_sales_service/platform_api.py daily_sales_service/sister_finance_api.py tests/test_mold_daily_orders_v1.py"
WEB_FILES="core/sister_sales.py"
for f in $SISTER_FILES $WEB_FILES; do test -s "$f" || { echo "STOP: missing file $f"; exit 1; }; done
for f in sister_invoices.py sister_finance_logic.py sister_business_cash_v1.py platform_packs_ui.py platform_api.py sister_finance_api.py; do
 docker cp "$SIS:/app/daily_sales_service/$f" "$backup/sister/$f"
done
docker cp "$WEB:/app/core/sister_sales.py" "$backup/web/sister_sales.py"

echo "=== Source-level tests on a temporary isolated database (no production writes) ==="
$DC run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/mold-daily-test.sqlite3 sister-digikala \
 python -m unittest discover -s /work/tests -p test_mold_daily_orders_v1.py -v
$DC run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/business-cash-test.sqlite3 sister-digikala \
 python -m unittest discover -s /work/tests -p test_sister_business_cash_v1.py -v
$DC exec -T web python manage.py check
echo "MOLD_DAILY_PREDEPLOY_TESTS_OK"

patched=0
restarted=0
on_failure(){
 rc=$?
 trap - ERR INT TERM
 if [ "$patched" = 1 ] && [ "$restarted" = 0 ]; then
   for f in sister_invoices.py sister_finance_logic.py sister_business_cash_v1.py platform_packs_ui.py platform_api.py sister_finance_api.py; do
      docker cp "$backup/sister/$f" "$SIS:/app/daily_sales_service/$f" || true
   done
   docker cp "$backup/web/sister_sales.py" "$WEB:/app/core/sister_sales.py" || true
   docker exec "$SIS" rm -f /app/daily_sales_service/mold_daily_orders_v1.py /app/daily_sales_service/mold_daily_ui_v1.py /app/tests/test_mold_daily_orders_v1.py || true
   echo "MOLD_DAILY_SOURCE_ROLLED_BACK_BEFORE_RESTART" >&2
 else
   echo "CHECK_DEPLOY_STATUS: restart began; backup=$backup" >&2
 fi
 exit "$rc"
}
trap on_failure ERR INT TERM
patched=1
for f in $SISTER_FILES; do
 docker cp "$f" "$SIS:/app/$f"
 docker exec "$SIS" python -m py_compile "/app/$f"
done
for f in $WEB_FILES; do
 docker cp "$f" "$WEB:/app/$f"
 docker exec "$WEB" python -m py_compile "/app/$f"
done
restarted=1
echo "=== Restart the app containers (database contents preserved) ==="
$DC restart sister-digikala web
echo "=== Live read-only validation of schema, sales page, and finance links ==="
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.engine import dbconnect
from daily_sales_service.app import DB,app
from daily_sales_service.mold_daily_ui_v1 import daily_mold_page
from daily_sales_service.mold_daily_orders_v1 import order_history
from daily_sales_service.sister_finance_logic import sales_report
from daily_sales_service.effective_costs import today
conn=dbconnect(DB)
try:
 assert conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sister_mold_daily_orders'").fetchone()
 body=daily_mold_page(conn,today()).body.decode("utf-8")
 for tag in ('name="qty_small"','name="qty_medium"','name="qty_large"','name="shipping"',
             'name="origin"','platforms/mold/daily/add','mold-daily-profit'):
  assert tag in body, tag
 paths={getattr(route,"path","") for route in app.routes}
 assert "/daily-sales/platforms/mold/daily/add" in paths
 assert "shipping" in sales_report(conn,"mold")
 print("MOLD_DAILY_SERVICE_PAGE_AND_FINANCE_VERIFIED_OK")
 print("NO_LIVE_ORDERS_OR_RECEIPTS_POSTED_BY_DEPLOY")
finally:conn.close()
PY
$DC exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; from django.urls import resolve; assert resolve("/sales/ghaleb/").url_name=="sister_sales_ghaleb"; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u is not None; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); resp=c.get("/sales/ghaleb/"); body=resp.content.decode("utf-8"); assert resp.status_code==200,(resp.status_code,body[:300]); assert "qty_small" in body and "qty_medium" in body and "qty_large" in body and "shipping" in body; print("ACTUAL_GHALEB_DAILY_PAGE_END_TO_END_VERIFIED_OK")'
trap - ERR INT TERM
echo "MOLD_DAILY_3_SIZE_FINANCE_DEPLOYED_OK"
echo "URL=https://forosh.filmjadiid.ir/sales/ghaleb/"
echo "BACKUP=$backup"
echo "NOTE: Future Docker rebuilds must include the checked-in GitHub source."
