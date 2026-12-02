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
    shared_post=int(conn.execute("""SELECT COALESCE(SUM(amount_toman),0)
            FROM sister_manual_outgoings
            WHERE kind='expense' AND category='post'
              AND business_code IS NULL AND item_description LIKE '[مشترک]%'
              AND cancelled_at IS NULL""").fetchone()[0])
    positions=[]
    for pos in cash:
        code=pos["code"]
        sale=sales.get(LABEL_BY_CODE[code])
        gross=int(sale["gross"]) if sale else 0
        profit=sale["profit"] if sale else 0
        exp=expenses.get(code,0)
        positions.append({
            **pos,
            "gross_sales":gross,
            "sold_units":int(sale["units"]) if sale else 0,
            "sales_profit":profit,
            "operating_expenses":exp,
            "profit_after_known_expenses":profit-exp if profit is not None else None,
            "unknown_cost_lines":int(sale["unknown_cost_lines"]) if sale else 0,
            "net_recorded_cash_flow":int(pos["inflow"])-int(pos["outflow"]),
            "cash_verified":pos["cash_toman"] is not None,
            "available_verified_basis":pos["available_toman"] is not None,
        })
    ledger=mehr_balance(conn)
    docs=summarize_mehr_documents(mehr_open_items(conn),ledger)
    owner=owner_receipts_earmarked_for_mehr(conn)
    missing=unallocated_summary(conn)
    return {
        "boxes":positions,
        "mehr":{
            "net_payable":max(0,-int(ledger["net"])),
            "net_receivable":max(0,int(ledger["net"])),
            "invoice_excess_before_net":int(docs["invoice_excess"]),
            "owner_receipts_earmarked_before_settlement":int(owner["supplier_share_before_settlement"]),
            "customer_advances_draft_at_owner":int(owner["draft_customer_advances_at_owner"]),
        },
        "platform_receivables":platform_balances(conn),
        "unallocated_cash":missing,
        "shared_post":shared_post,
        "verified_cashboxes":sum(x["cash_verified"] for x in positions),
        "available_cashboxes":sum(x["available_verified_basis"] for x in positions),
    }
