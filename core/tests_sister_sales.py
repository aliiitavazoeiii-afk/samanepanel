from types import SimpleNamespace
from unittest.mock import patch
import io
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from . import sister_sales

# The production runtime runs collectstatic before serving requests, whereas
# a standalone SimpleTestCase deliberately does not create a staticfiles manifest.
# Use the non-manifest storage backend ONLY for test rendering so we verify
# channel routes and HTML without depending on a built asset manifest.
@override_settings(STORAGES={
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class SalesChannelRoutesTest(SimpleTestCase):
    def test_sales_path_is_channels_and_all_four_named(self):
        self.assertEqual(reverse("sale_start"), "/sales/")
        self.assertEqual(resolve("/sales/").url_name, "sale_start")
        for route in ("sister_sales_digikala", "sister_sales_site",
                      "sister_sales_basalam", "sister_sales_ghaleb"):
            self.assertTrue(reverse(route).startswith("/sales/"))

    def test_authenticated_cards_without_old_brand_seed(self):
        request = RequestFactory().get("/sales/")
        request.user = SimpleNamespace(is_authenticated=True)
        response = sister_sales.channels(request)
        text = response.content.decode("utf-8")
        for word in ("فروش دیجی‌کالا", "فروش سایت", "فروش باسلام", "فروش قالب"):
            self.assertIn(word, text)
        self.assertEqual(response.status_code, 200)

    def test_definitions_routes_and_five_categories(self):
        self.assertEqual(reverse("settings_products"), "/settings/products/")
        self.assertEqual(reverse("settings_product_new"), "/settings/products/new/")
        self.assertEqual(reverse("sister_product_digikala"), "/settings/products/digikala/")
        self.assertEqual(reverse("inventory_stock"), "/inventory/stock/")
        self.assertEqual(resolve("/inventory/stock/").func, sister_sales.digikala_proxy)
        from . import sister_master
        request = RequestFactory().get("/settings/products/")
        request.user = SimpleNamespace(is_authenticated=True)
        response = sister_master.products(request)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        for category in ("زیرپوش دارما", "شورت زنانه دارما",
                         "شورت زنانه دیا", "بادیگارد", "قالب"):
            self.assertIn(category, html)
        self.assertIn("پلتفرم‌ها", html)

    def test_sister_pricing_and_inventory_operations_routes(self):
        self.assertEqual(reverse("sister_product_pricing"), "/settings/products/pricing/")
        self.assertEqual(reverse("inventory_operations"), "/inventory/operations/")
        self.assertEqual(resolve("/settings/products/pricing/").func, sister_sales.digikala_proxy)
        self.assertEqual(resolve("/inventory/operations/").func, sister_sales.digikala_proxy)

    def test_platforms_and_capital_routes(self):
        self.assertEqual(reverse("sister_product_platforms"), "/settings/products/platforms/")
        self.assertEqual(reverse("sister_product_platforms_digikala"), "/settings/products/platforms/digikala/")
        self.assertEqual(reverse("sister_capital_report"), "/report/sister-capital/")
        for url in ("/settings/products/platforms/", "/settings/products/platforms/digikala/",
                    "/report/sister-capital/", "/sales/digikala/platforms/site",
                    "/sales/site/", "/sales/basalam/", "/sales/ghaleb/"):
            self.assertEqual(resolve(url).func, sister_sales.digikala_proxy)
        self.assertEqual(
            sister_sales.public_redirect_location("/daily-sales/platforms"),
            "/settings/products/platforms/",
        )
        self.assertEqual(
            sister_sales.public_redirect_location("/daily-sales/capital-report"),
            "/report/sister-capital/",
        )

    def test_old_report_redirects_into_one_comprehensive_report(self):
        from .sister_sales_pages_v1 import sales_report
        req = RequestFactory().get("/report/sales/?jy=1405&jm=8&channel=digikala")
        req.user = SimpleNamespace(is_authenticated=True)
        response = sales_report(req)
        self.assertEqual(response.status_code,302)
        self.assertTrue(response.url.startswith("/finance/sales/?"))
        from urllib.parse import parse_qs, urlsplit
        q=parse_qs(urlsplit(response.url).query)
        self.assertEqual(q["start"],["2026-10-23"])
        self.assertEqual(q["end"],["2026-11-21"])
        self.assertEqual(q["channel"],["digikala"])
        req_all=RequestFactory().get("/report/sales/")
        req_all.user=SimpleNamespace(is_authenticated=True)
        self.assertEqual(sales_report(req_all).url,"/finance/sales/")

    def test_isolated_finance_normal_routes_and_audited_forms(self):
        for name,expected in (
            ("finance","/finance/"),
            ("finance_accounts","/finance/accounts/"),
            ("payments","/payments/"),
            ("sister_finance_sales","/finance/sales/"),
        ):
            self.assertEqual(reverse(name),expected)
            self.assertEqual(resolve(expected).func,sister_sales.digikala_proxy)
            self.assertEqual(self.client.get(expected).status_code,302)
        for name in ("legacy_finance","legacy_finance_accounts","legacy_payments"):
            self.assertNotEqual(resolve(reverse(name)).func,sister_sales.digikala_proxy)
        for route in ("finance","finance/accounts","finance/movements",
                      "finance/sales","api/sister-finance.json"):
            self.assertIn(route,sister_sales._ALLOWED)
        for route in ("finance/accounts/add","finance/parties/add",
                      "finance/movements/add","finance/movements/cancel"):
            self.assertIn(route,sister_sales._POST)
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/finance"),
                         "/finance/")
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/finance/accounts"),
                         "/finance/accounts/")
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/finance/movements?section=receipt"),
                         "/payments/?section=receipt")
        request=RequestFactory().get("/payments/")
        request.user=SimpleNamespace(is_authenticated=True)
        markup=('<html><head><style>.m2-shell{max-width:1200px}</style></head><body><main>'
                '<div class="m2-shell"><h1>دریافتی‌ها</h1>'
                '<form method="post" action="/sales/digikala/finance/movements/add"><input name="amount"></form>'
                '<a href="/sales/digikala/finance/accounts">حساب‌ها</a>'
                '</div></main></body></html>')
        html=sister_sales.embedded_response(request,markup,"finance/movements").content.decode()
        self.assertIn('name="csrfmiddlewaretoken"',html)
        self.assertIn('href="/finance/accounts/"',html)
        self.assertIn('action="/sales/digikala/finance/movements/add"',html)
        self.assertIn("دریافتی‌ها",html)

    def test_customer_invoice_urls_are_authenticated_and_protected(self):
        for route,expected in (
            ("sister_invoices","/invoices/"),
            ("sister_invoice_new","/invoices/new/"),
            ("sister_invoice_mehr","/invoices/mehr/"),
            ("sister_invoice_purchases","/invoices/purchases/"),
        ):
            self.assertEqual(reverse(route),expected)
            self.assertEqual(resolve(expected).func,sister_sales.digikala_proxy)
            self.assertEqual(self.client.get(expected).status_code,302)
        self.assertEqual(resolve("/invoices/15/").func,sister_sales.invoice_proxy)
        self.assertEqual(resolve("/invoices/15/receipt/").func,sister_sales.invoice_proxy)
        self.assertEqual(self.client.get("/invoices/15/").status_code,302)
        self.assertEqual(self.client.post("/invoices/15/receipt/").status_code,302)
        self.assertIn("invoices/mehr/settle",sister_sales._POST)
        self.assertIn("invoices/purchases/add",sister_sales._POST)
        self.assertIn("invoices/create",sister_sales._POST)
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/invoices/15"),
                         "/invoices/15/")

    def test_invoice_edit_void_and_receipt_correction_routes_are_authenticated(self):
        self.assertEqual(reverse("sister_invoice_action",kwargs={"invoice_id":15,"action":"edit"}),"/invoices/15/edit/")
        self.assertEqual(resolve("/invoices/15/edit/").func,sister_sales.invoice_proxy)
        self.assertEqual(resolve("/invoices/15/origin/").func,sister_sales.invoice_proxy)
        self.assertEqual(sister_sales.invoice_proxy.__name__,"invoice_proxy")
        self.assertEqual(resolve("/invoices/15/cancel/").func,sister_sales.invoice_proxy)
        self.assertEqual(resolve("/invoices/15/receipts/3/edit/").func,sister_sales.invoice_receipt_edit_proxy)
        for url in ("/invoices/15/edit/","/invoices/15/cancel/","/invoices/15/receipts/3/edit/"):
            self.assertEqual(self.client.get(url).status_code,302)
            self.assertEqual(self.client.post(url).status_code,302)
        self.assertEqual(sister_sales.invoice_proxy.__name__,"invoice_proxy")

    def test_invoice_receipt_delete_is_proxied_and_csrf_protected(self):
        url="/invoices/15/receipts/3/delete/"
        self.assertEqual(resolve(url).func,sister_sales.invoice_receipt_delete_proxy)
        self.assertEqual(reverse("sister_invoice_receipt_delete",
                         kwargs={"invoice_id":15,"receipt_id":3}),url)
        self.assertEqual(self.client.post(url).status_code,302)
        tail="invoices/15/receipts/3/delete"
        # Django's canonical relative action must reach this guarded proxy.
        req=RequestFactory().post("/sales/digikala/"+tail)
        req.user=SimpleNamespace(is_authenticated=True)
        with patch.dict("os.environ", {"SALES_ADMIN_PASSWORD":"test-only-secret-long-enough"}):
            with patch("core.sister_sales.http_request.build_opener") as opener:
                class Reply:
                    status=303
                    headers={"Location":"/daily-sales/invoices/15"}
                    def __enter__(self):return self
                    def __exit__(self,*args):return False
                    def read(self,n):return b""
                opener.return_value.open.return_value=Reply()
                response=sister_sales.digikala_proxy(req,tail)
                self.assertEqual(response.status_code,303)
                self.assertEqual(response["Location"],"/invoices/15/")
                forwarded=opener.return_value.open.call_args.args[0]
                self.assertEqual(forwarded.get_method(),"POST")
                self.assertIn("/daily-sales/"+tail,forwarded.full_url)
        self.assertEqual(sister_sales.public_redirect_location(
            "/daily-sales/invoices/15"),"/invoices/15/")

    def test_factory_origin_correction_route_requires_auth_and_post_allowlist(self):
        self.assertEqual(reverse("sister_invoice_origins"),"/invoices/origins/")
        self.assertEqual(resolve("/invoices/origins/").func,sister_sales.digikala_proxy)
        self.assertEqual(self.client.get("/invoices/origins/").status_code,302)
        self.assertIn("invoices/origins",sister_sales._ALLOWED)
        self.assertIn("invoices/origins/convert",sister_sales._ALLOWED)
        self.assertIn("invoices/origins/convert",sister_sales._POST)

    def test_new_purchasing_replaces_old_takvin_menu_but_preserves_old_route(self):
        from django.template.loader import get_template
        raw=get_template("base.html").template.source
        self.assertIn('title="خرید کالا"',raw)
        self.assertNotIn('title="خرید تکوین"',raw)
        self.assertEqual(resolve("/takvin/").url_name,"takvin")
        self.assertEqual(resolve("/purchases/").url_name,"sister_purchases")

    def test_mehr_finance_detail_route_is_protected_and_has_legacy_bookmark(self):
        self.assertEqual(reverse("sister_finance_mehr"),"/finance/mehr/")
        self.assertEqual(resolve("/finance/mehr/").func,sister_sales.digikala_proxy)
        self.assertEqual(resolve("/invoices/mehr/").func,sister_sales.digikala_proxy)
        self.assertEqual(self.client.get("/finance/mehr/").status_code,302)
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/invoices/mehr"),"/finance/mehr/")

    def test_supplier_purchasing_routes_are_authenticated_and_csrf_protected(self):
        self.assertEqual(reverse("sister_purchases"),"/purchases/")
        self.assertEqual(resolve("/purchases/").func,sister_sales.digikala_proxy)
        self.assertEqual(self.client.get("/purchases/").status_code,302)
        for route in ("purchases","purchases/add","purchases/payments/add"):
            self.assertIn(route,sister_sales._ALLOWED)
        for route in ("purchases/add","purchases/payments/add"):
            self.assertIn(route,sister_sales._POST)
            self.assertEqual(self.client.post("/sales/digikala/"+route).status_code,302)
        self.assertEqual(sister_sales.public_redirect_location("/daily-sales/purchases"),"/purchases/")

    def test_master_proxy_requires_auth(self):
        for url in ("/settings/products/new/", "/settings/products/digikala/",
                    "/settings/products/platforms/", "/report/sister-capital/",
                    "/settings/products/pricing/", "/inventory/stock/",
                    "/inventory/operations/", "/sales/digikala/master/add"):
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_proxy_requires_auth(self):
        response = self.client.get("/sales/digikala/")
        self.assertEqual(response.status_code,302)

    def test_digikala_manual_pack_save_is_auth_only_and_csrf_scoped(self):
        self.assertIn("catalog/parts/save",sister_sales._ALLOWED)
        self.assertIn("catalog/parts/save",sister_sales._POST)
        self.assertEqual(
            self.client.post("/sales/digikala/catalog/parts/save").status_code,302
        )
        req=RequestFactory().get("/settings/products/platforms/digikala/")
        req.user=SimpleNamespace(is_authenticated=True)
        form='<form method="post" action="/sales/digikala/catalog/parts/save"><select name="part_id"></select></form>'
        out=sister_sales.add_csrf(req,form)
        self.assertIn('name="csrfmiddlewaretoken"',out)
        self.assertIn('action="/sales/digikala/catalog/parts/save"',out)

    def test_digikala_catalog_row_edit_archive_restore_are_csrf_protected(self):
        for route in ("catalog/edit", "catalog/archive", "catalog/restore"):
            self.assertIn(route,sister_sales._ALLOWED)
            self.assertIn(route,sister_sales._POST)
            self.assertEqual(self.client.post("/sales/digikala/"+route).status_code,302)
            req=RequestFactory().get("/settings/products/platforms/digikala/")
            req.user=SimpleNamespace(is_authenticated=True)
            form='<form method="post" action="/sales/digikala/'+route+'"><button>ok</button></form>'
            html=sister_sales.add_csrf(req,form)
            self.assertIn('name="csrfmiddlewaretoken"',html)

    def test_delete_daily_report_route_has_auth_and_csrf(self):
        self.assertIn("day/delete",sister_sales._ALLOWED)
        self.assertIn("day/delete",sister_sales._POST)
        self.assertEqual(self.client.post("/sales/digikala/day/delete").status_code,302)
        req=RequestFactory().get("/sales/digikala/")
        req.user=SimpleNamespace(is_authenticated=True)
        form='<form method="post" action="/sales/digikala/day/delete"><button>حذف</button></form>'
        rendered=sister_sales.add_csrf(req,form)
        self.assertIn('name="csrfmiddlewaretoken"',rendered)
        self.assertIn('action="/sales/digikala/day/delete"',rendered)

    def test_digikala_pricing_bulk_archive_and_extra_assets_routes(self):
        self.assertEqual(reverse("sister_digikala_pricing"),
                         "/settings/products/platforms/digikala/pricing/")
        self.assertEqual(resolve("/settings/products/platforms/digikala/pricing/").func,
                         sister_sales.digikala_proxy)
        self.assertEqual(self.client.get("/settings/products/platforms/digikala/pricing/").status_code,302)
        self.assertEqual(sister_sales.public_redirect_location(
            "/daily-sales/pricing/digikala?category=bodyguard"),
            "/settings/products/platforms/digikala/pricing/?category=bodyguard")
        for route in ("pricing/digikala/save","catalog/archive-bulk",
                      "capital-report/component/save"):
            self.assertIn(route,sister_sales._ALLOWED)
            self.assertIn(route,sister_sales._POST)
            self.assertEqual(self.client.post("/sales/digikala/"+route).status_code,302)
        req=RequestFactory().get("/settings/products/platforms/digikala/")
        req.user=SimpleNamespace(is_authenticated=True)
        for route in ("catalog/archive-bulk","pricing/digikala/save",
                      "capital-report/component/save"):
            html=sister_sales.add_csrf(req,
                 '<form method="post" action="/sales/digikala/'+route+'">'
                 '<button>ذخیره</button></form>')
            self.assertIn('name="csrfmiddlewaretoken"',html)

    def test_post_form_has_csrf_token(self):
        request = RequestFactory().get("/sales/digikala/")
        html = sister_sales.add_csrf(request,'<form action="/x" method="post"><button>ok</button></form>')
        self.assertIn('name="csrfmiddlewaretoken"',html)

    def test_embedded_definition_uses_native_panel_without_second_html_shell(self):
        request = RequestFactory().get("/settings/products/new/")
        request.user = SimpleNamespace(is_authenticated=True)
        upstream = ('<!doctype html><html><head><title>پنل دوم</title></head>'
                    '<body><header>OLD STANDALONE HEADER</header><main>'
                    '<div class="hero"><div><h1>تعریف محصولات اصلی</h1></div></div>'
                    '<div class="panel"><form method="post" action="/sales/digikala/master/add">'
                    '<input name="code"><button>ثبت محصول</button></form></div>'
                    '<a href="/sales/digikala/catalog">محصولات دیجی‌کالا</a>'
                    '<form action="/sales/digikala/master" method="get"><input name="q"></form>'
                    '</main><footer>OLD FOOTER</footer></body></html>')
        result = sister_sales.embedded_response(request, upstream, "master")
        html = result.content.decode("utf-8")
        self.assertEqual(result.status_code, 200)
        self.assertIn('class="erp-sidebar"', html)
        self.assertIn('class="erp-main"', html)
        self.assertIn('DARMA General', html)
        self.assertIn('تعریف محصولات اصلی', html)
        self.assertIn('action="/sales/digikala/master/add"', html)
        self.assertIn('action="/settings/products/new/"', html)
        self.assertIn('href="/settings/products/platforms/digikala/"', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertNotIn("OLD STANDALONE HEADER", html)
        self.assertNotIn("OLD FOOTER", html)
        self.assertEqual(html.count("<html "), 1)
        self.assertEqual(html.count("</html>"), 1)

    def test_master_css_survives_embedded_proxy_and_extra_title_is_removed(self):
        request = RequestFactory().get("/inventory/stock/")
        request.user = SimpleNamespace(is_authenticated=True)
        upstream = (
            '<!doctype html><html><head>'
            '<style>body{background:red}</style>'
            '<style>.m2-shell{max-width:1500px}.m2-filters form{display:grid}'
            '.m2-table-scroll{overflow:auto}.m2-table th{position:sticky}</style>'
            '</head><body><header>OLD HEADER</header><main>'
            '<div class="hero"><div><h1>موجودی کالا</h1><p></p></div></div>'
            '<div class="m2-shell"><h1>موجودی کالا</h1>'
            '<div class="m2-filters"><form method="get"></form></div>'
            '<div class="m2-table-scroll"><table class="m2-table">'
            '<thead><tr><th>رنگ / مدل</th><th>L</th></tr></thead>'
            '<tbody><tr><th>مشکی</th><td>10</td></tr></tbody></table></div></div>'
            '</main><footer>OLD FOOTER</footer></body></html>'
        )
        response = sister_sales.embedded_response(request, upstream, "master/stock")
        html = response.content.decode("utf-8")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="sister-product-layout-v2"', html)
        self.assertIn('.m2-filters form{display:grid}', html)
        self.assertIn('.m2-table-scroll{overflow:auto}', html)
        self.assertNotIn('body{background:red}', html)
        self.assertEqual(html.count("<h1>موجودی کالا</h1>"), 1)
        self.assertIn('class="erp-sidebar"', html)
        self.assertIn('class="m2-table"', html)

    def test_canonical_get_redirects_but_not_post_endpoints(self):
        self.assertEqual(
            sister_sales.public_redirect_location("/daily-sales/master?category=%D9%82%D8%A7%D9%84%D8%A8"),
            "/settings/products/new/?category=%D9%82%D8%A7%D9%84%D8%A8",
        )
        self.assertEqual(
            sister_sales.public_redirect_location("/daily-sales/master/stock"),
            "/inventory/stock/",
        )
        self.assertIsNone(sister_sales.public_redirect_location("https://untrusted.example/x"))
        html = sister_sales.canonical_page_links(
            '<a href="/sales/digikala/master?category=x">test</a>'
            '<form action="/sales/digikala/master/edit" method="post"></form>'
        )
        self.assertIn('href="/settings/products/new/?category=x"', html)
        self.assertIn('action="/sales/digikala/master/edit"', html)

    def test_authenticated_proxy_embeds_backend_page_in_native_shell(self):
        class FakeUpstream(io.BytesIO):
            status = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}
        markup = (b'<html><head></head><body><header>OTHER UI</header><main>'
                  b'<div class="hero"><div><h1>Products</h1></div></div>'
                  b'<div class="panel">OK</div></main></body></html>')
        request = RequestFactory().get("/settings/products/new/")
        request.user = SimpleNamespace(is_authenticated=True)
        opener = SimpleNamespace(open=lambda *args, **kwargs: FakeUpstream(markup))
        with patch.dict(sister_sales.os.environ, {"SALES_ADMIN_PASSWORD": "x"*32}), \
             patch.object(sister_sales.http_request, "build_opener", return_value=opener):
            response = sister_sales.digikala_proxy(request, tail="master")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('class="erp-sidebar"', html)
        self.assertIn("Products", html)
        self.assertNotIn("OTHER UI", html)

    def test_multipart_preserves_uploaded_xlsx(self):
        upload=SimpleUploadedFile("sample.xlsx",b"example-bytes",content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        request=RequestFactory().post("/sales/digikala/preview",{"sale_date":"2026-10-31","files":upload})
        payload,mime=sister_sales.multipart_body(request)
        self.assertIn(b"example-bytes",payload)
        self.assertIn(b"sample.xlsx",payload)
        self.assertTrue(mime.startswith("multipart/form-data"))
