#!/usr/bin/env bash
# Deploy only the read-only sister sales report UI to its isolated FastAPI service.
# No DB migration, inventory adjustment, catalog apply or finance posting.
set -Eeuo pipefail
umask 077

APP=/opt/dia-darma-fresh
COMPOSE=(docker compose -f compose.fresh.yml)
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_TAG="dia-darma-fresh-sister-digikala:pre-report-$STAMP"
DEPLOY_STARTED=0

fail() { echo "ERROR: $*" >&2; exit 1; }
rollback_on_error() {
  local status=$?
  trap - ERR
  if [ "$DEPLOY_STARTED" = 1 ]; then
    echo "The updated report failed verification; rolling back only sister-digikala..."
    docker image tag "$BACKUP_TAG" dia-darma-fresh-sister-digikala:latest || true
    "${COMPOSE[@]}" up -d --no-build --no-deps --force-recreate sister-digikala || true
    echo "Previous sister-sales image restored if Docker allowed it. Check service health."
  else
    echo "Deployment aborted before service restart. Running containers remain unchanged."
  fi
  exit "$status"
}
trap rollback_on_error ERR

[ "$(id -u)" -eq 0 ] || fail "Run as root via PuTTY."
[ -f "$APP/compose.fresh.yml" ] && [ -d "$APP/.git" ] || fail "The isolated sister-panel checkout was not found."
cd "$APP"
[ "$(git branch --show-current)" = "dia-darma-fresh" ] || fail "Wrong git branch. Expected dia-darma-fresh."
git diff --quiet && git diff --cached --quiet || fail "Uncommitted tracked changes: stop rather than overwriting."
"${COMPOSE[@]}" config --quiet

CID="$("${COMPOSE[@]}" ps -q sister-digikala)"
[ -n "$CID" ] || fail "sister-digikala container is missing."
[ "$(docker inspect --format '{{.State.Running}}' "$CID")" = true ] || fail "sister-digikala is not running."
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$CID")" = "dia-darma-fresh" ] || fail "Wrong Docker compose project."
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$CID")" = "sister-digikala" ] || fail "Wrong Docker compose service."
PREVIOUS_IMAGE="$(docker inspect --format '{{.Image}}' "$CID")"
docker image inspect "$PREVIOUS_IMAGE" >/dev/null || fail "Live image is no longer available; no safe offline base."
docker image tag "$PREVIOUS_IMAGE" "$BACKUP_TAG"
docker image tag "$PREVIOUS_IMAGE" dia-darma-fresh-sister-offline-base:local
docker run --rm --network none --entrypoint python   dia-darma-fresh-sister-offline-base:local -c 'import fastapi,uvicorn,multipart; print("VERIFIED_SISTER_BASE")'

# Make verified database backups BEFORE fetching/updating source or images.
mkdir -p backups
printf '%s\n' "$(git rev-parse HEAD)" > "backups/pre-business-report-$STAMP.commit"
"${COMPOSE[@]}" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "backups/pre-business-report-$STAMP.pg.sql"
[ -s "backups/pre-business-report-$STAMP.pg.sql" ] || fail "PostgreSQL backup failed."
"${COMPOSE[@]}" exec -T sister-digikala python - "$STAMP" <<'PY'
import os,sqlite3,sys
stamp=sys.argv[1]
source="/data/sales.sqlite3"
destination="/tmp/sister-report-backup-"+stamp+".sqlite3"
if not os.path.isfile(source) or not os.path.getsize(source):
    raise SystemExit("Sales SQLite not found; no changes made.")
src=sqlite3.connect("file:"+source+"?mode=ro",uri=True)
try:
    dst=sqlite3.connect(destination)
    src.backup(dst)
    dst.close()
    print("SQLITE_CONSISTENT_BACKUP_OK")
finally:
    src.close()
PY
docker cp "$CID:/tmp/sister-report-backup-$STAMP.sqlite3"   "backups/pre-business-report-$STAMP.sqlite3"
[ -s "backups/pre-business-report-$STAMP.sqlite3" ] || fail "SQLite backup failed."
"${COMPOSE[@]}" exec -T sister-digikala rm -f "/tmp/sister-report-backup-$STAMP.sqlite3"
echo "BACKUPS_OK: backups/pre-business-report-$STAMP.*"

# Refuse surprise branch divergence; no hard reset, never discard local edits.
git fetch origin dia-darma-fresh
git merge-base --is-ancestor HEAD FETCH_HEAD || fail "Server/source branch diverged; stop for inspection."
git merge --ff-only FETCH_HEAD
[ -f daily_sales_service/business_report_ui_v1.py ] || fail "Report UI is missing from the fetched branch."
[ -f daily_sales_service/business_period_report_v1.py ] || fail "Report calculation module is missing."
[ -f tests/test_business_period_report_v1.py ] || fail "Report regression tests are missing."

