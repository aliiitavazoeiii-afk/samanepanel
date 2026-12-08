#!/usr/bin/env bash
# Fix the over-credit quantity editing guard without deploying unrelated report code.
# Rebuild from the currently running sister image and replace ONLY sister_invoices.py.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
COMPOSE="compose.fresh.yml"
dc() { docker compose -f "$COMPOSE" "$@"; }
test "$(id -u)" -eq 0 || { echo "STOP: run as root"; exit 1; }
test "$(git branch --show-current)" = "dia-darma-fresh" || { echo "STOP: wrong branch"; exit 1; }
test -z "$(git status --porcelain)" || { echo "STOP: uncommitted edits"; exit 1; }
test -f "$COMPOSE" && test -f .env
dc config --quiet
for service in db web sister-digikala; do
 dc ps --status running --services | grep -qx "$service" || { echo "STOP: service not running: $service"; exit 1; }
done

STAMP="$(date +%Y%m%d-%H%M%S)"
SISTER_CID="$(dc ps -q sister-digikala)"
OLD_IMAGE="$(docker inspect --format '{{.Image}}' "$SISTER_CID")"
docker image tag "$OLD_IMAGE" "dia-darma-fresh-sister-before-qty:$STAMP"
ACTIVE=0
rollback() {
 result="$?"
 trap - ERR
 if [ "$ACTIVE" -eq 1 ]; then
  echo "ROLLING_BACK_SISTER_INVOICE_QUANTITY"
  docker image tag "$OLD_IMAGE" dia-darma-fresh-sister-digikala:latest
  dc up -d --force-recreate --no-build --no-deps sister-digikala || echo "CRITICAL: manual rollback needed"
 fi
 echo "INVOICE_QUANTITY_NOT_CONFIRMED backup=$STAMP"
 exit "$result"
}
trap rollback ERR

echo "Creating offline-safe SQLite backup and PostgreSQL backup."
mkdir -p backups
PG_BACKUP="backups/pre-invoice-quantity-$STAMP.postgres.sql"
SQL_BACKUP="backups/pre-invoice-quantity-$STAMP.sqlite3"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$PG_BACKUP"
test -s "$PG_BACKUP"
TMP_SQL="/data/pre-invoice-quantity-$STAMP.sqlite3"
dc exec -T sister-digikala python -c \
 'import sqlite3,sys; s=sqlite3.connect("/data/sales.sqlite3"); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()' "$TMP_SQL"
docker cp "$SISTER_CID:$TMP_SQL" "$SQL_BACKUP"
test -s "$SQL_BACKUP"
dc exec -T sister-digikala python -c \
 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; c.close()' "$TMP_SQL"
dc exec -T sister-digikala python -c 'import os,sys; os.unlink(sys.argv[1])' "$TMP_SQL"
echo "BACKUPS_OK $STAMP"

echo "Fast-forward source without deploying any other changed files."
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
test -s daily_sales_service/sister_invoices.py
test -s tests/test_invoice_date_only_v1.py
grep -q 'if new_cost < old_cost and new_cost < customer_to_mehr+linked:' daily_sales_service/sister_invoices.py || { echo "STOP: expected guard correction missing"; exit 1; }

docker image tag "$OLD_IMAGE" dia-darma-fresh-sister-invoice-qty-base:local
CANDIDATE="dia-darma-fresh-sister-invoice-qty-candidate:$STAMP"
docker build --pull=false --network=none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-sister-invoice-qty-base:local
WORKDIR /app
COPY daily_sales_service/sister_invoices.py /app/daily_sales_service/sister_invoices.py
COPY tests/test_invoice_date_only_v1.py /app/tests/test_invoice_date_only_v1.py
DOCKERFILE

echo "Running invoice correction regressions in isolated test DB; no production data mounted."
docker run --rm --network none --read-only --tmpfs /tmp \
 -e SALES_DB_PATH=/tmp/test-quantity-edit.sqlite3 \
 --entrypoint python "$CANDIDATE" \
 -m unittest discover -s /app/tests -p test_invoice_date_only_v1.py -v
docker run --rm --network none --entrypoint python "$CANDIDATE" -c \
 'import inspect; from daily_sales_service.sister_invoices import edit_invoice; s=inspect.getsource(edit_invoice); assert "if new_cost < old_cost and new_cost < customer_to_mehr+linked:" in s; print("INVOICE_GUARD_CORRECTION_OK")'

echo "Recreating ONLY sister-digikala from its original image plus invoice logic fix."
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala

dc exec -T sister-digikala python - <<'PY'
import base64,datetime,json,os,sqlite3,time,urllib.request
from daily_sales_service.sister_invoices import mehr_balance
base="http://127.0.0.1:8018/daily-sales"
for attempt in range(40):
 try:
  with urllib.request.urlopen(base+"/healthz",timeout=5) as r:
   if r.status==200:break
 except Exception:
  time.sleep(2)
else:raise RuntimeError("Sister health check failed")
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
totals=mehr_balance(c)
count=c.execute("SELECT COUNT(*) FROM sister_invoices").fetchone()[0]
print("LIVE_READ_ONLY_INVOICES",count,"MEHR_LEDGER_NET",totals["net"])
c.close()
user=os.environ.get("SALES_ADMIN_USER","bridge")
password=os.environ["SALES_ADMIN_PASSWORD"]
auth="Basic "+base64.b64encode((user+":"+password).encode()).decode()
date=datetime.date.today()
routes=["/invoices","/invoices/mehr","/api/sales-overview.json?start="+date.replace(day=1).isoformat()+"&end="+date.isoformat()]
for route in routes:
 req=urllib.request.Request(base+route,headers={"Authorization":auth})
 with urllib.request.urlopen(req,timeout=30) as resp:
  assert resp.status==200,(route,resp.status)
  if "/api/" in route:
   payload=json.load(resp)
   assert "days" in payload and "total" in payload
 print("LIVE_ROUTE_OK",route)
PY
ACTIVE=0
trap - ERR
echo "INVOICE_QUANTITY_EDIT_INSTALLED source=$(git rev-parse --short HEAD) backup=$STAMP"
dc ps
