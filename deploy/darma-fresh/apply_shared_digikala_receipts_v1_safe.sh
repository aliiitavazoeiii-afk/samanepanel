#!/usr/bin/env bash
# Safely add cross-business marketplace receipt option without modifying prior receipts.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" -eq 0 || { echo STOP_NOT_ROOT;exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH;exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE;exit 1; }
dc config --quiet
for svc in db sister-digikala;do
 dc ps --status running --services | grep -qx "$svc" || { echo "STOP_SERVICE_DOWN_$svc";exit 1; }
done
CID="$(dc ps -q sister-digikala)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/shared-digikala-receipts-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
TMP="/data/shared-receipts-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$TMP"
docker cp "$CID:$TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$TMP"
test -s "$BACKUP/sales.sqlite3"
control(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3,hashlib,json
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
tables=["sister_unallocated_receipts","sister_finance_movements","sister_invoice_receipts","sister_mehr_ledger","sister_manual_outgoings","sister_invoices","master_stock_events"]
d={}
for t in tables:
 rows=c.execute("SELECT * FROM "+t+" ORDER BY id").fetchall()
 d[t]=hashlib.sha256(json.dumps(rows,ensure_ascii=False,default=str).encode()).hexdigest()
print(json.dumps(d,sort_keys=True))
c.close()
PY
}
BEFORE="$(control)"
echo "SOURCE_FINANCIAL_HASHES_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
for f in daily_sales_service/sister_finance_bankless_v1.py daily_sales_service/sister_shared_receipts_ui_v1.py deploy/darma-fresh/patch_shared_receipt_route_v1.py tests/test_shared_platform_receipt_v1.py;do
 test -s "$f" || { echo "STOP_MISSING_FILE=$f";exit 1; }
done
docker image tag "$BASE" dia-darma-fresh-receipts-base:local
CANDIDATE="dia-darma-fresh-shared-receipts-candidate:$STAMP"
docker build --pull=false --network none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-receipts-base:local
WORKDIR /app
COPY daily_sales_service/sister_finance_bankless_v1.py /app/daily_sales_service/sister_finance_bankless_v1.py
COPY daily_sales_service/sister_shared_receipts_ui_v1.py /app/daily_sales_service/sister_shared_receipts_ui_v1.py
COPY deploy/darma-fresh/patch_shared_receipt_route_v1.py /tmp/patch_shared_receipt_route_v1.py
COPY tests/test_shared_platform_receipt_v1.py /app/tests/test_shared_platform_receipt_v1.py
RUN python /tmp/patch_shared_receipt_route_v1.py && rm /tmp/patch_shared_receipt_route_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p test_shared_platform_receipt_v1.py -v
docker run --rm -i --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import re,sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_shared_receipts_ui_v1 import page_receipts
from daily_sales_service.sister_finance_logic import platform_balances
c=sqlite3.connect("file:/backup/sales.sqlite3?mode=ro&immutable=1",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
html=page_receipts(c).body.decode()
assert '<option value="all_businesses">' in html,"MISSING_SHARED_BUSINESS_CHOICE"
assert 'name="party_id"' in html,"MISSING_PLATFORM_SELECTOR"
assert any(r["code"]=="digikala" for r in c.execute("SELECT code FROM sister_finance_parties"))
assert isinstance(platform_balances(c)["digikala"]["outstanding"],int)
print("SHARED_DIGIKALA_RECEIPTS_SNAPSHOT_OK")
c.close()
PY
echo "SHARED_DIGIKALA_RECEIPTS_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]];then echo DRY_RUN_ONLY_NO_LIVE_CHANGE;exit 0;fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [ "$ACTIVE" = 1 ];then
  echo RESTORING_PREVIOUS_SALES_IMAGE >&2
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "SHARED_DIGIKALA_RECEIPTS_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_shared_receipts_ui_v1 import page_receipts
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
assert '<option value="all_businesses">' in page_receipts(c).body.decode()
print("SHARED_DIGIKALA_RECEIPTS_LIVE_OK")
c.close()
PY
AFTER="$(control)"
echo "SOURCE_FINANCIAL_HASHES_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo STOP_FINANCIAL_RECORDS_CHANGED;false; }
ACTIVE=0
trap - ERR INT TERM
echo SHARED_DIGIKALA_RECEIPTS_DEPLOYED_OK
echo "BACKUP=$BACKUP"
echo "FINANCIAL_RECORDS_UNCHANGED"
