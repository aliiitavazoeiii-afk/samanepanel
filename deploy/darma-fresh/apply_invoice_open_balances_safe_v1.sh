#!/usr/bin/env bash
# Invoice edits without artificial receipt/cost ceilings; source-preserving release.
# Only invoice and finance code. Never mutates production receipts, invoices or stock.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
dc(){ docker compose -f compose.fresh.yml "$@"; }
test "$(id -u)" = 0 || { echo STOP_NOT_ROOT; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo STOP_WRONG_BRANCH; exit 1; }
test -z "$(git status --porcelain)" || { echo STOP_DIRTY_WORKTREE; exit 1; }
dc config --quiet
for srv in db sister-digikala; do
 dc ps --status running --services | grep -qx "$srv" || { echo "STOP_SERVICE_DOWN_$srv"; exit 1; }
done
CID="$(dc ps -q sister-digikala)"
BASE="$(docker inspect -f '{{.Image}}' "$CID")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="backups/invoice-open-balances-$STAMP"
mkdir -p "$BACKUP"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP/postgres.sql"
test -s "$BACKUP/postgres.sql"
TMP="/data/invoice-open-balances-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys; src=sqlite3.connect("/data/sales.sqlite3"); dest=sqlite3.connect(sys.argv[1]);src.backup(dest);dest.close();src.close()' "$TMP"
docker cp "$CID:$TMP" "$BACKUP/sales.sqlite3"
dc exec -T sister-digikala python -c 'import os,sys;os.unlink(sys.argv[1])' "$TMP"
test -s "$BACKUP/sales.sqlite3"
control(){
 dc exec -T sister-digikala python - <<'PY'
import sqlite3
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
q=(
 "SELECT COUNT(*),COALESCE(SUM(debt_delta-credit_delta),0) FROM sister_mehr_ledger",
 "SELECT COUNT(*),COALESCE(SUM(amount),0) FROM sister_invoice_receipts",
 "SELECT COUNT(*) FROM sister_invoices",
 "SELECT COUNT(*) FROM sister_invoice_audit",
 "SELECT COUNT(*) FROM sister_purchase_orders",
 "SELECT COUNT(*) FROM master_stock_events",
 "SELECT COUNT(*) FROM sister_manual_outgoings"
)
print("|".join("/".join(map(str,c.execute(x).fetchone())) for x in q))
c.close()
PY
}
BEFORE="$(control)"
echo "CONTROLS_BEFORE=$BEFORE"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
FILES=(
 daily_sales_service/sister_invoices.py
 daily_sales_service/sister_invoice_api.py
 daily_sales_service/sister_finance_logic.py
 daily_sales_service/mehr_document_positions_v1.py
 daily_sales_service/sister_mehr_invoice_report_v1.py
 daily_sales_service/capital_api.py
 tests/test_invoice_open_balance_corrections_v1.py
 tests/test_invoice_date_only_v1.py
 tests/test_sister_mehr_compact_report.py
 tests/test_consolidated_cash_report_v1.py
)
for path in "${FILES[@]}"; do test -s "$path"; done
docker image tag "$BASE" dia-darma-fresh-invoice-open-base:local
CANDIDATE="dia-darma-fresh-invoice-open-candidate:$STAMP"
docker build --network=none --pull=false -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-invoice-open-base:local
WORKDIR /app
COPY daily_sales_service/sister_invoices.py /app/daily_sales_service/sister_invoices.py
COPY daily_sales_service/sister_invoice_api.py /app/daily_sales_service/sister_invoice_api.py
COPY daily_sales_service/sister_finance_logic.py /app/daily_sales_service/sister_finance_logic.py
COPY daily_sales_service/mehr_document_positions_v1.py /app/daily_sales_service/mehr_document_positions_v1.py
COPY daily_sales_service/sister_mehr_invoice_report_v1.py /app/daily_sales_service/sister_mehr_invoice_report_v1.py
COPY daily_sales_service/capital_api.py /app/daily_sales_service/capital_api.py
COPY tests/test_invoice_open_balance_corrections_v1.py /app/tests/test_invoice_open_balance_corrections_v1.py
COPY tests/test_invoice_date_only_v1.py /app/tests/test_invoice_date_only_v1.py
COPY tests/test_sister_mehr_compact_report.py /app/tests/test_sister_mehr_compact_report.py
COPY tests/test_consolidated_cash_report_v1.py /app/tests/test_consolidated_cash_report_v1.py
DOCKERFILE
for suite in test_invoice_open_balance_corrections_v1.py test_invoice_date_only_v1.py test_sister_mehr_compact_report.py test_consolidated_cash_report_v1.py; do
 docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p "$suite" -v
