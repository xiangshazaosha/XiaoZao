"""Validate food delivery observations without logging in, mutating a cart, or ordering."""

import time


PLATFORMS = ("meituan", "taobao_flash")
QUOTE_TTL_SECONDS = 120
MAX_TIMESTAMP = 4_102_444_800


class InputError(ValueError):
    """Malformed structured input."""


def _object(value, field):
    if not isinstance(value, dict):
        raise InputError(f"invalid {field}")
    return value


def _text(value, field, *, optional=False):
    if value is None and optional:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > 100
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise InputError(f"invalid {field}")
    return value.strip()


def _int(value, field, low=0, high=100_000_000, *, optional=False):
    if value is None and optional:
        return None
    if type(value) is not int or not low <= value <= high:
        raise InputError(f"invalid {field}")
    return value


def _timestamp(value, field, *, optional=False):
    return _int(value, field, 1, MAX_TIMESTAMP, optional=optional)


def _bool(value, field):
    if value is not None and type(value) is not bool:
        raise InputError(f"invalid {field}")
    return value


def _choice(value, allowed, field):
    if not isinstance(value, str) or value not in allowed:
        raise InputError(f"invalid {field}")
    return value


def _items(value, *, sku=False):
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise InputError("invalid items")
    result, seen = [], set()
    for row in value:
        row = _object(row, "item")
        dish = _text(row.get("dish"), "item.dish")
        variant = _text(row.get("variant"), "item.variant")
        if (dish, variant) in seen:
            raise InputError("duplicate dish/variant; combine quantities for identical selections")
        seen.add((dish, variant))
        result.append({"dish": dish, "variant": variant,
                       "quantity": _int(row.get("quantity"), "item.quantity", 1, 99)})
        if sku:
            result[-1]["sku"] = _text(row.get("sku"), "item.sku", optional=True)
    return sorted(result, key=lambda row: (row["dish"], row["variant"]))


def _request(value):
    value = _object(value, "request")
    platforms = value.get("platforms", list(PLATFORMS))
    if not isinstance(platforms, list) or not 1 <= len(platforms) <= len(PLATFORMS):
        raise InputError("invalid request.platforms")
    platforms = [_choice(p, PLATFORMS, "platform") for p in platforms]
    if len(set(platforms)) != len(platforms):
        raise InputError("duplicate request platform")
    return {"platforms": platforms, "branch": _text(value.get("branch"), "request.branch"),
            "address_alias": _text(value.get("address_alias"), "request.address_alias"),
            "items": _items(value.get("items")), "utensils": _bool(value.get("utensils"), "request.utensils"),
            "note": _text(value.get("note"), "request.note", optional=True),
            "budget_fen": _int(value.get("budget_fen"), "request.budget_fen", optional=True),
            "latest_arrival_at": _timestamp(value.get("latest_arrival_at"), "request.latest_arrival_at", optional=True)}


def _discounts(value):
    if not isinstance(value, list) or len(value) > 25:
        raise InputError("invalid discounts")
    result, names = [], set()
    for row in value:
        row = _object(row, "discount")
        name = _text(row.get("name"), "discount.name")
        if name in names:
            raise InputError("duplicate discount")
        names.add(name)
        result.append({"name": name, "amount_fen": _int(row.get("amount_fen"), "discount.amount_fen", 1),
                       "state": _choice(row.get("state"), ("applied", "conditional"), "discount.state")})
    return sorted(result, key=lambda row: row["name"])


