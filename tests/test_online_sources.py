"""Offline examples model the SKU, pricing and delivery sections of SG listings."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from online_sources import _rules, fetch_listing, parse_listing


PRODUCTS = json.loads((Path(__file__).resolve().parents[1] / "config" / "online-tech.json").read_text())
BY_SKU = {product["sku"]: product for product in PRODUCTS}
DRONE = BY_SKU["3142929346_SGAMZ-21907059848"]
HUB = BY_SKU["2760175870_SGAMZ-18766679114"]
SSD = BY_SKU["8806094489125"]

DRONE_HTML = """
<h1>DJI Neo camera drone</h1>
<span>Brand:</span><a>DJI</a><a>More Drones from DJI</a>
<div><span>$479.00</span><del>$579.00</del><span>-17%</span></div>
<div>Delivery Options :</div><div>Standard,with shipping fee $1.99</div>
<div>Variant:</div><span>Neo Motion FMC</span><span>Neo</span><span>Neo FMC</span>
<button>Buy Now</button><button>Add to Cart</button>
<a>DJI Singapore</a><p>Seller Ratings 98%</p><a>Chat</a>
<h2>Product Details</h2><div>SKU</div><div>3142929346_SGAMZ-21907059848</div>
"""

HUB_HTML = """
<h1>SwitchBot Hub 2</h1><div>Brand: SwitchBot</div>
<span>$89.00</span><del>$109.00</del>-18%
<h4>Promotions:</h4><span>$10</span>
<p>Delivery Options:</p><p>Standard,with shipping fee Free</p>
<p>Spend at least $50.00 on OSTSOME to enjoy free shipping</p>
<button>Add to Cart</button><a>OSTSOME</a><p>Seller Ratings 96%</p>
<h2>Product Details</h2><div>SKU</div><div>2760175870_SGAMZ-18766679114</div>
"""

SSD_HTML = """
<div>In-store availability</div><div>Out of Stock</div>
<h1>Samsung T9 1TB Portable SSD</h1><span>SKU:</span><span>8806094489125</span>
<div>S$299.00</div><s>S$399.00</s><p>Storage: 1TB</p>
<p>Purchase limit item reached</p><button>Add to Cart</button>
<span>$299.00</span><s>$399.00</s>
<div>Free shipping on orders over $60</div>
<section>Recommended Add-Ons $9.90 Sold out</section>
"""


def structured(**changes):
    offer = {"@type": "Offer", "price": "479.00", "seller": {"name": "DJI Singapore"},
             "priceCurrency": "SGD", "availability": "https://schema.org/InStock", **changes}
    obj = {"@graph": [{"@type": "Product", "sku": DRONE["sku"], "offers": offer}]}
    return '<script type="application/ld+json">' + json.dumps(obj) + '</script>'


class OnlineSources(unittest.TestCase):
    def test_config(self):
        self.assertEqual(len(PRODUCTS), len(BY_SKU))
        self.assertEqual(len(PRODUCTS), len({p["id"] for p in PRODUCTS}))
        for product in PRODUCTS:
            baseline = product["baseline"]
            self.assertGreater(baseline["price"], 0)
            self.assertEqual(baseline["date"], baseline["observed_at"][:10])
            self.assertTrue(product["url"].startswith("https://"))

    def test_merchant_observations(self):
        for product, html, price, reference, shipping in (
                (DRONE, DRONE_HTML, 479, 579, 1.99),
                (HUB, HUB_HTML, 89, 109, 0),
                (SSD, SSD_HTML, 299, 399, 0)):
            with self.subTest(name=product["name"]):
                result = parse_listing(product, html)
                self.assertEqual(result["availability"], "listed")
                self.assertEqual(result["price"], price)
                self.assertEqual(result["reference"], reference)
                self.assertEqual(result["shipping"], shipping)

    def test_missing_delivery_cost_never_defaults_to_free(self):
        cheap = SSD_HTML.replace("S$299.00", "S$60.00")
        self.assertIsNone(parse_listing(SSD, cheap)["shipping"])
        self.assertIsNone(parse_listing(HUB, HUB_HTML.replace("$89.00", "$39.00"))["shipping"])
        self.assertIsNone(parse_listing(DRONE, DRONE_HTML.replace("$1.99", "varies"))["shipping"])

    def test_coupon_and_script_are_not_item_price(self):
        html = HUB_HTML.replace("<del>$109.00</del>-18%", "<script>$10</script>")
        self.assertEqual(parse_listing(HUB, html)["price"], 89)
        self.assertIsNone(parse_listing(HUB, html)["reference"])
        self.assertEqual(parse_listing(SSD, SSD_HTML.replace("S$299.00", "S$1,399.00"))["price"], 1399)

    def test_variant_seller_and_availability_evidence(self):
        for old, new in [
            (DRONE["sku"], "3142929346_SGAMZ-other"),
            ("DJI Singapore", "Other shop"),
            ("Neo Motion FMC", "Neo FMC"),
            ("$479.00", "$229.00 – $479.00"),
            ("$479.00", "US$479.00"),
            ("Buy Now", "Sold out"),
            ("Buy Now", "Security Verification"),
            ("Buy Now", "Product is no longer available"),
            ("Buy Now", "SKU: DIFFERENT"),
        ]:
            with self.subTest(replacement=new), self.assertRaises(ValueError):
                parse_listing(DRONE, DRONE_HTML.replace(old, new))
        for text in ["Sold out", "Notify me", ""]:
            with self.assertRaises(ValueError):
                parse_listing(SSD, SSD_HTML.replace("Add to Cart", text))

    def test_schema_fallback_requires_one_exact_in_stock_sgd_offer(self):
        result = parse_listing(DRONE, structured())
        self.assertEqual(result["price"], 479)
        self.assertIsNone(result["shipping"])
        for html in [structured(priceCurrency="USD"), structured(availability="OutOfStock"),
                     structured(seller="Another shop"), structured(sku="wrong"),
                     structured(**{"@type": "AggregateOffer"}), structured() * 2,
                     structured(price=99) + DRONE_HTML, structured() + "Access denied"]:
            with self.assertRaises(ValueError):
                parse_listing(DRONE, html)

    def test_public_pages_only(self):
        _rules.cache_clear()
        self.addCleanup(_rules.cache_clear)
        with patch("online_sources._read", return_value="User-agent: *\nDisallow: /products/") as read:
            for p in [DRONE, HUB, dict(DRONE, url="https://example.org/products/a")]:
                with self.assertRaises(ValueError):
                    fetch_listing(p)
            self.assertEqual(read.call_count, 1)
        with patch("online_sources._read", side_effect=["User-agent: *\nAllow: /", SSD_HTML, TimeoutError()]):
            self.assertEqual(fetch_listing(SSD)["price"], 299)
            with self.assertRaises(ValueError):
                fetch_listing(SSD)

    @patch.dict("os.environ", GITHUB_ACTIONS="true", SCOUT_RENDER_LAZADA="1", PRIVATE_KEY="never pass")
    @patch("online_sources._rules")
    @patch("online_sources._read")
    @patch("online_sources.subprocess.run")
    def test_opt_in_rendering_for_known_unpriced_shell(self, run, read, rules):
        shell = structured(price=None, priceCurrency=None, seller={"name": ""}) + "Brand : DJI"
        read.return_value = shell
        run.return_value.stdout = (shell.split("Brand")[0] + DRONE_HTML).encode()
        self.assertEqual(fetch_listing(DRONE)["price"], 479)
        argv = run.call_args.args[0]
        options = run.call_args.kwargs
        self.assertEqual(argv[-1], DRONE["url"])
        self.assertNotIn("--no-sandbox", argv)
        self.assertLess(options["timeout"], 30)
        self.assertNotIn("PRIVATE_KEY", options["env"])
        self.assertFalse(Path(options["cwd"]).exists())
        run.return_value.stdout = b"Please complete the captcha"
        with self.assertRaises(ValueError):
            fetch_listing(DRONE)
        run.side_effect = TimeoutError()
        with self.assertRaises(ValueError):
            fetch_listing(DRONE)

    @patch.dict("os.environ", GITHUB_ACTIONS="true", SCOUT_RENDER_LAZADA="1")
    @patch("online_sources._rules")
    @patch("online_sources._read")
    @patch("online_sources._render")
    def test_rendering_skipped_for_blocks_variants_and_unapproved_sources(self, render, read, rules):
        shell = structured(price=None, priceCurrency=None) + "Brand: DJI"
        for html in [shell + "captcha", shell + "Verify you are human", shell + "Sold out",
                     shell.replace("InStock", "OutOfStock"), shell.replace(DRONE["sku"], "other")]:
            read.return_value = html
            with self.assertRaises(ValueError):
                fetch_listing(DRONE)
        read.return_value = shell
        with self.assertRaises(ValueError):
            fetch_listing(dict(DRONE, url="https://www.lazada.sg/products/other"))
        for switch in ("SCOUT_RENDER_LAZADA", "GITHUB_ACTIONS"):
            with patch.dict("os.environ", {switch: "0"}), self.assertRaises(ValueError):
                fetch_listing(DRONE)
        rules.return_value.can_fetch.return_value = False
        with self.assertRaises(ValueError):
            fetch_listing(DRONE)
        render.assert_not_called()
