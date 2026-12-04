"""Read-only six-column invoice report for the «مه مهر» account.

The report allocates receipts for presentation only. The persisted Mehr
ledger, source documents and settlement rules remain authoritative and
unchanged. Unassigned historical payments must be reconciled explicitly.
"""

def invoice_allocation(sale, cost, mine, mehr, assigned=0, origin="factory",
                       status="dispatched", is_void=False):
    """Return claim, payable and owner's supplier cash without posting entries.

    Customer receipts received by the owner first cover earned invoice margin.
    Mehr receipts cover remaining margin and then supplier purchase cost.
    Assigned supplier payments are reflected exactly once. This makes claim
    and debt visible separately while preserving their difference (the net).
    """
    sale, cost, mine, mehr, assigned = map(
        int, (sale, cost, mine, mehr, assigned))
    if min(sale, cost, mine, mehr, assigned) < 0:
        raise ValueError("Negative financial amounts are not valid")
    if is_void or status != "dispatched":
        return {"claim": 0, "debt": 0, "surplus": 0}
    if origin == "home":
        # No supplier purchase obligation; a receipt at Mehr belongs to owner.
        return {"claim": mehr, "debt": 0, "surplus": 0}
    if origin != "factory":
        raise ValueError("Unknown invoice origin")
    margin = max(0, sale - cost)
    margin_at_mehr = min(mehr, max(0, margin - min(margin, mine)))
    supplier_received_at_mehr = mehr - margin_at_mehr
    debt = max(0, cost - supplier_received_at_mehr - assigned)
    # Include an actual excess from overpayment, not only earned margin.
    claim = margin_at_mehr + max(
        0, supplier_received_at_mehr + assigned - cost)
    owner_supplier_money = min(cost, max(0, mine - margin))
    surplus = max(0, owner_supplier_money - assigned)
    return {"claim": claim, "debt": debt, "surplus": surplus}


def summarize_invoice_report(conn):
    """Read-only list of every invoice and three account cards.

    Monetary totals are Toman. Historical unassigned transfers stay in the
    ledger reconciliation difference; never assign them to a guessed invoice.
    """
    rows = conn.execute("""
        SELECT i.id,i.invoice_date,i.status,i.origin,i.is_void,c.name,
          COALESCE((SELECT SUM(l.qty*l.sale_unit) FROM sister_invoice_lines l
                    WHERE l.invoice_id=i.id),0)
                    +i.shipping_charge_toman AS sale,
          COALESCE((SELECT SUM(l.qty*l.purchase_unit) FROM sister_invoice_lines l
                    WHERE l.invoice_id=i.id),0) AS cost,
          COALESCE((SELECT SUM(r.amount) FROM sister_invoice_receipts r
                    WHERE r.invoice_id=i.id AND r.destination='mine'),0) AS mine,
          COALESCE((SELECT SUM(r.amount) FROM sister_invoice_receipts r
                    WHERE r.invoice_id=i.id
                    AND r.destination IN ('mehr','check_mehr')),0) AS mehr,
          COALESCE((SELECT SUM(-l.debt_delta)
                  FROM sister_mehr_settlement_links a
                  JOIN sister_mehr_ledger l ON l.reference=a.reference
                  WHERE a.target_type='invoice' AND a.target_id=i.id
                    AND l.kind='paid_to_mehr'),0) AS assigned
        FROM sister_invoices i
        JOIN sister_invoice_customers c ON c.id=i.customer_id
        ORDER BY i.id DESC
    """)
    entries = []
    claim = debt = surplus = 0
    overpaid = []
    draft_cash = []
    for r in rows:
        v = dict(r)
        sale, mine, mehr = int(v["sale"]), int(v["mine"]), int(v["mehr"])
        paid = mine + mehr
        p = invoice_allocation(
            sale, v["cost"], mine, mehr, v["assigned"], v["origin"],
            v["status"], bool(v["is_void"]))
        item = {
            "id": int(v["id"]), "name": v["name"], "date": v["invoice_date"], "sale": sale,
            "cost": int(v["cost"]),
            "profit": (sale - int(v["cost"]))
                      if v["status"] == "dispatched" and not v["is_void"]
                      else None,
            "mine": mine, "mehr": mehr, "paid": paid,
            "remaining": None if v["is_void"] else max(0, sale - paid),
            "origin": v["origin"], "status": v["status"],
            "claim": p["claim"], "debt": p["debt"],
            "surplus": p["surplus"], "is_void": bool(v["is_void"]),
            "draft": v["status"] != "dispatched",
        }
        entries.append(item)
        if not v["is_void"]:
            claim += p["claim"]
            debt += p["debt"]
            surplus += p["surplus"]
            if paid > sale:
                overpaid.append(item["id"])
            if item["draft"] and paid:
                draft_cash.append(item["id"])

    from .sister_invoices import mehr_balance, mehr_open_items
    purchases_due = sum(
        int(r["remaining"]) for r in mehr_open_items(conn)
        if r["kind"] != "invoice")
    debt += purchases_due
    ledger = mehr_balance(conn)
    difference = int(ledger["net"]) - (claim - debt)
    return {
        "invoices": entries, "claim": claim, "debt": debt,
        "surplus": surplus, "purchases_due": purchases_due,
        "unallocated_difference": difference,
        "overpaid": overpaid, "draft_cash": draft_cash,
        "ledger_net": int(ledger["net"]),
    }
