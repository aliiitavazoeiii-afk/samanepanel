#!/usr/bin/env bash
# Deploy consistent customer-postage / shared-post / 4-business reporting UI.
# No financial history rewriting, no stock changes, no cost-reconciliation replay.
# Before copying to running containers: isolated tests + source snapshots.
# If a startup or live UI check fails, restore previous code and restart.
set -Eeuo pipefail
cd /opt/dia-darma-fresh

test "$(id -u)" = 0 || { echo "STOP_ROOT_REQUIRED"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP_WRONG_BRANCH"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP_UNCOMMITTED_CHANGES"; exit 1; }
DC=(docker compose -f compose.fresh.yml)
"${DC[@]}" config --quiet
SIS="$("${DC[@]}" ps -q sister-digikala)"
WEB="$("${DC[@]}" ps -q web)"
for cid in "$SIS" "$WEB"; do
  test -n "$cid" && test "$(docker inspect -f '{{.State.Running}}' "$cid")" = true ||
    { echo "STOP_REQUIRED_SERVICE_NOT_RUNNING"; exit 1; }
done

echo "=== Isolated code + accounting checks ==="
TESTS=(
 test_dia_pack_cost_confirmed_v1.py
 test_dia_historical_cost_reconcile_v1.py
 test_dia_aban_backfill_v1.py
 test_shared_post_accounting_v1.py
 test_mold_daily_orders_v1.py
 test_business_comprehensive_report_v1.py
)
for name in "${TESTS[@]}"; do
  echo "TEST=$name"
  "${DC[@]}" run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work \
    -e SALES_DB_PATH="/tmp/isolated-$name.sqlite3" sister-digikala \
    python -m unittest discover -s /work/tests -p "$name" -v
done
echo "ISOLATED_SALES_POST_FINANCE_TESTS_OK"

SISTER_FILES=(
 daily_sales_service/sister_invoices.py
 daily_sales_service/sister_invoice_api.py
 daily_sales_service/sister_outgoings.py
 daily_sales_service/sister_business_cash_ui_v1.py
 daily_sales_service/sister_business_cash_v1.py
 daily_sales_service/sister_finance_api.py
 daily_sales_service/sister_finance_logic.py
 daily_sales_service/mold_daily_orders_v1.py
 daily_sales_service/mold_daily_ui_v1.py
 daily_sales_service/master_engine.py
 daily_sales_service/platform_packs_v4.py
 daily_sales_service/dia_pack_cost_v1.py
 daily_sales_service/dia_aban_backfill.py
 daily_sales_service/dia_historical_cost_reconcile_v1.py
)
WEB_FILES=(
 core/sister_capital.py
 core/report_v10.py
 templates/core/report_excel_sister_v1.html
)
for file in "${SISTER_FILES[@]}" "${WEB_FILES[@]}"; do
  test -s "$file" || { echo "STOP_MISSING_LOCAL_FILE=$file"; exit 1; }
done

umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
BACKUP="/opt/dia-darma-fresh/backups/shared-post-four-business-$STAMP"
mkdir -p "$BACKUP/sister" "$BACKUP/web"
echo "SOURCE_BACKUP=$BACKUP"
for file in "${SISTER_FILES[@]}"; do
  mkdir -p "$BACKUP/sister/$(dirname "$file")"
  if docker exec "$SIS" test -e "/app/$file"; then
     docker cp "$SIS:/app/$file" "$BACKUP/sister/$file"
  else
     touch "$BACKUP/sister/$file.ABSENT"
  fi
done
for file in "${WEB_FILES[@]}"; do
  mkdir -p "$BACKUP/web/$(dirname "$file")"
  docker cp "$WEB:/app/$file" "$BACKUP/web/$file"
done
echo "SOURCE_BACKUP_COMPLETE_OK"

