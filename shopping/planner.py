"""A single, task-local shortlist. Web leads never become checkout evidence."""

from datetime import date, datetime, timedelta, timezone
import time
from urllib.parse import urlsplit

from .compare import QUOTE_TTL_SECONDS, InputError, _int, _key, _platform, _text, _url, compare
from .deals import plan_deal


CHINA = timezone(timedelta(hours=8))
CALENDAR = (("618", 6, 18), ("双11", 11, 11), ("双12", 12, 12))


def _records(data, name):
    rows = data.get(name, [])
    if not isinstance(rows, list) or len(rows) > 200 or not all(isinstance(r, dict) for r in rows):
        raise InputError(f"invalid {name}")
    return rows


def _day(value):
    day = date.fromisoformat(_text(value, "date", 10))
    if day.isoformat() != value:
        raise InputError("expected YYYY-MM-DD")
    return day


def _event(data, request, today):
    """Prefer an applicable published start over a calendar reminder. Never predict a sale."""
    days = _int(data["request"].get("wait_days", 14), "wait_days", 0, 365)
    options = []
    for event in _records(data, "events"):
        site = _platform(event.get("platform"))
        if site not in request["platforms"] or event.get("applicable") is not True:
            continue
        when = _day(event.get("date"))
        if 0 <= (when - today).days <= days:
            options.append({"name": _text(event.get("name"), "event.name", 60),
                            "date": when.isoformat(), "days": (when - today).days,
                            "platform": site, "source": _url(event.get("source"), site, "event.source")})
    if options:
        return min(options, key=lambda e: e["days"])
    for year in (today.year, today.year + 1):
        for name, month, day in CALENDAR:
            when = date(year, month, day)
            if 0 <= (when - today).days <= days:
                return {"name": name, "date": when.isoformat(), "days": (when - today).days,
                        "calendar_only": True}
    return None


def _timing(data, request, today, samples, best, pending):
    # Restricted prices are useful context, not a realistic saving for this user.
    def order(row):
        return row["price_fen"], -_day(row["date"]).toordinal()

    history = min((r for r in samples if r["comparable"]), key=order, default=None)
    conditional = min((r for r in samples if not r["comparable"]), key=order, default=None)
    event = _event(data, request, today)
    gap = best["total_fen"] - history["price_fen"] if best and history else None
    if not best or pending:
        advice = "先核实当前可买价，不根据展示价或过期优惠判断买点。"
    elif data["request"].get("urgent") is True:
        advice = "急用不建议为未确定的降价等待。"
    elif not history:
        advice = "缺少条件可比的历史价，不能判断是否值得等。"
    elif gap * 100 < best["total_fen"] * 5:
        advice = "当前价已接近或低于可比历史好价，有需要可买。"
    elif not event:
        advice = "历史曾更低，近期没有明确的等待节点，不建议为远期大促久等。"
    elif event["days"] == 0:
        advice = "今天可复核活动入口，不假设优惠已生效。"
    elif event.get("calendar_only"):
        advice = f"不急可在{event['name']}前再比一次；仅为日历节点，未确认开售或降价。"
    else:
        advice = f"不急可等{event['date']}的{event['name']}再比；不保证历史价重现。"
    return {"history": history, "conditional_history": conditional, "gap_fen": gap,
            "event": event, "advice": advice}


def _route(row):
    # One SKU may have different activity entries and coupon combinations.
    return (_platform(row.get("platform")), _key(_text(row.get("sku"), "sku")),
            _key(_text(row.get("entry", "商品页"), "entry")))


def _target(row, request):
    if "deal" not in row:
        return {"price_fen": _int(row.get("price_fen"), "price_fen", 1)}
    if "price_fen" in row or not isinstance(row["deal"], dict):
        raise InputError("supply one precomputed target OR a pre-discount deal")
    deal = row["deal"]
    baskets = _records(deal, "baskets")
    if request.get("allow_filler") is not True:
        baskets = [b for b in baskets if b.get("filler_total_fen") == 0]
    trial = plan_deal({**deal, "baskets": baskets})
    return {"price_fen": trial["estimated_total_fen"], "basket": trial["basket"],
            "coupons_to_check": trial["coupons_to_check"]}


