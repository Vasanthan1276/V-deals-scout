"""Read a fixed list of public SG product pages. Missing evidence is a failed check."""

from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPException
import json
import os
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser


_AGENT = "VVDealsScout/1.0"
_HOSTS = {"Lazada Singapore": "www.lazada.sg", "Challenger": "online.challenger.sg"}
_DYNAMIC_SKUS = {
    "3142929346_SGAMZ-21907059848": "https://www.lazada.sg/products/-i3142929346-s21907059848.html",
    "2760175870_SGAMZ-18766679114": "https://www.lazada.sg/products/-i2760175870-s18766679114.html",
}
_AMOUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?(?![0-9.,])"
_MONEY = rf"S?\$\s*({_AMOUNT})"
_BLOCKED = re.compile(
    r"verify (?:you are|that you are|you're) human|slide to verify|"
    r"access denied|unusual traffic|security verification|"
    r"product (?:has been removed|is no longer available)|"
    r"page (?:does not exist|not found)|complete the captcha", re.I
)


class _DirectOnly(HTTPRedirectHandler):
    # A substitute product or sign-in page is not a valid continuation.
    def redirect_request(self, *args):
        return None


def _read(url, limit):
    request = Request(url, headers={"User-Agent": _AGENT, "Accept-Language": "en-SG,en"})
    with build_opener(_DirectOnly()).open(request, timeout=10) as response:
        body = response.read(limit + 1)
        if response.status != 200 or len(body) > limit:
            raise ValueError("Page incomplete")
        return body.decode("utf-8-sig", errors="replace")


@lru_cache(maxsize=2)
def _rules(host):
    policy = RobotFileParser()
    try:
        body = _read(f"https://{host}/robots.txt", 512 * 1024)
        if "<html" in body.lower() or _BLOCKED.search(body):
            return None
    except HTTPError as exc:
        if exc.code != 404:
            return None
        body = ""
    except (OSError, HTTPException, ValueError):
        return None
    policy.parse(body.splitlines())
    return policy


def _money(raw):
    value = str(raw).strip()
    if len(value) > 14 or not re.fullmatch(_AMOUNT, value):
        raise ValueError("Ambiguous price")
    return float(value.replace(",", ""))


class _Page(HTMLParser):
    """Keep storefront text and public schema.org data separate from scripts."""

    def __init__(self):
        super().__init__()
        self.text = []
        self.data = []
        self.skip = None
        self.ld = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in ("script", "style", "template", "noscript", "svg"):
            self.skip = tag
            if tag == "script" and dict(attrs).get("type") == "application/ld+json":
                self.ld = []

    def handle_endtag(self, tag):
        if tag != self.skip:
            return
        self.skip = None
        if self.ld is not None:
            try:
                self.data.append(json.loads("".join(self.ld)))
            except (ValueError, RecursionError):
                pass
            self.ld = None

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        elif not self.skip:
            self.text.append(data)


def _many(value):
    return value if isinstance(value, list) else [value]


def _offers(data, sku):
    """Use individual SG offers with a matching SKU, never an aggregate minimum."""
    for obj in _many(data):
        if not isinstance(obj, dict):
            continue
        for field in ("@graph", "hasVariant", "mainEntity"):
            if field in obj:
                yield from _offers(obj[field], sku)
        if "Product" not in _many(obj.get("@type")):
            continue
        offers = _many(obj.get("offers"))
        for offer in offers:
            if not isinstance(offer, dict) or offer.get("@type") != "Offer":
                continue
            # A product-level SKU cannot identify one offer among several.
            key = offer.get("sku") or (obj.get("sku") if len(offers) == 1 else None)
            if str(key) != sku:
                continue
            if offer.get("price") is not None and offer.get("priceCurrency") != "SGD":
                raise ValueError("Currency unverified")
            yield offer


