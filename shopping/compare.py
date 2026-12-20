"""Compare observed offers. No network calls or browser writes."""

from datetime import datetime, timezone
import time
import unicodedata
from urllib.parse import urlsplit


PLATFORMS = {
    "taobao": ("taobao.com", "tmall.com"),
    "jd": ("jd.com",),
    "pdd": ("yangkeduo.com", "pinduoduo.com"),
}
CHECK_STATES = frozenset({"searched", "blocked", "unavailable"})
STAGES = frozenset({"listing", "item", "cart", "checkout_preview"})
QUOTE_TTL_SECONDS = 120


class InputError(ValueError):
    pass


def _text(value, field, limit=200):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise InputError(f"invalid {field}")
    return value.strip()


def _int(value, field, low=0, high=100_000_000):
    if type(value) is not int or not low <= value <= high:
        raise InputError(f"invalid {field}")
    return value


def _optional_fen(value, field):
    return None if value is None else _int(value, field)


def _platform(value):
    if not isinstance(value, str) or value not in PLATFORMS:
        raise InputError("unsupported platform")
    return value


def _url(value, platform, field):
    value = _text(value, field, 2048)
    if any(c.isspace() for c in value) or "\\" in value:
        raise InputError(f"invalid {field}")
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        parts_ok = parts.scheme == "https" and parts.port in (None, 443) and "@" not in parts.netloc
    except ValueError as exc:
        raise InputError(f"invalid {field}") from exc
    if not parts_ok or not any(host == d or host.endswith("." + d) for d in PLATFORMS[platform]):
        raise InputError(f"{field} is not an official {platform} HTTPS URL")
    return value


def _key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _request(data):
    if not isinstance(data, dict):
        raise InputError("expected a request object")
    platforms = data.get("platforms", list(PLATFORMS))
    if not isinstance(platforms, list) or not platforms or len(platforms) > len(PLATFORMS):
        raise InputError("invalid request.platforms")
    platforms = [_platform(p) for p in platforms]
    if len(set(platforms)) != len(platforms):
        raise InputError("duplicate request platform")
    return {
        "model": _text(data.get("model"), "request.model"),
        "variant": _text(data.get("variant"), "request.variant"),
        "condition": _text(data.get("condition", "全新"), "request.condition"),
        "quantity": _int(data.get("quantity", 1), "request.quantity", 1, 99),
        "address_alias": _text(data.get("address_alias"), "request.address_alias"),
        "budget_fen": _optional_fen(data.get("budget_fen"), "request.budget_fen"),
        "platforms": platforms,
    }


def _promos(value):
    if not isinstance(value, list) or len(value) > 30:
        raise InputError("invalid promotions")
    result = []
    names = set()
    for item in value:
        if not isinstance(item, dict):
            raise InputError("invalid promotion")
        name = _text(item.get("name"), "promotion.name")
        state = item.get("state")
        if state not in ("applied", "conditional"):
            raise InputError("invalid promotion.state")
        if _key(name) in names:
            raise InputError("duplicate promotion")
        names.add(_key(name))
        result.append({
            "name": name,
            "state": state,
            "amount_fen": _int(item.get("amount_fen"), "promotion.amount_fen", 1),
            "evidence": _text(item.get("evidence"), "promotion.evidence", 300),
        })
    return result


def _offer(data):
    if not isinstance(data, dict):
        raise InputError("expected an offer object")
    platform = _platform(data.get("platform"))
    stage = data.get("stage")
    if not isinstance(stage, str) or stage not in STAGES:
        raise InputError("invalid offer.stage")
    for field in ("in_stock", "deliverable"):
        if data.get(field) is not None and type(data[field]) is not bool:
            raise InputError(f"invalid offer.{field}")
    return {
        "id": _text(data.get("id"), "offer.id"),
        "platform": platform,
        "store": _text(data.get("store"), "offer.store"),
        "sku": _text(data.get("sku"), "offer.sku"),
        "model": _text(data.get("model"), "offer.model"),
        "variant": _text(data.get("variant"), "offer.variant"),
        "condition": _text(data.get("condition"), "offer.condition"),
        "quantity": _int(data.get("quantity"), "offer.quantity", 1, 99),
        "address_alias": _text(data.get("address_alias"), "offer.address_alias") if data.get("address_alias") is not None else None,
        "in_stock": data.get("in_stock"),
        "deliverable": data.get("deliverable"),
        "stage": stage,
        "url": _url(data.get("url"), platform, "offer.url"),
        "evidence_url": _url(data.get("evidence_url"), platform, "offer.evidence_url"),
        "evidence": _text(data.get("evidence"), "offer.evidence", 600),
        "observed_at": _int(data.get("observed_at"), "offer.observed_at", 1, 4_102_444_800),
        **{key: _optional_fen(data.get(key), key) for key in ("subtotal_fen", "shipping_fen", "fees_fen", "total_fen")},
        "promotions": _promos(data.get("promotions", [])),
    }


