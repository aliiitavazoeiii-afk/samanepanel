"""Independent API routes for business cash, with lazy UI loading.

Keep this module free of top-level imports from sister_business_cash_ui_v1.
The UI imports .app and app imports the master router; eager imports here would
create a circular import when the UI is imported directly by tests.
"""
from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse
from .app import ROOT, conn_dep
from .engine import ImportErrorDetail
from .sister_business_cash_v1 import (
    record_cash_operation,cancel_cash_operation,set_business_opening,set_business_reserve,
    classify_legacy_transaction,
)

router=APIRouter()

def _error(exc):
    from .sister_business_cash_ui_v1 import _error as render_error
    return render_error(exc)

@router.get(ROOT+"/finance/business-cash")
def cashbox(business:str="dia",conn=Depends(conn_dep)):
    from .sister_business_cash_ui_v1 import page_cashbox
    try:return page_cashbox(conn,business=business)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)

@router.post(ROOT+"/finance/business-cash/operation")
def cashbox_operation(business_code:str=Form(...),kind:str=Form(...),purpose:str=Form(...),
        amount:str=Form(...),movement_date:str=Form(...),request_key:str=Form(...),
        note:str=Form(""),reference:str=Form(""),conn=Depends(conn_dep)):
    try:record_cash_operation(conn,business_code,kind,purpose,amount,movement_date,
                              request_key,note,reference)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/cancel")
def cashbox_cancel(operation_id:str=Form(...),conn=Depends(conn_dep)):
    try:cancel_cash_operation(conn,operation_id)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/opening")
def cashbox_opening(business_code:str=Form(...),opening_date:str=Form(...),
        opening:str=Form(...),reserve:str=Form(""),request_key:str=Form(...),
        conn=Depends(conn_dep)):
    try:set_business_opening(conn,business_code,opening_date,opening,reserve,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/reserve")
def cashbox_reserve(business_code:str=Form(...),reserve:str=Form(...),
        request_key:str=Form(...),conn=Depends(conn_dep)):
    try:set_business_reserve(conn,business_code,reserve,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    return RedirectResponse(ROOT+"/finance/business-cash",status_code=303)

@router.post(ROOT+"/finance/business-cash/classify")
def cashbox_classify(source:str=Form(...),source_id:str=Form(...),
         business_code:str=Form(...),request_key:str=Form(...),conn=Depends(conn_dep)):
    from .sister_business_cash_v1 import classify_legacy_transaction
    try:classify_legacy_transaction(conn,source,source_id,business_code,request_key)
    except (ImportErrorDetail,ValueError) as exc:return _error(exc)
    section="receipt" if source=="receipt" else "payment"
    return RedirectResponse(ROOT+"/finance/movements?section="+section,status_code=303)