def _challenger(text, sku):
    # Branch stock labels appear before the title. Scope to the online buy box.
    box = re.search(rf"\bSKU\s*:\s*{re.escape(sku)}\b", text, re.I)
    if not box:
        raise ValueError("Challenger SKU not found")
    body = text[box.end():].split("Recommended Add-Ons")[0][:1800].strip()
    price = re.match(rf"(?:Sale price |Price )?S\$\s*({_AMOUNT})"
                     rf"(?:\s+(?:Regular price )?S\$\s*({_AMOUNT}))?", body, re.I)
    if not price:
        raise ValueError("Challenger price not found beside SKU")
    current = _money(price[1])
    threshold = re.search(rf"free (?:standard )?(?:shipping|delivery) "
                          rf"(?:on|for) orders (?:over|above) {_MONEY}", body, re.I)
    shipping = 0 if threshold and current > _money(threshold[1]) else None
    return body, current, price[2], shipping


def _lazada(text, product):
    # Never infer a variant price from the first number in the title, a coupon,
    # the buy-more promotion or an alternative SKU in a product group.
    marker = re.search(r"\bBrand\s*:\s*" + re.escape(product["brand"]) + r"\b", text, re.I)
    if not marker:
        raise ValueError("Lazada brand not found")
    body = text[marker.end():].split("Product Details")[0][:2400]
    seller = re.escape(product["seller"])
    if not re.search(rf"\b{seller}\s+(?:Seller Ratings|Positive Seller Ratings|Chat|GO TO STORE)\b", body, re.I):
        raise ValueError("Lazada seller changed")
    variant = re.search(r"\bVariant\s*:\s*", body, re.I)
    if variant and not re.match(re.escape(product["variant"]) + r"(?:\s|$)", body[variant.end():]):
        raise ValueError("Lazada selected variant changed")
    heading = re.split(r"Promotions?\s*:|Delivery Options|Return & Warranty", body, flags=re.I)[0]
    if re.search(rf"{_MONEY}\s*[-–−]\s*{_MONEY}|(?:US|HK|AU|NZ)\$", heading):
        raise ValueError("Range or foreign currency")
    price = re.search(rf"{_MONEY}(?:\s*{_MONEY}\s*-\s*\d+%)?\s*$", heading)
    if not price:
        raise ValueError("Lazada price unavailable")
    current = _money(price[1])
    fee = re.search(rf"Standard\s*,?\s*with shipping fee\s*(?:Free|{_MONEY})", body, re.I)
    shipping = _money(fee[1] or 0) if fee else None
    threshold = re.search(rf"Spend at least {_MONEY}[^$]{{0,100}}free shipping", body, re.I)
    if fee and shipping == 0 and threshold and current < _money(threshold[1]):
        shipping = None
    return body, current, price[2], shipping


def _schema_only(product, offers):
    """An exact in-stock schema offer can support an item price, never a shipping estimate."""
    if len(offers) != 1 or offers[0].get("price") is None:
        raise ValueError("No unambiguous offer")
    offer = offers[0]
    seller = offer.get("seller")
    if isinstance(seller, dict):
        seller = seller.get("name")
    if product["source"] == "Lazada Singapore" and seller != product["seller"]:
        raise ValueError("Missing seller identity")
    if str(offer.get("availability", "")).rsplit("/", 1)[-1] != "InStock":
        raise ValueError("No in-stock offer")
    return _money(offer["price"])


def _inspect(product, html):
    page = _Page()
    page.feed(html)
    page.close()
    text = " ".join(" ".join(page.text).split())
    if _BLOCKED.search(text):
        raise ValueError("Manual verification required")
    sku = product["sku"]
    ids = set(re.findall(r"\bSKU(?:\s*:\s*|\s+)([\w-]+)", text, re.I))
    offers = list(_offers(page.data, sku))
    if (ids and ids != {sku}) or (not ids and not offers):
        raise ValueError("SKU missing or ambiguous")
    return text, ids, offers


