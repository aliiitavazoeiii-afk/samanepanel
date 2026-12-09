#!/usr/bin/env bash
# Scoped patch only: daily mold sale logic, daily page and manual-invoice listing.
# Does not post, migrate or edit old sales/receipts/stock/Mehr history.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
COMPOSE=compose.fresh.yml
dc() { docker compose -f "$COMPOSE" "$@"; }
test "$(id -u)" = 0
test "$(git branch --show-current)" = dia-darma-fresh
test -z "$(git status --porcelain)"
test -f .env && test -f "$COMPOSE"
dc config --quiet
for svc in db web sister-digikala; do dc ps --status running --services | grep -qx "$svc"; done
STAMP="$(date +%Y%m%d-%H%M%S)"
CID="$(dc ps -q sister-digikala)"
OLD_IMAGE="$(docker inspect --format '{{.Image}}' "$CID")"
docker image tag "$OLD_IMAGE" "dia-darma-fresh-sister-before-daily-sep:$STAMP"
ACTIVE=0
rollback() {
 rc="$?"
 trap - ERR
 if [ "$ACTIVE" = 1 ]; then
  docker image tag "$OLD_IMAGE" dia-darma-fresh-sister-digikala:latest
  dc up -d --force-recreate --no-build --no-deps sister-digikala || echo CRITICAL_ROLLBACK_FAILED
 fi
 echo "MOLD_DAILY_SEPARATION_UNCONFIRMED backup=$STAMP"
 exit "$rc"
}
trap rollback ERR
mkdir -p backups
PG="backups/pre-daily-sep-$STAMP.postgres.sql"
SQL="backups/pre-daily-sep-$STAMP.sqlite3"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$PG"
test -s "$PG"
TMP="/data/pre-daily-sep-$STAMP.sqlite3"
dc exec -T sister-digikala python -c 'import sqlite3,sys; s=sqlite3.connect("/data/sales.sqlite3"); t=sqlite3.connect(sys.argv[1]); s.backup(t); t.close(); s.close()' "$TMP"
docker cp "$CID:$TMP" "$SQL"
test -s "$SQL"
dc exec -T sister-digikala python -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; c.close()' "$TMP"
dc exec -T sister-digikala python -c 'import os,sys; os.remove(sys.argv[1])' "$TMP"
echo "BACKUPS_OK $STAMP"
git fetch origin dia-darma-fresh
git merge --ff-only origin/dia-darma-fresh
FILES=(daily_sales_service/mold_daily_orders_v1.py daily_sales_service/mold_daily_ui_v1.py daily_sales_service/sister_invoice_api.py daily_sales_service/sister_invoices.py daily_sales_service/sister_finance_logic.py daily_sales_service/sister_finance_api.py)
for file in "${FILES[@]}"; do test -s "$file"; done
test -s tests/test_mold_daily_orders_v1.py
docker image tag "$OLD_IMAGE" dia-darma-fresh-daily-sep-base:local
CANDIDATE="dia-darma-fresh-daily-sep-candidate:$STAMP"
docker build --pull=false --network=none -f - -t "$CANDIDATE" . <<'DOCKERFILE'
FROM dia-darma-fresh-daily-sep-base:local
WORKDIR /app
COPY daily_sales_service/mold_daily_orders_v1.py /app/daily_sales_service/mold_daily_orders_v1.py
COPY daily_sales_service/mold_daily_ui_v1.py /app/daily_sales_service/mold_daily_ui_v1.py
COPY daily_sales_service/sister_invoice_api.py /app/daily_sales_service/sister_invoice_api.py
COPY daily_sales_service/sister_invoices.py /app/daily_sales_service/sister_invoices.py
COPY daily_sales_service/sister_finance_logic.py /app/daily_sales_service/sister_finance_logic.py
COPY daily_sales_service/sister_finance_api.py /app/daily_sales_service/sister_finance_api.py
COPY tests/test_mold_daily_orders_v1.py /app/tests/test_mold_daily_orders_v1.py
DOCKERFILE
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -m unittest discover -s /app/tests -p test_mold_daily_orders_v1.py -v
# Check the real service import order before changing the running container.
docker run --rm --network none --read-only --tmpfs /tmp --entrypoint python "$CANDIDATE" -c 'from daily_sales_service.app import app; from daily_sales_service.sister_invoice_api import page_invoices; assert any(getattr(r,"path",None)=="/daily-sales/invoices" for r in app.routes); print("CANDIDATE_APP_IMPORT_AND_INVOICE_ROUTE_OK")'
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
dc up -d --force-recreate --no-build --no-deps sister-digikala
dc exec -T sister-digikala python - <<'PY'
import os,sqlite3,base64,urllib.request,time,datetime,json
# The production entrypoint imports app first. Importing sister_invoice_api
# before app starts master_v2_api -> sister_invoice_api mid-initialization
# and causes a false circular-import failure in this smoke test.
from daily_sales_service.app import app
from daily_sales_service.sister_invoices import mehr_balance
from daily_sales_service.sister_invoice_api import page_invoices
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True);c.row_factory=sqlite3.Row
assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
manual=c.execute("SELECT COUNT(*) FROM sister_invoices WHERE id NOT IN (SELECT invoice_id FROM sister_mold_daily_orders)").fetchone()[0]
daily=c.execute("SELECT COUNT(*) FROM sister_mold_daily_orders").fetchone()[0]
html=page_invoices(c).body.decode("utf-8")
assert "فاکتورهای دستی مشتریان" in html
print("READ_ONLY_MANUAL_COUNT",manual,"DAILY_TAGGED_COUNT",daily,"MEHR_NET",mehr_balance(c)["net"])
c.close()
base="http://127.0.0.1:8018/daily-sales";user=os.environ.get("SALES_ADMIN_USER","bridge");password=os.environ["SALES_ADMIN_PASSWORD"]
auth="Basic "+base64.b64encode((user+":"+password).encode()).decode()
date=datetime.date.today()
for route in ["/invoices","/platforms/mold/sales","/invoices/mehr","/api/sales-overview.json?start="+date.replace(day=1).isoformat()+"&end="+date.isoformat()]:
 for attempt in range(30):
  try:
   req=urllib.request.Request(base+route,headers={"Authorization":auth})
   with urllib.request.urlopen(req,timeout=10) as res:
    assert res.status==200
    if "/api/" in route: assert "days" in json.load(res)
   break
  except Exception:
   if attempt==29: raise
   time.sleep(2)
 print("ROUTE_OK",route)
PY
ACTIVE=0
trap - ERR
echo "MOLD_DAILY_SEPARATION_INSTALLED source=$(git rev-parse --short HEAD) backup=$STAMP"
dc ps
