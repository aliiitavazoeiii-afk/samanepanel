"""Read-only breakdown of Mehr document credits and debts, independently of net.

Document-level surplus must remain visible even if overall payable > 0.
Never add document surplus to net receivable; the global ledger already nets it.
"""
def summarize_mehr_documents(items, ledger):
    invoices=[]
    invoice_excess=0
    invoice_due=0
    purchases_due=0
    for doc in items:
        gross=int(doc["gross"])
        customer=int(doc["credit"])
        assigned=int(doc["paid"])
        raw=gross-customer-assigned
        if doc["kind"]=="invoice":
            extra=max(0,-raw)
            due=max(0,raw)
            invoice_excess+=extra
            invoice_due+=due
            invoices.append({
                "id":doc["id"], "label":doc["label"], "date":doc["date"],
                "gross":gross, "customer":customer, "assigned":assigned,
                "excess":extra, "due":due
            })
        else:
            purchases_due+=max(0,raw)
    net=int(ledger["net"])
    documents_net=invoice_excess-invoice_due-purchases_due
    return {
        "invoices":invoices,
        "invoice_excess":invoice_excess,
        "invoice_due":invoice_due,
        "purchases_due":purchases_due,
        "documents_net":documents_net,
        "ledger_net":net,
        "unallocated_difference":net-documents_net,
        "net_claim":max(0,net),
        "net_payable":max(0,-net),
    }


def owner_receipts_earmarked_for_mehr(conn):
    """Read-only explanation of customer money received by owner on FACTORY invoices.

    Gross margin is never rewritten or reduced again. The cash from a factory
    invoice above its full *potential* invoice margin (including customer post
    charge, so postage is not mislabelled as a supplier payment) is identified
    as money originally received for Mehr's purchase cost.

    This is the original supplier-linked portion of OWNER receipts, before
    subsequent cash settlements to Mehr. It is NOT a separate/additional debt,
    and cannot be called the current unsettled cash balance because legacy
    supplier payments and offsets are not fully linked per invoice.
    """
    query = """
        SELECT i.id,i.invoice_date,i.status,i.origin,c.name,
          i.shipping_charge_toman,
          COALESCE((SELECT SUM(l.qty*l.sale_unit)
            FROM sister_invoice_lines l WHERE l.invoice_id=i.id),0)
            AS merchandise_gross,
          COALESCE((SELECT SUM(l.qty*l.purchase_unit)
            FROM sister_invoice_lines l WHERE l.invoice_id=i.id),0)
            AS purchase_cost,
          COALESCE((SELECT SUM(r.amount)
            FROM sister_invoice_receipts r
            WHERE r.invoice_id=i.id AND r.destination='mine'),0)
            AS received_mine,
          COALESCE((SELECT SUM(r.amount)
            FROM sister_invoice_receipts r
            WHERE r.invoice_id=i.id AND r.destination IN ('mehr','check_mehr')),0)
            AS received_mehr
        FROM sister_invoices i
        JOIN sister_invoice_customers c ON c.id=i.customer_id
        WHERE i.is_void=0
        ORDER BY i.invoice_date DESC,i.id DESC
    """
    details=[]
    owner_deposits_on_drafts=0
    total_received_mine=0
    for inv in conn.execute(query):
        v=dict(inv)
        mine=int(v["received_mine"])
        if v["status"]!="dispatched":
            # Draft cash has no earned revenue/profit at all.
            owner_deposits_on_drafts+=mine
            continue
        if v["origin"]!="factory":continue
        sale=int(v["merchandise_gross"])+int(v["shipping_charge_toman"])
        cost=int(v["purchase_cost"])
        if sale<0 or cost<0 or mine<0 or mine>sale:
            raise ValueError("Invalid invoice receipts/amounts: #"+str(v["id"]))
        margin=max(0,sale-cost)
        supplier_part=min(cost,max(0,mine-margin))
        total_received_mine+=mine
        if supplier_part:
            details.append({
                "invoice_id":int(v["id"]),"customer":v["name"],
                "invoice_date":v["invoice_date"],"invoice_total":sale,
                "purchase_cost":cost,"invoice_margin":sale-cost,
                "received_mine":mine,"received_mehr":int(v["received_mehr"]),
                "supplier_share_before_settlement":supplier_part,
            })
    return {
        "supplier_share_before_settlement":sum(
            x["supplier_share_before_settlement"] for x in details),
        "factory_owner_receipts":total_received_mine,
        "draft_customer_advances_at_owner":owner_deposits_on_drafts,
        "invoices_with_supplier_share":len(details),
        "details":details,
    }
