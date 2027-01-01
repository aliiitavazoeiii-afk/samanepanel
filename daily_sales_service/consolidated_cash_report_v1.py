"""Single read-only dashboard for four independent business cashboxes.

There is no way to prove actual cash without a verified opening balance.
Keep signed known cash flow, invoiced profit, platform receivables and liabilities
separate. Do not double book Mehr or historical cash; do not write any ledger.
"""
from .sister_business_cash_v1 import business_snapshot, unallocated_summary
from .sister_finance_logic import business_sales_report, platform_balances
from .sister_invoices import mehr_balance, mehr_open_items
from .mehr_document_positions_v1 import (
    summarize_mehr_documents, owner_receipts_earmarked_for_mehr
)

LABEL_BY_CODE={"dia":"دیا","darma":"دارما","bodyguard":"بادیگارد","mold":"قالب"}

def dashboard_snapshot(conn):
    cash=business_snapshot(conn)
    sales={r["business"]:r for r in business_sales_report(conn)}
    expenses={}
    for r in conn.execute("""SELECT business_code,COALESCE(SUM(amount_toman),0) amount
            FROM sister_manual_outgoings
            WHERE kind='expense' AND cancelled_at IS NULL
              AND business_code IS NOT NULL
            GROUP BY business_code"""):
        expenses[r["business_code"]]=int(r["amount"])
    from .sister_outgoings import split_post_expenses_by_business
    split_post=split_post_expenses_by_business(conn)
    shared_post=int(conn.execute("""SELECT COALESCE(SUM(amount_toman),0)
            FROM sister_manual_outgoings
            WHERE kind='expense' AND category='post'
              AND business_code IS NULL AND item_description LIKE '[مشترک]%'
              AND NOT EXISTS (SELECT 1 FROM sister_outgoing_split_allocations a
                              WHERE a.outgoing_id=sister_manual_outgoings.id)
              AND cancelled_at IS NULL""").fetchone()[0])
    positions=[]
    for pos in cash:
        code=pos["code"]
        sale=sales.get(LABEL_BY_CODE[code])
        gross=int(sale["gross"]) if sale else 0
        profit=sale["profit"] if sale else 0
        exp=expenses.get(code,0)+split_post.get(code,0)
        positions.append({
            **pos,
            "gross_sales":gross,
            "sold_units":int(sale["units"]) if sale else 0,
            "sales_profit":profit,
            "operating_expenses":exp,
            "profit_after_known_expenses":profit-exp if profit is not None else None,
            "unknown_cost_lines":int(sale["unknown_cost_lines"]) if sale else 0,
            "sales_channels":dict(sale["channels"]) if sale else {},
            "sale_fees":int(sale["fees"]) if sale else 0,
            "sale_cogs":int(sale["cogs_known"]) if sale else 0,
            "net_recorded_cash_flow":int(pos["inflow"])-int(pos["outflow"]),
            "cash_verified":pos["cash_toman"] is not None,
            "available_verified_basis":pos["available_toman"] is not None,
        })
    ledger=mehr_balance(conn)
    docs=summarize_mehr_documents(mehr_open_items(conn),ledger)
    owner=owner_receipts_earmarked_for_mehr(conn)
    # Split actually collected customer-funded purchase money from obligations
    # that still depend on collecting an open customer invoice. This is a
    # read-only operational split, NOT a reclassification of legal payables.
    from .sister_mehr_invoice_report_v1 import summarize_invoice_report
    invoice_cash=summarize_invoice_report(conn)
    missing=unallocated_summary(conn)
    from .sister_finance_logic import invoice_claims
    manual_claims=invoice_claims(conn)
    # Per-invoice cash split is provisional if cross-document offsets have not
    # been assigned. Never silently equate it with presently payable cash.
    cash_split_reconciled=(bool(invoice_cash["cash_due_now_verified"])
                           and int(invoice_cash["offset_total"])==0)
    return {
        "boxes":positions,
        "mehr":{
            "net_payable":max(0,-int(ledger["net"])),
            "net_receivable":max(0,int(ledger["net"])),
            "invoice_excess_before_net":int(docs["invoice_excess"]),
            "owner_receipts_earmarked_before_settlement":int(owner["supplier_share_before_settlement"]),
            "customer_advances_draft_at_owner":int(owner["draft_customer_advances_at_owner"]),
            "customer_funded_supplier_cash_before_unlinked":int(invoice_cash["cash_due_now_before_unlinked_settlement"]),
            "supplier_commitment_awaiting_customer":int(invoice_cash["customer_funded_later"]),
            "customer_funded_supplier_cash_verified":cash_split_reconciled,
            "owner_supplier_share_after_linked_settlement":int(invoice_cash["surplus"]),
            "open_manual_customer_claim":int(manual_claims["customer_receivable"]),
            "independent_purchases_due":int(invoice_cash["purchases_due"]),
            "historical_global_offset_requires_allocation":bool(invoice_cash["offset_total"]),
            "unlinked_supplier_payments":int(invoice_cash["unlinked_paid_to_mehr"]),
            "unassigned_offset":int(invoice_cash["offset_unapplied"]),
            "global_offset_total":int(invoice_cash["offset_total"]),
        },
        "platform_receivables":platform_balances(conn),
        "unallocated_cash":missing,
        "shared_post":shared_post,
        "verified_cashboxes":sum(x["cash_verified"] for x in positions),
        "available_cashboxes":sum(x["available_verified_basis"] for x in positions),
    }
