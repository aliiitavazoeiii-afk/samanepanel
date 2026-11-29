#!/usr/bin/env bash
# Fix ONLY the live calculation display for three-size mold daily sales.
# No changes to invoices, stock, sales, Mehr, finance logic or live database.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: run as root"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: local uncommitted changes"; exit 1; }
DC="docker compose -f compose.fresh.yml"
$DC config --quiet
git pull --ff-only origin dia-darma-fresh
SIS="$($DC ps -q sister-digikala)"
test -n "$SIS" && test "$(docker inspect -f '{{.State.Running}}' "$SIS")" = true || { echo "STOP: sister app is down"; exit 1; }
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
backup="/opt/dia-darma-fresh/backups/mold-daily-live-totals-$stamp"
mkdir -p "$backup"
docker cp "$SIS:/app/daily_sales_service/mold_daily_ui_v1.py" "$backup/mold_daily_ui_before.py"
test -s "$backup/mold_daily_ui_before.py"
echo "MOLD_LIVE_TOTALS_UI_BACKUP_READY=$backup"
echo "=== Run 5 isolated tests: no production financial mutations ==="
$DC run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work \
 -e SALES_DB_PATH=/tmp/mold-live-calculator-test.sqlite3 sister-digikala \
 python -m unittest discover -s /work/tests -p test_mold_daily_orders_v1.py -v
echo "MOLD_LIVE_TOTALS_ISOLATED_TESTS_OK"
patched=0
restarted=0
rollback() {
 rc=$?
 trap - ERR INT TERM
 if [ "$patched" = 1 ]; then
   docker cp "$backup/mold_daily_ui_before.py" "$SIS:/app/daily_sales_service/mold_daily_ui_v1.py" || true
   if [ "$restarted" = 1 ]; then $DC restart sister-digikala || true; fi
 fi
 echo "MOLD_LIVE_TOTALS_FIX_FAILED; backup=$backup" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
patched=1
docker cp daily_sales_service/mold_daily_ui_v1.py "$SIS:/app/daily_sales_service/mold_daily_ui_v1.py"
$DC exec -T sister-digikala python -m py_compile /app/daily_sales_service/mold_daily_ui_v1.py
restarted=1
$DC restart sister-digikala
echo "=== Verify page rendered by live service (read only) ==="
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.engine import dbconnect
from daily_sales_service.app import DB
from daily_sales_service.mold_daily_ui_v1 import daily_mold_page
from daily_sales_service.effective_costs import today
conn=dbconnect(DB)
try:
 html=daily_mold_page(conn,today()).body.decode("utf-8")
 for marker in ('var moneyRaw=function(value)', 'Number(moneyRaw(field?field.value:""))',
                r'/[٬,\s\u00a0]/g', 'name="qty_small"', 'name="sale_small"',
                'id="mold-daily-gross"','id="mold-daily-profit"'):
  assert marker in html,("MISSING",marker)
 print("MOLD_LIVE_TOTALS_SERVICE_PAGE_VERIFIED_OK")
finally:conn.close()
PY
echo "=== Verify user-facing Django proxy output (read only) ==="
$DC exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u is not None; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); r=c.get("/sales/ghaleb/"); b=r.content.decode("utf-8"); assert r.status_code==200,(r.status_code,b[:200]); assert "var moneyRaw=function(value)" in b and "mold-daily-profit" in b; print("MOLD_LIVE_TOTALS_DJANGO_PAGE_VERIFIED_OK")'
trap - ERR INT TERM
echo "MOLD_DAILY_LIVE_CALCULATOR_DEPLOYED_OK"
echo "URL=https://forosh.filmjadiid.ir/sales/ghaleb/"
echo "BACKUP=$backup"
echo "NO_INVOICES_STOCK_RECEIPTS_OR_MEHR_DATA_CHANGED"
