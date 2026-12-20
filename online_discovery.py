"""Discover up to one verified, publicly listed sale per selected collection."""

from html import unescape
from http.client import HTTPException
from http.client import HTTPException
import re

from online_sources import _AGENT, _BLOCKED, _Page, _many, _money, _read, _rules, parse_listing

HOST = "online.challenger.sg"
BASE = "https://" + HOST
SECTIONS = {
    "drones": "drones",
    "smart_home": "smart-plugs-outlets",
    "computing": "solid-state-drives",
}


def _label(raw):
    return " ".join(unescape(raw).split())


def candidates(html, category):
    """Ignore scripts and adjacent products when locating sale and order evidence."""
    for block in html.split('class="product-card-wrapper ')[1:]:
        card = block.partition("<script")[0]
        if not re.search(r">\s*on sale\s*<", card, re.I):
            continue
        link = re.search(r'<a\s+href="(/products/[a-zA-Z0-9-]+)"\s+class="pet-title [^>]+>([^<]+)', card)
        brand = re.search(r'class="pet-vendor [^>]+>([^<]+)', card)
        prices = re.search(r'class="product-price"\s+price="S\$([\d,.]+)"\s+compare="S\$([\d,.]+)"', card)
        order = re.search(r'<button\b[^>]*data-variant-id="(\d+)"[^>]*data-product-url="([^"]+)"[^>]*>\s*Add to Cart\s*<', card, re.I)
        if not (link and brand and prices and order and link[1] == order[2]):
            continue
        try:
            price, reference = map(_money, prices.groups())
        except ValueError:
            continue
        title = _label(link[2])
        if 0 < price < reference and 3 <= len(title) <= 180:
            yield dict(name=title, brand=_label(brand[1]), path=link[1], subcategory=category,
                       variant_id=order[1], price=price, reference=reference)


def verify(candidate, html):
    page = _Page()
    page.feed(html)
    page.close()
    target = candidate["path"] + "?variant=" + candidate["variant_id"]
    skus = set()
    for record in page.data:
        if not isinstance(record, dict) or record.get("@type") != "Product":
            continue
        if _label(str(record.get("name"))) != candidate["name"]:
            continue
        for offer in _many(record.get("offers")):
            if (isinstance(offer, dict) and offer.get("@type") == "Offer"
                    and offer.get("url") in (target, BASE + target)
                    and offer.get("priceCurrency") == "SGD"
                    and str(offer.get("availability", "")).endswith("/InStock")
                    and re.fullmatch(r"[0-9]{8,14}", str(offer.get("sku")))):
                skus.add(str(offer["sku"]))
    if len(skus) != 1:
        raise ValueError("No single matching variant")
    sku = skus.pop()
    product = dict(id="challenger-" + sku, sku=sku, name=candidate["name"],
                   brand=candidate["brand"], source="Challenger", seller="Challenger",
                   subcategory=candidate["subcategory"], url=BASE + candidate["path"],
                   variant="SKU " + sku, discovered=True)
    obs = parse_listing(product, html)
    if any(obs[k] != candidate[k] for k in ("price", "reference")):
        raise ValueError("Collection and product disagree")
    return product, obs


def _get(url):
    rules = _rules(HOST)
    if not rules or not rules.can_fetch(_AGENT, url):
        raise ValueError("Collection checks unavailable")
    html = _read(url, 6 * 1024 * 1024)
    if _BLOCKED.search(html[:3000]):
        raise ValueError("Manual check required")
    return html


def discover(known_urls, get=_get):
    """At most three index checks and three product checks. Never crawl further."""
    seen = set(known_urls)
    for category, section in SECTIONS.items():
        try:
            page = get(BASE + "/collections/" + section)
            candidate = next((c for c in candidates(page, category) if BASE + c["path"] not in seen), None)
            if candidate:
                url = BASE + candidate["path"]
                seen.add(url)
                yield verify(candidate, get(url))
        except (OSError, HTTPException, ValueError, RecursionError, TypeError):
            print(section, "discovery unavailable")
