import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from online_scan import refresh, SGT


class PriceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for sub in ("data", "config"):
            (self.root / sub).mkdir()
        self.file = self.root / "config/online-tech.json"
        self.products = json.loads(Path("config/online-tech.json").read_text())[:2]
        self.file.write_text(json.dumps(self.products))
        self.origin = datetime(2026, 12, 20, 12, tzinfo=SGT)
        self.base = refresh(self.root, fetch=None, now=self.origin)["items"][0]

    def scan(self, price, shipping, day=1):
        def fetch(product):
            return dict(price=price, shipping=shipping, availability="listed")
        return refresh(self.root, fetch, self.origin + timedelta(days=day))["items"][0]

    def test_delivered_drop_and_no_reset(self):
        self.assertEqual(self.base["delivered"], 480.99)
        self.assertNotIn("drop_at", self.base)
        self.assertNotIn("drop_at", self.scan(478, 2.99))
        dropped = self.scan(470, 0, 2)
        self.assertEqual(dropped["previous_price"], 480.99)
        unchanged = self.scan(470, 0, 3)
        self.assertEqual(unchanged["drop_at"], dropped["drop_at"])
        self.assertEqual(unchanged["first_seen"], self.base["first_seen"])
        self.assertNotIn("drop_at", self.scan(471, 0, 4))

    def test_missing_delivery_and_history_window(self):
        item = self.scan(300, None)
        self.assertIsNone(item["delivered"])
        self.assertNotIn("drop_at", item)
        self.assertEqual(len(self.scan(300, 2)["history"]), 2)
        self.assertEqual(len(self.scan(300, 2, 91)["history"]), 1)

    def test_failed_check_keeps_last_good_observation(self):
        def failure(product):
            if product == self.products[0]:
                raise ValueError("private detail")
            return dict(price=92, shipping=0, availability="listed")
        state = refresh(self.root, failure, self.origin + timedelta(days=1))
        self.assertEqual(state["state"], "partial")
        self.assertNotIn("private detail", json.dumps(state))
        item = state["items"][0]
        self.assertTrue(item["check_failed"])
        for prop in ("observed_at", "history", "current_price", "first_seen"):
            self.assertEqual(item[prop], self.base[prop])
        self.assertFalse(state["items"][1]["check_failed"])
        self.assertTrue(self.scan(-1, 0, 2)["check_failed"])

    def test_cannot_transfer_alert_to_another_variant(self):
        self.products[0]["seller"] = "Other"
        self.file.write_text(json.dumps(self.products))
        with self.assertRaises(ValueError):
            self.scan(200, 0)
