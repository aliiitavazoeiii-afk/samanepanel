"""READ ONLY: invoice/customer/Mehr reconciliation and exact small mold stock.
Use with: docker compose -f compose.fresh.yml exec -T sister-digikala python - < this_file
No inserts, updates, migrations, schema changes, or commits.
"""
import sqlite3,os

DB="file:"+os.environ.get("SALES_DB_PATH","/data/sales.sqlite3")+"?mode=ro"
c=sqlite3.connect(DB,uri=True)
c.row_factory=sqlite3.Row
c.execute("PRAGMA query_only=ON")

def rows(q,par=()):
    return [dict(x) for x in c.execute(q,par)]
def val(q,par=()):
    return c.execute(q,par).fetchone()[0]
def existence(table):
    return bool(val("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?",(table,)))
def printrows(title, data):
    print("\n## "+title)
    if not data:print("NONE")
    for x in data:print(x)

print("READ_ONLY_AUDIT_BEGIN")
print("PRAGMA_QUERY_ONLY=",val("PRAGMA query_only"))
print("INTEGRITY=",val("PRAGMA integrity_check"))

print("\n## DEHKADEH_INVOICES")
invs=rows("""SELECT i.id,c.name,i.status,i.origin,i.is_void,i.invoice_date,
  i.shipping_charge_toman,
  COALESCE((SELECT SUM(l.qty*l.sale_unit) FROM sister_invoice_lines l
     WHERE l.invoice_id=i.id),0)+i.shipping_charge_toman AS sale_toman,
  COALESCE((SELECT SUM(l.qty*l.purchase_unit) FROM sister_invoice_lines l
     WHERE l.invoice_id=i.id),0) AS supplier_cost_toman,
  COALESCE((SELECT SUM(r.amount) FROM sister_invoice_receipts r
     WHERE r.invoice_id=i.id),0) AS paid_toman
  FROM sister_invoices i JOIN sister_invoice_customers c ON c.id=i.customer_id
  WHERE c.name LIKE '%دهکده%' OR c.name LIKE '%دهگده%'
  ORDER BY i.id""")
if not invs:print("NO_NAME_MATCH: check exact customer spelling in invoice list")
from daily_sales_service.sister_invoices import open_customer_invoices,mehr_open_items,mehr_balance
open_ids={int(r["id"]) for r in open_customer_invoices(c)}
from daily_sales_service.sister_mehr_invoice_report_v1 import summarize_invoice_report
report={int(x["id"]):x for x in summarize_invoice_report(c)["invoices"]}
supplier_items={int(x["id"]):x for x in mehr_open_items(c) if x["kind"]=="invoice"}
for i in invs:
    iid=int(i["id"])
    i["customer_due_toman"]=max(0,int(i["sale_toman"])-int(i["paid_toman"]))
    i["open_customer_report"]=iid in open_ids
    i["report_paid_toman"]=report.get(iid,{}).get("paid")
    i["report_remaining_toman"]=report.get(iid,{}).get("remaining")
    i["supplier_document_due_toman"]=supplier_items.get(iid,{}).get("remaining")
    print(i)
    rr=rows("""SELECT r.id,r.amount,r.destination,r.paid_on,r.check_date
               FROM sister_invoice_receipts r
               WHERE r.invoice_id=? ORDER BY r.id""",(iid,))
    printrows("INVOICE_%d_RECEIPTS"%iid,rr)
    printrows("INVOICE_%d_MEHR_RECEIPT_LEDGER"%iid,
      rows("""SELECT l.id,l.kind,l.debt_delta,l.credit_delta,l.reference,l.occurred_on
           FROM sister_mehr_ledger l WHERE l.reference IN
              (SELECT 'invoice-receipt:'||r.id FROM sister_invoice_receipts r
               WHERE r.invoice_id=?) ORDER BY l.id""",(iid,)))
    if existence("sister_mehr_settlement_links"):
        printrows("INVOICE_%d_TARGETED_SETTLEMENTS"%iid,
          rows("""SELECT a.reference,l.kind,l.debt_delta,l.credit_delta
             FROM sister_mehr_settlement_links a
             JOIN sister_mehr_ledger l ON l.reference=a.reference
             WHERE a.target_type='invoice' AND a.target_id=?""",(iid,)))
    if existence("sister_invoice_receipt_deletions"):
        printrows("INVOICE_%d_DELETED_RECEIPT_ARCHIVE"%iid,
          rows("""SELECT receipt_id,deleted_at FROM sister_invoice_receipt_deletions
                 WHERE invoice_id=?""",(iid,)))
print("\n## TOTAL_MEHR_LEDGER_SUMMARY (net=credit-debt)")
print(mehr_balance(c))

print("\n## SMALL_MOLD_MASTER_STOCK")
stocks=rows("""SELECT id,title,color,size,active,seller_stock,khorshid_stock,
                     digikala_stock
              FROM master_products WHERE category='قالب' AND size='کوچک'
              ORDER BY active DESC,color,id""")
printrows("SMALL_MOLD_ALL_SKUS",stocks)
active=[r for r in stocks if r["active"]]
home=sum(int(r["seller_stock"]) for r in active)
khorshid=sum(int(r["khorshid_stock"]) for r in active)
dk=sum(int(r["digikala_stock"]) for r in active)
print({"ACTIVE_SMALL_MOLD_SKUS":len(active),"HOME_TOTAL":home,
       "KHORSHID_TOTAL":khorshid,"HOME_PLUS_KHORSHID":home+khorshid,
       "DIGIKALA_LEGACY_STOCK_COLUMN":dk})
if active:
    ids=[r["id"] for r in active]
    marks=",".join(["?"]*len(ids))
    printrows("SMALL_MOLD_LATEST_STOCK_EVENTS",
        rows("SELECT id,master_id,source,delta,balance_after,reference FROM master_stock_events WHERE master_id IN ("+marks+") ORDER BY id DESC LIMIT 15",ids))
print("READ_ONLY_AUDIT_END")
c.close()