def parse_listing(product, html):
    text, ids, offers = _inspect(product, html)
    sku = product["sku"]
    if not ids and product["source"] in _HOSTS:
        # The retailer may return structured data without rendering a purchase
        # panel. Do not use this path to override an incomplete visible panel.
        if re.search(r"add to cart|buy now|sold out|out of stock|unavailable|notify me", text, re.I):
            raise ValueError("Incomplete purchase panel")
        price = _schema_only(product, offers)
        body, compare, shipping = None, None, None
    elif product["source"] == "Challenger":
        body, price, compare, shipping = _challenger(text, sku)
    elif product["source"] == "Lazada Singapore":
        body, price, compare, shipping = _lazada(text, product)
    else:
        raise ValueError("Unsupported retailer")
    if price <= 0 or any(_money(o["price"]) != price for o in offers if o.get("price") is not None):
        raise ValueError("Unconfirmed price")
    for offer in offers:
        seller = offer.get("seller")
        if isinstance(seller, dict):
            seller = seller.get("name")
        if seller and product["source"] == "Lazada Singapore" and seller != product["seller"]:
            raise ValueError("Seller mismatch")
        state = str(offer.get("availability", "")).rsplit("/", 1)[-1]
        if state and state not in ("InStock", "LimitedAvailability"):
            raise ValueError("Stock not confirmed")
    if body and re.search(r"sold out|out of stock|unavailable|pre-?order|notify me", body, re.I):
        raise ValueError("Listing unavailable")
    if body and not re.search(r"\b(?:add to cart|buy now)\b", body, re.I):
        raise ValueError("No purchase control")
    reference = _money(compare) if compare else None
    return {
        "price": price, "shipping": shipping,
        "reference": reference if reference and reference > price else None,
        "availability": "listed",
        "note": "Online listing only. Confirm stock, delivery and vouchers at checkout.",
    }


def _dynamic_shell(product, html):
    # Public Lazada pages sometimes ship the exact in-stock product schema
    # without an item price. This is the only eligible case for rendering.
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("SCOUT_RENDER_LAZADA") != "1"
            or _DYNAMIC_SKUS.get(product["sku"]) != product["url"]):
        return False
    text, ids, offers = _inspect(product, html)
    if (len(offers) != 1 or offers[0].get("price") is not None
            or str(offers[0].get("availability", "")).rsplit("/", 1)[-1] != "InStock"):
        return False
    if not re.search(r"\bBrand\s*:\s*" + re.escape(product["brand"]) + r"\b", text, re.I):
        return False
    return not ids and not re.search(
        r"\$\s*\d|sold out|out of stock|unavailable|captcha|challenge|"
        r"sign in to continue|add to cart|buy now|not a robot", text, re.I
    )


def _render(url):
    # Use only the hosted runner's Chrome. Keep its normal sandbox and TLS
    # checks, and give it no account, runner secrets or repository directory.
    with TemporaryDirectory() as profile:
        result = subprocess.run(
            ["/usr/bin/google-chrome", "--headless", "--no-first-run",
             "--disable-sync", "--disable-extensions", "--disable-background-networking",
             "--user-data-dir=" + profile, "--virtual-time-budget=12000", "--dump-dom", url],
            cwd=profile, env={"HOME": profile, "PATH": os.defpath, "LANG": "C.UTF-8"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=25, check=True,
        )
        if len(result.stdout) > 10 * 1024 * 1024:
            raise ValueError("Rendered page too large")
        return result.stdout.decode("utf-8", errors="replace")


def fetch_listing(product):
    """Return one observed price or raise ValueError. No accounts or saved sessions."""
    url = product["url"]
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != _HOSTS.get(product["source"])
            or not parts.path.startswith("/products/") or parts.query or parts.fragment):
        raise ValueError("Unexpected product URL")
    rules = _rules(parts.netloc)
    if rules is None or not rules.can_fetch(_AGENT, url):
        raise ValueError("Automatic checks unavailable")
    try:
        html = _read(url, 6 * 1024 * 1024)
        if _dynamic_shell(product, html) and rules.can_fetch("Chrome", url):
            html = _render(url)
        return parse_listing(product, html)
    except (OSError, HTTPException, RecursionError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not check retailer") from exc
