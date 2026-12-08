#!/usr/bin/env bash
# Scoped Mehr settlement UI: update only the read-only report and account page modules.
# Never rebuild Django, touch web, migrate databases or post finance entries.
set -Eeuo pipefail
umask 077
cd /opt/dia-darma-fresh
COMPOSE=compose.fresh.yml
test "$(id -u)" -eq 0 || { echo "ERROR: root required"; exit 1; }
test -f .env && test -f "$COMPOSE"
test "$(git branch --show-current)" = "dia-darma-fresh"
test -z "$(git status --porcelain)" || { echo "ERROR: local changes; abort"; exit 1; }
docker compose -f "$COMPOSE" config --quiet
for service in db web sister-digikala; do
  docker compose -f "$COMPOSE" ps --status running --services | grep -qx "$service" \
    || { echo "ERROR: $service not running"; exit 1; }
done
STAMP="$(date +%Y%m%d-%H%M%S)"
SISTER_CID="$(docker compose -f "$COMPOSE" ps -q sister-digikala)"
OLD_IMAGE="$(docker inspect --format '{{.Image}}' "$SISTER_CID")"
docker image tag "$OLD_IMAGE" "dia-darma-fresh-sister-pre-mehr-net:$STAMP"
ACTIVE=0
rollback() {
  result="$?"
  trap - ERR
  if [ "$ACTIVE" = "1" ]; then
    echo "SCOPED_REPORT_FAILED: reverting only sister service to original image."
    docker image tag "$OLD_IMAGE" dia-darma-fresh-sister-digikala:latest
    docker compose -f "$COMPOSE" up -d --force-recreate --no-build --no-deps sister-digikala \
      || echo "CRITICAL: rollback failed; inspect sister-digikala status."
  else
    echo "NOT_APPLIED: currently running services were not changed."
  fi
  echo "BACKUP_ID=$STAMP"
  exit "$result"
}
trap rollback ERR

echo "Backing up the persisted production SQLite and PostgreSQL data first."
mkdir -p backups
SQL_BACKUP="backups/pre-mehr-net-$STAMP.sqlite3"
PG_BACKUP="backups/pre-mehr-net-$STAMP.postgres.sql"
docker compose -f "$COMPOSE" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$PG_BACKUP"
test -s "$PG_BACKUP"
SQL_TMP="/data/pre-mehr-net-$STAMP.sqlite3"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
 'import sqlite3,sys; source=sqlite3.connect("/data/sales.sqlite3"); target=sqlite3.connect(sys.argv[1]); source.backup(target); target.close(); source.close()' "$SQL_TMP"
docker cp "$SISTER_CID:$SQL_TMP" "$SQL_BACKUP"
test -s "$SQL_BACKUP"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; c.close()' "$SQL_TMP"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
 'import os,sys; os.remove(sys.argv[1])' "$SQL_TMP"
echo "BACKUPS_OK $STAMP"

echo "Snapshot read-only ledger figures before changing presentation code."
docker compose -f "$COMPOSE" exec -T sister-digikala python - <<'PY'
import sqlite3
from daily_sales_service.sister_invoices import mehr_balance
c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
b=mehr_balance(c)
print("LEDGER_BEFORE",b["net"])
c.close()
PY

echo "Fast-forward the source checkout. No deployment until candidate passes."
git fetch origin dia-darma-fresh
git pull --ff-only origin dia-darma-fresh
test -s daily_sales_service/sister_mehr_invoice_report_v1.py
test -s tests/test_sister_mehr_compact_report.py
test -f deploy/darma-fresh/Dockerfile.mehr-report-only.offline

docker image tag "$OLD_IMAGE" dia-darma-fresh-sister-mehr-base:local
CANDIDATE="dia-darma-fresh-sister-mehr-net-candidate:$STAMP"
docker build --pull=false --network=none \
 -f deploy/darma-fresh/Dockerfile.mehr-report-only.offline \
 -t "$CANDIDATE" .

