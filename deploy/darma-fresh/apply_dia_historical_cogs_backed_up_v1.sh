#!/usr/bin/env bash
# One-shot, backed-up correction of already-posted DIA COGS snapshots.
# Safely refuses any live discrepancy from the reviewed 14 rows / -520,000 Toman.
# No sale quantity, sale price, fee, receipt, inventory or supplier postings.
set -Eeuo pipefail
cd /opt/dia-darma-fresh
test "$(id -u)" -eq 0 || { echo "STOP_ROOT_REQUIRED"; exit 1; }
test "$(git branch --show-current)" = dia-darma-fresh || { echo "STOP_WRONG_BRANCH"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "STOP_UNCOMMITTED_CHANGES"; exit 1; }
docker compose -f compose.fresh.yml config --quiet
SIS="$(docker compose -f compose.fresh.yml ps -q sister-digikala)"
test -n "$SIS" && test "$(docker inspect -f '{{.State.Running}}' "$SIS")" = true || {
  echo "STOP_SISTER_SERVICE_NOT_RUNNING"; exit 1;
}
# Private, dated host-side backup. The persisted SQLite volume remains mounted
# in the one-off container; use SQLite online backup rather than a live file copy.
umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
BACKUP="/opt/dia-darma-fresh/backups/dia-cogs-reconcile-$STAMP"
mkdir -p "$BACKUP"
echo "BACKUP_DIRECTORY=$BACKUP"
docker compose -f compose.fresh.yml run --rm --no-deps \
  -w /work -v "$PWD":/work:ro -v "$BACKUP":/dia-cogs-backup \
  -e PYTHONPATH=/work sister-digikala python - <<'PY'
import hashlib
import json
import sqlite3
from pathlib import Path
from collections import Counter
from daily_sales_service.app import DB
from daily_sales_service.engine import dbconnect
from daily_sales_service.dia_historical_cost_reconcile_v1 import (
    build_plan,totals,apply
)
from daily_sales_service.engine import ImportErrorDetail

EXPECTED_ROWS=14
EXPECTED_DELTA=-520000
EXPECTED_SOURCES={"digikala":13,"dia-aban":1}
backup_path=Path("/dia-cogs-backup/sales-before-diacogs.sqlite3")

def fail(text):
    raise SystemExit("STOP_UNEXPECTED_LIVE_DIA_COSTS: "+text)

if DB!="/data/sales.sqlite3":
    fail("Unexpected database path "+DB)

def verify(db):
    changes=build_plan(db)
    info=totals(changes)
    sources=dict(Counter(x["source"] for x in changes))
    if (info["rows"]!=EXPECTED_ROWS or
        info["total_cogs_delta"]!=EXPECTED_DELTA or
        sources!=EXPECTED_SOURCES):
        fail("Rows/delta/sources mismatch: "+repr(info)+" "+repr(sources))
    return changes,info

def unchanged_fingerprint(db):
    tables={
      "master_products":"SELECT * FROM master_products ORDER BY id",
      "master_stock_events":"SELECT * FROM master_stock_events ORDER BY id",
      "sales_no_cost":"""SELECT sale_date,source,variant_id,qty,price_toman,
                commission_toman,processing_toman,vat_toman,fee_toman
                FROM sales ORDER BY sale_date,source,variant_id""",
      "historical_no_cost":"""SELECT batch_key,row_key,sale_date,period_start,
                period_end,is_exact_day,title,size,packs,units,unit_price_toman,
                unit_fee_toman,components_json,created_at
                FROM dia_aban_manual_backfill ORDER BY batch_key,row_key""",
      "invoice_lines":"SELECT * FROM sister_invoice_lines ORDER BY invoice_id,size",
      "receipts":"SELECT * FROM sister_invoice_receipts ORDER BY id",
      "mehr":"SELECT * FROM sister_mehr_ledger ORDER BY id",
    }
    hashes={}
    for name,sql in tables.items():
        h=hashlib.sha256()
        for item in db.execute(sql):
            h.update(repr(tuple(item)).encode("utf-8"))
            h.update(b"\\n")
        hashes[name]=h.hexdigest()
    return hashes

with sqlite3.connect("file:"+DB+"?mode=ro",uri=True) as src:
    src.row_factory=sqlite3.Row
    changes,info=verify(src)
    print("LIVE_PREVIEW="+json.dumps(info,sort_keys=True))
    print("CHANGE_SOURCES="+repr(dict(Counter(x["source"] for x in changes))))
    for x in changes:
        print("DIA_COST_CORRECTION="+json.dumps(x,ensure_ascii=False,sort_keys=True))
    if backup_path.exists():fail("backup already exists")
    dest=sqlite3.connect(str(backup_path))
    dest.row_factory=sqlite3.Row  # backup verification needs named columns like live DB
    try:
        src.backup(dest)
        result=dest.execute("PRAGMA integrity_check").fetchone()[0]
        if result!="ok":fail("backup integrity check failed: "+str(result))
        before_changes,before_info=verify(dest)
        if before_info!=info:fail("backup differs from verified live preview")
        if before_changes!=changes:fail("backup contains differing sales")
        before_hashes=unchanged_fingerprint(dest)
        print("ONLINE_SQLITE_BACKUP_VERIFIED_OK",str(backup_path))
    finally:
        dest.close()

# Lock, rebuild, compare the exact original digest, and atomically update only
# old cost snapshots. If another sale changed in between, apply aborts.
db=dbconnect(DB)
try:
    corrected=apply(db,info["rows"],info["total_cogs_delta"],info["digest"])
    after=totals(build_plan(db))
    if after["rows"]!=0:
        fail("post-apply cost discrepancies remain: "+repr(after))
    after_hashes=unchanged_fingerprint(db)
    if before_hashes!=after_hashes:
        fail("Non-cost ledger changed concurrently or during apply; inspect backup")
    print("DIA_HISTORICAL_COGS_APPLIED_OK")
    print("AUDITED_RESULT="+json.dumps(corrected,sort_keys=True))
    print("POST_VERIFY_NO_DIA_COST_DIFFERENCES_OK")
    print("NON_COST_INVENTORY_STOCK_SALES_RECEIPTS_MEHR_VERIFIED_UNCHANGED_OK")
    print("EXACT_BACKUP="+str(backup_path))
finally:
    db.close()
PY
echo "DIA_COGS_RECONCILIATION_SCRIPT_DONE"
echo "BACKUP=$BACKUP"
