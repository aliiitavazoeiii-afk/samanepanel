#!/usr/bin/env bash
# Fix Django receipt deletion proxy only; preserve sales SQLite and both ledgers.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" -eq 0 || { echo STOP_NOT_ROOT;exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH;exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE;exit 1; }
dc config --quiet
for svc in db web sister-digikala; do
 dc ps --status running --services | grep -qx "$svc" || { echo "STOP_SERVICE_DOWN_$svc";exit 1; }
done
CID="$(dc ps -q web)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/invoice-delete-proxy-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
SCOPY="/data/proxy-check-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys;s=sqlite3.connect("/data/sales.sqlite3");d=sqlite3.connect(sys.argv[1]);s.backup(d);d.close();s.close()' "$SCOPY"
docker cp "$(dc ps -q sister-digikala):$SCOPY" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$SCOPY"
test -s "$BACKUP/sales.sqlite3"
financial_controls(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
queries=[
 "SELECT COUNT(*),COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
 "SELECT COUNT(*),COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
 "SELECT COUNT(*) FROM sister_invoice_audit",
 "SELECT COUNT(*) FROM sister_invoice_receipt_deletions",
 "SELECT COUNT(*) FROM sister_invoices",
 "SELECT COUNT(*) FROM master_stock_events",
 "SELECT COUNT(*) FROM sister_finance_movements WHERE cancelled_at IS NULL"
]
print("|".join("/".join(map(str,c.execute(q).fetchone())) for q in queries))
c.close()
PY
}
BEFORE="$(financial_controls)"
echo "FINANCIAL_CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
test -s core/sister_sales.py
test -s core/urls.py
test -s core/tests_sister_sales.py
docker image tag "$BASE" dia-darma-fresh-delete-proxy-base:local
CANDIDATE="dia-darma-fresh-delete-proxy-candidate:$STAMP"
docker build --pull=false --network none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-delete-proxy-base:local
WORKDIR /app
COPY core/sister_sales.py /app/core/sister_sales.py
COPY core/urls.py /app/core/urls.py
COPY core/tests_sister_sales.py /app/core/tests_sister_sales.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" manage.py test core.tests_sister_sales -v 2
docker run --rm -i --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" - <<'PY'
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.urls import resolve
from core import sister_sales
assert resolve("/invoices/15/receipts/3/delete/").func is sister_sales.invoice_receipt_delete_proxy
print("DELETE_ROUTE_RESOLVES_OK")
PY
echo "PROXY_DELETE_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]];then echo DRY_RUN_ONLY_NO_LIVE_CHANGE;exit 0;fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [[ "$ACTIVE" == 1 ]]; then
  echo RESTORE_OLD_WEB_IMAGE >&2
  docker image tag "$BASE" dia-darma-fresh-web:latest || true
  dc up -d --force-recreate --no-build --no-deps web || true
 fi
 echo "PROXY_DELETE_INSTALL_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-web:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps web
dc exec -T web python manage.py check
dc exec -T web python - <<'PY'
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.urls import resolve
from core.sister_sales import invoice_receipt_delete_proxy
assert resolve("/invoices/15/receipts/3/delete/").func is invoice_receipt_delete_proxy
print("PROXY_DELETE_LIVE_ROUTE_OK")
PY
AFTER="$(financial_controls)"
echo "FINANCIAL_CONTROLS_AFTER=$AFTER"
test "$AFTER" = "$BEFORE" || { echo STOP_FINANCIAL_SOURCE_CHANGE;false; }
ACTIVE=0
trap - ERR INT TERM
echo PROXY_DELETE_DEPLOYED_OK
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo FINANCIAL_RECORDS_UNCHANGED
