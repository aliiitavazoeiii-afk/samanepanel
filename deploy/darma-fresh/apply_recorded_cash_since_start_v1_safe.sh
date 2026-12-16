#!/usr/bin/env bash
# Read-only cashbox presentation from first entered movement. No ledger writes.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" -eq 0 || { echo STOP_NOT_ROOT; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE; exit 1; }
dc config --quiet
for svc in db sister-digikala; do
  dc ps --status running --services | grep -qx "$svc" || { echo "STOP_SERVICE_DOWN_$svc"; exit 1; }
done
CID="$(dc ps -q sister-digikala)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/recorded-cash-from-start-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
TMP="/data/recorded-cash-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$TMP"
docker cp "$CID:$TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$TMP"
test -s "$BACKUP/sales.sqlite3"
financial_hashes(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3,hashlib,json
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
tables=["sister_unallocated_receipts","sister_finance_movements","sister_invoice_receipts",
        "sister_mehr_ledger","sister_manual_outgoings","sister_invoices",
        "master_stock_events","sister_business_cash_operations","sister_business_cash_settings"]
result={}
for t in tables:
 rows=c.execute("SELECT * FROM "+t+" ORDER BY 1").fetchall()
 result[t]=hashlib.sha256(json.dumps(rows,ensure_ascii=False,default=str).encode()).hexdigest()
print(json.dumps(result,sort_keys=True))
c.close()
PY
}
BEFORE="$(financial_hashes)"
echo "FINANCIAL_SOURCE_HASHES_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
for f in daily_sales_service/sister_recorded_cash_since_start_v1.py \
         deploy/darma-fresh/patch_recorded_cash_ui_v1.py \
         tests/test_recorded_cash_since_start_v1.py; do
 test -s "$f" || { echo "STOP_MISSING_FILE_$f"; exit 1; }
done
docker image tag "$BASE" dia-darma-fresh-recorded-cash-base:local
CANDIDATE="dia-darma-fresh-recorded-cash-candidate:$STAMP"
docker build --pull=false --network none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-recorded-cash-base:local
WORKDIR /app
COPY daily_sales_service/sister_recorded_cash_since_start_v1.py /app/daily_sales_service/sister_recorded_cash_since_start_v1.py
COPY deploy/darma-fresh/patch_recorded_cash_ui_v1.py /tmp/patch_recorded_cash_ui_v1.py
COPY tests/test_recorded_cash_since_start_v1.py /app/tests/test_recorded_cash_since_start_v1.py
RUN python /tmp/patch_recorded_cash_ui_v1.py && rm /tmp/patch_recorded_cash_ui_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" \
 -m unittest discover -s /app/tests -p test_recorded_cash_since_start_v1.py -v
docker run --rm -i --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_business_cash_ui_v1 import _summaries,page_cashbox
from daily_sales_service.sister_recorded_cash_since_start_v1 import recorded_cash_since_start
c=sqlite3.connect("file:/backup/sales.sqlite3?mode=ro&immutable=1",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
data=recorded_cash_since_start(c)
assert len(data)==4 and all(isinstance(x["net"],int) for x in data)
html=_summaries(c)
assert "مانده گردش ثبت‌شده از روز شروع" in html
assert "نیازمند تعیین مانده اولیه" not in html
cash_page=page_cashbox(c).body.decode()
assert "مانده گردش ثبت‌شده از روز شروع" in cash_page
assert "تعریف مانده افتتاحیه" not in cash_page
print("RECORDED_CASH_SNAPSHOT_PREFLIGHT_OK")
c.close()
PY
echo "RECORDED_CASH_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]]; then echo DRY_RUN_ONLY_NO_LIVE_CHANGE; exit 0; fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [[ "$ACTIVE" == 1 ]];then
  echo RESTORING_PREVIOUS_SALES_IMAGE >&2
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "RECORDED_CASH_INSTALL_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_business_cash_ui_v1 import _summaries,page_cashbox
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
assert "مانده گردش ثبت‌شده از روز شروع" in _summaries(c)
assert "تعریف مانده افتتاحیه" not in page_cashbox(c).body.decode()
print("RECORDED_CASH_LIVE_UI_OK")
c.close()
PY
AFTER="$(financial_hashes)"
echo "FINANCIAL_SOURCE_HASHES_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo STOP_FINANCIAL_RECORDS_CHANGED; false; }
ACTIVE=0
trap - ERR INT TERM
echo RECORDED_CASH_DEPLOYED_OK
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo FINANCIAL_RECORDS_UNCHANGED
