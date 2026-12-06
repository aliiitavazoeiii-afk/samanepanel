#!/usr/bin/env bash
# Rebuild missing Django sale calendar/dashboard modules and read-only sister
# sales-overview endpoint without touching PostgreSQL or SQLite data volumes.
# Intended for /opt/dia-darma-fresh only. Backup-first, offline, tested,
# with explicit image recreation and rollback.
set -Eeuo pipefail
umask 077
APP=/opt/dia-darma-fresh
COMPOSE=compose.fresh.yml
test "$(id -u)" -eq 0 || { echo "ERROR: root required"; exit 1; }
cd "$APP"
test -f .env && test -f "$COMPOSE" || { echo "ERROR: wrong project"; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo "ERROR: wrong branch"; exit 1; }
test -z "$(git status --porcelain)" || { echo "ERROR: local edits detected, not continuing"; exit 1; }
docker compose -f "$COMPOSE" config --quiet
for name in db web sister-digikala; do
  docker compose -f "$COMPOSE" ps --status running --services | grep -qx "$name" || { echo "ERROR: $name is not running"; exit 1; }
done

STAMP="$(date +%Y%m%d-%H%M%S)"
ROLLBACK_STARTED=0
CANDIDATE_ACTIVATED=0
PREV_WEB="$(docker inspect --format '{{.Image}}' "$(docker compose -f "$COMPOSE" ps -q web)")"
PREV_SISTER="$(docker inspect --format '{{.Image}}' "$(docker compose -f "$COMPOSE" ps -q sister-digikala)")"
docker image tag "$PREV_WEB" "dia-darma-fresh-web-pre-dashboard:$STAMP"
docker image tag "$PREV_SISTER" "dia-darma-fresh-sister-pre-dashboard:$STAMP"

rollback() {
  original="$?"
  trap - ERR
  if [ "$CANDIDATE_ACTIVATED" = 1 ] && [ "$ROLLBACK_STARTED" = 0 ]; then
    ROLLBACK_STARTED=1
    echo "CHECK_FAILED: force-recreating previous application images."
    docker image tag "$PREV_WEB" dia-darma-fresh-web:latest
    docker image tag "$PREV_SISTER" dia-darma-fresh-sister-digikala:latest
    if docker compose -f "$COMPOSE" up -d --force-recreate --no-build --no-deps web sister-digikala; then
      echo "PREVIOUS_IMAGES_REINSTALLED: verify app routes before use."
    else
      echo "URGENT: rollback recreate failed; inspect docker compose ps/logs."
    fi
  else
    echo "NO_SERVICE_CHANGE: staging failed before application switch."
  fi
  echo "BACKUP_ID=$STAMP"
  exit "$original"
}
trap rollback ERR

echo "Backup both databases before any deployment."
mkdir -p backups
PG_BACKUP="backups/pre-dashboard-repair-$STAMP.postgres.sql"
SQL_BACKUP="backups/pre-dashboard-repair-$STAMP.sqlite3"
docker compose -f "$COMPOSE" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$PG_BACKUP"
test -s "$PG_BACKUP"
SQL_TMP="/data/pre-dashboard-repair-$STAMP.sqlite3"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import sqlite3,sys; a=sqlite3.connect("/data/sales.sqlite3"); b=sqlite3.connect(sys.argv[1]); a.backup(b); b.close(); a.close()' "$SQL_TMP"
SISTER_CID="$(docker compose -f "$COMPOSE" ps -q sister-digikala)"
docker cp "$SISTER_CID:$SQL_TMP" "$SQL_BACKUP"
test -s "$SQL_BACKUP"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute("pragma integrity_check").fetchone()[0]=="ok"; c.close()' "$SQL_TMP"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import os,sys; os.unlink(sys.argv[1])' "$SQL_TMP"
echo "DATABASE_BACKUPS_OK $STAMP"

echo "Fast-forward source only. Do not check out earlier source versions."
git fetch origin dia-darma-fresh
git pull --ff-only origin dia-darma-fresh
for source in core/sister_sales_pages_v1.py templates/core/sister_sales_calendar_v1.html \
              templates/core/sister_sales_day_v1.html daily_sales_service/sister_sales_overview_v1.py; do
  test -s "$source" || { echo "ERROR: missing GitHub source $source"; false; }
done
grep -Fq "@app.get(ROOT+'/api/sales-overview.json')" daily_sales_service/app.py

echo "Build two disposable candidate images without touching running containers."
docker image tag "$PREV_WEB" dia-darma-fresh-web-offline-base:local
docker image tag "$PREV_SISTER" dia-darma-fresh-sister-offline-base:local
WEB_CANDIDATE="dia-darma-fresh-web-dashboard-candidate:$STAMP"
SISTER_CANDIDATE="dia-darma-fresh-sister-dashboard-candidate:$STAMP"
docker build --pull=false --network=none \
  -f deploy/darma-fresh/Dockerfile.web.offline -t "$WEB_CANDIDATE" .
