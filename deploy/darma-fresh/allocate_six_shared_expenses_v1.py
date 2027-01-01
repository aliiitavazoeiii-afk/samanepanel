"""Backfill the six specifically confirmed historical shared expenses.

No guesswork: exact original document IDs, dates, descriptions and amounts
must all match the owner's read-only audit. One SQLite transaction adds 18
allocation rows; the six original amounts, descriptions and postings are kept.
A per-document audit trail records the exact shares. All six must be eligible
together or no change is made. Intended to run ONCE after a verified backup.
"""
import argparse
import json
import sqlite3
from datetime import datetime, timezone

# The owner supplied these exact active, unallocated [مشترک] documents.
# Allocation order is chosen so remainder Toman cancel across documents.
DOCUMENTS = (
    (41, "2026-10-23", 1_000_000, "[مشترک] طرح"),
    (27, "2026-11-08", 1_500_000, "[مشترک] مالیات"),
    (40, "2026-11-22", 1_000_000, "[مشترک] طرح"),
    (37, "2026-11-29", 185_000, "[مشترک] دیجی"),
    (38, "2026-11-29", 449_000, "[مشترک] پست"),
    (39, "2026-12-04", 987_000, "[مشترک] سرور"),
)
TARGETS = ("dia", "bodyguard", "mold")
AUDIT = "sister_legacy_shared_six_allocation_audit_v1"
EXPECTED_TOTAL = 5_121_000
EXPECTED_PER_BUSINESS = 1_707_000


def desired_allocations():
    """Spread indivisible remainder Tomans fairly across the six documents."""
    result = {}
    cursor = 0
    for document_id, _, amount, _ in DOCUMENTS:
        q, r = divmod(amount, 3)
        shares = {code: q for code in TARGETS}
        for _ in range(r):
            shares[TARGETS[cursor % 3]] += 1
            cursor += 1
        result[document_id] = shares
    assert sum(amount for _, _, amount, _ in DOCUMENTS) == EXPECTED_TOTAL
    assert all(sum(shares.values()) == amount
               for (i, _, amount, _), shares in zip(DOCUMENTS, result.values()))
    assert all(sum(v[code] for v in result.values()) == EXPECTED_PER_BUSINESS
               for code in TARGETS)
    return result


def inspect(conn):
    expected = desired_allocations()
    rows = {}
    for doc_id, _, _, _ in DOCUMENTS:
        row = conn.execute("""SELECT id,kind,category,paid_on,amount_toman,
            item_description,business_code,cancelled_at
            FROM sister_manual_outgoings WHERE id=?""",(doc_id,)).fetchone()
        if row is None:
            raise ValueError(f"Missing original expense ID={doc_id}. No changes allowed.")
        rows[doc_id] = dict(row)

    pending, completed = [], []
    for doc_id, day, amount, description in DOCUMENTS:
        row = rows[doc_id]
        if (row["kind"] != "expense" or row["category"] != "post"
                or row["paid_on"] != day or int(row["amount_toman"]) != amount
                or row["item_description"] != description
                or row["business_code"] is not None or row["cancelled_at"] is not None):
            raise ValueError(f"Original shared expense {doc_id} no longer matches owner's audit.")
        splits = {r["business_code"]:int(r["amount_toman"]) for r in conn.execute("""
            SELECT business_code,amount_toman FROM sister_outgoing_split_allocations
            WHERE outgoing_id=?""",(doc_id,))}
        if not splits:
            pending.append(doc_id)
        elif splits == expected[doc_id]:
            completed.append(doc_id)
        else:
            raise ValueError(f"Unexpected partial or different allocations for ID={doc_id}.")
    if pending and completed:
        raise ValueError("Partially migrated shared costs; stop for manual reconciliation.")
    return pending, completed, expected


