"""Patch only the receipt-view import in the existing production finance router.

Run inside an image built FROM the currently running service, to avoid
installing unrelated expense-accounting changes from the repository checkout.
"""
from pathlib import Path
path=Path("/app/daily_sales_service/sister_finance_api.py")
content=path.read_text(encoding="utf-8")
original="from .sister_business_cash_ui_v1 import page_receipts"
replacement="from .sister_shared_receipts_ui_v1 import page_receipts"
if replacement in content and original not in content:
    print("SHARED_RECEIPT_ROUTE_ALREADY_PATCHED")
elif content.count(original)==1:
    path.write_text(content.replace(original,replacement,1),encoding="utf-8")
    print("SHARED_RECEIPT_ROUTE_PATCHED")
else:
    raise SystemExit("STOP_FINANCE_ROUTE_IMPORT_UNEXPECTED")
