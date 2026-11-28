"""Regression tests for four and only four DIA dated SKU price/cost changes."""
import tempfile
import unittest
from pathlib import Path
from daily_sales_service.engine import init_db
from daily_sales_service.master_engine import add_master,_daily_digikala_price,now
from daily_sales_service.effective_costs import dated_cost
from daily_sales_service.dia_target_price_5_azar import plan,apply,verify,EFFECTIVE
from daily_sales_service.engine import ImportErrorDetail

class DiaTargetPriceTests(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory()
  self.addCleanup(temp.cleanup)
  self.db=init_db(Path(temp.name)/"price.sqlite3")
  self.addCleanup(self.db.close)
  self.masters={}
  for code,color in (("DI-W-01","راه راه مشکی"),
                     ("DI-W-02","سرمه ای"),
                     ("DI-W-03","سفید")):
   for size in ("M","L","XL","XXL"):
    mid=add_master(self.db,"شورت زنانه دیا",code,color,size,color,180000,65000)
    self.masters[(code,size)]=mid
  self.variants={}
  for idx,(code,size) in enumerate([
      ("DI-W-01","M"),("DI-W-01","L"),("DI-W-01","XL"),
      ("DI-W-02","M"),("DI-W-02","L"),("DI-W-01","XXL"),
      ("DI-W-03","M")],1):
    vid=99500000+idx
    mid=self.masters[(code,size)]
    self.db.execute("""INSERT INTO products
       (variant_id,product_id,category,title,title_key,active,
        list_price_rial,promotion_price_rial,seller_stock,digikala_stock,
        reserved,cost_toman,seeded_at,master_id,sale_price_toman)
        VALUES (?,?,?,?,?,1,1800000,1800000,0,0,0,65000,?,?,?)""",
        (vid,999,"شورت زنانه دیا",code+"-"+size,code+"-"+size,now(),mid,180000))
    self.db.execute("INSERT INTO dk_variant_parts(variant_id,position,master_id) VALUES(?,?,?)",(vid,1,mid))
    self.variants[(code,size)]=vid
  bundle=99509999
  mid=self.masters[("DI-W-01","M")]
  self.db.execute("""INSERT INTO products
       (variant_id,product_id,category,title,title_key,active,
        list_price_rial,promotion_price_rial,seller_stock,digikala_stock,
        reserved,seeded_at,master_id,sale_price_toman)
        VALUES (?,?,?,?,?,1,3000000,3000000,0,0,0,?,?,300000)""",
        (bundle,999,"شورت زنانه دیا","DIA 24 combo","dia 24 combo",now(),mid))
  self.db.execute("INSERT INTO dk_variant_parts VALUES(?,?,?)",(bundle,1,mid))
  self.db.execute("INSERT INTO dk_variant_parts VALUES(?,?,?)",
                  (bundle,2,self.masters[("DI-W-02","M")]))
  self.bundle=bundle
  self.initial_master=[tuple(x) for x in self.db.execute(
    "SELECT id,seller_stock,digikala_stock FROM master_products ORDER BY id")]
  self.initial_sales=self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]

 def get_price(self,vid,day):
  row=dict(self.db.execute("SELECT * FROM products WHERE variant_id=?",(vid,)).fetchone())
  master=dict(self.db.execute("SELECT * FROM master_products WHERE id=?",(row["master_id"],)).fetchone())
  return _daily_digikala_price(self.db,row,master,day)[0]

 def test_four_exact_skus_5_azar_only(self):
  master,variants=plan(self.db)
  self.assertEqual(len(master),4)
  self.assertEqual(len(variants),4)
  for mid,sku in master.items():
   self.assertEqual(dated_cost(self.db,sku,"2026-11-25"),65000)
  self.assertEqual(self.get_price(self.bundle,EFFECTIVE),300000)
  apply(self.db)
  verify(self.db)
  for mid,sku in master.items():
   self.assertEqual(dated_cost(self.db,sku,"2026-11-25"),65000)
   self.assertEqual(dated_cost(self.db,sku,EFFECTIVE),25000)
  for vid,_,_,_,_ in variants:
   self.assertEqual(self.get_price(vid,"2026-11-25"),180000)
   self.assertEqual(self.get_price(vid,EFFECTIVE),130000)
  self.assertEqual(self.get_price(self.bundle,EFFECTIVE),300000)
  self.assertEqual(self.get_price(self.variants[("DI-W-01","XXL")],EFFECTIVE),180000)
  self.assertEqual(self.get_price(self.variants[("DI-W-02","L")],EFFECTIVE),180000)
  self.assertEqual(self.get_price(self.variants[("DI-W-03","M")],EFFECTIVE),180000)
  self.assertEqual(dated_cost(self.db,dict(self.db.execute(
    "SELECT * FROM master_products WHERE id=?",(self.masters[("DI-W-01","XXL")],)).fetchone()),EFFECTIVE),65000)
  self.assertEqual(self.initial_master,[tuple(x) for x in self.db.execute(
    "SELECT id,seller_stock,digikala_stock FROM master_products ORDER BY id")])
  self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sales").fetchone()[0],self.initial_sales)
  with self.assertRaises(ImportErrorDetail):apply(self.db)

if __name__=="__main__":
 unittest.main()
