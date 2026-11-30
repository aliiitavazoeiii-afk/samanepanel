"""DIA actual piece cost varies only by stripe single/bundle and navy M.

No source snapshot or stock writes in these tests.
"""
import tempfile,unittest
from pathlib import Path
import daily_sales_service.app
from daily_sales_service.engine import init_db
from daily_sales_service.master_engine import add_master
from daily_sales_service.dia_pack_cost_v1 import physical_piece_cost,physical_pack_cost

class DiaConfirmedCostRulesTest(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.c=init_db(Path(tmp.name)/"dia-rule.sqlite3")
  self.addCleanup(self.c.close)
  self.m={}
  for code,color in (("DI-W-01","راه راه مشکی"),("DI-W-02","سرمه ای"),
                     ("DI-W-03","سفید"),("DI-W-04","مشکی")):
   for size in ("M","L","XL","XXL"):
    ident=add_master(self.c,"شورت زنانه دیا",code,"دیا",size,color,cost=65000)
    self.m[code,size]=dict(self.c.execute("SELECT * FROM master_products WHERE id=?",(ident,)).fetchone())
 def sku(self,code,size):return self.m[code,size]
 def test_single_stripe_is_25k_all_sizes(self):
  for size in ("M","L","XL","XXL"):
   self.assertEqual(physical_piece_cost(self.c,self.sku("DI-W-01",size),1),25000)
 def test_stripe_in_any_multi_pack_is_65k(self):
  for size in ("M","L","XL","XXL"):
   for n in (2,3):
    self.assertEqual(physical_piece_cost(self.c,self.sku("DI-W-01",size),n),65000)
 def test_navy_m_is_25k_in_single_two_three(self):
  for n in (1,2,3):
   self.assertEqual(physical_piece_cost(self.c,self.sku("DI-W-02","M"),n),25000)
 def test_other_navy_sizes_and_non_exception_colors_are_65k(self):
  for code,size in self.m:
   if code=="DI-W-01" or (code=="DI-W-02" and size=="M"):continue
   for n in (1,2,3):
    self.assertEqual(physical_piece_cost(self.c,self.sku(code,size),n),65000)
 def test_real_pack_compositions(self):
  stripe=self.sku("DI-W-01","XL")
  white=self.sku("DI-W-03","XL")
  black=self.sku("DI-W-04","XL")
  navy_m=self.sku("DI-W-02","M")
  self.assertEqual(physical_pack_cost(self.c,[(stripe,1)]),25000)
  self.assertEqual(physical_pack_cost(self.c,[(stripe,1),(white,1)]),130000)
  self.assertEqual(physical_pack_cost(self.c,[(stripe,1),(white,1),(black,1)]),195000)
  self.assertEqual(physical_pack_cost(self.c,[(navy_m,2)]),50000)
  self.assertEqual(physical_pack_cost(self.c,[(navy_m,1),(white,1)]),90000)
 def test_non_dia_prices_unchanged(self):
  ident=add_master(self.c,"قالب","M-TEST","قالب تست",size="کوچک",cost=88000)
  sku=dict(self.c.execute("SELECT * FROM master_products WHERE id=?",(ident,)).fetchone())
  self.assertEqual(physical_piece_cost(self.c,sku,1),88000)
  self.assertEqual(physical_piece_cost(self.c,sku,3),88000)

if __name__=="__main__":unittest.main()
