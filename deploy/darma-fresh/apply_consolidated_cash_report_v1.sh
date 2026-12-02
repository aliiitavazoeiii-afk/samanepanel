#!/usr/bin/env bash
# Consolidate /report into a single four-business cashbox/capital dashboard.
# READ-ONLY reporting changes: never update sales, postings, stock or bank.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
DC=(docker compose -f compose.fresh.yml)
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo STOP_DIRTY_WORKTREE; exit 1; }
"${DC[@]}" config --quiet
for suite in test_consolidated_cash_report_v1.py test_business_comprehensive_report_v1.py;do
  "${DC[@]}" run --rm --no-deps -w /work -v "$PWD":/work:ro \
   -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/test-consolidated-cash-report.sqlite3 \
   sister-digikala python -m unittest discover -s /work/tests -p "$suite" -v
done
"${DC[@]}" exec -T web python manage.py check
"${DC[@]}" exec -T web python -m py_compile /app/core/report_v10.py
echo CONSOLIDATED_CASH_REPORT_PREFLIGHT_OK
if [[ "${1:-}" != "--apply" ]];then
 echo DRY_RUN_ONLY_NO_LIVE_CHANGES
 exit 0
fi
SIS="$("${DC[@]}" ps -q sister-digikala)"
WEB="$("${DC[@]}" ps -q web)"
for id in "$SIS" "$WEB";do
 test -n "$id" && test "$(docker inspect -f '{{.State.Running}}' "$id")" = true || { echo STOP_SERVICE_DOWN;exit 1; }
done
SISTER_FILES=(daily_sales_service/capital_api.py daily_sales_service/consolidated_cash_report_v1.py)
WEB_FILES=(core/report_v10.py)
BACKUP="/opt/dia-darma-fresh/backups/consolidated-cash-report-$(date +%Y%m%dT%H%M%S)"
umask 077
mkdir -p "$BACKUP/sister" "$BACKUP/web"
for path in "${SISTER_FILES[@]}";do
  mkdir -p "$BACKUP/sister/$(dirname "$path")"
  if docker cp "$SIS:/app/$path" "$BACKUP/sister/$path";then
    printf 'OLD\n' > "$BACKUP/sister/$path.state"
  else
    printf 'NEW\n' > "$BACKUP/sister/$path.state"
    rm -f "$BACKUP/sister/$path"
  fi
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
 if [[ "$PATCHED" == 1 ]];then
   echo ROLLING_BACK_CONSOLIDATED_REPORT >&2
   for path in "${SISTER_FILES[@]}";do
      if grep -qx OLD "$BACKUP/sister/$path.state";then
       docker cp "$BACKUP/sister/$path" "$SIS:/app/$path" || true
      else
       docker exec "$SIS" rm -f "/app/$path" || true
      fi
   done
   for path in "${WEB_FILES[@]}";do docker cp "$BACKUP/web/$path" "$WEB:/app/$path" || true;done
   "${DC[@]}" restart sister-digikala web || true
 fi
 echo "CONSOLIDATED_REPORT_DEPLOY_UNCONFIRMED_BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
PATCHED=1
for path in "${SISTER_FILES[@]}";do docker cp "$path" "$SIS:/app/$path";done
for path in "${WEB_FILES[@]}";do docker cp "$path" "$WEB:/app/$path";done
"${DC[@]}" exec -T sister-digikala python -m compileall -q /app/daily_sales_service
"${DC[@]}" exec -T web python manage.py check
"${DC[@]}" restart sister-digikala web

echo "=== Read-only smoke check ==="
"${DC[@]}" exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import DB
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.capital_api import financial_capital
conn=sqlite3.connect("file:"+DB+"?mode=ro",uri=True)
conn.row_factory=sqlite3.Row
try:
    result=dashboard_snapshot(conn)
    assert len(result["boxes"])==4
    assert [x["code"] for x in result["boxes"]]==["dia","darma","bodyguard","mold"]
    for x in result["boxes"]:
        assert x["net_recorded_cash_flow"]==x["inflow"]-x["outflow"]
        assert (x["cash_toman"] is None) == (not x["cash_verified"])
    cap=financial_capital(conn)
    assert cap["mehr_payable"]==result["mehr"]["net_payable"]
    assert cap["mehr_receivable"]==result["mehr"]["net_receivable"]
    print("LIVE_FOUR_CASHBOX_RECONCILIATION_OK")
    print("KNOWN_NET_CASH_FLOWS="+repr([(x["label"],x["net_recorded_cash_flow"]) for x in result["boxes"]]))
finally: conn.close()
PY
"${DC[@]}" exec -T web python manage.py shell -c 'from django.test import Client;from django.contrib.auth import get_user_model;u=get_user_model().objects.filter(is_superuser=True,is_active=True).first();assert u;c=Client(HTTP_HOST="forosh.filmjadiid.ir");c.force_login(u);r=c.get("/report/");assert r.status_code==302,r.status_code;assert r.headers["Location"].endswith("/report/sister-capital/"),r.headers["Location"];r=c.get("/report/sister-capital/");h=r.content.decode("utf-8");assert r.status_code==200,r.status_code;assert "صندوق‌های چهار کسب‌وکار" in h;assert "خالص گردش ثبت‌شده" in h;assert "حساب مهر و تعهدات نقدی" in h;print("LIVE_SINGLE_CONSOLIDATED_REPORT_OK")'
trap - ERR INT TERM
echo CONSOLIDATED_CASHBOX_CAPITAL_REPORT_DEPLOYED_OK
echo "REPORT=https://forosh.filmjadiid.ir/report/"
echo "BACKUP=$BACKUP"
echo FINANCIAL_RECORDS_AND_STOCK_UNCHANGED_BY_DEPLOYMENT
