"""Django-authenticated proxy to the isolated, tested Samanepanel DigiKala engine.

All state remains in the separate sister-sales SQLite volume. The legacy Darma
ERP financial ledger is NOT modified by these transactions.
"""
import base64
import os
import re
import secrets
from urllib import error, parse, request as http_request

from html import unescape

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.views.decorators.http import require_GET


@login_required
@require_GET
def channels(request):
    from .sister_sales_pages_v1 import sales_calendar
    return sales_calendar(request)


def _placeholder(request, title):
    return render(request, "core/sister_sales_channels.html", {"selected": title})


@login_required
@require_GET
def site(request):
    return _placeholder(request, "فروش سایت")


@login_required
@require_GET
def basalam(request):
    return _placeholder(request, "فروش باسلام")


@login_required
@require_GET
def ghaleb(request):
    return _placeholder(request, "فروش قالب")


_ALLOWED = {"", "import", "preview", "commit", "inventory", "cost", "costs/upload",
            "stock/adjust", "settings", "setting", "day/delete", "api/report.json", "api/report.csv",
            "master", "master/add", "master/rename", "master/edit", "master/stock", "master/stock/adjust",
            "master/stock/operations", "master/stock/bulk-adjust", "master/stock/transfer",
            "master/stock/undo", "master/stock/transfer/revise",
            "pricing", "pricing/cost", "pricing/sales", "pricing/digikala", "pricing/digikala/save", "pricing/cost/save", "pricing/sales/save", "pricing/sales/variants/save",
            "catalog", "catalog/map", "catalog/parts/save", "catalog/edit", "catalog/archive", "catalog/archive-bulk", "catalog/restore", "finance", "finance/accounts", "finance/open-invoices", "finance/movements", "finance/sales", "finance/business-cash", "finance/business-cash/operation", "finance/business-cash/cancel", "finance/business-cash/opening", "finance/business-cash/reserve", "finance/business-cash/classify", "finance/receipts/add", "finance/receipts/cancel", "api/sister-finance.json", "api/sales-overview.json", "finance/accounts/add", "finance/parties/add", "finance/movements/add", "finance/movements/cancel", "finance/outgoings/add", "finance/outgoings/cancel", "platforms", "capital-report", "capital-report/component/save", "api/sister-capital.json",
            "platforms/digikala", "platforms/basalam", "platforms/basalam/add", "platforms/basalam/sales", "platforms/basalam/sales/add", "platforms/site", "platforms/site/add", "platforms/site/sales", "platforms/site/sales/add", "platforms/mold", "platforms/mold/add", "platforms/mold/sales", "platforms/mold/sales/add", "platforms/mold/daily/add", "invoices", "invoices/new", "invoices/create", "invoices/origins", "invoices/origins/convert", "invoices/mehr", "invoices/mehr/settle", "invoices/purchases", "invoices/purchases/add", "purchases", "purchases/add", "purchases/payments/add"}
_POST = {"preview", "commit", "day/delete", "cost", "costs/upload", "stock/adjust", "setting",
         "master/add", "master/rename", "master/edit", "master/stock/adjust",
         "master/stock/bulk-adjust", "master/stock/transfer",
         "master/stock/undo", "master/stock/transfer/revise",
         "pricing/cost/save", "pricing/sales/save", "pricing/sales/variants/save", "pricing/digikala/save", "capital-report/component/save", "catalog/map", "catalog/parts/save", "catalog/edit", "catalog/archive", "catalog/archive-bulk", "catalog/restore", "finance/accounts/add", "finance/parties/add", "finance/movements/add", "finance/movements/cancel", "finance/receipts/add", "finance/receipts/cancel", "finance/business-cash/operation", "finance/business-cash/cancel", "finance/business-cash/opening", "finance/business-cash/reserve", "finance/business-cash/classify", "finance/outgoings/add", "finance/outgoings/cancel",
         "platforms/basalam/add", "platforms/basalam/sales/add", "platforms/site/add", "platforms/site/sales/add", "platforms/mold/add", "platforms/mold/sales/add", "platforms/mold/daily/add", "invoices/create", "invoices/origins/convert", "invoices/mehr/settle", "invoices/purchases/add", "purchases/add", "purchases/payments/add"}
_LIMIT = 64 * 1024 * 1024
_ROOT = "/sales/digikala"
_API = "/daily-sales"

# The FastAPI service is a private data/form backend. Django owns the layout.
# Only public GET page links are canonicalized; POST operations keep their
# authenticated /sales/digikala/* proxy endpoints.
_CANONICAL_PAGES = {
    "master": "/settings/products/new/",
    "invoices": "/invoices/",
    "invoices/new": "/invoices/new/",
    "finance/open-invoices": "/finance/open-invoices/",
    "invoices/mehr": "/finance/mehr/",
    "invoices/purchases": "/invoices/purchases/",
    "purchases": "/purchases/",
    "master/stock": "/inventory/stock/",
    "pricing/digikala": "/settings/products/platforms/digikala/pricing/",
    "catalog": "/settings/products/platforms/digikala/",
    "platforms": "/settings/products/platforms/",
    "capital-report": "/report/sister-capital/",
    "finance": "/finance/",
    "finance/accounts": "/finance/accounts/",
    "finance/movements": "/payments/",
    "finance/business-cash": "/finance/business-cash/",
    "finance/sales": "/finance/sales/",
}


