"""Read-only six-column invoice report for the «مه مهر» account.

The report allocates receipts for presentation only. The persisted Mehr
ledger, source documents and settlement rules remain authoritative and
unchanged. Unassigned historical payments must be reconciled explicitly.
"""

def invoice_allocation(sale, cost, mine, mehr, assigned=0, origin="factory",
                       status="dispatched", is_void=False):
    """Return claim, payable and owner's supplier cash without posting entries.

    Claim and payable are NETTED within each invoice, exactly as the
    supplier document is: direct receipts at Mehr plus assigned supplier
    settlements minus factory purchase cost. A single invoice must never
    simultaneously appear as supplier claim and supplier debt.
    Owner receipts are independent: the share above earned margin is shown
    as supplier cash at the owner (not added again to the ledger net).
    All calculations are read-only and preserve the original ledger net.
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
    # This agrees with sister_invoices.mehr_open_items() document balances.
    # Example: cost 492m, Mehr received 650m => 158m owner claim, zero
    # supplier debt; do not report 164m claim and an artificial 6m debt.
    net_at_mehr = mehr + assigned - cost
    claim = max(0, net_at_mehr)
    debt = max(0, -net_at_mehr)
    margin = max(0, sale - cost)
    owner_supplier_money = min(cost, max(0, mine - margin))
    surplus = max(0, owner_supplier_money - assigned)
    return {"claim": claim, "debt": debt, "surplus": surplus}



def invoice_cash_settlement(sale, cost, mine, mehr, assigned=0,
                            origin="factory", status="dispatched",
                            is_void=False):
    """Read-only customer-funded supplier payment position for ONE invoice.

    The owner's receipts first cover the invoice's full profit. Only money
    received over that profit is supplier cash already available at the owner.
    Direct customer receipts at Mehr and invoice-linked supplier payments
    reduce the eventual supplier amount; the unpaid customer part is future,
    not current cash to settle. Independent stock purchases are separate.
    Historical global offsets/unlinked payments cannot be assigned here.
    """
    sale, cost, mine, mehr, assigned = map(
        int, (sale, cost, mine, mehr, assigned))
    if min(sale, cost, mine, mehr, assigned) < 0:
        raise ValueError("Negative financial amounts are not valid")
    if is_void or status != "dispatched":
        return {"cash_due_now": 0, "customer_funded_later": 0,
                "supplier_cash_before_settlement": 0}
    if origin == "home":
        return {"cash_due_now": 0, "customer_funded_later": 0,
                "supplier_cash_before_settlement": 0}
    if origin != "factory":
        raise ValueError("Unknown invoice origin")

    margin = max(0, sale - cost)
    supplier_cash = min(cost, max(0, mine - margin))
    supplier_unpaid = max(0, cost - mehr - assigned)
    # A linked supplier payment has already covered the owner's available
    # supplier cash before we consider any future customer collection.
    current_cash = min(supplier_unpaid, max(0, supplier_cash - assigned))
    future_cash = max(0, supplier_unpaid - current_cash)
    return {
        "cash_due_now": current_cash,
        "customer_funded_later": future_cash,
        "supplier_cash_before_settlement": supplier_cash,
    }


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
    cash_due_now = customer_funded_later = 0
    overpaid = []
    draft_cash = []
    for r in rows:
        v = dict(r)
        sale, mine, mehr = int(v["sale"]), int(v["mine"]), int(v["mehr"])
        paid = mine + mehr
        p = invoice_allocation(
            sale, v["cost"], mine, mehr, v["assigned"], v["origin"],
            v["status"], bool(v["is_void"]))
        cash = invoice_cash_settlement(
            sale, v["cost"], mine, mehr, v["assigned"], v["origin"],
            v["status"], bool(v["is_void"]))
        item = {
            "cash_due_now": cash["cash_due_now"],
            "customer_funded_later": cash["customer_funded_later"],
            "id": int(v["id"]), "name": v["name"], "date": v["invoice_date"], "sale": sale,
            "cost": int(v["cost"]),
            "profit": (sale - int(v["cost"]))
                      if v["status"] == "dispatched" and not v["is_void"]
                      else None,
            "mine": mine, "mehr": mehr, "paid": paid,
            "remaining": None if v["is_void"] else max(0, sale - paid),
            "customer_overpayment": 0 if v["is_void"] else max(0, paid - sale),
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
            cash_due_now += cash["cash_due_now"]
            customer_funded_later += cash["customer_funded_later"]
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

    # Every explicit Mehr offset posts equal *negative* debt and credit
    # changes. The per-invoice display above is intentionally calculated
    # from purchase/receipt documents, so it remains BEFORE cross-document
    # offsetting. Reduce BOTH aggregate cards only for actual posted offsets;
    # doing so leaves the authoritative net ledger balance unchanged.
    #
    # Do NOT infer offset amounts from gross cumulative ledger debt/credit:
    # those contain historical purchases, customer receipts and settlements.
    # Do NOT consume a posted offset twice or invent an invoice assignment.
    offset_total = 0
    invalid_offsets = []
    for offset in conn.execute(
        "SELECT id, debt_delta, credit_delta FROM sister_mehr_ledger "
        "WHERE kind='offset' ORDER BY id"
    ):
        debt_delta = int(offset["debt_delta"])
        credit_delta = int(offset["credit_delta"])
        if debt_delta == credit_delta and debt_delta < 0:
            offset_total += -debt_delta
        else:
            invalid_offsets.append(int(offset["id"]))

    # If underlying ledger and invoice summaries are not reconciled, show
    # the untouched document positions and existing reconciliation warning.
    # This avoids silently masking unassigned historical payments.
    offset_applied = (
        min(offset_total, claim, debt)
        if difference == 0 and not invalid_offsets else 0
    )
    claim -= offset_applied
    debt -= offset_applied

    # Legacy supplier transfers with no document link cannot safely be
    # assigned to any particular customer's collected cash. Do not silently
    # reduce the current-cash figure or re-post them to the ledger.
    unlinked_payments = list(conn.execute("""
        SELECT l.id, -l.debt_delta AS amount
        FROM sister_mehr_ledger l
        LEFT JOIN sister_mehr_settlement_links a
          ON a.reference=l.reference
        WHERE l.kind='paid_to_mehr' AND a.reference IS NULL
        ORDER BY l.id
    """))
    unlinked_paid_to_mehr = sum(int(r["amount"]) for r in unlinked_payments)
    unlinked_payment_ids = [int(r["id"]) for r in unlinked_payments]
    current_cash_verified = (
        unlinked_paid_to_mehr == 0 and difference == 0
        and not invalid_offsets
    )

    return {
        "invoices": entries, "claim": claim, "debt": debt,
        "surplus": surplus, "purchases_due": purchases_due,
        "cash_due_now_before_unlinked_settlement": cash_due_now,
        "cash_due_now_verified": current_cash_verified,
        "unlinked_paid_to_mehr": unlinked_paid_to_mehr,
        "unlinked_payment_ids": unlinked_payment_ids,
        "customer_funded_later": customer_funded_later,
        "offset_total": offset_total, "offset_applied": offset_applied,
        "offset_unapplied": offset_total - offset_applied,
        "invalid_offsets": invalid_offsets,
        "unallocated_difference": difference,
        "overpaid": overpaid, "draft_cash": draft_cash,
        "ledger_net": int(ledger["net"]),
    }
