#!/usr/bin/env bash
# Add a read-only reference view for Mehr, without modifying ledger or invoices.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc() { docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" -eq 0 || { echo STOP_NOT_ROOT; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE; exit 1; }
dc config --quiet
for service in db sister-digikala; do
 dc ps --services --status running | grep -qx "$service" || { echo "STOP_SERVICE_NOT_RUNNING_$service";exit 1; }
done
CID="$(dc ps -q sister-digikala)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/mehr-agreed-reference-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
SNAP="/data/mehr-agreed-reference-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$SNAP"
docker cp "$CID:$SNAP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$SNAP"
test -s "$BACKUP/sales.sqlite3"
control(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.execute("PRAGMA query_only=ON")
queries=[
 "SELECT COUNT(*),COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
 "SELECT COUNT(*),COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
 "SELECT COUNT(*) FROM sister_invoices",
 "SELECT COUNT(*) FROM sister_invoice_audit",
 "SELECT COUNT(*) FROM sister_purchase_orders",
 "SELECT COUNT(*) FROM master_stock_events",
 "SELECT COUNT(*) FROM sister_manual_outgoings"
]
print("|".join("/".join(map(str,c.execute(q).fetchone())) for q in queries))
c.close()
PY
}
BEFORE="$(control)"
echo "FINANCIAL_CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
test -s daily_sales_service/mehr_agreed_reference_v1.py
test -s daily_sales_service/sister_invoice_api.py
test -s tests/test_mehr_agreed_reference_v1.py
docker image tag "$BASE" dia-darma-fresh-mehr-reference-base:local
CANDIDATE="dia-darma-fresh-mehr-reference-candidate:$STAMP"
docker build --network none --pull=false -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-mehr-reference-base:local
WORKDIR /app
COPY daily_sales_service/mehr_agreed_reference_v1.py /app/daily_sales_service/mehr_agreed_reference_v1.py
COPY daily_sales_service/sister_invoice_api.py /app/daily_sales_service/sister_invoice_api.py
COPY tests/test_mehr_agreed_reference_v1.py /app/tests/test_mehr_agreed_reference_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p test_mehr_agreed_reference_v1.py -v
docker run --rm -i --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.mehr_agreed_reference_v1 import agreed_reference_snapshot
from daily_sales_service.sister_invoice_api import supplier
c=sqlite3.connect("file:/backup/sales.sqlite3?mode=ro&immutable=1",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
x=agreed_reference_snapshot(c)
assert supplier(conn=c).status_code==200
if x["valid"]:
 assert x["agreed_base"]==50960000, x
 assert x["customer_unreceived"]==335000000, x
 assert x["cash_at_owner_for_mehr"]==28000000, x
 assert x["illustrative_after_direct_customer_collection"]==71960000,x
 print("AGREED_REFERENCE_SNAPSHOT_OK",x["illustrative_settlement_now"])
else:
 print("AGREED_REFERENCE_STALE_READONLY",x["reason"])
c.close()
PY
echo "MEHR_REFERENCE_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]]; then echo "DRY_RUN_ONLY_NO_LIVE_CHANGE";exit 0;fi
ACTIVE=0
rollback(){
 code="$?"
 trap - ERR INT TERM
 if [ "$ACTIVE" = 1 ]; then
  echo ROLLING_BACK_MEHR_REFERENCE
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "MEHR_REFERENCE_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$code"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_invoice_api import supplier
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert supplier(conn=c).status_code==200
print("MEHR_REFERENCE_LIVE_REPORT_OK")
c.close()
PY
AFTER="$(control)"
echo "FINANCIAL_CONTROLS_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo STOP_SOURCE_FINANCIAL_CHANGE; false; }
ACTIVE=0
trap - ERR INT TERM
echo MEHR_REFERENCE_DEPLOYED_OK
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo SOURCE_FINANCIAL_RECORDS_UNCHANGED