def _research(data, request, today):
    routes, failed, samples = {}, set(), []
    for lead in _records(data, "leads"):
        key = _route(lead)
        site = key[0]
        if site not in request["platforms"]:
            continue
        if any(k in lead and _key(_text(lead[k], k)) != _key(request[k])
               for k in ("model", "variant", "condition", "address_alias")):
            continue
        if "quantity" in lead and _int(lead["quantity"], "quantity", 1, 99) != request["quantity"]:
            continue
        if lead.get("failed"):
            failed.add(key)
            continue
        day = _day(lead.get("date"))
        until = _day(lead["until"]) if "until" in lead else day
        if day > today or until < day or lead.get("same_item") is not True:
            continue
        source = _text(lead.get("source"), "lead.source", 2048)
        url = urlsplit(source)
        if (url.scheme != "https" or not url.hostname or "@" in url.netloc or "\\" in source
                or any(c.isspace() for c in source)):
            raise InputError("invalid lead.source")
        row = {"platform": site, "sku": lead["sku"], "entry": lead.get("entry", "商品页"),
               "date": day.isoformat(), "source": source, "terms": _text(lead.get("terms"), "terms")}
        if lead.get("history") is True or until < today:
            # A simulated coupon basket is not a historical transaction.
            if "deal" not in lead and (lead.get("history") is True or "until" in lead):
                samples.append({**row, **_target(lead, data["request"]),
                                "comparable": lead.get("comparable") is True and lead.get("eligible") is not False})
            continue
        if lead.get("eligible") is False:
            continue
        row.update(_target(lead, data["request"]))
        if "pending" in lead:
            row["pending"] = _text(lead["pending"], "pending")
        if "until" in lead:
            row["until"] = until.isoformat()
        if "url" in lead:
            row["url"] = _url(lead["url"], site, "lead.url")
        old = routes.get(key)
        if not old or row["date"] > old["date"] or (
                row["date"] == old["date"] and row["price_fen"] < old["price_fen"]):
            routes[key] = row
    return routes, failed, samples


def _apply_observations(result, offers, now, routes, failed):
    # Prefer a fresh official observation to a repost. Do not resurrect an older
    # low quote when the same route has since changed in price or availability.
    original = {r["id"].strip(): (i, r.get("entry", "商品页")) for i, r in enumerate(offers)}

    def recency(row):
        return row["observed_at"], row["stage"] == "checkout_preview", original[row["id"]][0]

    seen, checked = set(), []
    for row in sorted(result["offers"], key=recency, reverse=True):
        entry = original[row["id"]][1]
        key = _route({**row, "entry": entry})
        if (key in seen or key in failed or key[0] not in result["request"]["platforms"]
                or not 0 <= now - row["observed_at"] < QUOTE_TTL_SECONDS):
            continue
        seen.add(key)
        if row["level"] == "excluded":
            failed.add(key)
        elif row["level"] == "verified" and row["stage"] == "checkout_preview":
            checked.append({k: row[k] for k in ("id", "platform", "store", "sku", "total_fen", "url")})
            checked[-1]["entry"] = entry
            routes.pop(key, None)
        else:
            amount = row["comparable_fen"] if row["comparable_fen"] is not None else row["subtotal_fen"]
            target = routes.setdefault(key, {"platform": row["platform"], "sku": row["sku"],
                                             "entry": entry, "price_fen": amount})
            if amount is not None and amount < target["price_fen"]:
                target["price_fen"] = amount
                target["basis"] = "display_only"
            # Keep the activity URL even when a listing only supplies a bare item link.
            target.setdefault("url", row["url"])
            if amount is not None:
                coupon = max((p for p in row["promotions"] if p["state"] == "conditional"
                              and p["amount_fen"] <= amount), key=lambda p: p["amount_fen"], default=None)
                if coupon:
                    target["_check"] = (amount, coupon)
    return checked


def plan(data, *, now=None):
    """Combine a scoped research pass and subsequent observations, without I/O or writes."""
    if data.get("data_source") == "fixture" and now is None:
        now = _int(data.get("now"), "now", 1, 4_102_444_800)
    now = int(time.time()) if now is None else now
    offers = _records(data, "offers")
    result = compare(data.get("request"), offers, checks=data.get("checks"), now=now,
                     data_source=data.get("data_source", "browser"))
    request = result["request"]
    today = datetime.fromtimestamp(now, CHINA).date()
    blocked = {p: c["detail"] for p, c in result["coverage"].items()
               if c["state"] in {"blocked", "unavailable"}}
    routes, failed, samples = _research(data, request, today)
    checked = _apply_observations(result, offers, now, routes, failed)
    best = min(checked, key=lambda r: r["total_fen"], default=None)
    queue = [row for k, row in routes.items() if k not in failed and k[0] not in blocked]
    queue.sort(key=lambda r: (r["price_fen"] is None, r["price_fen"], "url" not in r))
    covered = {r["platform"] for r in queue + checked}
    missing = [p for p in request["platforms"] if p not in covered and result["coverage"][p]["state"] == "not_checked"]
    # A higher estimate isn't proof of a price floor. Defer, don't claim it was checked.
    ceiling = best["total_fen"] - 1 if best else request["budget_fen"]
    active = []
    for row in queue:
        # The largest single unverified coupon can justify one eligibility check.
        # Never stack guesses, change the target amount or mark a coupon applied.
        if check := row.pop("_check", None):
            amount, coupon = check
            if ceiling is None or coupon["amount_fen"] >= amount - ceiling:
                row.setdefault("pending", "仅核条件，不预扣：" + coupon["name"])
        if (ceiling is None or row["price_fen"] is None or row["price_fen"] <= ceiling
                or row.get("pending")):
            active.append(row)
    return {"stage": "plan_only", "best_checkout": best, "queue": active, "missing": missing,
            "deferred": len(queue) - len(active), "blocked": blocked,
            "timing": _timing(data, request, today, samples, best, active or missing), "ordered": False}
