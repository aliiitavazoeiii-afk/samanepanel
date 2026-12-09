#!/usr/bin/env bash
# Deploy ONLY two read-only finance reporting modules; preserve ALL live data.
# Requires a clean production checkout; no migrations, ledger edits or stock changes.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" = 0 || { echo "STOP_RUN_AS_ROOT"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP_WRONG_BRANCH"; exit 1; }
test -z "$(git status --porcelain)" || { echo "STOP_DIRTY_WORKTREE"; exit 1; }
dc config --quiet
dc ps --status running --services | grep -qx sister-digikala
dc ps --status running --services | grep -qx db
SRC="$(dc ps -q sister-digikala)"
test -n "$SRC"
BASE_IMAGE="$(docker inspect -f '{{.Image}}' "$SRC")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/dashboard-cash-split-$STAMP"
mkdir -p "$BACKUP"
# Snapshot BOTH databases before any candidate service is constructed.
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/production-postgres.sql"
test -s "$BACKUP/production-postgres.sql"
DB_TMP="/data/dashboard-split-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys; a=sqlite3.connect("/data/sales.sqlite3"); b=sqlite3.connect(sys.argv[1]); a.backup(b);b.close();a.close()' "$DB_TMP"
docker cp "$SRC:$DB_TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$DB_TMP"
test -s "$BACKUP/sales.sqlite3"
# No writes allowed during the report-only release: compare stable table controls.
control(){
dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
queries=(
 "SELECT COUNT(*), COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
 "SELECT COUNT(*), COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
 "SELECT COUNT(*) FROM sister_invoices",
 "SELECT COUNT(*) FROM sister_purchase_orders",
 "SELECT COUNT(*) FROM sister_manual_outgoings",
 "SELECT COUNT(*) FROM master_stock_events",
)
print("|".join("/".join(map(str,c.execute(q).fetchone())) for q in queries))
c.close()
PY
}
BEFORE="$(control)"
echo "FINANCIAL_CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
for p in daily_sales_service/consolidated_cash_report_v1.py daily_sales_service/capital_api.py tests/test_dashboard_cash_profit_split_v2.py tests/test_consolidated_cash_report_v1.py; do test -s "$p"; done
docker image tag "$BASE_IMAGE" "dia-darma-fresh-dashboard-base:local"
CANDIDATE="dia-darma-fresh-dashboard-split:$STAMP"
docker build --network=none --pull=false -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-dashboard-base:local
WORKDIR /app
COPY daily_sales_service/consolidated_cash_report_v1.py /app/daily_sales_service/consolidated_cash_report_v1.py
COPY daily_sales_service/capital_api.py /app/daily_sales_service/capital_api.py
COPY tests/test_dashboard_cash_profit_split_v2.py /app/tests/test_dashboard_cash_profit_split_v2.py
COPY tests/test_consolidated_cash_report_v1.py /app/tests/test_consolidated_cash_report_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p 'test_dashboard_cash_profit_split_v2.py' -v
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p 'test_consolidated_cash_report_v1.py' -v
# Against the immutable copy of production, render BEFORE changing live service.
docker run --rm -i --user 0:0 --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.capital_api import capital_report
c=sqlite3.connect("file:/backup/sales.sqlite3?mode=ro&immutable=1",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
v=dashboard_snapshot(c)
assert [x["code"] for x in v["boxes"]]==["dia","darma","bodyguard","mold"]
page=capital_report(conn=c)
assert page.status_code==200,page.status_code
h=page.body.decode("utf-8")
assert "تفکیک سود، وصول و طلب در مسیرهای فروش" in h
assert "تعهد منتظر دریافت از مشتری" in h
assert "صندوق‌های چهار کسب‌وکار" in h
assert all(x["available_toman"] is None or x["cash_toman"] is not None for x in v["boxes"])
print("IMMUTABLE_PRODUCTION_SNAPSHOT_REPORT_OK")
print("MEHR_NET",v["mehr"]["net_payable"]-v["mehr"]["net_receivable"])
c.close()
PY
echo "PREFLIGHT_OK: backup=$BACKUP"
if [ "${1:-}" != "--apply" ]; then echo "DRY_RUN_ONLY_NO_LIVE_CHANGE"; exit 0; fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [ "$ACTIVE" = 1 ]; then
   echo "ROLLBACK_TO_PREVIOUS_SISTER_IMAGE" >&2
   docker image tag "$BASE_IMAGE" dia-darma-fresh-sister-digikala:latest || true
   dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "DASHBOARD_SPLIT_NOT_CONFIRMED backup=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
from daily_sales_service.capital_api import capital_report
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
r=dashboard_snapshot(c)
assert len(r["boxes"])==4
assert capital_report(conn=c).status_code==200
print("LIVE_REPORT_READONLY_OK")
c.close()
PY
AFTER="$(control)"
echo "FINANCIAL_CONTROLS_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo "FINANCIAL_SOURCE_CHANGED_DURING_RELEASE"; false; }
ACTIVE=0
trap - ERR INT TERM
echo "DASHBOARD_SPLIT_DEPLOYED_OK"
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo "SOURCE_FINANCIAL_RECORDS_UNCHANGED"