# Build only the sister sales image from the verified live image, without internet.
docker build --pull=false --network=none   -f deploy/darma-fresh/Dockerfile.sister-sales.offline   -t dia-darma-fresh-sister-digikala:latest .
docker run --rm --network none --entrypoint python   dia-darma-fresh-sister-digikala:latest   -m compileall -q daily_sales_service tests/test_business_period_report_v1.py
docker run --rm --network none --entrypoint env   dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK   python -m unittest discover -s tests -p test_business_period_report_v1.py -v
docker run --rm --network none --entrypoint env   dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK   python -m unittest discover -s tests -p test_excel_style_cashbook_v1.py -v
docker run --rm --network none --entrypoint env   dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK   python -m unittest discover -s tests -p test_digikala_dey_processing_vat_v1.py -v
docker run --rm --network none --entrypoint env   dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK   python -m unittest discover -s tests -p test_business_comprehensive_report_v1.py -v
docker run --rm --network none --entrypoint env   dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK   python -m unittest discover -s tests -p test_three_business_expense_split_v1.py -v

echo "Source-only report tests passed; replacing only the sister-digikala container."
DEPLOY_STARTED=1
"${COMPOSE[@]}" up -d --no-build --no-deps --force-recreate sister-digikala

# Health and read-only live-data render; do not read/mutate the actual user ledger.
"${COMPOSE[@]}" exec -T sister-digikala python - <<'PY'
import sqlite3,urllib.request
from daily_sales_service.app import app
from daily_sales_service.business_report_ui_v1 import render_business_sales
paths=app.openapi()["paths"]
assert "/daily-sales/finance/sales" in paths
url="http://127.0.0.1:8018/daily-sales/healthz"
status=urllib.request.urlopen(url,timeout=8).status
assert status==200, ("HEALTH_BAD",status)
db=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
db.row_factory=sqlite3.Row
db.execute("PRAGMA query_only=ON")
try:
    result=render_business_sales(db,period="month",business="dia")
    html=result.body.decode("utf-8")
    assert "گزارش جامع فروش" in html
    assert "گزارش ماهانه به تفکیک هر کسب‌وکار" in html
    from daily_sales_service.sister_cashbook_ledger_v1 import cashbook_snapshot
    from daily_sales_service.sister_business_cash_ui_v1 import page_cashbox
    cashbook=cashbook_snapshot(db,"dia")
    assert cashbook["entries"] is not None
    cash_html=page_cashbox(db,business="dia").body.decode("utf-8")
    assert "دفتر صندوق و سود" in cash_html
    assert "ریز دفتر صندوق" in cash_html
    print("LIVE_EXCEL_CASHBOOK_READ_ONLY_OK")
    from daily_sales_service.engine import fee_unit,settings_for
    from decimal import Decimal,ROUND_HALF_UP
    cfg=settings_for(db)
    old=fee_unit(500000,"شورت زنانه",cfg,sale_date="2026-12-21")
    new=fee_unit(500000,"شورت زنانه",cfg,sale_date="2026-12-22")
    assert old["commission"] == new["commission"], (old,new)
    vat_rate=Decimal(cfg["vat_percent"])/100
    commission=Decimal(500000)*Decimal(cfg["commission_women"])/100
    processing=Decimal(500000)*Decimal(cfg["processing_percent"])/100
    per_leg=max(processing/2,Decimal(cfg["floor_taxable_part"])*(1+vat_rate))
    r=lambda x:int(x.quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    expected=r(commission+per_leg*2+(commission+per_leg)*vat_rate)
    assert new["fee"] == expected, (cfg,new,expected)
    assert new["processing"] == r(per_leg*2), (cfg,new)
    print("DIGIKALA_TWO_FEE_LINES_FROM_DEY_LIVE_OK")
    assert 'name="start"' in html and 'name="end"' in html
    assert 'name="business"' in html and 'name="channel"' in html
    print("LIVE_READ_ONLY_REPORT_RENDER_OK")
finally:
    db.close()
print("SISTER_REPORT_HEALTH_200")
PY

DEPLOY_STARTED=0
echo "SUCCESS: READ-ONLY BRAND/PERIOD SALES REPORT DEPLOYED"
echo "GIT_HEAD=$(git rev-parse HEAD)"
echo "Backup files: backups/pre-business-report-$STAMP.*"
echo "Rollback image: $BACKUP_TAG"

echo "SUCCESS: EXCEL STYLE CASHBOOK READONLY DEPLOYED"

echo "SUCCESS: DIGIKALA TWO FEE LINES VERIFIED FROM 1 DEY 1405"