patched=0
on_error() {
  rc=$?
  trap - ERR INT TERM
  if [ "$patched" = 1 ]; then
    echo "RESTORING_PREVIOUS_CODE" >&2
    for file in "${SISTER_FILES[@]}"; do
      if [ -f "$BACKUP/sister/$file.ABSENT" ]; then
        docker exec "$SIS" rm -f "/app/$file" || true
      else
        docker cp "$BACKUP/sister/$file" "$SIS:/app/$file" || true
      fi
    done
    for file in "${WEB_FILES[@]}"; do
      docker cp "$BACKUP/web/$file" "$WEB:/app/$file" || true
    done
    "${DC[@]}" restart sister-digikala web || true
    echo "SOURCE_ROLLBACK_ATTEMPTED; CHECK_SITE_HEALTH" >&2
  fi
  echo "DEPLOY_NOT_CONFIRMED; BACKUP=$BACKUP" >&2
  exit "$rc"
}
trap on_error ERR INT TERM
patched=1
for file in "${SISTER_FILES[@]}"; do
  docker cp "$file" "$SIS:/app/$file"
done
for file in "${WEB_FILES[@]}"; do
  docker cp "$file" "$WEB:/app/$file"
done

echo "=== Installed code syntax ==="
"${DC[@]}" exec -T sister-digikala python -m compileall -q /app/daily_sales_service
"${DC[@]}" exec -T web python -m py_compile /app/core/sister_capital.py /app/core/report_v10.py
"${DC[@]}" exec -T web python manage.py check
"${DC[@]}" restart sister-digikala web

echo "=== Await running application readiness ==="
HEALTHY=0
for attempt in $(seq 1 25); do
  if "${DC[@]}" exec -T sister-digikala python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8018/daily-sales/healthz',timeout=2)" 2>/dev/null; then
    HEALTHY=1
    break
  fi
  sleep 2
done
test "$HEALTHY" = 1 || { echo "STOP_SISTER_HEALTHZ_NOT_READY"; exit 1; }
echo "SISTER_HEALTHZ_OK"

echo "=== Live read-only integrated report checks ==="
"${DC[@]}" exec -T sister-digikala python - <<'PY'
from daily_sales_service.app import DB,app,ROOT
from daily_sales_service.engine import dbconnect
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.effective_costs import today
routes=[r for r in app.routes if getattr(r,"path",None)==ROOT+"/api/business-report.json"
        and "GET" in getattr(r,"methods",set())]
assert len(routes)==1,("report api route count",len(routes))
db=dbconnect(DB)
try:
 data=business_report_snapshot(db,"2026-10-23",today())
 assert [x["code"] for x in data["businesses"]]==["dia","darma","bodyguard","mold"]
 print("BUSINESS_REPORT_4_BRANDS_LIVE_OK")
 print("SHARED_POST_EXPENSE_TOMAN",data["shared_post_toman"])
 print("OLD_UNALLOCATED_RECEIPTS_TOMAN",data["unallocated_receipts_toman"])
 count=db.execute("SELECT COUNT(*) FROM dia_cogs_correction_audit_v1").fetchone()[0]
 assert count>=14,("DIA cost fix audit missing",count)
 print("DIA_HISTORICAL_COST_FIX_STILL_PRESENT_OK",count)
finally: db.close()
PY

"${DC[@]}" exec -T web python manage.py shell -c '
from django.test import Client
from django.contrib.auth import get_user_model
u=get_user_model().objects.filter(is_superuser=True,is_active=True).first()
assert u is not None,"No superuser to inspect report"
c=Client(HTTP_HOST="forosh.filmjadiid.ir")
c.force_login(u)
r=c.get("/report/")
html=r.content.decode("utf-8")
assert r.status_code==200,(r.status_code,html[:350])
assert "sister-business-separated-report" in html,"Missing separate-business report"
assert "پست مشترک" in html,"Missing shared postage section"
assert "دیا" in html and "دارما" in html and "بادیگارد" in html and "قالب / نوبنیان" in html,"Missing business report card"
assert "ارتباط با دفتر مستقل فروش برقرار نشد" not in html,"Read-only bridge unavailable"
print("ACTUAL_MAIN_REPORT_4_BRANDS_WITH_SHARED_POST_OK")
'
trap - ERR INT TERM
echo "SHARED_POST_AND_FOUR_BUSINESS_REPORT_DEPLOYED_OK"
echo "REPORT_URL=https://forosh.filmjadiid.ir/report/"
echo "PAYMENTS_URL=https://forosh.filmjadiid.ir/daily-sales/finance/movements?section=payment"
echo "BACKUP=$BACKUP"
echo "NO_PREVIOUS_SALES_OR_INVENTORY_DATA_REWRITTEN"
