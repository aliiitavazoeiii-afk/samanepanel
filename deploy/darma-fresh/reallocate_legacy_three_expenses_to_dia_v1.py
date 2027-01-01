"""One-off, audited transfer of OLD shared expenses from Darma to Dia.

Only ACTIVE, three-way expense allocations with the exact historical
(darma, bodyguard, mold) distribution are eligible. Each transferred amount is
unchanged: no new expense, cash movement, invoice, or inventory transaction.
Does not change cancelled allocations. Run --plan first; --apply requires a
verified offline backup by the caller. All writes are one SQLite transaction.
"""
import argparse
import json
import sqlite3
from datetime import datetime, timezone

OLD = ("darma", "bodyguard", "mold")
NEW = ("dia", "bodyguard", "mold")
AUDIT_TABLE = "sister_three_way_expense_reallocation_audit_v1"


def _read_current(conn):
    sql = """
    SELECT o.id, o.kind, o.cancelled_at, o.business_code, o.amount_toman,
           a.business_code AS split_code, a.amount_toman AS share
    FROM sister_manual_outgoings o
    JOIN sister_outgoing_split_allocations a ON a.outgoing_id=o.id
    WHERE o.kind='expense' AND o.business_code IS NULL
    ORDER BY o.id,a.business_code
    """
    groups = {}
    for row in conn.execute(sql):
        item = groups.setdefault(int(row["id"]), {
            "id": int(row["id"]), "total": int(row["amount_toman"]),
            "cancelled": row["cancelled_at"] is not None, "splits": {},
        })
        code = str(row["split_code"])
        if code in item["splits"]:
            raise ValueError("Repeated allocation for expense " + str(item["id"]))
        item["splits"][code] = int(row["share"])
    return groups


def _expected(amount, labels):
    per, rem = divmod(int(amount), 3)
    return {code: per + (1 if i < rem else 0)
            for i, code in enumerate(labels)}


def examine(conn):
    """Strict, non-mutating identification; reject incompatible legacy splits."""
    changes = []
    skipped_cancelled = 0
    untouched_new = 0
    for doc in _read_current(conn).values():
        codes = set(doc["splits"])
        if codes == set(NEW):
            untouched_new += 1
            continue
        if codes != set(OLD):
            if "darma" in codes:
                raise ValueError("Unexpected historic split schema on expense "
                                 + str(doc["id"]) + ": " + str(sorted(codes)))
            continue
        if doc["cancelled"]:
            skipped_cancelled += 1
            continue
        if doc["splits"] != _expected(doc["total"], OLD):
            raise ValueError("Historic three-way amounts do not match original "
                             "equal thirds on expense " + str(doc["id"]))
        changes.append(doc)
    return changes, skipped_cancelled, untouched_new


def plan(conn):
    changes, cancelled, already_new = examine(conn)
    moved = sum(row["splits"]["darma"] for row in changes)
    total = sum(row["total"] for row in changes)
    return {
        "documents_to_change": len(changes),
        "document_amounts_total": total,
        "darma_to_dia_toman": moved,
        "skipped_cancelled_documents": cancelled,
        "untouched_current_three_way_documents": already_new,
        "outgoing_ids": [d["id"] for d in changes],
    }


def _allocation_fingerprint(conn):
    return tuple(conn.execute("""SELECT COUNT(*),COALESCE(SUM(amount_toman),0)
         FROM sister_outgoing_split_allocations""").fetchone())


def apply(conn):
    """Atomic migration with audit; safe to run again (then changes=0)."""
    if conn.in_transaction:
        raise ValueError("Start this operation outside any open transaction.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        changes, cancelled, current = examine(conn)
        before = _allocation_fingerprint(conn)
        count_before = int(conn.execute(
            "SELECT COUNT(*) FROM sister_manual_outgoings"
        ).fetchone()[0])
        if changes:
            conn.execute(f"""CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
                outgoing_id INTEGER PRIMARY KEY,
                moved_toman INTEGER NOT NULL CHECK(moved_toman>=0),
                expense_total_toman INTEGER NOT NULL,
                old_split_json TEXT NOT NULL,
                new_split_json TEXT NOT NULL,
                applied_utc TEXT NOT NULL
            )""")
        for doc in changes:
            old = doc["splits"]
            new = _expected(doc["total"], NEW)
            if old["darma"] != new["dia"]:
                raise ValueError("Rounding mismatch for expense " + str(doc["id"]))
            existed = conn.execute(
                f"SELECT 1 FROM {AUDIT_TABLE} WHERE outgoing_id=?",
                (doc["id"],)
            ).fetchone()
            if existed:
                raise ValueError("Previously audited document still has Darma "
                                 "shares: " + str(doc["id"]))
            result = conn.execute("""UPDATE sister_outgoing_split_allocations
                SET business_code='dia'
                WHERE outgoing_id=? AND business_code='darma'
                  AND amount_toman=?""", (doc["id"], old["darma"]))
            if result.rowcount != 1:
                raise ValueError("Concurrent alteration detected: " + str(doc["id"]))
            conn.execute(f"""INSERT INTO {AUDIT_TABLE}
                (outgoing_id,moved_toman,expense_total_toman,old_split_json,
                 new_split_json,applied_utc)
                VALUES (?,?,?,?,?,?)""", (
                doc["id"], old["darma"], doc["total"],
                json.dumps(old, ensure_ascii=False, sort_keys=True),
                json.dumps(new, ensure_ascii=False, sort_keys=True),
                datetime.now(timezone.utc).isoformat(),
            ))
        after = _allocation_fingerprint(conn)
        count_after = int(conn.execute(
            "SELECT COUNT(*) FROM sister_manual_outgoings"
        ).fetchone()[0])
        if before != after or count_before != count_after:
            raise ValueError("Global expense/allocation count or amount changed.")
        if examine(conn)[0]:
            raise ValueError("Old active allocation remained after migration.")
        conn.execute("COMMIT")
        return {
            "changed_documents": len(changes),
            "darma_to_dia_toman": sum(d["splits"]["darma"] for d in changes),
            "total_expense_toman": sum(d["total"] for d in changes),
            "cancelled_unchanged": cancelled,
            "previously_new_unchanged": current,
            "allocation_count_and_amount_before_after": before,
            "ids": [d["id"] for d in changes],
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("--db", default="/data/sales.sqlite3")
    mode = arg.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--apply", action="store_true")
    opt = arg.parse_args()
    db = "file:" + opt.db + ("?mode=rw" if opt.apply else "?mode=ro")
    conn = sqlite3.connect(db, uri=True, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        if opt.plan:
            conn.execute("PRAGMA query_only=ON")
        outcome = apply(conn) if opt.apply else plan(conn)
        print(json.dumps(outcome, ensure_ascii=False, indent=2, sort_keys=True))
        print("HISTORIC_THREE_WAY_REALLOCATION_APPLIED" if opt.apply
              else "HISTORIC_THREE_WAY_REALLOCATION_PLAN_ONLY")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