def canonical_page_links(body):
    """Keep internal navigation inside the original Django sidebar/layout."""
    for tail, target in sorted(_CANONICAL_PAGES.items(), key=lambda pair: -len(pair[0])):
        original = _ROOT + "/" + tail
        body = re.sub(
            r'(?P<attribute>\b(?:href|action)=")' + re.escape(original) + r'(?=[?"])',
            lambda match: match.group("attribute") + target,
            body,
        )
    return body


def embedded_response(request, upstream_html, tail, status=200):
    """Extract only backend <main> so its standalone html/head/header never render.

    The same original base.html controls the top bar, sidebar, brand, fonts,
    spacing, glass cards and mobile menu. Keep the upstream business forms
    and CSRF protection intact.
    """
    match = re.search(r"<main(?:\s[^>]*)?>(.*?)</main>", upstream_html, flags=re.I | re.S)
    if match is None:
        return HttpResponse("قالب محتوای سرویس فروش معتبر نیست.", status=502)
    # Preserve ONLY the isolated sister product stylesheet from the upstream
    # <head>. The Django proxy previously copied only <main> and silently
    # dropped all .m2-* layout rules, breaking filters, cards and stock tables.
    embedded_page_css = ""
    head = re.search(r"<head\b[^>]*>(.*?)</head>", upstream_html, flags=re.I | re.S)
    if head:
        for css in re.findall(r"<style\b[^>]*>(.*?)</style>", head.group(1), flags=re.I | re.S):
            if css.lstrip().startswith(".m2-shell") and len(css) <= 30000:
                embedded_page_css = css
                break
    page_body = match.group(1)
    if embedded_page_css:
        # app.page adds a generic hero in addition to the master view title.
        # Remove that redundant wrapper only on the new styled pages.
        page_body = re.sub(
            r'^\s*<div class="hero">\s*<div>.*?</div>\s*</div>',
            "",
            page_body,
            count=1,
            flags=re.I | re.S,
        )
    body = canonical_page_links(add_csrf(request, page_body))
    title_match = re.search(r"<h1[^>]*>(.*?)</h1>", body, flags=re.I | re.S)
    title = unescape(re.sub(r"<[^>]*>", "", title_match.group(1))).strip() if title_match else "مدیریت محصولات و فروش"
    section = (
        "finance" if tail.startswith("finance")
        else "stock" if tail.startswith("master/stock")
        else "catalog" if tail.startswith(("catalog","platforms"))
        else "pricing" if tail.startswith("pricing")
        else "master" if tail.startswith("master")
        else "sales"
    )
    return render(
        request,
        "core/sister_sales_embedded.html",
        {"embedded_html": body, "embedded_title": title,
         "embedded_page_css": embedded_page_css, "section": section},
        status=status,
    )


def public_redirect_location(location):
    """Map trusted internal 303 pages to their proper original-panel URLs."""
    if not location.startswith(_API + "/"):
        return None
    pieces = parse.urlsplit(location)
    tail = pieces.path[len(_API) + 1:]
    target = _CANONICAL_PAGES.get(tail, _ROOT + "/" + tail)
    if re.fullmatch(r"invoices/\d+", tail):
        target = "/" + tail + "/"
    return target + ("?" + pieces.query if pieces.query else "")



