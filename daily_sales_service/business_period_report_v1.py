"""Read-only Jalali-period and business drilldown for the sister sales dashboard.

Sales come exclusively from sister_finance_logic.sale_lines (including dispatched
invoices). Tagged expenses are NOT sales; unallocated shared postage is reported
separately. No historical record or inventory is mutated.
"""
from collections import defaultdict
from datetime import date, timedelta

from .effective_costs import today, valid_date
from .engine import ImportErrorDetail
from .sister_finance_logic import PLATFORM_KEYS, sale_lines

BUSINESSES = (("dia", "دیا"), ("darma", "دارما"),
              ("bodyguard", "بادیگارد"), ("mold", "قالب / نوبنیان"))
LABELS = {"dia": "دیا", "darma": "دارما",
          "bodyguard": "بادیگارد", "mold": "قالب"}
CODES = {label: code for code, label in LABELS.items()}
MONTHS = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
          "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
FIELDS = ("rows", "packs", "units", "gross", "fees", "net",
          "cogs_known", "shipping", "unknown_cost_lines")


def gregorian_to_jalali(day):
    """Pure-Python civil calendar conversion; independent of Django dependencies."""
    gy, gm, gd = day.year - 1600, day.month - 1, day.day - 1
    days_in_month = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    number = 365 * gy + (gy + 3) // 4 - (gy + 99) // 100 + (gy + 399) // 400
    number += sum(days_in_month[:gm])
    if gm > 1 and day.year % 4 == 0 and (day.year % 100 != 0 or day.year % 400 == 0):
        number += 1
    number += gd
    number -= 79
    cycles, rem = divmod(number, 12053)
    jy = 979 + 33 * cycles + 4 * (rem // 1461)
    rem %= 1461
    if rem >= 366:
        extra, rem = divmod(rem - 1, 365)
        jy += extra
    if rem < 186:
        jm, jd = 1 + rem // 31, 1 + rem % 31
    else:
        jm, jd = 7 + (rem - 186) // 30, 1 + (rem - 186) % 30
    return jy, jm, jd


def jalali_to_gregorian(year, month, day):
    """Convert a validated Jalali date to the stored Gregorian date."""
    if not 1300 <= year <= 1500 or not 1 <= month <= 12 or not 1 <= day <= 31:
        raise ImportErrorDetail("تاریخ شمسی نامعتبر است.")
    jy = year + 1595
    days = (-355668 + 365 * jy + jy // 33 * 8 +
            (jy % 33 + 3) // 4 + day +
            ((month - 1) * 31 if month < 7 else (month - 7) * 30 + 186))
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    month_days = (31, 29 if gy % 4 == 0 and (gy % 100 != 0 or gy % 400 == 0) else 28,
                  31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    for gm, maxday in enumerate(month_days, 1):
        if gd <= maxday:
            result = date(gy, gm, gd)
            if gregorian_to_jalali(result) != (year, month, day):
                raise ImportErrorDetail("روز شمسی نامعتبر است.")
            return result
        gd -= maxday
    raise ImportErrorDetail("تاریخ شمسی نامعتبر است.")


def period_dates(period="all", jy="", jm="", half="", start="", end=""):
    """Inclusive ISO Gregorian bounds for Persian calendar selections."""
    if period not in ("all", "month", "half", "year", "custom"):
        raise ImportErrorDetail("دوره گزارش نامعتبر است.")
    current_year, current_month, _ = gregorian_to_jalali(date.fromisoformat(today()))
    if period in ("month", "half", "year"):
        try:
            year = int(jy) if jy != "" else current_year
            month = int(jm) if jm != "" else current_month
            segment = int(half) if half != "" else 1
        except (ValueError, TypeError):
            raise ImportErrorDetail("سال یا ماه نامعتبر است.")
        if not 1300 <= year <= 1500:
            raise ImportErrorDetail("سال شمسی نامعتبر است.")
        if period == "month" and not 1 <= month <= 12:
            raise ImportErrorDetail("ماه شمسی نامعتبر است.")
        if period == "half" and segment not in (1, 2):
            raise ImportErrorDetail("نیمه سال نامعتبر است.")
        first = (month if period == "month" else
                 (1 if period == "year" or segment == 1 else 7))
        last = (month if period == "month" else
                (12 if period == "year" else (6 if segment == 1 else 12)))
        beginning = jalali_to_gregorian(year, first, 1)
        finish = (jalali_to_gregorian(year + 1, 1, 1) if last == 12
                  else jalali_to_gregorian(year, last + 1, 1)) - timedelta(days=1)
        return beginning.isoformat(), finish.isoformat()
    if period == "all":
        return None, None
    first = valid_date(start) if start else None
    last = valid_date(end) if end else None
    if first and last and first > last:
        raise ImportErrorDetail("تاریخ شروع از پایان بزرگ‌تر است.")
    return first, last


def _blank():
    return {**{name: 0 for name in FIELDS},
            "other_expenses": 0, "sales_profit": 0, "profit_after_expenses": 0}


def _add_line(target, line):
    target["rows"] += 1  # One sale *row*, never claim this is a customer order.
    for name in ("packs", "units", "gross", "fees", "net"):
        target[name] += int(line.get(name) or 0)
    target["shipping"] += int(line.get("shipping") or 0)
    if line.get("cogs") is None:
        target["unknown_cost_lines"] += 1
    else:
        target["cogs_known"] += int(line["cogs"])


def _finish(target):
    target["sales_profit"] = (None if target["unknown_cost_lines"]
                              else target["net"] - target["cogs_known"] - target["shipping"])
    target["profit_after_expenses"] = (
        None if target["sales_profit"] is None
        else target["sales_profit"] - target["other_expenses"])
    return target


def _month(day):
    y, m, _ = gregorian_to_jalali(date.fromisoformat(str(day)[:10]))
    return f"{y:04d}/{m:02d}"


def _expenses(conn, start, end):
    """Return (dated allocations, unallocated company postage) without write."""
    constraint = ""
    args = []
    if start:
        constraint += " AND o.paid_on>=?"
        args.append(start)
    if end:
        constraint += " AND o.paid_on<=?"
        args.append(end)
    direct = conn.execute(
        """SELECT o.paid_on AS paid_on, o.business_code AS business_code,
                  o.amount_toman AS amount
           FROM sister_manual_outgoings o
           WHERE o.kind='expense' AND o.cancelled_at IS NULL
             AND o.business_code IS NOT NULL""" + constraint, args
    )
    result = [(r["paid_on"], r["business_code"], int(r["amount"])) for r in direct]
    allocated = conn.execute(
        """SELECT o.paid_on AS paid_on, a.business_code AS business_code,
                  a.amount_toman AS amount
           FROM sister_outgoing_split_allocations a
           JOIN sister_manual_outgoings o ON o.id=a.outgoing_id
           WHERE o.kind='expense' AND o.cancelled_at IS NULL""" + constraint, args
    )
    result.extend((r["paid_on"], r["business_code"], int(r["amount"])) for r in allocated)
    shared = conn.execute(
        """SELECT o.paid_on AS paid_on, o.amount_toman AS amount
           FROM sister_manual_outgoings o
           WHERE o.kind='expense' AND o.cancelled_at IS NULL
             AND o.category='post' AND o.business_code IS NULL
             AND o.item_description LIKE '[مشترک]%'
             AND NOT EXISTS (SELECT 1 FROM sister_outgoing_split_allocations a
                             WHERE a.outgoing_id=o.id)""" + constraint, args
    )
    shared_rows = [(r["paid_on"], int(r["amount"])) for r in shared]
    return result, shared_rows


def business_period_report(conn, start=None, end=None, channel="", business=""):
    """One immutable sale-lines query; four brand totals + monthly details."""
    if business and business not in LABELS:
        raise ImportErrorDetail("کسب‌وکار نامعتبر است.")
    if channel and channel not in PLATFORM_KEYS:
        raise ImportErrorDetail("پلتفرم نامعتبر است.")
    lines = sale_lines(conn, channel or None, start, end, include_invoices=True)
    selected = [row for row in lines if not business or row.get("business") == LABELS[business]]
    by_code = {code: _blank() for code in LABELS}
    by_channel = defaultdict(_blank)
    by_month = defaultdict(_blank)
    by_month_business = defaultdict(_blank)
    overall = _blank()
    unmapped_rows = 0
    for row in selected:
        code = CODES.get(row.get("business"))
        month = _month(row["sale_date"])
        _add_line(overall, row)
        _add_line(by_month[month], row)
        if code:
            _add_line(by_month_business[(month, code)], row)
        _add_line(by_channel["invoice" if row.get("kind") == "invoice" else row["source"]], row)
        if code:
            _add_line(by_code[code], row)
        else:
            unmapped_rows += 1
    # Operating expenses are tagged to businesses, not sale channels.
    # Never assign a business-wide expense to a selected single channel.
    expense_rows, shared_rows = _expenses(conn, start, end) if not channel else ([], [])
    for paid_on, code, amount in expense_rows:
        if code not in by_code or business and code != business:
            continue
        by_code[code]["other_expenses"] += amount
        by_month[_month(paid_on)]["other_expenses"] += amount
        by_month_business[(_month(paid_on), code)]["other_expenses"] += amount
        overall["other_expenses"] += amount
    shared_total = 0
    shared_by_month = defaultdict(int)
    if not business:
        for paid_on, amount in shared_rows:
            shared_total += amount
            shared_by_month[_month(paid_on)] += amount
            by_month[_month(paid_on)]  # A month with costs but no sales is visible.
    for entry in by_code.values():
        _finish(entry)
    for entry in by_channel.values():
        _finish(entry)
    for entry in by_month_business.values():
        _finish(entry)
    for month, entry in by_month.items():
        _finish(entry)
        entry["shared_post_toman"] = shared_by_month[month]
        entry["company_profit_after_shared_post"] = (
            entry["profit_after_expenses"] - shared_by_month[month]
            if entry["profit_after_expenses"] is not None and not business else None
        )
    _finish(overall)
    company_after_shared = (overall["profit_after_expenses"] - shared_total
                            if overall["profit_after_expenses"] is not None and not business
                            else None)
    return {
        "business": business, "start": start, "end": end, "channel": channel,
        "total": overall, "businesses": [
            {"code": code, "label": label, **by_code[code]}
            for code, label in BUSINESSES if not business or business == code
        ],
        "channels": [{"code": code, **entry} for code, entry in sorted(by_channel.items())],
        "months": [{"month": key, "label": f"{MONTHS[int(key[5:])-1]} {key[:4]}",
                    **by_month[key]} for key in sorted(by_month, reverse=True)],
        "lines": selected,
        "monthly_businesses": [
            {"month": month, "month_label": f"{MONTHS[int(month[5:])-1]} {month[:4]}",
             "code": code, "label": label,
             **by_month_business.get((month, code), _finish(_blank()))}
            for month in sorted(by_month, reverse=True)
            for code, label in BUSINESSES if not business or business == code
        ],
        "unmapped_rows": unmapped_rows,
        "shared_post_toman": shared_total,
        "company_profit_after_shared_post": company_after_shared,
    }
