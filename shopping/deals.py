"""Estimate coupon/filler scenarios before attempting any account changes.

The caller supplies alternatives from ONE platform/store/currency. Each basket
has its own freight and fees; every coupon bundle is an explicitly compatible
alternative, never a guessed cross-product of promotions.
"""

from .compare import InputError, _int, _text


def plan_deal(data):
    base = _int(data.get("product_subtotal_fen"), "product_subtotal_fen", 1)
    baskets = data.get("baskets")
    if not isinstance(baskets, list) or not 1 <= len(baskets) <= 50:
        raise InputError("expected basket alternatives for one SKU")
    baseline, rows, seen = None, [], set()
    for basket in baskets:
        if not isinstance(basket, dict):
            raise InputError("invalid basket")
        name = _text(basket.get("id"), "basket.id", 80)
        if name in seen:
            raise InputError("duplicate basket")
        seen.add(name)
        extra = _int(basket.get("filler_total_fen"), "filler_total_fen")
        shipping = _int(basket.get("shipping_fen"), "shipping_fen")
        fees = _int(basket.get("fees_fen"), "fees_fen")
        sticker = base + extra
        gross = sticker + shipping + fees
        if extra == 0:
            baseline = min(baseline, gross) if baseline is not None else gross
        rows.append((gross, extra, name, ()))
        bundles = basket.get("coupon_bundles", [])
        if not isinstance(bundles, list) or len(bundles) > 40:
            raise InputError("invalid coupon bundles")
        for bundle in bundles:
            if not isinstance(bundle, list) or not 1 <= len(bundle) <= 12:
                raise InputError("invalid coupon bundle")
            ids, discount, qualifies = [], 0, True
            for coupon in bundle:
                if not isinstance(coupon, dict):
                    raise InputError("invalid coupon")
                ident = _text(coupon.get("id"), "coupon.id", 80)
                if ident in ids:
                    raise InputError("coupon counted twice")
                ids.append(ident)
                eligible = _int(coupon.get("eligible_subtotal_fen"), "eligible_subtotal_fen", 0, sticker)
                threshold = _int(coupon.get("threshold_fen"), "threshold_fen")
                off = _int(coupon.get("discount_fen"), "discount_fen", 1)
                qualifies &= eligible >= threshold and off <= eligible and coupon.get("eligible") is True
                discount += off
            if qualifies and discount <= sticker:
                rows.append((gross - discount, extra, name, tuple(sorted(ids))))
    if baseline is None:
        raise InputError("missing no-filler baseline")
    # On a tie prefer no extra items, then fewer coupon actions.
    total, extra, basket, coupons = min(rows, key=lambda r: (r[0], r[1], len(r[3]), r[2], r[3]))
    best_without_filler = min(r[0] for r in rows if r[1] == 0)
    return {"stage": "plan_only", "basket": basket, "coupons_to_check": list(coupons),
            "estimated_total_fen": total, "filler_total_fen": extra,
            "saving_vs_no_filler_after_coupons_fen": best_without_filler - total,
            "claimed": False, "cart_changed": False, "ordered": False}
