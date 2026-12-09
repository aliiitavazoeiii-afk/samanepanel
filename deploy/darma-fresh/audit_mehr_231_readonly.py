#!/usr/bin/env python3
"""Read-only audit of the Mehr 231m offset against customer receipts and open invoices.

Run inside sister-digikala using: python - < deploy/darma-fresh/audit_mehr_231_readonly.py
Never opens a write transaction or imports application database initialization.
"""
import sqlite3

DATABASE = "file:/data/sales.sqlite3?mode=ro"
c = sqlite3.connect(DATABASE, uri=True)
c.row_factory = sqlite3.Row
c.execute("PRAGMA query_only=ON")

def val(query, params=()):
    return c.execute(query, params).fetchone()[0]

def fmt(n):
    return f"{int(n):,}"

ledger = [dict(row) for row in c.execute("""
    SELECT id, occurred_on, kind, debt_delta, credit_delta, reference
    FROM sister_mehr_ledger ORDER BY id
""")]
debt = sum(int(r["debt_delta"]) for r in ledger)
credit = sum(int(r["credit_delta"]) for r in ledger)
print("=== LIVE MEHR LEDGER, READ-ONLY (TOMAN) ===")
print("LEDGER_ROWS", len(ledger))
print("DEBT_AFTER_ALL", fmt(debt))
print("CREDIT_AFTER_ALL", fmt(credit))
print("NET_OWED_AFTER_ALL", fmt(debt - credit))
print("OFFSET_ROWS", sum(r["kind"] == "offset" for r in ledger))
print()
running_debt = running_credit = 0
for row in ledger:
    if row["kind"] == "offset":
        print("OFFSET_ID", row["id"], "DATE", row["occurred_on"])
        print("BEFORE_OFFSET_DEBT", fmt(running_debt))
        print("BEFORE_OFFSET_CREDIT", fmt(running_credit))
        print("BEFORE_OFFSET_NET_OWED", fmt(running_debt-running_credit))
        print("OFFSET_DEBT_DELTA", fmt(row["debt_delta"]))
        print("OFFSET_CREDIT_DELTA", fmt(row["credit_delta"]))
        prior_receipts = sum(int(x["credit_delta"]) for x in ledger
                             if x["kind"] == "customer_to_mehr"
                             and int(x["id"]) < int(row["id"]))
        print("DIRECT_CUSTOMER_RECEIPT_CREDITS_ALREADY_POSTED", fmt(prior_receipts))
    running_debt += int(row["debt_delta"])
    running_credit += int(row["credit_delta"])
    if row["kind"] == "offset":
        print("AFTER_OFFSET_DEBT", fmt(running_debt))
        print("AFTER_OFFSET_CREDIT", fmt(running_credit))
        print("AFTER_OFFSET_NET_OWED", fmt(running_debt-running_credit))
        print()
print("=== POSTING TYPES ===")
for row in c.execute("""
    SELECT kind, COUNT(*) AS n,
        SUM(debt_delta) AS debt, SUM(credit_delta) AS credit
    FROM sister_mehr_ledger GROUP BY kind ORDER BY kind
"""):
    print("TYPE", row["kind"], "ROWS", row["n"],
          "DEBT", fmt(row["debt"]), "CREDIT", fmt(row["credit"]))
print()
print("=== CUSTOMER RECEIPT / LEDGER LINK CHECK ===")
checks = c.execute("""
    SELECT
      COUNT(*) AS receipts,
      COALESCE(SUM(r.amount),0) AS amount,
      COALESCE(SUM(CASE WHEN l.id IS NULL OR l.kind!='customer_to_mehr'
                           OR l.credit_delta!=r.amount
                           OR l.debt_delta!=0
                       THEN 1 ELSE 0 END),0) AS mismatches
    FROM sister_invoice_receipts r
    LEFT JOIN sister_mehr_ledger l ON l.reference='invoice-receipt:'||r.id
    WHERE r.destination IN ('mehr','check_mehr')
""").fetchone()
print("RECEIPTS_TO_MEHR", checks["receipts"],
      "AMOUNT", fmt(checks["amount"]),
      "MISSING_OR_MISMATCHED_LEDGER", checks["mismatches"])
print()
print("=== MEHR PAYMENTS ===")
for row in c.execute("""
    SELECT l.id, l.occurred_on, -l.debt_delta AS amount,
       COALESCE(a.target_type,'unlinked') AS target_type,
       COALESCE(a.target_id,0) AS target_id
    FROM sister_mehr_ledger l
    LEFT JOIN sister_mehr_settlement_links a ON a.reference=l.reference
    WHERE l.kind='paid_to_mehr' ORDER BY l.id
"""):
    print("PAID", row["id"], row["occurred_on"], fmt(row["amount"]),
          row["target_type"], row["target_id"])
print()
print("=== TARGET CUSTOMER INVOICES (READ-ONLY) ===")
results = []
for row in c.execute("""
    SELECT i.id, c.name, i.status, i.origin, i.is_void,
       COALESCE((SELECT SUM(qty*purchase_unit) FROM sister_invoice_lines
                 WHERE invoice_id=i.id),0) AS cost,
       COALESCE((SELECT SUM(qty*sale_unit) FROM sister_invoice_lines
                 WHERE invoice_id=i.id),0)+i.shipping_charge_toman AS sale,
       COALESCE((SELECT SUM(amount) FROM sister_invoice_receipts
                 WHERE invoice_id=i.id AND destination='mine'),0) AS mine,
       COALESCE((SELECT SUM(amount) FROM sister_invoice_receipts
                 WHERE invoice_id=i.id AND destination IN ('mehr','check_mehr')),0) AS mehr
    FROM sister_invoices i
    JOIN sister_invoice_customers c ON c.id=i.customer_id
    ORDER BY i.id
"""):
    name = row["name"].replace("\u200c","").replace(" ","").replace("ي","ی").replace("ك","ک")
    if any(x in name for x in ("واشماش","شرعی","تک")):
        results.append(row)
for row in results:
    paid = int(row["mine"])+int(row["mehr"])
    print("INVOICE", row["id"], row["name"], "STATUS", row["status"],
          "ORIGIN", row["origin"], "VOID", row["is_void"],
          "COST", fmt(row["cost"]), "SALE", fmt(row["sale"]),
          "RECEIVED_MINE", fmt(row["mine"]), "RECEIVED_MEHR", fmt(row["mehr"]),
          "CUSTOMER_UNPAID", fmt(max(0,int(row["sale"])-paid)))
print("TARGET_INVOICE_MATCHES", len(results))
print()
print("=== CHECK ===")
assert val("PRAGMA query_only") == 1
assert (debt-credit) == (running_debt-running_credit)
print("MEHR_231_AUDIT_READONLY_OK")
c.close()
