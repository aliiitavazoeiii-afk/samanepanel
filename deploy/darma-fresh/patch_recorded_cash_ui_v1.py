"""Change only DISPLAY of existing finance cashbox. Does not post any ledger,
alter any source data, or change the validated withdrawal rules.
"""
from pathlib import Path
path=Path("/app/daily_sales_service/sister_business_cash_ui_v1.py")
s=path.read_text(encoding="utf-8")
head="def _summaries(conn):"
after="def page_payments(conn):"
i=s.find(head)
j=s.find(after,i+len(head))
if i<0 or j<0 or s.count(head)!=1 or s.count(after)!=1:
    raise SystemExit("STOP_CASH_SUMMARY_ANCHORS_MISSING")
replacement='''def _summaries(conn):
    from .sister_recorded_cash_since_start_v1 import recorded_cash_summary_html
    return recorded_cash_summary_html(conn)

'''
s=s[:i]+replacement+s[j:]
start=s.find("def page_cashbox(conn):")
if start<0 or s.count("def page_cashbox(conn):")!=1:
    raise SystemExit("STOP_CASHBOX_PAGE_NOT_FOUND")
intro='''    body+='<p class="m2-hint">فروش، سود، طلب دیجی‌کالا و صندوق نقدی یکسان نیستند. ثبت مانده افتتاحیه باید از شمارش واقعی پول باشد و فقط یک‌بار انجام می‌شود.</p>' '''
if intro.strip() not in s[start:]:
    raise SystemExit("STOP_UNEXPECTED_CASHBOX_INTRO")
s=s.replace(intro.strip(),'''    body+='<p class="m2-hint">این گزارش از اولین دریافت و پرداخت ثبت‌شده محاسبه می‌شود؛ نیازی به وارد کردن مانده اولیه نیست. موجودی ثبت‌شده با پول قابل برداشت پس از تعهدات یکسان نیست.</p>' ''',1)
start=s.find("def page_cashbox(conn):")
section=s.find('    settings={r["business_code"]:dict(r) for r in conn.execute("SELECT * FROM sister_business_cash_settings")}',start)
nextsection=s.find("    body+='<section class=\"m2-card m2-finance-section\"><h3>ثبت آورده مالک، برگشت وجه یا برداشت</h3>'",section)
if section<0 or nextsection<0 or section>=nextsection:
    raise SystemExit("STOP_UNEXPECTED_OPENING_BALANCE_FORM")
s=s[:section]+'''    body+='<p class="m2-hint">تاریخ شروع صندوق همان اولین تاریخ گردش ثبت‌شده است. تعریف دستی مانده اولیه از این نمای صندوق حذف شده؛ سوابق افتتاحیه احتمالی قبلی تغییر نمی‌کنند.</p>'
'''+s[nextsection:]
path.write_text(s,encoding="utf-8")
print("RECORDED_CASH_UI_PATCH_OK")
