#!/usr/bin/env bash
# Install the revised reporting code and allocate exactly six confirmed old shared expenses.
# No invoice, sales, supplier, physical stock or amount rewrite.
set -Eeuo pipefail
umask 077
APP=/opt/dia-darma-fresh
COMPOSE=(docker compose -f compose.fresh.yml)
MIGRATION=deploy/darma-fresh/allocate_six_shared_expenses_v1.py
STAMP="$(date +%Y%m%d-%H%M%S)"
fail(){ echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run as root via PuTTY."
[ -d "$APP/.git" ] && [ -f "$APP/compose.fresh.yml" ] || fail "Wrong sister panel."
cd "$APP"
[ "$(git branch --show-current)" = dia-darma-fresh ] || fail "Wrong branch."
git diff --quiet && git diff --cached --quiet || fail "Uncommitted tracked source changes."
"${COMPOSE[@]}" config --quiet

# First install the read-only report fix, from the same pinned mainline.
# This existing script does source-only builds, regression tests and backups.
# It never redistributes expenses or changes the invoice/stock ledgers.
if [ "${1:-}" = "--resume-only" ]; then
  echo "RESUME_ONLY: Existing sister sales image is healthy; validating its live source before applying only the six expense allocations."
elif [ "$#" -eq 0 ]; then
  bash deploy/darma-fresh/upgrade_three_business_expense_v2.sh
else
  fail "Unknown option. Use --resume-only when the new report was already deployed."
fi
[ -f "$MIGRATION" ] || fail "Migration file absent after update."
python3 -m py_compile "$MIGRATION"
CID="$("${COMPOSE[@]}" ps -q sister-digikala)"
[ -n "$CID" ] || fail "Sister sales service not running."
[ "$(docker inspect --format '{{.State.Running}}' "$CID")" = true ] || fail "Sister service stopped."

# Verify the current deployed Python module excludes already split shared
# amounts from separate company shared-post expenses (no double-counting).
"${COMPOSE[@]}" exec -T sister-digikala python - <<'PY'
import inspect
# The FastAPI router graph must initialize before importing sister_finance_api:
# master_v2_api imports its router and a direct initial import causes a cycle.
from daily_sales_service.app import app
from daily_sales_service import consolidated_cash_report_v1,business_period_report_v1,sister_finance_api
for source in (
    inspect.getsource(consolidated_cash_report_v1.dashboard_snapshot),
    inspect.getsource(business_period_report_v1._expenses),
    inspect.getsource(sister_finance_api.business_report_snapshot)
):
    assert "NOT EXISTS" in source and "sister_outgoing_split_allocations" in source, (
        "REPORT_SHARED_EXPENSE_EXCLUSION_MISSING")
print("LIVE_REPORT_NO_DOUBLE_COUNT_VERIFIED")
PY

# Read-only plan: exact 6 IDs, dates, descriptions, amounts, no current shares.
echo "READ_ONLY_PLAN"
"${COMPOSE[@]}" exec -T sister-digikala python - --plan < "$MIGRATION" |
    tee "backups/plan-six-shared-$STAMP.txt"
# Produce another consistent SQLite backup immediately before mutating.
"${COMPOSE[@]}" exec -T sister-digikala python - "$STAMP" <<'PY'
import os,sqlite3,sys
stamp=sys.argv[1]
src="/data/sales.sqlite3"
dst="/tmp/backup-six-shared-"+stamp+".sqlite3"
assert os.path.isfile(src) and os.path.getsize(src)>0
a=sqlite3.connect("file:"+src+"?mode=ro",uri=True)
b=sqlite3.connect(dst)
try:a.backup(b)
finally:b.close();a.close()
print("SIX_SHARED_DB_BACKUP_CREATED")
PY
docker cp "$CID:/tmp/backup-six-shared-$STAMP.sqlite3" "backups/before-six-shared-$STAMP.sqlite3"
[ -s "backups/before-six-shared-$STAMP.sqlite3" ] || fail "SQLite backup copy failed."
"${COMPOSE[@]}" exec -T sister-digikala rm -f "/tmp/backup-six-shared-$STAMP.sqlite3"
python3 - "backups/before-six-shared-$STAMP.sqlite3" <<'PY'
import sqlite3,sys
db=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True)
assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
db.close()
print("PRE_MIGRATION_BACKUP_INTEGRITY_OK")
PY
sha256sum "backups/before-six-shared-$STAMP.sqlite3" > "backups/before-six-shared-$STAMP.sha256"

# One SQLite transaction adds only 18 per-business allocation rows and an
# independent audit. A second run safely reports already_applied.
echo "APPLYING_EXACTLY_SIX_SHARED_EXPENSES"
"${COMPOSE[@]}" exec -T sister-digikala python - --apply < "$MIGRATION" |
    tee "backups/applied-six-shared-$STAMP.txt"
echo "VERIFY_READ_ONLY_AFTER"
"${COMPOSE[@]}" exec -T sister-digikala python - --plan < "$MIGRATION" |
    tee "backups/after-six-shared-$STAMP.txt"
echo "SUCCESS: SIX HISTORICAL SHARED EXPENSES ALLOCATED TO DIA BODYGUARD MOLD"
echo "BACKUP: backups/before-six-shared-$STAMP.sqlite3"
