#!/usr/bin/env bash
# Read-only report integration. No writes to SQLite/Postgres or finance records.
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
 test -n "$cid" && test "$(docker inspect -f '{{.State.Running}}' "$cid")" = true || { echo "STOP: service not running"; exit 1; }
done
umask 077
stamp="$(date +%Y%m%dT%H%M%S)"
backup="/opt/dia-darma-fresh/backups/separate-business-report-$stamp"
mkdir -p "$backup/sister" "$backup/web"
docker cp "$SIS:/app/daily_sales_service/sister_finance_api.py" "$backup/sister/sister_finance_api.py"
docker cp "$WEB:/app/core/sister_capital.py" "$backup/web/sister_capital.py"
docker cp "$WEB:/app/core/report_v10.py" "$backup/web/report_v10.py"
docker cp "$WEB:/app/templates/core/report_excel_sister_v1.html" "$backup/web/report_excel_sister_v1.html"
echo "REPORT_SOURCE_BACKUP=$backup"
$DC run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/sep-business-report-tests.sqlite3 sister-digikala \
 python -m unittest discover -s /work/tests -p test_business_comprehensive_report_v1.py -v
echo "FOUR_BUSINESS_REPORT_ISOLATED_TESTS_OK"
patched=0
restarted=0
on_error() {
 rc=$?
 trap - ERR INT TERM
 if [ "$patched" = 1 ]; then
  docker cp "$backup/sister/sister_finance_api.py" "$SIS:/app/daily_sales_service/sister_finance_api.py" || true
  for f in sister_capital.py report_v10.py; do docker cp "$backup/web/$f" "$WEB:/app/core/$f" || true; done
  docker cp "$backup/web/report_excel_sister_v1.html" "$WEB:/app/templates/core/report_excel_sister_v1.html" || true
  if [ "$restarted" = 1 ]; then $DC restart sister-digikala web || true; fi
  echo "REPORT_SOURCE_ROLLED_BACK" >&2
 fi
 echo "REPORT_FIX_NOT_CONFIRMED_BACKUP=$backup" >&2
 exit "$rc"
}
trap on_error ERR INT TERM
patched=1
docker cp daily_sales_service/sister_finance_api.py "$SIS:/app/daily_sales_service/sister_finance_api.py"
docker cp core/sister_capital.py "$WEB:/app/core/sister_capital.py"
docker cp core/report_v10.py "$WEB:/app/core/report_v10.py"
docker cp templates/core/report_excel_sister_v1.html "$WEB:/app/templates/core/report_excel_sister_v1.html"
for f in daily_sales_service/sister_finance_api.py; do $DC exec -T sister-digikala python -m py_compile /app/$f; done
for f in core/sister_capital.py core/report_v10.py; do $DC exec -T web python -m py_compile /app/$f; done
$DC exec -T web python manage.py check
restarted=1
$DC restart sister-digikala web
echo "=== Live read-only API and old main report checks ==="
$DC exec -T sister-digikala python - <<'PY'
from daily_sales_service.app import app,DB,ROOT
from daily_sales_service.engine import dbconnect
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.effective_costs import today
routes=[r for r in app.routes if getattr(r,"path",None)==ROOT+"/api/business-report.json" and "GET" in getattr(r,"methods",set())]
assert len(routes)==1,("business-report API route",len(routes))
con=dbconnect(DB)
try:
 info=business_report_snapshot(con,"2026-10-23",today())
 assert [r["code"] for r in info["businesses"]]==["dia","darma","bodyguard","mold"]
 assert len(info["businesses"])==4
 print("BUSINESS_REPORT_API_4_BRANDS_OK")
 print("UNALLOCATED_RECEIPTS_TOMAN",info["unallocated_receipts_toman"])
finally:
 con.close()
PY
$DC exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u is not None; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); r=c.get("/report/"); html=r.content.decode("utf-8"); assert r.status_code==200,(r.status_code,html[:300]); assert "sister-business-separated-report" in html; assert "دیا" in html and "دارما" in html and "بادیگارد" in html and "قالب / نوبنیان" in html,("missing business or bridge",html.find("ارتباط با دفتر مستقل")); print("ACTUAL_MAIN_REPORT_FOUR_SEPARATE_BUSINESSES_OK")'
trap - ERR INT TERM
echo "MAIN_REPORT_FOUR_BUSINESSES_DEPLOYED_OK"
echo "URL=https://forosh.filmjadiid.ir/report/"
echo "BACKUP=$backup"
echo "READ_ONLY_REPORT_NO_FINANCIAL_POSTINGS"
