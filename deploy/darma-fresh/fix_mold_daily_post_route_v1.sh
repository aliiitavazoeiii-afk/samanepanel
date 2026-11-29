#!/usr/bin/env bash
# Repair missing /platforms/mold/daily/add POST route ONLY.
# The prior deployment copied code, restarted both apps and ran isolated tests,
# but its final check found the new POST route absent. Do not re-run full deploy.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted local changes"; exit 1; }
DC="docker compose -f compose.fresh.yml"
$DC config --quiet
git pull --ff-only origin dia-darma-fresh
SIS="$($DC ps -q sister-digikala)"
WEB="$($DC ps -q web)"
test -n "$SIS" && test "$(docker inspect -f '{{.State.Running}}' "$SIS")" = true
test -n "$WEB" && test "$(docker inspect -f '{{.State.Running}}' "$WEB")" = true
test -s daily_sales_service/app.py
stamp="$(date +%Y%m%dT%H%M%S)"
umask 077
backup="/opt/dia-darma-fresh/backups/mold-daily-route-fix-$stamp"
mkdir -p "$backup"
docker cp "$SIS:/app/daily_sales_service/app.py" "$backup/app-before.py"
test -s "$backup/app-before.py"
echo "MOLD_ROUTE_BACKUP_READY=$backup/app-before.py"
# Explicitly run only on isolated copy of test database.
$DC run --rm --no-deps -w /work -v "$PWD":/work:ro \
  -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/mold-route-test.sqlite3 \
  sister-digikala python -m unittest discover -s /work/tests -p test_mold_daily_orders_v1.py -v
echo "MOLD_ROUTE_PRECHECK_TESTS_OK"

patched=0
restarted=0
onerror(){
  rc=$?
  trap - ERR INT TERM
  if [ "$patched" = 1 ]; then
    docker cp "$backup/app-before.py" "$SIS:/app/daily_sales_service/app.py" || true
    if [ "$restarted" = 1 ]; then
      $DC restart sister-digikala || true
      echo "MOLD_ROUTE_ROLLED_BACK_AND_SERVICE_RESTARTED" >&2
    else
      echo "MOLD_ROUTE_SOURCE_ROLLED_BACK" >&2
    fi
  fi
  echo "MOLD_ROUTE_FIX_FAILED; no test sales posted. BACKUP=$backup" >&2
  exit "$rc"
}
trap onerror ERR INT TERM
patched=1
docker cp daily_sales_service/app.py "$SIS:/app/daily_sales_service/app.py"
$DC exec -T sister-digikala python -m py_compile /app/daily_sales_service/app.py
# Check route on disk before restart; imports only, no orders posted.
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.app import app,ROOT
path=ROOT+"/platforms/mold/daily/add"
routes=[r for r in app.routes if getattr(r,"path",None)==path and "POST" in getattr(r,"methods",set())]
assert len(routes)==1,(path,len(routes))
print("MOLD_DAILY_POST_ROUTE_REGISTERED_ON_DISK_OK")
PY
restarted=1
$DC restart sister-digikala
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.app import app,DB,ROOT
from daily_sales_service.engine import dbconnect
from daily_sales_service.mold_daily_ui_v1 import daily_mold_page
from daily_sales_service.sister_finance_logic import sales_report
from daily_sales_service.effective_costs import today
path=ROOT+"/platforms/mold/daily/add"
routes=[r for r in app.routes if getattr(r,"path",None)==path and "POST" in getattr(r,"methods",set())]
assert len(routes)==1,(path,len(routes))
con=dbconnect(DB)
try:
 assert con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sister_mold_daily_orders'").fetchone()
 body=daily_mold_page(con,today()).body.decode("utf-8")
 for marker in ('name="qty_small"','name="qty_medium"','name="qty_large"',
                'name="shipping"','name="origin"','platforms/mold/daily/add',
                'mold-daily-profit'):
  assert marker in body,marker
 assert "shipping" in sales_report(con,"mold")
finally:
 con.close()
print("MOLD_DAILY_ROUTE_FORM_FINANCE_VERIFIED_OK")
print("NO_SALES_RECEIPTS_STOCK_OR_MEHR_WRITES_BY_REPAIR")
PY
# End-to-end check of existing Django-authenticated public GET page.
$DC exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u is not None; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); r=c.get("/sales/ghaleb/"); body=r.content.decode("utf-8"); assert r.status_code==200,(r.status_code,body[:300]); assert "qty_small" in body and "qty_medium" in body and "qty_large" in body and "shipping" in body; print("ACTUAL_GHALEB_PAGE_VERIFIED_OK")'
trap - ERR INT TERM
echo "MOLD_DAILY_ROUTE_FIX_DEPLOYED_OK"
echo "URL=https://forosh.filmjadiid.ir/sales/ghaleb/"
echo "BACKUP=$backup"
