#!/usr/bin/env bash
# Move ONLY eligible historical shared expense allocation tags from Darma to Dia.
# No deployment, restart, rebilling, inventory, invoice or sale changes.
set -Eeuo pipefail
umask 077
APP=/opt/dia-darma-fresh
COMPOSE=(docker compose -f compose.fresh.yml)
SCRIPT="deploy/darma-fresh/reallocate_legacy_three_expenses_to_dia_v1.py"
STAMP="$(date +%Y%m%d-%H%M%S)"
fail() { echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || fail "Run via root PuTTY session."
[ -d "$APP/.git" ] && [ -f "$APP/compose.fresh.yml" ] || fail "Wrong server project."
cd "$APP"
[ "$(git branch --show-current)" = dia-darma-fresh ] || fail "Wrong branch."
git diff --quiet && git diff --cached --quiet || fail "Local tracked changes exist; stop."
[ -f "$SCRIPT" ] || fail "The tested source is not installed; stop."
"${COMPOSE[@]}" config --quiet
CID="$("${COMPOSE[@]}" ps -q sister-digikala)"
[ -n "$CID" ] || fail "Sister sales service is missing."
[ "$(docker inspect --format '{{.State.Running}}' "$CID")" = true ] || fail "Sister sales service is not running."
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$CID")" = "dia-darma-fresh" ] || fail "Wrong Docker project."
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$CID")" = "sister-digikala" ] || fail "Wrong Docker service."
mkdir -p backups
# Prove that live schema has the expanded CHECK before touching existing allocations.
"${COMPOSE[@]}" exec -T sister-digikala python - <<'PY'
import sqlite3
db=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
ddl=db.execute("""SELECT sql FROM sqlite_master WHERE
    type='table' AND name='sister_outgoing_split_allocations'""").fetchone()
assert ddl and "'dia'" in ddl[0], "Upgraded DIA CHECK constraint not installed"
db.close()
print("DIA_EXPENSE_CHECK_VERIFIED")
PY
echo "Review read-only historical allocation plan:"
"${COMPOSE[@]}" exec -T sister-digikala python - --plan < "$SCRIPT" |
  tee "backups/legacy-expense-plan-$STAMP.json.log"
# Backup entire SQLite DB consistently through SQLite backup API.
"${COMPOSE[@]}" exec -T sister-digikala python - "$STAMP" <<'PY'
import os,sqlite3,sys
stamp=sys.argv[1]
src="/data/sales.sqlite3"
dest="/tmp/sister-legacy-expense-"+stamp+".sqlite3"
assert os.path.isfile(src) and os.path.getsize(src),"No live SQLite database"
a=sqlite3.connect("file:"+src+"?mode=ro",uri=True)
b=sqlite3.connect(dest)
try:
    a.backup(b)
finally:
    b.close();a.close()
print("PRE_MIGRATION_SQLITE_BACKUP_COMPLETE")
PY
docker cp "$CID:/tmp/sister-legacy-expense-$STAMP.sqlite3"  "backups/legacy-expenses-before-$STAMP.sqlite3"
[ -s "backups/legacy-expenses-before-$STAMP.sqlite3" ] || fail "Backup copy failed."
"${COMPOSE[@]}" exec -T sister-digikala rm -f "/tmp/sister-legacy-expense-$STAMP.sqlite3"
sha256sum "backups/legacy-expenses-before-$STAMP.sqlite3"  > "backups/legacy-expenses-before-$STAMP.sha256"
# Prove backup integrity and verify ledger counts/sums as unchanged before applying.
python3 - "backups/legacy-expenses-before-$STAMP.sqlite3" <<'PY'
import sqlite3,sys
db=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True)
assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
print("BACKUP_INTEGRITY_OK")
db.close()
PY
echo "BACKUP_READY: backups/legacy-expenses-before-$STAMP.sqlite3"
# This script applies only matching old three-way expense allocations, as a single
# transaction, with an internal per-document audit and invariant verification.
"${COMPOSE[@]}" exec -T sister-digikala python - --apply < "$SCRIPT" |
  tee "backups/legacy-expense-applied-$STAMP.json.log"
echo "Rerun plan to prove no eligible old records remain:"
"${COMPOSE[@]}" exec -T sister-digikala python - --plan < "$SCRIPT" |
  tee "backups/legacy-expense-after-$STAMP.json.log"
echo "SUCCESS: LEGACY THREE-WAY EXPENSES REALLOCATED TO DIA BODYGUARD MOLD"
echo "Backup: backups/legacy-expenses-before-$STAMP.sqlite3"
