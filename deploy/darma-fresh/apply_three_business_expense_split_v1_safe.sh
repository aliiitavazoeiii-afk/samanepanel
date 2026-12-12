#!/usr/bin/env bash
# Scope: expense UI/report + isolated expense allocations. Do not mutate older postings.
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
BACKUP="backups/three-business-current-expenses-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
TMP="/data/three-business-expenses-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$TMP"
docker cp "$CID:$TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$TMP"
test -s "$BACKUP/sales.sqlite3"
controls(){
dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
qs=[
"SELECT COUNT(*),COALESCE(SUM(amount_toman),0) FROM sister_manual_outgoings",
"SELECT COUNT(*),COALESCE(SUM(amount_toman),0) FROM sister_manual_outgoings WHERE kind='expense' AND cancelled_at IS NULL",
"SELECT COUNT(*),COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
"SELECT COUNT(*),COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
"SELECT COUNT(*) FROM sister_invoices",
"SELECT COUNT(*) FROM sister_invoice_audit",
"SELECT COUNT(*) FROM master_stock_events",
"SELECT COUNT(*) FROM sister_unallocated_receipts"
]
print("|".join("/".join(map(str,c.execute(q).fetchone())) for q in qs))
c.close()
PY
}
BEFORE="$(controls)"
echo "FINANCIAL_CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
for f in sister_outgoings sister_business_cash_v1 sister_business_cash_ui_v1 sister_finance_api consolidated_cash_report_v1; do
 test -s "daily_sales_service/$f.py" || { echo "STOP_MISSING_$f"; exit 1; }
done
test -s tests/test_three_business_expense_split_v1.py
docker image tag "$BASE" dia-darma-fresh-three-expenses-base:local
CANDIDATE="dia-darma-fresh-three-expenses-candidate:$STAMP"
docker build --pull=false --network none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-three-expenses-base:local
WORKDIR /app
COPY daily_sales_service/sister_outgoings.py /app/daily_sales_service/sister_outgoings.py
COPY daily_sales_service/sister_business_cash_v1.py /app/daily_sales_service/sister_business_cash_v1.py
COPY daily_sales_service/sister_business_cash_ui_v1.py /app/daily_sales_service/sister_business_cash_ui_v1.py
COPY daily_sales_service/sister_finance_api.py /app/daily_sales_service/sister_finance_api.py
COPY daily_sales_service/consolidated_cash_report_v1.py /app/daily_sales_service/consolidated_cash_report_v1.py
COPY tests/test_three_business_expense_split_v1.py /app/tests/test_three_business_expense_split_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p test_three_business_expense_split_v1.py -v
docker run --rm -i --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import shutil,sqlite3,tempfile
from daily_sales_service.app import app
from daily_sales_service.engine import dbconnect
from daily_sales_service.sister_outgoings import ensure_schema,expense_total
from daily_sales_service.sister_business_cash_ui_v1 import page_payments
from daily_sales_service.sister_finance_api import finance_home,all_sales
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
with tempfile.TemporaryDirectory() as t:
 p=t+"/sales.sqlite3"
 shutil.copyfile("/backup/sales.sqlite3",p)
 c=dbconnect(p)
 ensure_schema(c)
 assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
 assert c.execute("SELECT 1 FROM sqlite_master WHERE name='sister_outgoing_split_allocations'").fetchone()
 import re
 html=page_payments(c).body.decode()
 business=re.search(r'<select\\b[^>]*id="business-outgoing-business"[^>]*>(.*?)</select>',html,re.S)
 purpose=re.search(r'<select\\b[^>]*id="business-outgoing-purpose"[^>]*>(.*?)</select>',html,re.S)
 assert business is not None,"MISSING_BUSINESS_SELECTOR"
 assert purpose is not None,"MISSING_PURPOSE_SELECTOR"
 assert '<option value="three_post">' in business.group(1),"MISSING_THREE_BUSINESS_CHOICE"
 assert '<option value="shared">' not in business.group(1),"OLD_SHARED_CHOICE_STILL_VISIBLE"
 assert '<option value="expense:post">' not in purpose.group(1),"POST_STILL_A_SEPARATE_CHOICE"
 print("PAYMENT_FORM_BUSINESS_AND_EXPENSE_CHOICES_OK")
 assert finance_home(conn=c).status_code==200
 assert all_sales(conn=c).status_code==200
 assert isinstance(dashboard_snapshot(c)["boxes"],list)
 print("THREE_BUSINESS_EXPENSE_SNAPSHOT_OK",expense_total(c))
 c.close()
PY
echo "THREE_BUSINESS_EXPENSE_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]]; then echo "DRY_RUN_ONLY_NO_LIVE_CHANGE";exit 0;fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [[ "$ACTIVE" = 1 ]]; then
  echo RESTORING_PREVIOUS_SALES_IMAGE >&2
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "THREE_BUSINESS_EXPENSE_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_business_cash_ui_v1 import page_payments
from daily_sales_service.sister_finance_api import finance_home,all_sales
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
assert c.execute("SELECT 1 FROM sqlite_master WHERE name='sister_outgoing_split_allocations'").fetchone()
import re
html=page_payments(c).body.decode()
business=re.search(r'<select\\b[^>]*id="business-outgoing-business"[^>]*>(.*?)</select>',html,re.S)
purpose=re.search(r'<select\\b[^>]*id="business-outgoing-purpose"[^>]*>(.*?)</select>',html,re.S)
assert business is not None,"MISSING_BUSINESS_SELECTOR_LIVE"
assert purpose is not None,"MISSING_PURPOSE_SELECTOR_LIVE"
assert '<option value="three_post">' in business.group(1),"MISSING_THREE_BUSINESS_CHOICE_LIVE"
assert '<option value="shared">' not in business.group(1),"OLD_SHARED_CHOICE_STILL_VISIBLE_LIVE"
assert '<option value="expense:post">' not in purpose.group(1),"POST_STILL_A_SEPARATE_CHOICE_LIVE"
assert finance_home(conn=c).status_code==200
assert all_sales(conn=c).status_code==200
print("THREE_BUSINESS_EXPENSE_LIVE_UI_OK")
c.close()
PY
AFTER="$(controls)"
echo "FINANCIAL_CONTROLS_AFTER=$AFTER"
test "$BEFORE" = "$AFTER" || { echo "STOP_FINANCIAL_SOURCE_CHANGED"; false; }
ACTIVE=0
trap - ERR INT TERM
echo "THREE_BUSINESS_EXPENSE_DEPLOYED_OK"
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo "FINANCIAL_SOURCE_RECORDS_UNCHANGED"