class NoRedirect(http_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def multipart_body(request):
    boundary = "sb" + secrets.token_hex(16)
    chunks, total = [], 0

    def write(blob):
        nonlocal total
        total += len(blob)
        if total > _LIMIT:
            raise ValueError("حجم فایل‌های اکسل بیش از حد مجاز است.")
        chunks.append(blob)

    for name, values in request.POST.lists():
        if name == "csrfmiddlewaretoken":
            continue
        clean = name.replace('"', "_").replace("\r", "").replace("\n", "")
        for value in values:
            write(('--' + boundary + '\r\nContent-Disposition: form-data; name="' +
                   clean + '"\r\n\r\n').encode("utf-8"))
            write(value.encode("utf-8"))
            write(b"\r\n")
    for name, uploads in request.FILES.lists():
        clean = name.replace('"', "_").replace("\r", "").replace("\n", "")
        for uploaded in uploads:
            filename = os.path.basename(uploaded.name).replace('"', "_").replace("\r", "").replace("\n", "")
            content_type = (uploaded.content_type or "application/octet-stream").split(";")[0]
            if not re.fullmatch(r"[\w.+/-]+", content_type):
                content_type = "application/octet-stream"
            write(('--' + boundary + '\r\nContent-Disposition: form-data; name="' +
                   clean + '"; filename="' + filename + '"\r\nContent-Type: ' +
                   content_type + '\r\n\r\n').encode("utf-8"))
            for block in uploaded.chunks():
                write(block)
            write(b"\r\n")
    write(('--' + boundary + '--\r\n').encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=" + boundary


def add_csrf(request, html):
    from html import escape
    csrf = escape(get_token(request), quote=True)

    def substitute(match):
        tag = match.group(0)
        if re.search(r"\bmethod=['\"]?post\b", tag, flags=re.I):
            return tag + '<input type="hidden" name="csrfmiddlewaretoken" value="' + csrf + '">'
        return tag
    return re.sub(r"<form\b[^>]*>", substitute, html, flags=re.I)


@login_required
def invoice_proxy(request, invoice_id, action=""):
    if action and action not in ("dispatch", "receipt", "edit", "date", "cancel", "origin", "origin-home"):
        return HttpResponse("مسیر نامعتبر است.", status=404)
    return digikala_proxy(request, "invoices/" + str(invoice_id) + ("/" + action if action else ""))


def invoice_receipt_edit_proxy(request, invoice_id, receipt_id):
    return digikala_proxy(request, "invoices/"+str(invoice_id)+"/receipts/"+str(receipt_id)+"/edit")


def invoice_receipt_delete_proxy(request, invoice_id, receipt_id):
    """Forward authenticated, CSRF-protected invoice receipt deletion."""
    return digikala_proxy(request, "invoices/"+str(invoice_id)+"/receipts/"+str(receipt_id)+"/delete")


@login_required
def digikala_proxy(request, tail=""):
    if tail not in _ALLOWED and not re.fullmatch(r"invoices/\d+(?:/(?:dispatch|receipt|edit|date|cancel|origin|origin-home|receipts/\d+/(?:edit|delete)))?",tail):
        return HttpResponse("مسیر نامعتبر است.", status=404)
    if request.method not in ("GET", "POST"):
        return HttpResponse("متد غیرمجاز است.", status=405)
    if request.method == "POST" and tail not in _POST and not re.fullmatch(r"invoices/\d+/(?:dispatch|receipt|edit|date|cancel|origin-home|receipts/\d+/(?:edit|delete))",tail):
        return HttpResponse("متد غیرمجاز است.", status=405)
    password = os.getenv("SALES_ADMIN_PASSWORD", "")
    if len(password) < 16:
        return HttpResponse("سرویس فروش دیجی‌کالا پیکربندی نشده است.", status=503)

    url = "http://sister-digikala:8018" + _API + "/" + tail
    if request.method == "GET" and request.META.get("QUERY_STRING"):
        url += "?" + request.META["QUERY_STRING"]
    headers = {"Authorization": "Basic " + base64.b64encode(("bridge:" + password).encode()).decode(),
               "Accept-Encoding": "identity"}
    data = None
    if request.method == "POST":
        if request.FILES or (request.content_type or "").startswith("multipart/form-data"):
            try:
                data, content_type = multipart_body(request)
            except ValueError as exc:
                return HttpResponse(str(exc), status=413)
        else:
            fields = [(k, v) for k, values in request.POST.lists() for v in values
                      if k != "csrfmiddlewaretoken"]
            data, content_type = parse.urlencode(fields).encode(), "application/x-www-form-urlencoded"
        if len(data) > _LIMIT:
            return HttpResponse("حجم درخواست بیش از حد مجاز است.", status=413)
        headers["Content-Type"] = content_type

    outbound = http_request.Request(url, data=data, headers=headers, method=request.method)
    try:
        upstream = http_request.build_opener(NoRedirect).open(outbound, timeout=50)
    except error.HTTPError as exc:
        upstream = exc
    except (OSError, error.URLError):
        return HttpResponse("سرویس دیجی‌کالا پاسخ نمی‌دهد. وضعیت کانتینر را بررسی کن.", status=503)

    with upstream:
        status = upstream.status
        raw = upstream.read(_LIMIT + 1)
        mime = upstream.headers.get("Content-Type", "text/plain")
        location = upstream.headers.get("Location", "")
        disposition = upstream.headers.get("Content-Disposition", "")
    if len(raw) > _LIMIT:
        return HttpResponse("پاسخ بیش از حد بزرگ است.", status=502)
    if 300 <= status < 400:
        safe_location = public_redirect_location(location)
        if safe_location is None:
            return HttpResponse("مسیر انتقال نامعتبر است.", status=502)
        res = HttpResponse(status=status)
        res["Location"] = safe_location
        return res
    if "text/html" in mime:
        html = raw.decode("utf-8", errors="replace").replace(_API, _ROOT)
        res = embedded_response(request, html, tail, status=status)
    else:
        res = HttpResponse(raw, status=status, content_type=mime)
        if disposition and "\n" not in disposition and "\r" not in disposition:
            res["Content-Disposition"] = disposition
    res["Cache-Control"] = "private, no-store"
    return res
