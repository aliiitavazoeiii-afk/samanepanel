#!/usr/bin/env bash
# Safe receipt-delete UI release: no source financial edits during installation.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" = 0 || { echo STOP_NOT_ROOT; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE; exit 1; }
dc config --quiet
for svc in db sister-digikala; do
 dc ps --status running --services | grep -qx "$svc" || { echo "STOP_SERVICE_DOWN_$svc"; exit 1; }
done
CID="$(dc ps -q sister-digikala)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/invoice-receipt-delete-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
TMP="/data/invoice-receipt-delete-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$TMP"
docker cp "$CID:$TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$TMP"
test -s "$BACKUP/sales.sqlite3"
control(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
q=[
 "SELECT COUNT(*),COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
 "SELECT COUNT(*),COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
 "SELECT COUNT(*) FROM sister_invoices",
 "SELECT COUNT(*) FROM sister_invoice_audit",
 "SELECT COUNT(*) FROM sister_purchase_orders",
 "SELECT COUNT(*) FROM master_stock_events",
 "SELECT COUNT(*) FROM sister_manual_outgoings",
 "SELECT COUNT(*) FROM sister_finance_movements WHERE cancelled_at IS NULL",
]
print("|".join("/".join(map(str,c.execute(x).fetchone())) for x in q))
c.close()
PY
}
BEFORE="$(control)"
echo "FINANCIAL_CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
for f in daily_sales_service/sister_invoices.py daily_sales_service/sister_invoice_api.py daily_sales_service/mehr_agreed_reference_v1.py tests/test_invoice_receipt_delete_v1.py; do
 test -s "$f" || { echo "STOP_MISSING_FILE=$f";exit 1; }
done
docker image tag "$BASE" dia-darma-fresh-receipt-delete-base:local
CANDIDATE="dia-darma-fresh-receipt-delete-candidate:$STAMP"
docker build --network none --pull=false -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-receipt-delete-base:local
WORKDIR /app
COPY daily_sales_service/sister_invoices.py /app/daily_sales_service/sister_invoices.py
COPY daily_sales_service/sister_invoice_api.py /app/daily_sales_service/sister_invoice_api.py
COPY daily_sales_service/mehr_agreed_reference_v1.py /app/daily_sales_service/mehr_agreed_reference_v1.py
COPY tests/test_invoice_receipt_delete_v1.py /app/tests/test_invoice_receipt_delete_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p test_invoice_receipt_delete_v1.py -v
# Test schema migration and all manual invoice renders on an isolated COPY only.
docker run --rm -i --network none --user 0:0 --tmpfs /tmp --read-only \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import shutil,sqlite3,tempfile
from daily_sales_service.app import app
from daily_sales_service.engine import dbconnect
from daily_sales_service.sister_invoices import ensure_schema
from daily_sales_service.sister_invoice_api import detail,supplier
with tempfile.TemporaryDirectory() as d:
 p=d+"/snapshot.sqlite3"
 shutil.copyfile("/backup/sales.sqlite3",p)
 c=dbconnect(p)
 ensure_schema(c)
 assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
 assert c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sister_invoice_receipt_deletions'").fetchone()
 assert supplier(conn=c).status_code==200
 for (iid,) in c.execute("SELECT id FROM sister_invoices WHERE is_void=0"):
  rendered=detail(invoice_id=iid,conn=c)
  assert rendered.status_code==200,(iid,rendered.status_code)
 print("INVOICE_RECEIPT_DELETE_SNAPSHOT_PREFLIGHT_OK")
 c.close()
PY
echo "RECEIPT_DELETE_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]];then echo DRY_RUN_ONLY_NO_LIVE_CHANGE;exit 0;fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [ "$ACTIVE" = 1 ];then
  echo ROLLBACK_SERVICE_IMAGE >&2
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "RECEIPT_DELETE_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_invoice_api import supplier,detail
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("SELECT 1 FROM sqlite_master WHERE name='sister_invoice_receipt_deletions'").fetchone()
assert supplier(conn=c).status_code==200
for (iid,) in c.execute("SELECT id FROM sister_invoices WHERE is_void=0"):
 assert detail(invoice_id=iid,conn=c).status_code==200
print("RECEIPT_DELETE_LIVE_UI_OK")
c.close()
PY
AFTER="$(control)"
echo "FINANCIAL_CONTROLS_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo STOP_FINANCIAL_SOURCE_CHANGED;false; }
ACTIVE=0
trap - ERR INT TERM
echo RECEIPT_DELETE_DEPLOYED_OK
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo FINANCIAL_RECORDS_UNCHANGED
