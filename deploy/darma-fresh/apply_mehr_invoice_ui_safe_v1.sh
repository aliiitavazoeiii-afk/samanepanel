#!/usr/bin/env bash
# Scoped Dec-2026 invoice/account UI release. No catalog import or accounting postings.
# Back up first. Keep the production database volumes and PostgreSQL service unchanged.
set -Eeuo pipefail
umask 077

APP=/opt/dia-darma-fresh
COMPOSE=compose.fresh.yml
test "$(id -u)" -eq 0 || { echo "ERROR: root required"; exit 1; }
cd "$APP"
test -f .env && test -f "$COMPOSE" || { echo "ERROR: project files missing"; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo "ERROR: wrong Git branch"; exit 1; }
test -z "$(git status --porcelain)" || { echo "ERROR: uncommitted local changes, refusing"; exit 1; }
docker compose -f "$COMPOSE" config --quiet
for name in db web sister-digikala; do
  docker compose -f "$COMPOSE" ps --status running --services | grep -qx "$name" \
    || { echo "ERROR: service not running: $name"; exit 1; }
done

START_SHA="$(git rev-parse HEAD)"
STAMP="$(date +%Y%m%d-%H%M%S)"
DEPLOY_STARTED=0
ROLLED_BACK=0

rollback_on_failure() {
  code="$?"
  if [ "$DEPLOY_STARTED" = "1" ] && [ "$ROLLED_BACK" = "0" ]; then
    echo "RELEASE_SMOKE_FAILED: restoring previous web and sister image tags."
    ROLLED_BACK=1
    docker image tag "dia-darma-fresh-web-premehr:$STAMP" dia-darma-fresh-web:latest || true
    docker image tag "dia-darma-fresh-sister-premehr:$STAMP" dia-darma-fresh-sister-digikala:latest || true
    # Force containers to be recreated from the preserved old image digests.
    # Without --force-recreate, Compose may simply report 'Running' and keep
    # the newly deployed containers despite the attempted rollback.
    if docker compose -f "$COMPOSE" up -d --force-recreate --no-build --no-deps sister-digikala web; then
      echo "ROLLBACK_RECREATE_OK: check service health. Do not restore database."
    else
      echo "ROLLBACK_RECREATE_FAILED: inspect Docker service state before further actions."
    fi
  else
    echo "RELEASE_NOT_APPLIED: previous running containers were not intentionally replaced."
  fi
  echo "PREVIOUS_COMMIT $START_SHA; BACKUP_ID $STAMP"
  exit "$code"
}
trap rollback_on_failure ERR

echo "PRE_FLIGHT_OK $(git rev-parse --short HEAD)"
mkdir -p backups
PG_BACKUP="backups/pre-mehr-ui-$STAMP.postgres.sql"
SQLITE_BACKUP="backups/pre-mehr-ui-$STAMP.sqlite3"
echo "Creating PostgreSQL backup before code changes."
docker compose -f "$COMPOSE" exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$PG_BACKUP"
test -s "$PG_BACKUP"
echo "Creating SQLite backup via online backup API."
SQLITE_COPY="/data/pre-mehr-ui-$STAMP.sqlite3"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import sqlite3,sys; source=sqlite3.connect("/data/sales.sqlite3"); target=sqlite3.connect(sys.argv[1]); source.backup(target); target.close(); source.close()' "$SQLITE_COPY"
SALES_CID="$(docker compose -f "$COMPOSE" ps -q sister-digikala)"
WEB_CID="$(docker compose -f "$COMPOSE" ps -q web)"
docker cp "$SALES_CID:$SQLITE_COPY" "$SQLITE_BACKUP"
test -s "$SQLITE_BACKUP"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; c.close()' "$SQLITE_COPY"
docker compose -f "$COMPOSE" exec -T sister-digikala python -c \
  'import os,sys; os.remove(sys.argv[1])' "$SQLITE_COPY"
echo "BACKUPS_OK $PG_BACKUP $SQLITE_BACKUP"

# Retain precisely the running images, not potentially stale local tags.
WEB_IMAGE="$(docker inspect --format '{{.Image}}' "$WEB_CID")"
SALES_IMAGE="$(docker inspect --format '{{.Image}}' "$SALES_CID")"
docker image inspect "$WEB_IMAGE" >/dev/null
docker image inspect "$SALES_IMAGE" >/dev/null
docker image tag "$WEB_IMAGE" "dia-darma-fresh-web-premehr:$STAMP"
docker image tag "$SALES_IMAGE" "dia-darma-fresh-sister-premehr:$STAMP"
docker image tag "$WEB_IMAGE" dia-darma-fresh-web-offline-base:local
docker image tag "$SALES_IMAGE" dia-darma-fresh-sister-offline-base:local
echo "OLD_IMAGES_SAVED $STAMP"

echo "Fast-forwarding only isolated project branch."
git fetch origin dia-darma-fresh
git pull --ff-only origin dia-darma-fresh

