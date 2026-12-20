"""Update exact online listings independently of the hotel and promotion feeds."""
import argparse
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from online_sources import fetch_listing
from online_discovery import discover

ROOT = Path(__file__).resolve().parent
SGT = ZoneInfo("Asia/Singapore")
IDENTITY = ("sku", "variant", "seller", "source")


def total(price, shipping):
    if price is None or shipping is None:
        return None
    return float(Decimal(str(price)) + Decimal(str(shipping)))


def check(obs):
    for name in ("price", "shipping", "reference"):
        value = obs.get(name)
        if name != "price" and value is None:
            continue
        if (type(value) not in (float, int) or not math.isfinite(value)
                or value < 0 or (value == 0 and name != "shipping")
                or value != round(value, 2)):
            raise ValueError("Invalid price")
    if obs.get("availability") not in ("listed", "unknown", "out_of_stock"):
        raise ValueError("Missing listing status")
    return obs


def observe(product, old, stamp, fetch):
    seed = product.get("baseline")
    # A replacement variant must have a new ID so personal targets cannot transfer.
    if old and any(old.get(k) != product.get(k) for k in IDENTITY):
        raise ValueError("New seller or variant requires a new id")
    item = {k: v for k, v in product.items() if k != "baseline"}
    item.update(category="online", location="Online / Singapore", currency="SGD",
                offer_kind="online_listing", exclude_from_best=True,
                first_seen=old.get("first_seen"), availability="unknown",
                current_price=None, shipping=None, delivered=None, observed_at=None,
                reference=None, history=[], check_failed=False)
    if old:
        for field in ("history", "current_price", "shipping", "delivered", "observed_at",
                      "reference", "note", "availability", "previous_price", "drop_at",
                      "check_failed", "last_attempt", "manual"):
            if field in old:
                item[field] = old[field]
    elif seed:
        update_price(item, check(seed), seed["observed_at"], manual=True)
    if fetch:
        item["last_attempt"] = stamp
        try:
            fresh = check(fetch(product))
        except Exception as exc:
            # Never publish raw error bodies or replace the last successful price.
            print(product["id"], "manual check required", type(exc).__name__)
            item["check_failed"] = True
        else:
            update_price(item, fresh, stamp)
    return item


def update_price(item, obs, stamp, manual=False):
    now = datetime.fromisoformat(stamp).astimezone(SGT)
    price, shipping = obs["price"], obs.get("shipping")
    delivered = total(price, shipping)
    last = item.get("delivered")
    listed = obs["availability"] == "listed"
    if not listed or delivered is None or last is None or delivered > last:
        item.pop("drop_at", None)
        item.pop("previous_price", None)
    elif delivered < last:
        item.update(previous_price=last, drop_at=stamp)
    if not item["first_seen"]:
        item["first_seen"] = stamp
    item.update(current_price=price, shipping=shipping, delivered=delivered,
                reference=obs.get("reference"), availability=obs["availability"],
                observed_at=stamp, check_failed=False, manual=manual,
                note=obs.get("note") or "")
    if listed:
        day = now.date().isoformat()
        first = (now.date() - timedelta(days=89)).isoformat()
        points = [p for p in item["history"] if first <= p["date"] < day]
        item["history"] = points + [dict(date=day, price=price, shipping=shipping)]


def refresh(root=ROOT, fetch=fetch_listing, now=None, find=None):
    products = json.loads((root / "config/online-tech.json").read_text(encoding="utf-8"))
    path = root / "data/online-tech.json"
    before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not products or len({p["id"] for p in products}) != len(products):
        raise ValueError("Invalid online product list")
    old = {i["id"]: i for i in before.get("items", [])}
    stamp = (now or datetime.now(SGT)).astimezone(SGT).isoformat(timespec="seconds")
    items = [observe(p, old.get(p["id"], {}), stamp, fetch) for p in products]
    # Keep a small additional pool. Pinned products never rotate. Pause a
    # discovered product only after a week without a confirmed discount.
    pinned = {p["id"] for p in products}
    clock = datetime.fromisoformat(stamp)
    archive = {i["id"]: i for i in before.get("archive", [])
               if i["id"] not in pinned and
               clock - datetime.fromisoformat(i["paused_at"]) <= timedelta(days=90)}
    for ident, previous in old.items():
        if ident in pinned or not previous.get("discovered"):
            continue
        product = {k: previous[k] for k in ("name", "id", "brand", "subcategory", "seller",
                                             "source", "sku", "variant", "url", "discovered")}
        item = observe(product, previous, stamp, fetch)
        if (item["check_failed"] or item["availability"] != "listed" or
                not item["reference"] or item["reference"] <= item["current_price"]):
            item["inactive_since"] = previous.get("inactive_since", stamp)
            if clock - datetime.fromisoformat(item["inactive_since"]) >= timedelta(days=7):
                archive[ident] = dict(item, paused_at=stamp, check_failed=True)
                continue
        items.append(item)
    if find is not None and len(items) - len(pinned) < 18:
        known = {i["url"] for i in items}
        ids = {i["id"] for i in items}
        for product, observation in find(known):
            ident = product["id"]
            if ident in ids or product["url"] in known:
                continue
            recovered = archive.pop(ident, {})
            item = observe(product, recovered, stamp, lambda _: observation)
            ids.add(ident)
            known.add(product["url"])
            items.append(item)
            if len(items) - len(pinned) >= 18:
                break
    failures = sum(i["check_failed"] for i in items)
    status = "failed_retained" if failures == len(items) else ("partial" if failures else "success")
    latest = max((i["observed_at"] for i in items if i["observed_at"]), default=None)
    result = dict(items=items, archive=list(archive.values()), updated_at=latest, state=status,
                  last_attempt=stamp if fetch else before.get("last_attempt"),
                  last_success=stamp if fetch and not failures else before.get("last_success"))
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                       encoding="utf-8")
    pending.replace(path)
    print(f"Online Tech: {len(items)} listings, {failures} manual checks needed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true", help="Use dated observations without fetching")
    args = parser.parse_args()
    refresh(fetch=None if args.seed else fetch_listing, find=None if args.seed else discover)