echo "Checking isolated accounting tests in a throwaway container (no production volumes)."
docker run --rm --network none --read-only --tmpfs /tmp \
 -e SALES_DB_PATH=/tmp/mehr-net-regression.sqlite3 \
 -e SALES_START_EMPTY_STOCK=0 \
 --entrypoint python "$CANDIDATE" \
 -m unittest discover -s /app/tests -p test_sister_mehr_compact_report.py -v

echo "Confirm invoice accounting report code is installed in the candidate image."
docker run --rm --network none --read-only --entrypoint python "$CANDIDATE" -c \
 'from daily_sales_service.sister_mehr_invoice_report_v1 import invoice_allocation; assert invoice_allocation(656000000,492000000,0,650000000)=={"claim":158000000,"debt":0,"surplus":0}; print("MEHR_ALLOCATION_FIX_OK")'

echo "Starting only the sister service, with original image retained for rollback."
docker image tag "$CANDIDATE" dia-darma-fresh-sister-digikala:latest
ACTIVE=1
docker compose -f "$COMPOSE" up -d --force-recreate --no-build --no-deps sister-digikala

echo "Read-only live reconciliation, including cash-settlement allocation warnings."
docker compose -f "$COMPOSE" exec -T sister-digikala python - <<'PY'
import os,time,base64,json,datetime,sqlite3,urllib.request
from daily_sales_service.sister_mehr_invoice_report_v1 import summarize_invoice_report
from daily_sales_service.sister_invoices import mehr_balance

base="http://127.0.0.1:8018/daily-sales"
for attempt in range(40):
    try:
        with urllib.request.urlopen(base+"/healthz",timeout=5) as res:
            if res.status==200: break
    except Exception:
        time.sleep(2)
else: raise RuntimeError("sister health check failed")

c=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
c.row_factory=sqlite3.Row
r=summarize_invoice_report(c)
net=mehr_balance(c)["net"]
assert r["unallocated_difference"]==0,(r["unallocated_difference"],r["ledger_net"])
assert r["ledger_net"]==net
assert r["claim"]-r["debt"]==net
for inv in r["invoices"]:
    assert not (inv["claim"] and inv["debt"]),("double-position",inv["id"])
print("SCOPED_REPORT_LIVE_OK",
      "invoices",len(r["invoices"]),"claim",r["claim"],
      "debt",r["debt"],"surplus",r["surplus"],
      "net",r["ledger_net"])
print("CASH_SETTLEMENT_POSITION",
      "provisional",r["cash_due_now_before_unlinked_settlement"],
      "verified",r["cash_due_now_verified"],
      "unlinked_supplier_payments",r["unlinked_paid_to_mehr"],
      "pending_customer_share",r["customer_funded_later"])
c.close()

user=os.environ.get("SALES_ADMIN_USER","bridge")
password=os.environ["SALES_ADMIN_PASSWORD"]
auth="Basic "+base64.b64encode((user+":"+password).encode()).decode()
today=datetime.date.today()
start=today.replace(day=1)
for route in ["/invoices","/invoices/mehr",
              "/api/sales-overview.json?start="+start.isoformat()+"&end="+today.isoformat()]:
    req=urllib.request.Request(base+route,headers={"Authorization":auth})
    with urllib.request.urlopen(req,timeout=30) as res:
        assert res.status==200,(route,res.status)
        if "/api/" in route:
            payload=json.load(res)
            assert "total" in payload and "days" in payload
        elif route == "/invoices/mehr":
            html=res.read().decode("utf-8")
            assert "الان از پول مشتری چقدر باید به مه مهر بدهم؟" in html
    print("SISTER_ROUTE_OK",route)
PY
echo "MEHR_REPORT_ONLY_INSTALLED source=$(git rev-parse --short HEAD) backups=$STAMP"
docker compose -f "$COMPOSE" ps
