"""Read-only, spreadsheet-style business cash ledger with sales kept distinct.

Source cash entries are the same audited flows used by business_snapshot.
Sales amounts are earned/receivable, NOT cash receipts. Never allocate shared
payouts by guess or subtract a supplier payment twice from sale COGS.
"""
from datetime import date, timedelta

from .effective_costs import today, valid_date
from .engine import ImportErrorDetail
from .sister_business_cash_v1 import (
    BUSINESS_NAMES, _rows, business_snapshot, validate_business, unallocated_summary,
)
from .business_period_report_v1 import business_period_report


def _descriptions(conn, entries):
    """Resolve descriptions without exposing raw request keys/customer data."""
    outgoing_ids = set()
    manual_ids = set()
    platform_ids = set()
    for _, _, _, source in entries:
        parts = source.split(":")
        if parts[0] in ("outgoing", "shared-expense"):
            outgoing_ids.add(int(parts[1]))
        elif parts[0] == "manual":
            manual_ids.add(int(parts[1]))
        elif parts[0] in ("platform", "auto-platform"):
            platform_ids.add(int(parts[1]))

    def query(table, ids, cols):
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        results = conn.execute(
            "SELECT " + cols + " FROM " + table +
            " WHERE id IN (" + placeholders + ")", sorted(ids)
        )
        return {int(r["id"]): dict(r) for r in results}

    out = query("sister_manual_outgoings", outgoing_ids,
                "id,kind,category,party_title,item_description,notes")
    ops = query("sister_business_cash_operations", manual_ids,
                "id,kind,purpose,note")
    receipts = query("sister_unallocated_receipts", platform_ids,
                     "id,reference,note")
    result = {}
    for _, _, base, source in entries:
        parts = source.split(":")
        if parts[0] in ("outgoing", "shared-expense"):
            v = out.get(int(parts[1]), {})
            detail = "؛ ".join(str(v.get(k) or "").strip() for k in
                             ("party_title", "item_description", "notes")
                             if str(v.get(k) or "").strip())
            result[source] = base + ((" — " + detail) if detail else "")
        elif parts[0] == "manual":
            detail = str(ops.get(int(parts[1]), {}).get("note") or "").strip()
            result[source] = base + ((" — " + detail) if detail else "")
        elif parts[0] in ("platform", "auto-platform"):
            v = receipts.get(int(parts[1]), {})
            detail = "؛ ".join(str(v.get(k) or "").strip() for k in ("reference", "note")
                             if str(v.get(k) or "").strip())
            result[source] = base + ((" — " + detail) if detail else "")
        else:
            result[source] = base
    return result


def cashbook_snapshot(conn, business_code="dia", as_of=None):
    """A reproducible, read-only partner ledger, never inferred bank cash."""
    code = validate_business(business_code)
    until = valid_date(as_of or today())
    if until > today():
        raise ImportErrorDetail("تاریخ گزارش نمی‌تواند در آینده باشد.")
    position = next(p for p in business_snapshot(conn, as_of=until)
                    if p["code"] == code)
    opening_date = position["opening_date"]
    # The opening is an end-of-day baseline: no transactions on or before it.
    entries = sorted(_rows(conn, code, opening_date, until),
                     key=lambda x: (x[0], x[3]))
    labels = _descriptions(conn, entries)
    running = position["opening_toman"]
    table = []
    for movement_date, signed, purpose, source in entries:
        if running is not None:
            running += signed
        table.append({
            "date": movement_date, "source": source,
            "description": labels.get(source, purpose),
            "inflow": max(signed, 0), "outflow": max(-signed, 0),
            "running": running,
        })
    assert sum(x["inflow"] for x in table) == position["inflow"]
    assert sum(x["outflow"] for x in table) == position["outflow"]
    assert running == position["cash_toman"]
    # Align the period used for sales with the same cashbook timeline.
    start = (date.fromisoformat(opening_date)+timedelta(days=1)).isoformat() if opening_date else None
    sales = business_period_report(conn,start=start,end=until,business=code)["total"]
    # Sale-based balance is an activity indicator, not real cash or profit:
    # it includes platform receivables, and all outflows incl. purchases.
    sale_net_less_payments = int(sales["net"]) - position["outflow"]
    return {
        "code": code, "label": BUSINESS_NAMES[code],
        "opening_date": opening_date, "opening_toman": position["opening_toman"],
        "as_of": until, "inflow": position["inflow"], "outflow": position["outflow"],
        "cash_toman": position["cash_toman"], "reserve_toman": position["reserve_toman"],
        "available_toman": position["available_toman"],
        "sales_gross": int(sales["gross"]),
        "sales_net": int(sales["net"]), "sales_cogs": int(sales["cogs_known"]),
        "sales_profit": sales["sales_profit"],
        "profit_after_expenses": sales["profit_after_expenses"],
        "unknown_cost_lines": int(sales["unknown_cost_lines"]),
        "sale_net_less_payments": sale_net_less_payments,
        "entries": table,
        "unallocated": unallocated_summary(conn),
    }
