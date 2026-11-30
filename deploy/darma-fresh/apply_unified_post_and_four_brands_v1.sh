#!/usr/bin/env bash
# Activate customer postage + one shared real-post payment + four-brand report.
# Run isolated tests first; keep a private copy of *every* patched live file.
# No posted sale, receipt, inventory, supplier or historical COGS is rewritten.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" = 0 || { echo STOP_ROOT_REQUIRED; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo STOP_UNCOMMITTED_WORKTREE; exit 1; }
DC=(docker compose -f compose.fresh.yml)
"${DC[@]}" config --quiet
git pull --ff-only origin dia-darma-fresh
SIS="$("${DC[@]}" ps -q sister-digikala)"
WEB="$("${DC[@]}" ps -q web)"
for cid in "$SIS" "$WEB"; do
  test -n "$cid" && test "$(docker inspect -f '{{.State.Running}}' "$cid")" = true || {
    echo STOP_REQUIRED_CONTAINER_NOT_RUNNING; exit 1;
  }
done

echo "=== Preflight: confirm expected API is registered by repository app ==="
"${DC[@]}" run --rm --no-deps -w /work -v "$PWD":/work:ro -e PYTHONPATH=/work \
  sister-digikala python - <<'PY'
from daily_sales_service.app import app,ROOT,finalize_public_routes
finalize_public_routes()
found={(r.path,m) for r in app.routes for m in getattr(r,"methods",set())}
need={(ROOT+"/finance/outgoings/add","POST"),
      (ROOT+"/api/business-report.json","GET"),
      (ROOT+"/finance/movements","GET")}
assert need<=found,("Source router mismatch",sorted(need-found))
print("REPOSITORY_FINANCE_ROUTES_REGISTERED_OK")
PY
echo "=== Isolated, stock-neutral tests (before any live patch) ==="
for suite in test_public_finance_routes_v1.py test_shared_post_accounting_v1.py test_mold_daily_orders_v1.py test_business_comprehensive_report_v1.py test_dia_pack_cost_confirmed_v1.py test_dia_historical_cost_reconcile_v1.py; do
  "${DC[@]}" run --rm --no-deps -w /work -v "$PWD":/work:ro \
    -e PYTHONPATH=/work -e SALES_DB_PATH=/tmp/unified-post-isolated.sqlite3 \
    sister-digikala python -m unittest discover -s /work/tests -p "$suite" -v
done
echo ALL_ISOLATED_POST_AND_FINANCE_TESTS_OK

SISTER_FILES=(
  # The deployed image can contain an older router registry. Updating only
  # sister_finance_api.py does not necessarily mount its new endpoints.
  daily_sales_service/app.py
  daily_sales_service/master_v2_api.py
  daily_sales_service/sister_outgoings.py
  daily_sales_service/sister_business_cash_ui_v1.py
  daily_sales_service/sister_business_cash_v1.py
  daily_sales_service/sister_finance_api.py
  daily_sales_service/sister_finance_logic.py
  daily_sales_service/sister_invoice_api.py
  daily_sales_service/sister_invoices.py
  daily_sales_service/mold_daily_orders_v1.py
  daily_sales_service/mold_daily_ui_v1.py
  daily_sales_service/dia_pack_cost_v1.py
  daily_sales_service/master_engine.py
  daily_sales_service/platform_packs_v4.py
  daily_sales_service/dia_aban_backfill.py
)
WEB_FILES=(core/sister_capital.py core/report_v10.py templates/core/report_excel_sister_v1.html)
umask 077
BACKUP="/opt/dia-darma-fresh/backups/unified-shared-post-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$BACKUP/sister" "$BACKUP/web"
for path in "${SISTER_FILES[@]}"; do
  test -f "$path" || { echo "STOP_MISSING_SOURCE=$path"; exit 1; }
  mkdir -p "$BACKUP/sister/$(dirname "$path")"
  if docker cp "$SIS:/app/$path" "$BACKUP/sister/$path"; then
    printf 'OLD\n' > "$BACKUP/sister/$path.state"
  else
    printf 'NEW\n' > "$BACKUP/sister/$path.state"
    rm -f "$BACKUP/sister/$path"
  fi
done
for path in "${WEB_FILES[@]}"; do
  test -f "$path" || { echo "STOP_MISSING_SOURCE=$path"; exit 1; }
  mkdir -p "$BACKUP/web/$(dirname "$path")"
  docker cp "$WEB:/app/$path" "$BACKUP/web/$path"
done
echo "LIVE_CODE_BACKUP=$BACKUP"