def _quote(value, source):
    value = _object(value, "quote")
    channels = ("fixture",) if source == "fixture" else ("official_app", "official_web")
    return {
        "observation_id": _text(value.get("observation_id"), "quote.observation_id"),
        "channel": _choice(value.get("channel"), channels, "quote.channel"),
        "platform": _choice(value.get("platform"), PLATFORMS, "quote.platform"),
        "page": _choice(value.get("page"), ("menu", "cart", "checkout_preview"), "quote.page"),
        "branch": _text(value.get("branch"), "quote.branch", optional=True),
        "merchant_id": _text(value.get("merchant_id"), "quote.merchant_id", optional=True),
        "address_alias": _text(value.get("address_alias"), "quote.address_alias", optional=True),
        "items": _items(value.get("items"), sku=True),
        "observed_at": _timestamp(value.get("observed_at"), "quote.observed_at"),
        "eta_earliest": _timestamp(value.get("eta_earliest"), "quote.eta_earliest", optional=True),
        "eta_latest": _timestamp(value.get("eta_latest"), "quote.eta_latest", optional=True),
        "fulfillment": _choice(value.get("fulfillment", "unknown"), ("delivery", "pickup", "unknown"), "quote.fulfillment"),
        "note": _text(value.get("note"), "quote.note", optional=True),
        **{k: _bool(value.get(k), f"quote.{k}") for k in (
            "deliverable", "in_stock", "minimum_met", "utensils", "order_created")},
        **{k: _int(value.get(k), f"quote.{k}", optional=True) for k in (
            "subtotal_fen", "packing_fen", "delivery_fen", "other_fees_fen", "total_fen")},
        "discounts": _discounts(value.get("discounts", [])),
    }


def _applied(quote):
    return [(p["name"], p["amount_fen"]) for p in quote["discounts"] if p["state"] == "applied"]


def _classify(request, quote, now):
    status = lambda level, reason: (level, reason)
    if quote["platform"] not in request["platforms"]:
        return status("excluded", "platform_not_requested")
    if quote["order_created"] is True:
        return status("excluded", "not_a_pre_order_observation")
    if not 0 <= now - quote["observed_at"] < QUOTE_TTL_SECONDS:
        return status("excluded", "stale_or_future_observation")
    for field in ("branch", "address_alias", "utensils", "note"):
        expected, observed = request[field], quote[field]
        if expected is not None and observed is not None and expected != observed:
            return status("excluded", f"mismatch_{field}")
    plain_items = [{k: row[k] for k in ("dish", "variant", "quantity")} for row in quote["items"]]
    if request["items"] != plain_items:
        return status("excluded", "mismatch_items")
    if quote["fulfillment"] == "pickup":
        return status("excluded", "pickup_not_delivery")
    for field, reason in (("deliverable", "outside_delivery_range"), ("in_stock", "unavailable"),
                          ("minimum_met", "minimum_order_not_met")):
        if quote[field] is False:
            return status("excluded", reason)

    fees = [quote[k] for k in ("subtotal_fen", "packing_fen", "delivery_fen", "other_fees_fen")]
    total = quote["total_fen"]
    if None not in fees:
        summed = sum(fees) - sum(amount for _, amount in _applied(quote))
        if summed < 0 or (total is not None and summed != total):
            return status("excluded", "inconsistent_total")
    start, end = quote["eta_earliest"], quote["eta_latest"]
    if start is not None and end is not None and not quote["observed_at"] <= start <= end:
        return status("excluded", "invalid_eta_window")
    if end is not None and end < now:
        return status("excluded", "eta_expired")
    if request["latest_arrival_at"] is not None and end is not None and end > request["latest_arrival_at"]:
        return status("excluded", "arrival_after_deadline")
    if request["budget_fen"] is not None and total is not None and total > request["budget_fen"]:
        return status("excluded", "over_budget")
    if quote["page"] == "menu":
        return status("estimated", "menu_price_only")
    if quote["page"] == "checkout_preview" and quote["order_created"] is not False:
        return status("estimated", "pre_order_state_unconfirmed")
    if (quote["fulfillment"] != "delivery" or None in fees or total is None
            or any(quote[k] is None for k in ("branch", "merchant_id", "address_alias", "eta_earliest", "eta_latest"))
            or any(quote[k] is not True for k in ("deliverable", "in_stock", "minimum_met"))
            or any(quote[k] is None and request[k] is not None for k in ("utensils", "note"))
            or any(item["sku"] is None for item in quote["items"])):
        return status("estimated", "missing_delivery_or_price_evidence")
    return status("verified", "payable_checked")


