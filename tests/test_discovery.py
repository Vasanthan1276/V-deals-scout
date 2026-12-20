import json
from pathlib import Path
import tempfile
import unittest

from scripts.discovery import advance, update


def clock(day):
    return f"2026-12-{day:02d}T09:30:00+08:00"


def hotel(key="a", price=120, **changes):
    row = dict(category="hotel", id=key, provider="hotelbeds", hotelbeds_code=51,
               room_name="Deluxe", board_name="Room only", flexible_cancellation=False,
               check_in="2027-02-12", check_out="2027-02-14", currency="SGD",
               current_price=price, nights=2)
    return dict(row, **changes)


def feed(state, day, promos=(), rooms=()):
    return advance(state, {"updated_at": clock(day), "items": list(promos)},
                   {"updated_at": clock(day), "items": list(rooms)})


class DiscoveryTests(unittest.TestCase):
    def test_baseline_returning_and_refresh(self):
        one = dict(category="sale", id="1", name="Original", discount_percent=30)
        two = dict(one, id="2", observed_at=clock(2))
        base = feed({}, 1, [one])
        current = feed(base, 2, [two])
        current = feed(current, 3, [])
        current = feed(current, 4, [one, dict(two, observed_at=clock(4), discount_percent=50)])
        self.assertIsNone(current["items"]["1"]["first_seen"])
        self.assertEqual(current["items"]["2"]["first_seen"], clock(2))
        self.assertNotIn("drop_at", current["items"]["2"])
        self.assertEqual(current, feed(current, 4, [one, dict(two, observed_at=clock(4))]))

    def test_hotel_identity_uses_full_feed_and_known_properties(self):
        base = feed({}, 1, rooms=[hotel()])
        next_date = hotel("b", check_in="2027-02-19", check_out="2027-02-21")
        new_property = hotel("c", hotelbeds_code=52)
        result = feed(base, 2, rooms=[next_date, new_property])
        self.assertTrue(result["items"]["b"]["new_dates"])
        self.assertFalse(result["items"]["c"]["new_dates"])
        self.assertEqual(result["items"]["c"]["first_seen"], clock(2))
        self.assertFalse(result["items"]["a"]["new_dates"])

    def test_drop_only_for_like_for_like_dates_terms_and_currency(self):
        base = feed({}, 1, rooms=[hotel()])
        for change in (dict(currency="USD"), dict(room_name="Other"), dict(board_name=""),
                       dict(check_out="2027-02-15"), dict(flexible_cancellation=True),
                       dict(flexible_cancellation=None), dict(hotelbeds_code=52),
                       dict(cancellation_policy="Refundable")):
            with self.subTest(change=change):
                record = feed(base, 2, rooms=[hotel(price=100, **change)])["items"]["a"]
                self.assertNotIn("drop_at", record)
        reduced = feed(base, 2, rooms=[hotel(price=100)])
        same = feed(reduced, 3, rooms=[hotel(price=100)])
        self.assertEqual(same["items"]["a"]["drop_at"], clock(2))
        self.assertEqual(same["items"]["a"]["previous_price"], 120)
        higher = feed(same, 4, rooms=[hotel(price=105)])
        self.assertNotIn("drop_at", higher["items"]["a"])

    def test_retail_groups_and_mismatched_discovery(self):
        one = dict(category="sale", id="a", deal_type="discovery", discount_percent=65,
                   name="COURTS Ang Mo Kio Roadshow: Up to 65% Off LG TVs & Tefal Home Appliances, $400 Climate Vouchers, Cashback",
                   valid_from="2026-12-01", valid_until="2026-12-31")
        two = dict(one, id="b", name=one["name"].replace("&", "and"))
        other = dict(two, id="c", access_requirement="Members only")
        wrong = dict(category="food", id="d", deal_type="discovery",
                     name="Local Hawker Bakery Sells Pecan Tarts",
                     offer_text="15 Best 1-For-1 Buffet Deals In 2026")
        state = feed(feed({}, 1, [one]), 2, [one, two, other, wrong])
        self.assertEqual(state["items"]["b"]["duplicate_of"], "a")
        self.assertNotIn("duplicate_of", state["items"]["c"])
        self.assertIn("review", state["items"]["d"])
        single = feed(state, 3, [two])["items"]["b"]
        self.assertNotIn("duplicate_of", single)
        self.assertIsNone(single["first_seen"])

    def test_partial_refresh_no_history_damage_on_invalid_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "hotels.json").write_text(json.dumps({"updated_at": clock(1), "items": [hotel()]}))
            path = data / "deals.json"
            path.write_text(json.dumps({"updated_at": clock(1), "items": []}))
            update(data)
            path.write_text(json.dumps({"updated_at": clock(1), "nonhotel_updated_at": clock(2),
                                        "items": [dict(category="food", id="a1", name="Lunch")]}))
            result = update(data)
            self.assertEqual(result["updated_at"], clock(2))
            self.assertEqual(result["items"]["a"]["last_seen"], clock(1))
            self.assertIsNone(result["items"]["a1"]["first_seen"])
            path.write_text("{")
            with self.assertRaises(ValueError):
                update(data)
            self.assertEqual(json.loads((data / "discovery.json").read_text()), result)


if __name__ == "__main__":
    unittest.main()
