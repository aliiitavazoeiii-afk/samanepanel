#!/usr/bin/env bash
# Effective 5 Azar 1405: DIA design 24 M/L/XL, Navy M — price 130k, cost 25k.
# Other products / bundles / historic sales / inventory remain unchanged.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP: Run as root"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong git branch"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP: local changes exist"; exit 1; }
docker compose -f compose.fresh.yml config --quiet
git pull --ff-only origin dia-darma-fresh
DC="docker compose -f compose.fresh.yml"
CID="$($DC ps -q sister-digikala)"
test -n "$CID" && test "$(docker inspect -f '{{.State.Running}}' "$CID")" = true
umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
BACKUP="/opt/dia-darma-fresh/backups/dia-dated-5azar-$STAMP"
mkdir -p "$BACKUP/daily_sales_service"
echo "=== Online backup before mutation ==="
$DC exec -T sister-digikala python - "$STAMP" <<'PY'
import sqlite3,sys,os
path=os.getenv("SALES_DB_PATH","/data/sales.sqlite3")
src=sqlite3.connect("file:"+path+"?mode=ro",uri=True)
dst=sqlite3.connect("/data/dia-dated-5azar-"+sys.argv[1]+".sqlite3")
try:src.backup(dst)
finally:src.close();dst.close()
PY
docker cp "$CID:/data/dia-dated-5azar-$STAMP.sqlite3" "$BACKUP/sister-sales.sqlite3"
test -s "$BACKUP/sister-sales.sqlite3"
for f in effective_costs.py master_engine.py; do
 docker cp "$CID:/app/daily_sales_service/$f" "$BACKUP/daily_sales_service/$f"
done
echo "BACKUP_READY=$BACKUP"
FILES="daily_sales_service/dia_target_price_5_azar.py daily_sales_service/effective_costs.py daily_sales_service/master_engine.py tests/test_dia_target_price_5_azar_v1.py"
for f in $FILES; do test -s "$f"; done
PATCHED=0
APPLIED=0
rollback(){
 rc=$?
 trap - ERR INT TERM
 if [ "$PATCHED" = 1 ] && [ "$APPLIED" = 0 ]; then
  for f in effective_costs.py master_engine.py; do
   docker cp "$BACKUP/daily_sales_service/$f" "$CID:/app/daily_sales_service/$f" || true
  done
  docker exec "$CID" rm -f /app/daily_sales_service/dia_target_price_5_azar.py /app/tests/test_dia_target_price_5_azar_v1.py || true
  $DC restart sister-digikala || true
  echo "PATCH_ROLLED_BACK_BEFORE_APPLY"
 elif [ "$APPLIED" = 1 ]; then
  echo "CHECK_MANUALLY: price changes were already applied, saved backup=$BACKUP" >&2
 fi
 exit "$rc"
}
trap rollback ERR INT TERM
PATCHED=1
for f in $FILES; do
 docker cp "$f" "$CID:/app/$f"
 docker exec "$CID" python -m py_compile "/app/$f"
done
echo "=== Isolated tests against temporary database ==="
$DC exec -T sister-digikala python -m unittest discover -s tests -p test_dia_target_price_5_azar_v1.py -v
echo "=== Preview EXACT mapped DIA SKUs and one-item listings ==="
$DC exec -T sister-digikala python -m daily_sales_service.dia_target_price_5_azar
echo "=== Atomic one-time effective date correction ==="
$DC exec -T sister-digikala python -m daily_sales_service.dia_target_price_5_azar --apply
APPLIED=1
echo "=== Verify live scheduled costs and sales prices ==="
$DC exec -T sister-digikala python -m daily_sales_service.dia_target_price_5_azar --verify
echo "=== Restart to load updated cost lookup and price fallback ==="
$DC restart sister-digikala
$DC exec -T sister-digikala python -m daily_sales_service.dia_target_price_5_azar --verify
trap - ERR INT TERM
echo "DIA_24_THREE_SIZES_NAVY_M_DATED_DEPLOYED_OK"
echo "EFFECTIVE_GREGORIAN=2026-11-26"
echo "EFFECTIVE_JALALI=1405-09-05"
echo "SALE_PRICE_TOMAN=130000"
echo "PURCHASE_COST_TOMAN=25000"
echo "BACKUP=$BACKUP"
echo "NOTE: Runtime patch: future image rebuilds must include branch changes."