def _coverage(request, checks):
    checks = {} if checks is None else _object(checks, "checks")
    if not set(checks).issubset(request["platforms"]):
        raise InputError("unknown platform in checks")
    result = {}
    for platform in request["platforms"]:
        if platform not in checks:
            result[platform] = {"state": "not_checked"}
        else:
            check = _object(checks[platform], "check")
            result[platform] = {"state": _choice(check.get("state"), ("searched", "blocked", "unavailable"), "check.state"),
                                "detail": _text(check.get("detail"), "check.detail")}
    return result


def compare(request, quotes, *, checks=None, now=None, source="observed"):
    """Rank confirmed totals and the fastest confirmed ETA window; never execute an order."""
    request = _request(request)
    source = _choice(source, ("observed", "fixture"), "data_source")
    now = int(time.time()) if now is None else _timestamp(now, "now")
    if not isinstance(quotes, list) or len(quotes) > 100:
        raise InputError("invalid quotes")
    coverage = _coverage(request, checks)
    rows, seen = [], set()
    for incoming in quotes:
        quote = _quote(incoming, source)
        oid = quote["observation_id"]
        if oid in seen:
            raise InputError("duplicate observation id")
        seen.add(oid)
        level, reason = _classify(request, quote, now)
        rows.append({**quote, "level": level, "reason": reason})
    rows.sort(key=lambda row: (("verified", "estimated", "excluded").index(row["level"]),
                               row["total_fen"] is None, row["total_fen"], row["observation_id"]))
    verified = [row for row in rows if row["level"] == "verified"]

    def best(key):
        if not verified:
            return []
        value = min(key(row) for row in verified)
        return [row["observation_id"] for row in verified if key(row) == value]

    return {"data_source": source, "status": "compared" if verified else "handoff", "ordered": False,
            "reason": "ranked_verified_quotes" if verified else "no_verified_delivery_quote",
            "coverage": coverage, "quotes": rows, "cheapest_ids": best(lambda row: row["total_fen"]),
            "fastest_ids": best(lambda row: (row["eta_latest"], row["eta_earliest"]))}


def verify_handoff(request, selected, preview, *, now=None, source="observed"):
    """Validate freshly re-read checkout details against a user-selected quote."""
    request = _request(request)
    source = _choice(source, ("observed", "fixture"), "data_source")
    now = int(time.time()) if now is None else _timestamp(now, "now")
    selected, preview = _quote(selected, source), _quote(preview, source)
    base = {"data_source": source, "ordered": False}

    def stop(reason):
        return {**base, "status": "handoff", "reason": reason}

    if preview["page"] != "checkout_preview" or preview["order_created"] is not False:
        return stop("not_safe_checkout_preview")
    if (preview["observation_id"] == selected["observation_id"]
            or preview["observed_at"] < selected["observed_at"]):
        return stop("fresh_preview_required")
    fields = ("platform", "channel", "branch", "merchant_id", "address_alias", "items", "utensils", "note")
    if any(preview[field] != selected[field] for field in fields):
        return stop("selection_changed")
    for quote in (selected, preview):
        level, reason = _classify(request, quote, now)
        if level != "verified":
            return stop(reason)
    fields = ("subtotal_fen", "packing_fen", "delivery_fen", "other_fees_fen", "total_fen")
    if any(preview[k] != selected[k] for k in fields) or _applied(preview) != _applied(selected):
        return stop("price_or_discount_changed")
    if preview["eta_latest"] > selected["eta_latest"]:
        return stop("arrival_delayed")
    return {**base, "status": "prepared", "reason": "manual_checkout_only",
            **{k: preview[k] for k in ("platform", "branch", "address_alias", "items", "total_fen",
                                       "eta_earliest", "eta_latest", "observation_id", "observed_at")}}