done
docker run --rm -i --user 0:0 --network none --read-only --tmpfs /tmp \
 --mount "type=bind,src=$PWD/$BACKUP/sales.sqlite3,dst=/backup/sales.sqlite3,readonly" \
 --entrypoint python "$CANDIDATE" - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_invoice_api import page_invoices, detail, edit_form
from daily_sales_service.sister_finance_logic import invoice_claims,overview
from daily_sales_service.capital_api import capital_report
from daily_sales_service.consolidated_cash_report_v1 import dashboard_snapshot
c=sqlite3.connect("file:/backup/sales.sqlite3?mode=ro&immutable=1",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
assert page_invoices(c).status_code==200
assert capital_report(conn=c).status_code==200
assert len(dashboard_snapshot(c)["boxes"])==4
assert "customer_overpayments" in invoice_claims(c)
assert "customer_overpayments" in overview(c)
for row in c.execute("SELECT id FROM sister_invoices WHERE is_void=0"):
 assert edit_form(int(row["id"]),conn=c).status_code==200
 assert detail(int(row["id"]),conn=c).status_code==200
print("READONLY_PRODUCTION_SNAPSHOT_ALL_INVOICES_RENDER_OK")
c.close()
PY
echo "INVOICE_OPEN_BALANCE_PREFLIGHT_OK BACKUP=$BACKUP"
if [[ "${1:-}" != "--apply" ]];then echo "DRY_RUN_ONLY_NO_LIVE_CHANGE";exit 0;fi
ACTIVE=0
rollback(){
 rc="$?"
 trap - ERR INT TERM
 if [[ "$ACTIVE" == "1" ]];then
  echo "ROLLBACK_INVOICE_SERVICE_IMAGE" >&2
  docker image tag "$BASE" dia-darma-fresh-sister-digikala:latest || true
  dc up -d --force-recreate --no-build --no-deps sister-digikala || true
 fi
 echo "INVOICE_OPEN_BALANCE_NOT_CONFIRMED BACKUP=$BACKUP" >&2
 exit "$rc"
}
trap rollback ERR INT TERM
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.app import app
from daily_sales_service.sister_invoice_api import page_invoices,detail
from daily_sales_service.sister_finance_logic import invoice_claims
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
assert page_invoices(c).status_code==200
assert "customer_overpayments" in invoice_claims(c)
for x in c.execute("SELECT id FROM sister_invoices WHERE is_void=0"):
 assert detail(int(x["id"]),conn=c).status_code==200
print("INVOICE_OPEN_BALANCE_LIVE_READONLY_OK")
c.close()
PY
AFTER="$(control)"
echo "CONTROLS_AFTER=$AFTER"
test "$AFTER" = "$BEFORE" || { echo "STOP_FINANCIAL_SOURCE_CHANGED";false; }
ACTIVE=0
trap - ERR INT TERM
echo "INVOICE_OPEN_BALANCE_DEPLOYED_OK"
echo "GIT_COMMIT=$(git rev-parse --short HEAD)"
echo "BACKUP=$BACKUP"
echo "FINANCIAL_RECORDS_UNCHANGED"
