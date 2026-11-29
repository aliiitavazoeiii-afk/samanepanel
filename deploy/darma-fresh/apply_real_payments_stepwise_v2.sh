#!/usr/bin/env bash
# Deploy corrected staged payment flow at actual /payments/ Django URL.
# No customer receipts, expenses, cash openings, supplier settlements or stock are posted.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong git branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted local changes"; exit 1; }
DC="docker compose -f compose.fresh.yml"
$DC config --quiet
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
SIS="$($DC ps -q sister-digikala)"
WEB="$($DC ps -q web)"
for cid in "$SIS" "$WEB"; do
 test -n "$cid" && test "$(docker inspect -f '{{.State.Running}}' "$cid")" = true ||
 { echo "STOP: service container is not running"; exit 1; }
done
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
backup="/opt/dia-darma-fresh/backups/payments-business-form-$stamp"
mkdir -p "$backup/sister" "$backup/web"
$DC exec -T sister-digikala python - "$stamp" <<'PY'
import os,sqlite3,sys
src=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
dst=sqlite3.connect("/data/payments-business-before-"+sys.argv[1]+".sqlite3")
try:src.backup(dst)
finally:src.close();dst.close()
PY
docker cp "$SIS:/data/payments-business-before-$stamp.sqlite3" "$backup/finance-before.sqlite3"
test -s "$backup/finance-before.sqlite3" || { echo "STOP: no database backup"; exit 1; }
sister_files="daily_sales_service/sister_business_cash_v1.py daily_sales_service/sister_business_cash_ui_v1.py daily_sales_service/sister_business_cash_routes_v1.py daily_sales_service/sister_finance_logic.py daily_sales_service/sister_finance_api.py daily_sales_service/sister_finance_bankless_v1.py daily_sales_service/sister_outgoings.py daily_sales_service/master_v2_api.py daily_sales_service/capital_api.py tests/test_sister_business_cash_v1.py"
web_files="core/sister_sales.py core/urls.py"
for f in $sister_files $web_files; do test -s "$f" || { echo "STOP: missing $f"; exit 1; }; done
for f in sister_finance_logic.py sister_finance_api.py sister_finance_bankless_v1.py sister_outgoings.py master_v2_api.py capital_api.py; do
 docker cp "$SIS:/app/daily_sales_service/$f" "$backup/sister/$f"
done
for f in $web_files; do docker cp "$WEB:/app/$f" "$backup/web/$(basename "$f")"; done
echo "PAYMENTS_DB_AND_SOURCE_BACKUP_READY=$backup"

patched=0
restarted=0
onerror(){
 rc=$?
 trap - ERR INT TERM
 if [ "$patched" = 1 ] && [ "$restarted" = 0 ]; then
   for f in sister_finance_logic.py sister_finance_api.py sister_finance_bankless_v1.py sister_outgoings.py master_v2_api.py capital_api.py; do
     docker cp "$backup/sister/$f" "$SIS:/app/daily_sales_service/$f" || true
   done
   docker exec "$SIS" rm -f /app/daily_sales_service/sister_business_cash_v1.py /app/daily_sales_service/sister_business_cash_ui_v1.py /app/daily_sales_service/sister_business_cash_routes_v1.py /app/tests/test_sister_business_cash_v1.py || true
   for f in core/sister_sales.py core/urls.py; do
     docker cp "$backup/web/$(basename "$f")" "$WEB:/app/$f" || true
   done
   echo "SOURCE_ROLLED_BACK_BEFORE_RESTART" >&2
 else
   echo "CHECK_BOTH_CONTAINERS: deployment began. Source and database backup=$backup" >&2
 fi
 exit "$rc"
}
trap onerror ERR INT TERM
patched=1
for f in $sister_files; do
  docker cp "$f" "$SIS:/app/$f"
  docker exec "$SIS" python -m py_compile "/app/$f"
done
for f in $web_files; do
  docker cp "$f" "$WEB:/app/$f"
  docker exec "$WEB" python -m py_compile "/app/$f"
done
echo "=== Unit tests in isolated SQLite database ==="
$DC exec -T sister-digikala python -m unittest discover -s tests -p test_sister_business_cash_v1.py -v
echo "=== Django route and proxy checks ==="
$DC exec -T web python manage.py check
$DC exec -T web python manage.py shell -c 'from django.urls import resolve; from core import sister_sales; assert resolve("/payments/").url_name=="payments"; assert resolve("/finance/business-cash/").url_name=="sister_business_cash"; assert "finance/business-cash/classify" in sister_sales._ALLOWED; assert "finance/business-cash/classify" in sister_sales._POST; print("ACTUAL_DJANGO_PAYMENTS_PROXY_ROUTE_OK")'

restarted=1
echo "=== Restart the two app services (PostgreSQL DB untouched) ==="
$DC restart sister-digikala web
echo "=== Live read-only verification of actual staged payment page ==="
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.engine import dbconnect
from daily_sales_service.app import DB,app
from daily_sales_service.sister_business_cash_ui_v1 import page_payments
conn=dbconnect(DB)
try:
 cols={r["name"] for r in conn.execute("PRAGMA table_info(sister_manual_outgoings)")}
 assert {"business_code","item_description"}.issubset(cols),cols
 body=page_payments(conn).body.decode("utf-8")
 assert 'id="business-outgoing-form"' in body
 assert 'id="business-outgoing-details" hidden' in body
 assert 'name="item_description"' in body
 assert 'name="business_code"' in body
 assert 'value="expense:carton"' in body
 assert 'value="expense:post"' in body
 assert 'value="expense:snap"' in body
 assert 'value="supplier:mehr"' not in body
 assert 'بدهی خالص به مهر' not in body
 print("STAGED_BUSINESS_PAYMENT_FORM_VERIFIED_OK")
finally:conn.close()
PY
$DC exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u is not None, "NO_SUPERUSER"; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); r=c.get("/payments/?section=payment"); html=r.content.decode("utf-8"); assert r.status_code==200,(r.status_code,html[:300]); assert "business-outgoing-details" in html and "item_description" in html and "business_code" in html; assert "value=\"supplier:mehr\"" not in html; print("ACTUAL_PAYMENTS_PAGE_END_TO_END_VERIFIED_OK")'
trap - ERR INT TERM
echo "BUSINESS_PAYMENTS_ACTUAL_PAGE_DEPLOYED_OK"
echo "URL=https://forosh.filmjadiid.ir/payments/?section=payment"
echo "BACKUP=$backup"
echo "NOTE: the runtime is patched. Any future docker image rebuild must include these GitHub commits."