PATCHED=0
restore() {
  local rc=$?
  trap - ERR INT TERM
  if [ "$PATCHED" = 1 ]; then
    echo "ROLLING_BACK_LIVE_CODE (database additive schema is retained)" >&2
    for path in "${SISTER_FILES[@]}"; do
      if grep -qx OLD "$BACKUP/sister/$path.state"; then
        docker cp "$BACKUP/sister/$path" "$SIS:/app/$path" || true
      else
        docker exec "$SIS" rm -f "/app/$path" || true
      fi
    done
    for path in "${WEB_FILES[@]}"; do
      docker cp "$BACKUP/web/$path" "$WEB:/app/$path" || true
    done
    "${DC[@]}" restart sister-digikala web || true
    echo "LIVE_CODE_ROLLBACK_ATTEMPTED_CHECK_SERVICES" >&2
  fi
  echo "UNIFIED_POST_DEPLOY_NOT_CONFIRMED_BACKUP=$BACKUP" >&2
  exit "$rc"
}
trap restore ERR INT TERM

PATCHED=1
for path in "${SISTER_FILES[@]}"; do
  docker cp "$path" "$SIS:/app/$path"
done
for path in "${WEB_FILES[@]}"; do
  docker cp "$path" "$WEB:/app/$path"
done
"${DC[@]}" exec -T sister-digikala python -m compileall -q /app/daily_sales_service
"${DC[@]}" exec -T web python -m compileall -q /app/core
"${DC[@]}" exec -T web python manage.py check
"${DC[@]}" restart sister-digikala web

echo "=== Health and live SQL schema checks ==="
"${DC[@]}" exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import DB,app,ROOT,finalize_public_routes
from daily_sales_service.engine import dbconnect
from daily_sales_service.sister_finance_api import business_report_snapshot
from daily_sales_service.effective_costs import today
finalize_public_routes()
conn=dbconnect(DB)
try:
    assert any(x["name"]=="shipping_charge_toman" for x in conn.execute("PRAGMA table_info(sister_invoices)")), "No shipping-charge migration"
    result=business_report_snapshot(conn,"2026-10-23",today())
    assert [x["code"] for x in result["businesses"]]==["dia","darma","bodyguard","mold"]
    assert "shared_post_toman" in result and "net_profit_after_shared_post" in result
    route_map={(getattr(r,"path",None),verb)
               for r in app.routes for verb in getattr(r,"methods",set())}
    expected={(ROOT+"/finance/outgoings/add","POST"),
              (ROOT+"/api/business-report.json","GET"),
              (ROOT+"/finance/movements","GET"),
              (ROOT+"/invoices/new","GET")}
    missing=expected-route_map
    if missing:
        candidates=sorted(set(path for path,verb in route_map
                              if path and ("/finance/" in path or "/invoices/" in path
                                           or "business-report" in path)))
        raise AssertionError("MISSING_LIVE_FINANCE_ROUTES "+
                             repr(sorted(missing))+"; AVAILABLE="+repr(candidates[:70]))
    print("LIVE_SHIPPING_SCHEMA_SHARED_POST_REPORT_4_BRANDS_OK")
    print("CURRENT_SHARED_POST_TOMAN",result["shared_post_toman"])
    print("CURRENT_UNALLOCATED_RECEIPTS_TOMAN",result["unallocated_receipts_toman"])
finally:
    conn.close()
PY
"${DC[@]}" exec -T web python manage.py shell -c 'from django.test import Client; from django.contrib.auth import get_user_model; u=get_user_model().objects.filter(is_superuser=True,is_active=True).first(); assert u; c=Client(HTTP_HOST="forosh.filmjadiid.ir"); c.force_login(u); r=c.get("/report/"); h=r.content.decode("utf-8"); assert r.status_code==200,r.status_code; assert "sister-business-separated-report" in h; assert "پست مشترک" in h; assert "گزارش جداگانه چهار کسب" in h; assert "ارتباط با دفتر مستقل فروش برقرار نشد" not in h,"Finance bridge not ready"; print("MAIN_REPORT_FOUR_BRANDS_AND_SHARED_POST_VISIBLE_OK")'
trap - ERR INT TERM
echo "UNIFIED_SHARED_POST_AND_FOUR_BUSINESS_REPORT_DEPLOYED_OK"
echo "REPORT=https://forosh.filmjadiid.ir/report/"
echo "PAYMENTS=https://forosh.filmjadiid.ir/daily-sales/finance/movements?section=payment"
echo "BACKUP=$BACKUP"
echo "EXISTING_POSTED_FINANCIAL_RECORDS_NOT_MODIFIED"