def plan(conn):
    pending, completed, allocations = inspect(conn)
    return {
        "status":"ready" if len(pending)==6 else "already_applied",
        "documents_to_allocate":len(pending),
        "ids":pending,
        "total_expenses_toman":EXPECTED_TOTAL,
        "sum_each_business_toman":EXPECTED_PER_BUSINESS,
        "allocation_preview": {
            str(i): allocations[i] for i in pending
        },
        "already_allocated_ids":completed,
    }


def apply(conn):
    if conn.in_transaction:
        raise RuntimeError("Apply must start outside another transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        pending, completed, allocations = inspect(conn)
        before = tuple(conn.execute("""SELECT COUNT(*),COALESCE(SUM(amount_toman),0)
           FROM sister_manual_outgoings WHERE kind='expense' AND cancelled_at IS NULL""").fetchone())
        original_count = int(conn.execute("SELECT COUNT(*) FROM sister_outgoing_split_allocations").fetchone()[0])
        if pending:
            conn.execute(f"""CREATE TABLE IF NOT EXISTS {AUDIT}(
                outgoing_id INTEGER PRIMARY KEY REFERENCES sister_manual_outgoings(id),
                original_amount_toman INTEGER NOT NULL,
                original_description TEXT NOT NULL,
                shares_json TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            )""")
            for doc_id, _, amount, description in DOCUMENTS:
                if conn.execute(f"SELECT 1 FROM {AUDIT} WHERE outgoing_id=?",(doc_id,)).fetchone():
                    raise ValueError(f"Already audited ID {doc_id}; refusing duplication")
                shares = allocations[doc_id]
                for code, share in shares.items():
                    conn.execute("""INSERT INTO sister_outgoing_split_allocations
                      (outgoing_id,business_code,amount_toman) VALUES (?,?,?)""",
                      (doc_id,code,share))
                conn.execute(f"""INSERT INTO {AUDIT}
                    (outgoing_id,original_amount_toman,original_description,
                     shares_json,recorded_at) VALUES (?,?,?,?,?)""",
                    (doc_id,amount,description,
                     json.dumps(shares,ensure_ascii=False,sort_keys=True),
                     datetime.now(timezone.utc).isoformat()))
        after = tuple(conn.execute("""SELECT COUNT(*),COALESCE(SUM(amount_toman),0)
           FROM sister_manual_outgoings WHERE kind='expense' AND cancelled_at IS NULL""").fetchone())
        new_count = int(conn.execute("SELECT COUNT(*) FROM sister_outgoing_split_allocations").fetchone()[0])
        if before != after:
            raise RuntimeError("Original expense amounts changed; rolling back")
        if new_count-original_count != 3*len(pending):
            raise RuntimeError("Unexpected new allocation row count; rolling back")
        remain, complete, _ = inspect(conn)
        if remain or len(complete)!=6:
            raise RuntimeError("Final allocation validation failed; rolling back")
        conn.execute("COMMIT")
        return {
            "changed_documents":len(pending),
            "new_allocation_rows":3*len(pending),
            "unchanged_original_expense_total_toman":EXPECTED_TOTAL,
            "allocated_to_dia":EXPECTED_PER_BUSINESS,
            "allocated_to_bodyguard":EXPECTED_PER_BUSINESS,
            "allocated_to_mold":EXPECTED_PER_BUSINESS,
            "status":"success" if pending else "already_applied",
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",default="/data/sales.sqlite3")
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--plan",action="store_true")
    modes.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    db="file:"+args.db+("?mode=rw" if args.apply else "?mode=ro")
    conn=sqlite3.connect(db,uri=True,timeout=30,isolation_level=None)
    conn.row_factory=sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        if args.plan:
            conn.execute("PRAGMA query_only=ON")
        result=apply(conn) if args.apply else plan(conn)
        print(json.dumps(result,indent=2,ensure_ascii=False,sort_keys=True))
        print("SHARED_SIX_ALLOCATION_APPLIED" if args.apply else "SHARED_SIX_ALLOCATION_PLAN_ONLY")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
