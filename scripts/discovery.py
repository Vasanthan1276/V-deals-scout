"""Remember first appearances and comparable hotel rate changes across scans."""

from datetime import datetime
import json
import math
from pathlib import Path
import re
import tempfile


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Scout timestamps must include a UTC offset")
    return stamp


def _words(value):
    return set(re.findall(r"[a-z0-9]+", (value or "").lower())) - {
        "and", "the", "with", "from", "for", "plus", "to", "on", "in", "a", "at", "of"
    }


def _review(item):
    # A discovery parser can pair two unrelated article headings. Keep the lead
    # visible for inspection, but withhold it from the curated Best list.
    name, offer = _words(item.get("name")), _words(item.get("offer_text"))
    if (item.get("deal_type") == "discovery" and min(len(name), len(offer)) >= 5
            and name.isdisjoint(offer)):
        return "Title and promotion text may refer to different offers. Check the source."


def _campaign(item):
    if item.get("category") != "sale" or item.get("deal_type") != "discovery":
        return None
    prefix, sep, body = item.get("name", "").partition(":")
    if (not sep or len(_words(prefix)) < 3 or not item.get("valid_from")
            or not item.get("valid_until") or not item.get("discount_percent")):
        return None
    match = tuple(item.get(k) for k in (
        "source", "subcategory", "location", "discount_percent", "discount_qualifier",
        "valid_from", "valid_until", "access_requirement"
    ))
    return (" ".join(prefix.lower().split()), match), _words(body)


def _mark_duplicates(items, records):
    """Group only highly similar, co-present sale reports. Keep both source IDs."""
    campaigns = {}
    # Prefer the earliest sighting, then the more detailed listing.
    def order(i):
        return records[i["id"]]["first_seen"] or "", -len(i.get("name", "")), i["id"]

    for item in sorted(items, key=order):
        campaign = _campaign(item)
        if not campaign:
            continue
        key, words = campaign
        candidates = campaigns.setdefault(key, [])
        for other, tokens in candidates:
            shared = len(words & tokens)
            if shared >= max(8, 0.85 * min(len(words), len(tokens))):
                records[item["id"]]["duplicate_of"] = other
                # A second report of the same campaign cannot restart its new badge.
                records[item["id"]]["first_seen"] = records[other]["first_seen"]
                break
        else:
            candidates.append((item["id"], words))


def _hotel(item, prior, record, properties, observed):
    code = item.get("hotelbeds_code") or item.get("property_id")
    if not code:
        return
    prop = f"{item.get('provider', '')}:{code}"
    record["property"] = prop
    if not prior and record["first_seen"]:
        record["new_dates"] = prop in properties

    # Nightly evaluation rates only. A booking date, meal plan, currency,
    # cancellation or room change breaks the chain of comparable observations.
    required = ("check_in", "check_out", "room_name", "board_name", "currency")
    price = item.get("current_price")
    if (not all(item.get(k) for k in required)
            or not isinstance(item.get("flexible_cancellation"), bool)
            or type(price) not in (float, int) or not math.isfinite(price) or price <= 0):
        return
    terms = [prop] + [item.get(k) for k in required + (
        "flexible_cancellation", "provider_environment", "price_type", "nights",
        "breakfast", "cancellation_policy", "occupancy",
    )]
    price = round(price, 2)
    record.update(terms=terms, price=price)
    if prior.get("terms") != terms:
        return
    if price < prior["price"]:
        record.update(drop_at=observed, previous_price=prior["price"])
    elif price == prior["price"] and "drop_at" in prior:
        record.update(drop_at=prior["drop_at"], previous_price=prior["previous_price"])


def advance(state, deals, hotels):
    """Apply one published scan. Preserve absent IDs across partial scans and reappearances."""
    # A promotion-only refresh retains the full scan timestamp.
    stamp = max(filter(None, [deals.get("updated_at"), deals.get("nonhotel_updated_at"),
                              hotels.get("updated_at")]), key=_stamp)
    if state and _stamp(stamp) < _stamp(state["updated_at"]):
        raise ValueError("Refusing to roll back discovery history")
    previous = state.get("items", {})
    records = {key: value.copy() for key, value in previous.items()}
    properties = {p["property"] for p in previous.values() if "property" in p}
    initialized = set(state.get("categories", []))
    categories = initialized.copy()
    # Ideas reuse their hotel_id. The main feed includes only a subset of hotels.
    promos = [p for p in deals["items"] if p["category"] in ("sale", "food")]
    for item in promos + hotels["items"]:
        ident, category = item["id"], item["category"]
        if item.get("is_demo"):
            continue
        categories.add(category)
        feed = {"sale": "sales", "food": "food", "hotel": "hotels"}[category]
        observed = (item.get("observed_at") or deals.get("source_updated_at", {}).get(feed)
                    or (hotels.get("updated_at") if category == "hotel" else None) or stamp)
        prior = previous.get(ident, {})
        if _stamp(observed) < _stamp(prior.get("last_seen", observed)):
            continue
        # The first snapshot is a baseline. Its publication date cannot show
        # when those offers were originally introduced.
        record = {
            "first_seen": prior.get("first_seen", observed if category in initialized else None),
            "new_dates": prior.get("new_dates", False),
            "last_seen": observed,
        }
        if category == "hotel":
            _hotel(item, prior, record, properties, observed)
        elif review := _review(item):
            record["review"] = review
        records[ident] = record
    _mark_duplicates([p for p in promos if not p.get("is_demo")], records)
    return {"updated_at": stamp, "categories": sorted(categories), "items": records}


def update(data_dir, *, snapshots=()):
    """Persist one scan, optionally bootstrapping a new file from oldest-first archives."""
    data_dir = Path(data_dir)
    path = data_dir / "discovery.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for folder in [*snapshots, data_dir]:
        feeds = [json.loads((Path(folder) / f"{name}.json").read_text(encoding="utf-8"))
                 for name in ("deals", "hotels")]
        state = advance(state, *feeds)
    body = json.dumps(state, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")) + "\n"
    temp = tempfile.NamedTemporaryFile(dir=data_dir, delete=False, mode="w", encoding="utf-8")
    pending = Path(temp.name)
    try:
        with temp:
            temp.write(body)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return state


if __name__ == "__main__":
    update(Path(__file__).resolve().parents[1] / "data")
