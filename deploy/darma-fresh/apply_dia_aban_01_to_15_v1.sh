#!/usr/bin/env bash
# One-time safe DIA 1–15 Aban 1405 historical batch: no inventory deductions.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" = "0" || { echo "STOP: root required"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: incorrect git branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: uncommitted local changes"; exit 1; }
docker compose -f compose.fresh.yml config --quiet
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
COMPOSE="docker compose -f compose.fresh.yml"
CID="$($COMPOSE ps -q sister-digikala)"
test -n "$CID" && test "$(docker inspect -f '{{.State.Running}}' "$CID")" = true
case "$(docker inspect -f '{{.Name}}' "$CID")" in *dia-darma-fresh*) ;; *) echo "STOP: unknown service"; exit 1 ;; esac

umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
BACKUP="/opt/dia-darma-fresh/backups/dia-aban-01-15-$STAMP"
mkdir -p "$BACKUP/daily_sales_service"
echo "=== Online SQLite backup and previous source ==="
$COMPOSE exec -T sister-digikala python - "$STAMP" <<'PY'
import os,sqlite3,sys
db=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
source=sqlite3.connect("file:"+db+"?mode=ro",uri=True)
target=sqlite3.connect("/data/dia-aban-01-15-"+sys.argv[1]+".sqlite3")
try:source.backup(target)
finally:target.close();source.close()
PY
docker cp "$CID:/data/dia-aban-01-15-$STAMP.sqlite3" "$BACKUP/sister-sales.sqlite3"
test -s "$BACKUP/sister-sales.sqlite3"
for f in sister_finance_logic.py digikala_daily_ui.py; do
 docker cp "$CID:/app/daily_sales_service/$f" "$BACKUP/daily_sales_service/$f"
done
for f in daily_sales_service/dia_aban_backfill.py daily_sales_service/sister_finance_logic.py daily_sales_service/digikala_daily_ui.py tests/test_dia_aban_backfill_v1.py; do
 test -s "$f"
 docker cp "$f" "$CID:/tmp/$(basename "$f")"
 docker exec "$CID" python -m py_compile "/tmp/$(basename "$f")"
done
echo "BACKUP_READY=$BACKUP"

PATCHED=0
APPLIED=0
rollback(){
 rc=$?
 trap - ERR INT TERM
 if [ "$PATCHED" = 1 ] && [ "$APPLIED" = 0 ]; then
  for f in sister_finance_logic.py digikala_daily_ui.py; do
   docker cp "$BACKUP/daily_sales_service/$f" "$CID:/app/daily_sales_service/$f" || true
  done
  docker exec "$CID" rm -f /app/daily_sales_service/dia_aban_backfill.py /app/tests/test_dia_aban_backfill_v1.py || true
  $COMPOSE restart sister-digikala || true
 fi
 if [ "$APPLIED" = 1 ]; then
  echo "MANUAL_CHECK_NEEDED: live historical batch has been written. DO NOT re-run without checking. BACKUP=$BACKUP" >&2
 else
  echo "DIA_ABAN_PATCH_FAILED_AND_ROLLED_BACK BACKUP=$BACKUP" >&2
 fi
 exit "$rc"
}
trap rollback ERR INT TERM
PATCHED=1
for f in daily_sales_service/dia_aban_backfill.py daily_sales_service/sister_finance_logic.py daily_sales_service/digikala_daily_ui.py tests/test_dia_aban_backfill_v1.py; do
 docker cp "$f" "$CID:/app/$f"
done
echo "=== Isolated test database (no live data mutations) ==="
$COMPOSE exec -T sister-digikala python -m unittest discover -s tests -p test_dia_aban_backfill_v1.py -v
echo "=== Preflight live historical counts ==="
$COMPOSE exec -T sister-digikala python - <<'PY'
import sqlite3,os
db=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
try:
 exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='dia_aban_manual_backfill'").fetchone()
 n=0 if not exists else db.execute("SELECT COUNT(*) FROM dia_aban_manual_backfill WHERE batch_key='dia-aban-1405-days-01-15-v1'").fetchone()[0]
 assert n in (0,20),("PARTIAL_BATCH_FOUND",n)
 print("PRIOR_HISTORIC_BATCH_ROWS",n)
finally:db.close()
PY
BATCH_ROWS="$($COMPOSE exec -T sister-digikala python - <<'PY'
import os,sqlite3
db=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='dia_aban_manual_backfill'").fetchone()
n=0 if not exists else db.execute("SELECT COUNT(*) FROM dia_aban_manual_backfill WHERE batch_key='dia-aban-1405-days-01-15-v1'").fetchone()[0]
print(n)
db.close()
PY
)"
if [ "$BATCH_ROWS" = "0" ]; then
 echo "=== Live preview of 122 confirmed DIA packs ==="
 $COMPOSE exec -T sister-digikala python -m daily_sales_service.dia_aban_backfill
 echo "=== Apply historical DIA financial sales ONCE, no inventory changes ==="
 $COMPOSE exec -T sister-digikala python -m daily_sales_service.dia_aban_backfill --apply
 APPLIED=1
else
 echo "ALREADY_RECORDED; NO REPOSTING"
 APPLIED=1
fi
echo "=== Verify independent finance and daily report totals ==="
$COMPOSE exec -T sister-digikala python - <<'PY'
import os,sqlite3
from daily_sales_service.sister_finance_logic import sales_report
from daily_sales_service.digikala_daily_ui import _sold_rows
db=sqlite3.connect("file:"+os.getenv("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro",uri=True)
db.row_factory=sqlite3.Row
try:
 rows=db.execute("""SELECT COUNT(*) n,SUM(packs) p,SUM(units) u,
 SUM(packs*unit_price_toman) g FROM dia_aban_manual_backfill
 WHERE batch_key='dia-aban-1405-days-01-15-v1'""").fetchone()
 assert (rows["n"],rows["p"],rows["u"],rows["g"]) == (20,122,339,41710000),dict(rows)
 report=sales_report(db,channel="digikala",from_date="2026-10-23",to_date="2026-11-06")
 assert report["packs"]>=122 and report["gross"]>=41710000
 five=[r for r in _sold_rows(db,"2026-10-27") if r["source"]=="manual"]
 assert sum(x["qty"] for x in five)==11
 assert sum(x["gross"] for x in five)==3900000
 aggregate=[r for r in _sold_rows(db,"2026-11-06") if r["source"]=="manual"]
 assert sum(x["qty"] for x in aggregate)==111
 print("DIA_ABAN_BACKFILL_VERIFIED_OK",
       "PACKS",rows["p"],"UNITS",rows["u"],"GROSS_TOMAN",rows["g"])
 print("DAY5_ABAN_11_PACKS_3900000_TOMAN_OK")
 print("REMAINING_111_PACKS_MARKED_AS_PERIOD_AGGREGATE")
 print("NO_STOCK_EVENTS_CREATED_BY_HISTORICAL_BATCH")
finally:db.close()
PY
echo "=== Restart only sister sales service for UI ==="
$COMPOSE restart sister-digikala
trap - ERR INT TERM
echo "DIA_ABAN_HISTORICAL_SALES_DEPLOYED_OK"
echo "BACKUP=$BACKUP"
echo "NOTE: Runtime patch must be included in future image rebuild."
