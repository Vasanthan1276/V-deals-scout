import unittest
from unittest.mock import Mock

from online_discovery import BASE, candidates, discover, verify

CARD = """
<div class="product-card-wrapper col-12">
<a href="/collections/dji" class="pet-vendor p6">DJI</a>
<a href="/products/mini" class="pet-title mt-2"> Mini Test </a>
<div class="product-price" price="S$1,439.00" compare="S$1,449.00">
<div>on sale</div>
<button data-variant-id="12345" data-product-url="/products/mini">Add to Cart</button>
</div></div><script>ignored</script>
"""

PRODUCT = """
<script type="application/ld+json">
{"@type":"Product","name":"Mini Test","offers":[
{"@type":"Offer","price":1439,"priceCurrency":"SGD","sku":"6937224123205",
 "url":"/products/mini?variant=12345","availability":"https://schema.org/InStock"}]}
</script>
SKU: 6937224123205 S$1,439.00 S$1,449.00 <button>Add to Cart</button>
Free shipping on orders over $60
"""


class DiscoveryTests(unittest.TestCase):
    def test_exact_match_and_bounded_reads(self):
        get = Mock(side_effect=lambda url: CARD if "/collections/" in url else PRODUCT)
        [(item, obs)] = discover([], get)
        self.assertEqual(item["id"], "challenger-6937224123205")
        self.assertEqual(obs["price"], 1439)
        self.assertEqual(obs["shipping"], 0)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(list(discover([BASE + "/products/mini"], get)), [])
        self.assertEqual(get.call_count, 7)

    def test_skip_non_sale_and_incomplete_card(self):
        for old, new in [("on sale", "regular"), ("Add to Cart", "Sold out"),
                         ("1,439", "1,449"), ("/products/mini", "//other.example/item"),
                         ("data-variant-id", "unused")]:
            self.assertEqual(list(candidates(CARD.replace(old, new), "drones")), [])

    def test_product_and_collection_must_agree(self):
        candidate = next(candidates(CARD, "drones"))
        for old, new in [("12345", "67890"), ("1,449", "1,749"),
                         ("InStock", "OutOfStock"), ("Mini Test", "Other SKU")]:
            with self.assertRaises(ValueError):
                verify(candidate, PRODUCT.replace(old, new))

    def test_new_items_are_tracked_and_a_return_keeps_its_original_date(self):
        from datetime import datetime, timedelta
        import json
        from pathlib import Path
        import tempfile
        from online_scan import refresh, SGT
        candidate = next(candidates(CARD, "drones"))
        product, obs = verify(candidate, PRODUCT)
        first = datetime(2026, 12, 21, 7, tzinfo=SGT)
        pinned = json.loads(Path("config/online-tech.json").read_text())[:1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "config").mkdir()
            (root / "config/online-tech.json").write_text(json.dumps(pinned))
            def scan(day, reference, reoffer=False):
                return refresh(root, lambda p: dict(obs, reference=reference),
                               first + timedelta(days=day),
                               lambda known: [(product, obs)] * 2 if reoffer else [])
            initial = scan(0, 1449, True)
            self.assertEqual(len(initial["items"]), 2)
            tracked = scan(1, None)
            self.assertEqual(len(tracked["items"][1]["history"]), 2)
            paused = scan(8, None)
            self.assertEqual(len(paused["items"]), 1)
            self.assertEqual(len(paused["archive"]), 1)
            restored = scan(9, 1449, True)
            self.assertEqual(restored["items"][1]["first_seen"], initial["items"][1]["first_seen"])
            self.assertFalse(restored["archive"])