def _classify(request, offer, now):
    if offer["platform"] not in request["platforms"]:
        return "excluded", "platform_not_requested", None
    for field in ("model", "variant", "condition"):
        if _key(request[field]) != _key(offer[field]):
            return "excluded", f"mismatch_{field}", None
    if request["quantity"] != offer["quantity"]:
        return "excluded", "mismatch_quantity", None
    if offer["address_alias"] is not None and request["address_alias"] != offer["address_alias"]:
        return "excluded", "mismatch_address", None
    if offer["in_stock"] is False or offer["deliverable"] is False:
        return "excluded", "unavailable", None
    if not 0 <= now - offer["observed_at"] < QUOTE_TTL_SECONDS:
        return "excluded", "stale_or_future_observation", None

    subtotal, shipping, fees = (offer[k] for k in ("subtotal_fen", "shipping_fen", "fees_fen"))
    # Only amounts already applied together by the platform can reduce a quote.
    applied = sum(p["amount_fen"] for p in offer["promotions"] if p["state"] == "applied")
    amount = subtotal + shipping + fees - applied if None not in (subtotal, shipping, fees) else None
    if amount is not None and amount < 0:
        return "excluded", "inconsistent_total", None
    if amount is not None and offer["total_fen"] is not None and offer["total_fen"] != amount:
        return "excluded", "inconsistent_total", None
    if amount is None or offer["total_fen"] is None:
        return "estimated", "total_not_reconciled", amount
    if (offer["stage"] not in ("cart", "checkout_preview") or offer["address_alias"] is None
            or offer["in_stock"] is not True or offer["deliverable"] is not True):
        return "estimated", "no_verified_payable_quote", amount
    if request["budget_fen"] is not None and amount > request["budget_fen"]:
        return "excluded", "over_budget", amount
    return "verified", "payable_checked", amount


def _row(request, offer, now):
    level, reason, amount = _classify(request, offer, now)
    return {**offer, "level": level, "reason": reason, "comparable_fen": amount,
            "observed_at_iso": datetime.fromtimestamp(offer["observed_at"], timezone.utc).isoformat()}


def compare(request, offers, *, checks=None, now=None, data_source="browser"):
    """Return cheapest verified offer among observations, not a whole-market claim."""
    now = int(time.time()) if now is None else _int(now, "now", 1, 4_102_444_800)
    request = _request(request)
    if data_source not in ("browser", "fixture"):
        raise InputError("invalid data_source")
    if not isinstance(offers, list) or len(offers) > 200:
        raise InputError("invalid offers")
    checks = {} if checks is None else checks
    if not isinstance(checks, dict) or not set(checks).issubset(request["platforms"]):
        raise InputError("invalid platform checks")
    coverage = {}
    for platform in request["platforms"]:
        check = checks.get(platform)
        if check is None:
            coverage[platform] = {"state": "not_checked"}
        elif not isinstance(check, dict) or not isinstance(check.get("state"), str) or check["state"] not in CHECK_STATES:
            raise InputError("invalid check state")
        else:
            coverage[platform] = {"state": check["state"], "detail": _text(check.get("detail"), "check.detail")}
    rows = [_row(request, _offer(offer), now) for offer in offers]
    if len({row["id"] for row in rows}) != len(rows):
        raise InputError("duplicate offer id")
    rows.sort(key=lambda row: (
        ("verified", "estimated", "excluded").index(row["level"]),
        row["comparable_fen"] is None, row["comparable_fen"], row["id"],
    ))
    verified = [row for row in rows if row["level"] == "verified"]
    return {
        "data_source": data_source,
        "request": request,
        "coverage": coverage,
        "status": "compared" if verified else "handoff",
        "reason": "lowest_verified_observation" if verified else "no_verified_payable_quote",
        "recommended_offer_ids": [r["id"] for r in verified if r["comparable_fen"] == verified[0]["comparable_fen"]],
        "offers": rows,
        "ordered": False,
    }


def verify_handoff(request, selected, preview, *, now=None):
    """Validate a fresh preview. This function never invokes any shopping action."""
    now = int(time.time()) if now is None else _int(now, "now", 1, 4_102_444_800)
    request, selected, preview = _request(request), _offer(selected), _offer(preview)
    stop = {"status": "handoff", "ordered": False}
    if preview["stage"] != "checkout_preview":
        return {**stop, "reason": "not_checkout_preview"}
    if any(selected[field] != preview[field] for field in ("platform", "sku", "store", "url")):
        return {**stop, "reason": "selection_changed"}
    # Both observations must be fresh, and the preview must not be older than the selection.
    if preview["observed_at"] < selected["observed_at"]:
        return {**stop, "reason": "preview_older_than_selection"}
    for offer in (selected, preview):
        level, reason, amount = _classify(request, offer, now)
        if level != "verified":
            return {**stop, "reason": reason}
    if selected["total_fen"] != amount:
        return {**stop, "reason": "price_changed"}
    expected = {(p["name"], p["amount_fen"]) for p in selected["promotions"] if p["state"] == "applied"}
    observed = {(p["name"], p["amount_fen"]) for p in preview["promotions"] if p["state"] == "applied"}
    if expected != observed:
        return {**stop, "reason": "promotions_changed"}
    if any(selected[field] != preview[field] for field in ("subtotal_fen", "shipping_fen", "fees_fen")):
        return {**stop, "reason": "price_breakdown_changed"}
    return {"status": "prepared", "reason": "manual_checkout_only", "ordered": False,
            "total_fen": amount, "platform": preview["platform"], "offer_id": selected["id"],
            "observed_at": preview["observed_at"]}