echo "Validate UI-only scope and source integrity."
test -f daily_sales_service/sister_mehr_invoice_report_v1.py
test -f tests/test_sister_mehr_compact_report.py
python3 - <<'PY'
from pathlib import Path
shell=Path("templates/base.html").read_text()
assert 'title="فروش عمده"' not in shell, "Wholesale sidebar link still present"
api=Path("daily_sales_service/sister_invoice_api.py").read_text()
for phrase in ("summarize_invoice_report", "واریزی به مه مهر", "مازاد نزد من"):
    assert phrase in api,phrase
assert 'path("wholesale/"' in Path("core/urls.py").read_text(), "Wholesale routes were accidentally removed"
print("SCOPED_SOURCE_OK")
PY

echo "Build offline from preserved running images. Existing services remain active."
docker build --pull=false --network=none -f deploy/darma-fresh/Dockerfile.web.offline \
  -t dia-darma-fresh-web:latest .
docker build --pull=false --network=none -f deploy/darma-fresh/Dockerfile.sister-sales.offline \
  -t dia-darma-fresh-sister-digikala:latest .

echo "Run Django checks and isolated invoice/purchase tests before restart."
docker compose -f "$COMPOSE" run --rm --no-deps --entrypoint python web manage.py check
docker compose -f "$COMPOSE" run --rm --no-deps --entrypoint python web manage.py test core.tests_sister_sales -v 2
docker compose -f "$COMPOSE" run --rm --no-deps \
  -e SALES_DB_PATH=/tmp/mehr-ui-release-tests.sqlite3 \
  -e SALES_START_EMPTY_STOCK=0 --entrypoint python sister-digikala \
  -m unittest discover -s tests -p 'test_sister_mehr_compact_report.py' -v
docker compose -f "$COMPOSE" run --rm --no-deps \
  -e SALES_DB_PATH=/tmp/mehr-ui-purchases-tests.sqlite3 \
  -e SALES_START_EMPTY_STOCK=0 --entrypoint python sister-digikala \
  -m unittest discover -s tests -p 'test_sister_purchases.py' -v
# The broader legacy test suite was already RED on the deployed base d7ca540.
# Do not silently misrepresent it as green. This limited UI release runs
# focused regression checks plus Django proxy tests and post-release smoke.
echo "NOTE_BASELINE_LEGACY_TESTS_REMAIN_RED: see GitHub CI; no accounting write paths modified."

echo "Restart only isolated sister service and Django web; leave database service running."
DEPLOY_STARTED=1
docker compose -f "$COMPOSE" up -d --no-build --no-deps sister-digikala web

echo "Read-only authenticated smoke checks of actual invoice and account pages."
docker compose -f "$COMPOSE" exec -T sister-digikala python - <<'PY'
import base64,os,time,urllib.request
secret=os.environ["SALES_ADMIN_PASSWORD"]
account=os.environ.get("SALES_ADMIN_USER","bridge")
auth="Basic "+base64.b64encode((account+":"+secret).encode()).decode()
base="http://127.0.0.1:8018/daily-sales"
for attempt in range(40):
    try:
        with urllib.request.urlopen(base+"/healthz",timeout=5) as response:
            assert response.status==200
        break
    except Exception:
        time.sleep(2)
else:
    raise RuntimeError("Sister health endpoint did not recover")
for route,markers in (
    ("/invoices",("واریزی به مه مهر","مانده مشتری","مازاد نزد من")),
    ("/invoices/mehr",("طلب من","بدهی من","مازاد نزد من")),
    ("/invoices/new",("invoice-gross-profit",)),
    ("/purchases",("خرید کالا",))
):
    req=urllib.request.Request(base+route,headers={"Authorization":auth})
    with urllib.request.urlopen(req,timeout=30) as res:
        assert res.status==200,(route,res.status)
        html=res.read().decode("utf-8")
    for marker in markers:
        assert marker in html,(route,marker)
    print("SCOPED_HTTP_OK",route)
PY
# Django may need time to bind after container replacement. In HTTPS-only
# deployments, local plain HTTP returns a legitimate 301 instead of login 302.
# Always surface the status and avoid failing silently on connection refusal.
check_django_route() {
  route="$1"
  code="000"
  for attempt in $(seq 1 30); do
    code="$(curl --max-time 6 --connect-timeout 3 -s -o /dev/null -w '%{http_code}' \
      "http://127.0.0.1:18081$route")" || code="000"
    case "$code" in
      301|302|303) echo "DJANGO_ROUTE_OK $route HTTP=$code"; return 0 ;;
      000|502|503|504) sleep 2 ;;
      *) echo "DJANGO_ROUTE_UNEXPECTED $route HTTP=$code"; return 1 ;;
    esac
  done
  echo "DJANGO_ROUTE_UNAVAILABLE $route HTTP=$code"
  return 1
}
check_django_route /invoices/
check_django_route /purchases/
echo "MEHR_UI_INSTALL_DONE version=$(git rev-parse --short HEAD) backup=$STAMP"
docker compose -f "$COMPOSE" ps
