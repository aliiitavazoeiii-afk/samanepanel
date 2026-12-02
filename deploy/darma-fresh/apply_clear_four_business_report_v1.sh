#!/usr/bin/env bash
# Deploy ONLY report presentation + read-only channel aggregation.
# Never mutate the persisted sales database, posted finance, stock or invoices.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
DC=(docker compose -f compose.fresh.yml)
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo STOP_WRONG_BRANCH; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo STOP_UNCOMMITTED_CHANGES; exit 1; }
"${DC[@]}" config --quiet

echo "=== Verify report sources and isolated report tests ==="
"${DC[@]}" run --rm --no-deps -w /work -v "$PWD":/work:ro \
  -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/test-finance-report.sqlite3 \
  sister-digikala python -m unittest discover \
  -s /work/tests -p 'test_business_comprehensive_report_v1.py' -v

echo "=== Check new template syntax via running Django (not yet installed) ==="
"${DC[@]}" exec -T web python manage.py shell -c \
 'import sys;from django.template import engines;engines["django"].engine.from_string(sys.stdin.read());print("NEW_REPORT_TEMPLATE_SYNTAX_OK")' \
 < templates/core/report_excel_sister_v1.html

echo REPORT_REDESIGN_ISOLATED_TESTS_OK
if [[ "${1:-}" != "--apply" ]]; then
  echo DRY_RUN_ONLY_PRODUCTION_UNCHANGED
  echo "Apply explicitly with: bash deploy/darma-fresh/apply_clear_four_business_report_v1.sh --apply"
  exit 0
fi

SIS="$("${DC[@]}" ps -q sister-digikala)"
WEB="$("${DC[@]}" ps -q web)"
for id in "$SIS" "$WEB";do
  test -n "$id" && test "$(docker inspect -f '{{.State.Running}}' "$id")" = true || {
    echo STOP_CONTAINER_NOT_RUNNING;exit 1;
  }
done
SISTER_FILES=(daily_sales_service/sister_finance_logic.py daily_sales_service/sister_finance_api.py daily_sales_service/mehr_document_positions_v1.py)
WEB_FILES=(templates/core/report_excel_sister_v1.html)
umask 077
BACKUP="/opt/dia-darma-fresh/backups/business-report-clarity-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$BACKUP/sister" "$BACKUP/web"
for path in "${SISTER_FILES[@]}";do
  mkdir -p "$BACKUP/sister/$(dirname "$path")"
  docker cp "$SIS:/app/$path" "$BACKUP/sister/$path"
done
for path in "${WEB_FILES[@]}";do
  mkdir -p "$BACKUP/web/$(dirname "$path")"
  docker cp "$WEB:/app/$path" "$BACKUP/web/$path"
done
echo "BACKUP=$BACKUP"

PATCHED=0
rollback(){
  local rc=$?
  trap - ERR INT TERM
  if [[ "$PATCHED" = 1 ]];then
    echo ROLLING_BACK_REPORT_CODE >&2
    for path in "${SISTER_FILES[@]}";do docker cp "$BACKUP/sister/$path" "$SIS:/app/$path" || true;done
    for path in "${WEB_FILES[@]}";do docker cp "$BACKUP/web/$path" "$WEB:/app/$path" || true;done
    "${DC[@]}" restart sister-digikala web || true
  fi
  echo "REPORT_CHANGE_UNCONFIRMED_BACKUP=$BACKUP" >&2
  exit "$rc"
}
trap rollback ERR INT TERM
PATCHED=1
for path in "${SISTER_FILES[@]}";do docker cp "$path" "$SIS:/app/$path";done
for path in "${WEB_FILES[@]}";do docker cp "$path" "$WEB:/app/$path";done
"${DC[@]}" exec -T sister-digikala python -m compileall -q /app/daily_sales_service
"${DC[@]}" exec -T web python manage.py check
"${DC[@]}" restart sister-digikala web
echo "=== Live read-only report smoke test ==="
"${DC[@]}" exec -T sister-digikala python - <<'PY'
from daily_sales_service.engine import dbconnect
from daily_sales_service.app import DB
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.effective_costs import today
db=dbconnect(DB)
try:
    report=business_report_snapshot(db,"2026-10-23",today())
    assert len(report["businesses"])==4
    for b in report["businesses"]:
        channels=b["channels"]
        assert sum(row["gross"] for row in channels.values())==b["gross"]
        assert sum(row["units"] for row in channels.values())==b["units"]
        assert sum(row["sale_rows"] for row in channels.values())==b["sale_row_count"]
    print("FOUR_BUSINESS_CHANNEL_TOTALS_RECONCILE_OK")
finally:db.close()
PY
"${DC[@]}" exec -T web python manage.py shell -c 'from django.test import Client;from django.contrib.auth import get_user_model;u=get_user_model().objects.filter(is_superuser=True,is_active=True).first();assert u; c=Client(HTTP_HOST="forosh.filmjadiid.ir");c.force_login(u);r=c.get("/report/");h=r.content.decode("utf-8");assert r.status_code==200,r.status_code;assert "گزارش فروش چهار کسب" in h;assert "ردیف‌های فروش" in h;assert "فروش هر کسب‌وکار به تفکیک مسیر فروش" in h;assert "دیجی‌کالا" in h;print("REPORT_UI_LIVE_OK")'
trap - ERR INT TERM
echo FOUR_BUSINESS_REPORT_CLARITY_DEPLOYED_OK
echo "LIVE_REPORT=https://forosh.filmjadiid.ir/report/"
echo "BACKUP=$BACKUP"
echo FINANCIAL_LEDGER_AND_INVENTORY_NOT_MODIFIED_BY_DEPLOYMENT
