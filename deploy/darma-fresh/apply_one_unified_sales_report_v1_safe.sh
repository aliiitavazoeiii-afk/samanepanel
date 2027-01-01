#!/usr/bin/env bash
# One unified sales report: source-only build, original data untouched.
set -Eeuo pipefail
umask 077
APP=/opt/dia-darma-fresh
COMPOSE=(docker compose -f compose.fresh.yml)
STAMP="$(date +%Y%m%d-%H%M%S)"
SALES_BACKUP="dia-darma-fresh-sister-digikala:pre-one-report-$STAMP"
WEB_BACKUP="dia-darma-fresh-web:pre-one-report-$STAMP"
RESTARTED=0
fail(){ echo "ERROR: $*" >&2; exit 1; }
rollback(){
  code=$?
  trap - ERR
  if [ "$RESTARTED" = 1 ]; then
    echo "ROLLBACK: restored previous sister sales and web images"
    docker image tag "$SALES_BACKUP" dia-darma-fresh-sister-digikala:latest || true
    docker image tag "$WEB_BACKUP" dia-darma-fresh-web:latest || true
    "${COMPOSE[@]}" up -d --no-build --no-deps --force-recreate sister-digikala web || true
  else
    echo "Stopped before replacing running services."
  fi
  exit "$code"
}
trap rollback ERR
[ "$(id -u)" = 0 ] || fail "Run as root"
[ -d "$APP/.git" ] && [ -f "$APP/compose.fresh.yml" ] || fail "Wrong project directory"
cd "$APP"
[ "$(git branch --show-current)" = dia-darma-fresh ] || fail "Wrong branch"
git diff --quiet && git diff --cached --quiet || fail "Uncommitted tracked files"
"${COMPOSE[@]}" config --quiet
mkdir -p backups
SCID="$("${COMPOSE[@]}" ps -q sister-digikala)"
WCID="$("${COMPOSE[@]}" ps -q web)"
[ -n "$SCID" ] && [ -n "$WCID" ] || fail "Containers not running"
for CID in "$SCID" "$WCID"; do
  [ "$(docker inspect --format '{{.State.Running}}' "$CID")" = true ] || fail "Container stopped"
  [ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$CID")" = dia-darma-fresh ] || fail "Wrong compose project"
done
SI="$(docker inspect --format '{{.Image}}' "$SCID")"
WI="$(docker inspect --format '{{.Image}}' "$WCID")"
docker image inspect "$SI" >/dev/null || fail "Sister sales base image missing"
docker image inspect "$WI" >/dev/null || fail "Django web base image missing"
docker image tag "$SI" "$SALES_BACKUP"
docker image tag "$WI" "$WEB_BACKUP"
docker image tag "$SI" dia-darma-fresh-sister-offline-base:local
docker image tag "$WI" dia-darma-fresh-web-offline-base:local

echo "BACKUP_POSTGRESQL_AND_SQLITE"
printf '%s\n' "$(git rev-parse HEAD)" > "backups/before-one-report-$STAMP.commit"
"${COMPOSE[@]}" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "backups/before-one-report-$STAMP.pg.sql"
[ -s "backups/before-one-report-$STAMP.pg.sql" ] || fail "PostgreSQL backup failed"
"${COMPOSE[@]}" exec -T sister-digikala python - "$STAMP" <<'PY'
import os,sqlite3,sys
src="/data/sales.sqlite3"
dest="/tmp/before-one-report-"+sys.argv[1]+".sqlite3"
assert os.path.isfile(src) and os.path.getsize(src)>0
a=sqlite3.connect("file:"+src+"?mode=ro",uri=True)
b=sqlite3.connect(dest)
try:a.backup(b)
finally:b.close();a.close()
print("SQLITE_BACKUP_OK")
PY
docker cp "$SCID:/tmp/before-one-report-$STAMP.sqlite3" "backups/before-one-report-$STAMP.sqlite3"
"${COMPOSE[@]}" exec -T sister-digikala rm -f "/tmp/before-one-report-$STAMP.sqlite3"
python3 - "backups/before-one-report-$STAMP.sqlite3" <<'PY'
import sqlite3,sys
d=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True)
assert d.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
d.close()
print("BACKUP_INTEGRITY_OK")
PY
sha256sum "backups/before-one-report-$STAMP.sqlite3" > "backups/before-one-report-$STAMP.sha256"

git fetch origin dia-darma-fresh
git merge-base --is-ancestor HEAD FETCH_HEAD || fail "Unexpected branch divergence"
git merge --ff-only FETCH_HEAD
echo "BUILD_ISOLATED_REPORT_IMAGES"
docker build --pull=false --network=none -f deploy/darma-fresh/Dockerfile.sister-sales.offline -t dia-darma-fresh-sister-digikala:latest .
docker build --pull=false --network=none -f deploy/darma-fresh/Dockerfile.web.offline -t dia-darma-fresh-web:latest .
docker run --rm --network none --entrypoint env dia-darma-fresh-sister-digikala:latest -u SALES_START_EMPTY_STOCK python -m unittest discover -s tests -p test_business_period_report_v1.py -v
"${COMPOSE[@]}" run --rm --no-deps --entrypoint python web manage.py check
"${COMPOSE[@]}" run --rm --no-deps --entrypoint python web manage.py test core.tests_sister_sales -v 2

RESTARTED=1
"${COMPOSE[@]}" up -d --no-build --no-deps --force-recreate sister-digikala web
"${COMPOSE[@]}" exec -T sister-digikala python - <<'PY'
import sqlite3,urllib.request
from daily_sales_service.app import app
from daily_sales_service.business_report_ui_v1 import render_business_sales
assert "/daily-sales/finance/sales" in app.openapi()["paths"]
assert urllib.request.urlopen("http://127.0.0.1:8018/daily-sales/healthz",timeout=10).status==200
d=sqlite3.connect("file:/data/sales.sqlite3?mode=ro",uri=True)
d.row_factory=sqlite3.Row
d.execute("PRAGMA query_only=ON")
html=render_business_sales(d).body.decode("utf-8")
for k in ('name="start"','name="end"','name="business"','name="channel"'):
    assert k in html,k
for k in ('name="period"','name="jy"','name="jm"','name="half"'):
    assert k not in html,k
assert "گزارش ماهانه به تفکیک هر کسب‌وکار" in html
print("ONE_SALES_REPORT_FOUR_FILTERS_LIVE_OK")
d.close()
PY
"${COMPOSE[@]}" exec -T web python manage.py check
echo "SUCCESS: ONE UNIFIED SALES REPORT DEPLOYED"
echo "GIT_HEAD=$(git rev-parse HEAD)"
echo "Backup: backups/before-one-report-$STAMP.*"
echo "Rollback images: $SALES_BACKUP and $WEB_BACKUP"
