"""Read-only bridge between a supplier-agreed reference and three unposted orders.

The supplier agreed base is NOT imported as a ledger transaction. The three
factory orders remain posted in the internal invoice ledger and must not be
duplicated, deleted, or represented as paid. All amounts are integer toman.
Reference captured from owner: 2026-12-09, after supplier statement correction.
"""
from .sister_mehr_invoice_report_v1 import invoice_cash_settlement

AGREED_BASE_TOMAN = 50_960_000
AGREED_REFERENCE_DATE = "2026-12-09"
OPEN_INVOICES = {12: "تک2", 13: "شرعی1", 17: "واشماش2"}
SNAPSHOT_LAST_LEDGER_ID = 39

def _normalize(text):
    return (str(text or "").replace("ي","ی").replace("ك","ک")
            .replace("‌","").replace(" ","").replace("-",""))

def agreed_reference_snapshot(conn):
    """A separate, explicitly historical reference; NEVER changes accounting.

    The reconciliation is only usable while its starting documents match the
    owner-confirmed snapshot. New ledger events require a new reconciliation.
    """
    last_ledger_id = int(conn.execute(
        "SELECT COALESCE(MAX(id),0) FROM sister_mehr_ledger").fetchone()[0])
    rows = []
    for iid, expected in OPEN_INVOICES.items():
        row = conn.execute("""
            SELECT i.id, c.name, i.status, i.origin, i.is_void,
              COALESCE((SELECT SUM(qty*purchase_unit)
               FROM sister_invoice_lines WHERE invoice_id=i.id),0) AS cost,
              COALESCE((SELECT SUM(qty*sale_unit)
               FROM sister_invoice_lines WHERE invoice_id=i.id),0)
               +i.shipping_charge_toman AS sale,
              COALESCE((SELECT SUM(amount)
               FROM sister_invoice_receipts
               WHERE invoice_id=i.id AND destination='mine'),0) AS mine,
              COALESCE((SELECT SUM(amount)
               FROM sister_invoice_receipts
               WHERE invoice_id=i.id AND destination IN ('mehr','check_mehr')),0) AS mehr,
              COALESCE((SELECT SUM(-l.debt_delta)
               FROM sister_mehr_settlement_links a
               JOIN sister_mehr_ledger l ON a.reference=l.reference
               WHERE a.target_type='invoice' AND a.target_id=i.id
                 AND l.kind='paid_to_mehr'),0) AS assigned
            FROM sister_invoices i
            JOIN sister_invoice_customers c ON c.id=i.customer_id
            WHERE i.id=?
        """, (iid,)).fetchone()
        if row is None:
            return {"valid": False, "reason": "missing_invoice", "invoice_id": iid}
        r = dict(row)
        if (_normalize(r["name"]) != _normalize(expected)
                or r["origin"] != "factory"
                or r["status"] != "dispatched" or int(r["is_void"])):
            return {"valid": False, "reason": "changed_invoice", "invoice_id": iid}
        rows.append(r)

    if last_ledger_id != SNAPSHOT_LAST_LEDGER_ID:
        return {"valid": False, "reason": "ledger_changed",
                "last_ledger_id":last_ledger_id,
                "snapshot_last_ledger_id":SNAPSHOT_LAST_LEDGER_ID}

    # The precise values of these three invoices were owner-verified in the
    # Dec 9 read-only output. Avoid applying a stale agreed baseline when one
    # of those source documents has changed without an explicit reconciling
    # update of this reference.
    expected = {
        12: (127_500_000,172_000_000,40_000_000,0,0),
        13: (131_000_000,173_500_000,40_000_000,0,0),
        17: (97_500_000,124_500_000,55_000_000,0,0)
    }
    if any((int(x["cost"]),int(x["sale"]),int(x["mine"]),
             int(x["mehr"]),int(x["assigned"])) != expected[x["id"]]
           for x in rows):
        return {"valid":False, "reason":"invoice_values_changed"}

    cash_now = 0
    future_net = 0
    unreceived = 0
    display = []
    for x in rows:
        sale, cost = int(x["sale"]), int(x["cost"])
        mine, mehr, assigned = int(x["mine"]),int(x["mehr"]),int(x["assigned"])
        remaining = max(0,sale-mine-mehr)
        money = invoice_cash_settlement(sale,cost,mine,mehr,assigned)
        cash_now += money["cash_due_now"]
        future_net += cost-mehr-assigned-remaining
        unreceived += remaining
        display.append({
            "id":x["id"],"name":x["name"],"cost":cost,
            "sale":sale,"received_mine":mine,"received_mehr":mehr,
            "remaining_customer":remaining,
            "supplier_cash_now":money["cash_due_now"],
            "net_after_direct_collection":cost-mehr-assigned-remaining,
        })
    return {
        "valid":True,
        "agreed_base":AGREED_BASE_TOMAN,
        "agreed_date":AGREED_REFERENCE_DATE,
        "cash_at_owner_for_mehr":cash_now,
        "illustrative_settlement_now":AGREED_BASE_TOMAN+cash_now,
        "future_net_open_orders":future_net,
        "illustrative_after_direct_customer_collection":AGREED_BASE_TOMAN+future_net,
        "customer_unreceived":unreceived,
        "orders":display,
        "read_only":True,
    }
