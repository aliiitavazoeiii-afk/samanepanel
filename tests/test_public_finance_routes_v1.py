"""FastAPI public app must register each finance route exactly once.

Import app in the same order used by Uvicorn. This catches nested router
registration races before any deployment or live account modification.
"""
import unittest
from daily_sales_service.app import app,ROOT,finalize_public_routes

class PublicFinanceRoutesTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  finalize_public_routes()
  finalize_public_routes()  # idempotency / duplicate route check
 def test_required_public_endpoints(self):
  actual={(r.path,method) for r in app.routes
          for method in getattr(r,"methods",set())}
  wanted={
   (ROOT+"/finance/outgoings/add","POST"),
   (ROOT+"/finance/movements","GET"),
   (ROOT+"/api/business-report.json","GET"),
   (ROOT+"/invoices/new","GET"),
   (ROOT+"/finance/business-cash","GET"),
   (ROOT+"/platforms/mold/daily/add","POST"),
  }
  self.assertFalse(wanted-actual,sorted(wanted-actual))
 def test_no_duplicate_public_finance_route_methods(self):
  relevant=("/finance/","/invoices/","/purchases","/platforms/mold/daily/add","/api/business-report.json")
  entries=[(r.path,method) for r in app.routes for method in getattr(r,"methods",set())
           if any(key in r.path for key in relevant)]
  self.assertEqual(len(entries),len(set(entries)),
                   "Each finance method/path must be mounted just once")

if __name__=="__main__":unittest.main()