docker build --pull=false --network=none \
  -f deploy/darma-fresh/Dockerfile.sister-sales.offline -t "$SISTER_CANDIDATE" .

echo "Inspect candidate files and route without production database mounts."
docker run --rm --network none --read-only --entrypoint python "$WEB_CANDIDATE" -c \
  'from pathlib import Path; p=Path("/app"); names=["core/sister_sales_pages_v1.py","templates/core/sister_sales_calendar_v1.html","templates/core/sister_sales_day_v1.html","templates/core/dashboard_excel_v89.html"]; assert all((p/name).is_file() for name in names),names; print("DJANGO_CALENDAR_FILES_OK")'
docker run --rm --network none --read-only --entrypoint python "$SISTER_CANDIDATE" -c \
  'from daily_sales_service.app import app; urls={(r.path,tuple(sorted(getattr(r,"methods",[])))) for r in app.routes if hasattr(r,"path")}; assert any(p=="/daily-sales/api/sales-overview.json" and "GET" in m for p,m in urls),urls; print("SALES_OVERVIEW_ROUTE_OK")'
docker run --rm --network none \
  -e SALES_DB_PATH=/tmp/isolated-compact-test.sqlite3 \
  -e SALES_START_EMPTY_STOCK=0 --entrypoint python "$SISTER_CANDIDATE" \
  -m unittest discover -s /app/tests -p test_sister_mehr_compact_report.py -v
docker run --rm --network none \
  -e SALES_DB_PATH=/tmp/isolated-purchases-test.sqlite3 \
  -e SALES_START_EMPTY_STOCK=0 --entrypoint python "$SISTER_CANDIDATE" \
  -m unittest discover -s /app/tests -p test_sister_purchases.py -v

echo "Replacing only web and sister service images; db service/volumes untouched."
docker image tag "$WEB_CANDIDATE" dia-darma-fresh-web:latest
docker image tag "$SISTER_CANDIDATE" dia-darma-fresh-sister-digikala:latest
CANDIDATE_ACTIVATED=1
docker compose -f "$COMPOSE" up -d --force-recreate --no-build --no-deps web sister-digikala

echo "Live read-only backend and Django routing checks."
docker compose -f "$COMPOSE" exec -T sister-digikala python - <<'PY'
import os,time,base64,json,urllib.request,datetime
auth="Basic "+base64.b64encode((os.environ.get("SALES_ADMIN_USER","bridge")+":"+os.environ["SALES_ADMIN_PASSWORD"]).encode()).decode()
base="http://127.0.0.1:8018/daily-sales"
for _ in range(40):
 try:
  with urllib.request.urlopen(base+"/healthz",timeout=5) as r:
   if r.status==200:break
 except Exception:time.sleep(2)
else:raise RuntimeError("Backend not healthy")
today=datetime.date.today()
start=today.replace(day=1)
for path in ["/api/sales-overview.json?start="+start.isoformat()+"&end="+today.isoformat(),"/invoices","/invoices/mehr"]:
 req=urllib.request.Request(base+path,headers={"Authorization":auth})
 with urllib.request.urlopen(req,timeout=30) as r:
  body=r.read()
  assert r.status==200,(path,r.status)
  if path.startswith("/api/"):
   data=json.loads(body)
   assert "total" in data and "days" in data,data.keys()
 print("LIVE_SALES_AND_INVOICE_OK",path)
PY
docker compose -f "$COMPOSE" exec -T web python - <<'PY'
from pathlib import Path
paths=["core/sister_sales_pages_v1.py","templates/core/sister_sales_calendar_v1.html","templates/core/sister_sales_day_v1.html"]
for item in paths:assert (Path("/app")/item).is_file(),item
print("LIVE_DJANGO_CALENDAR_FILES_OK")
PY
for path in / /sales/ /invoices/; do
  code=000
  for try_num in $(seq 1 30); do
    code="$(curl -s --max-time 6 -o /dev/null -w '%{http_code}' "http://127.0.0.1:18081$path")" || code=000
    case "$code" in 301|302|303) break ;; 000|502|503|504) sleep 2 ;; *) break ;; esac
  done
  case "$code" in 301|302|303) echo "LIVE_DJANGO_ROUTE_OK $path $code" ;; *) echo "DJANGO_ROUTE_FAILED $path $code"; false ;; esac
done
echo "DASHBOARD_SALES_REPAIRED source=$(git rev-parse --short HEAD) backups=$STAMP"
docker compose -f "$COMPOSE" ps
