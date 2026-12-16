"""Change only DISPLAY of existing finance cashbox. Does not post any ledger,
alter any source data, or change the validated withdrawal rules.
"""
import os
from pathlib import Path
path=Path(os.environ.get("RECORDED_CASH_UI_TARGET",
                 "/app/daily_sales_service/sister_business_cash_ui_v1.py"))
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
if intro.rstrip() not in s[start:]:
    raise SystemExit("STOP_UNEXPECTED_CASHBOX_INTRO")
s=s.replace(intro.rstrip(),'''    body+='<p class="m2-hint">این گزارش از اولین دریافت و پرداخت ثبت‌شده محاسبه می‌شود؛ نیازی به وارد کردن مانده اولیه نیست. موجودی ثبت‌شده با پول قابل برداشت پس از تعهدات یکسان نیست.</p>' ''',1)
start=s.find("def page_cashbox(conn):")
section=s.find('    settings={r["business_code"]:dict(r) for r in conn.execute("SELECT * FROM sister_business_cash_settings")}',start)
nextsection=s.find("    body+='<section class=\"m2-card m2-finance-section\"><h3>ثبت آورده مالک، برگشت وجه یا برداشت</h3>'",section)
if section<0 or nextsection<0 or section>=nextsection:
    raise SystemExit("STOP_UNEXPECTED_OPENING_BALANCE_FORM")
# Keep the pre-existing opening/reserve functionality for legacy users,
# but put it in an optional, closed section. It is NOT needed for the new
# from-first-entry figures. No existing settings are mutated.
block=s[section:nextsection]
first='''    body+='<section class="m2-card m2-finance-section"><h3>تعریف مانده افتتاحیه و مبلغ کنارگذاشته‌شده</h3>' '''
if first.rstrip() not in block or "    body+='</section>'" not in block:
    raise SystemExit("STOP_CANNOT_PRESERVE_OPTIONAL_OPENING_FORM")
block=block.replace(first.rstrip(),'''    body+='<details class="m2-card m2-finance-section"><summary>تنظیمات اختیاری برای تطبیق موجودی بانکی و ذخیره تعهدات</summary>' ''',1)
block=block.replace("    body+='</section>'","    body+='</details>'",1)
block=block.replace(
    "مانده افتتاحیه یعنی پول واقعی متعلق به کسب‌وکار در پایان تاریخ انتخاب‌شده.",
    "این بخش اختیاری است و برای دیدن مانده از شروع ثبت‌ها لازم نیست. مانده افتتاحیه فقط برای تطبیق تاریخی است.")
s=s[:section]+block+s[nextsection:]
path.write_text(s,encoding="utf-8")
print("RECORDED_CASH_UI_PATCH_OK")
