import copy
import json
from pathlib import Path
from unittest import TestCase

from takeout.quotes import InputError, compare, verify_handoff


class TakeoutTest(TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "takeout.fixture.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.request, self.quotes, self.now, self.checks = (data[k] for k in ("request", "quotes", "now", "checks"))

    def compare(self):
        return compare(self.request, self.quotes, checks=self.checks, now=self.now, source="fixture")

    def reason(self):
        return next(row["reason"] for row in self.compare()["quotes"] if row["platform"] == "meituan")

    def preview(self):
        quote = copy.deepcopy(self.quotes[0])
        quote.update(page="checkout_preview", observation_id="demo-meituan-preview",
                     observed_at=self.now, order_created=False)
        return quote

    def verify(self, preview):
        return verify_handoff(self.request, self.quotes[0], preview, now=self.now, source="fixture")

    def test_compare_different_cheapest_and_fastest(self):
        result = self.compare()
        self.assertEqual(result["cheapest_ids"], ["demo-flash-cart"])
        self.assertEqual(result["fastest_ids"], ["demo-meituan-cart"])
        self.assertEqual(result["data_source"], "fixture")
        self.assertFalse(result["ordered"])

    def test_another_branch_or_address_is_not_comparable(self):
        quote = self.quotes[0]
        for field, value in (("branch", "演示盖饭店（北门店）"), ("address_alias", "公司")):
            with self.subTest(field=field):
                self.quotes[0] = {**quote, field: value}
                self.assertEqual(self.reason(), f"mismatch_{field}")

    def test_changed_spice_or_quantity_is_not_comparable(self):
        self.quotes[0]["items"][0]["variant"] = "中辣"
        self.assertEqual(self.reason(), "mismatch_items")
        self.quotes[0]["items"][0].update(variant="不辣", quantity=2)
        self.assertEqual(self.reason(), "mismatch_items")

    def test_pickup_or_different_utensils_is_not_comparable(self):
        self.quotes[0]["fulfillment"] = "pickup"
        self.assertEqual(self.reason(), "pickup_not_delivery")
        self.quotes[0].update(fulfillment="delivery", utensils=True)
        self.assertEqual(self.reason(), "mismatch_utensils")

    def test_below_minimum_outside_range_and_out_of_stock_are_not_ranked(self):
        quote = self.quotes[0]
        for field, reason in (("minimum_met", "minimum_order_not_met"),
                              ("deliverable", "outside_delivery_range"), ("in_stock", "unavailable")):
            with self.subTest(field=field):
                self.quotes[0] = {**quote, field: False}
                self.assertEqual(self.reason(), reason)
                self.assertNotIn(quote["observation_id"], self.compare()["fastest_ids"])

    def test_unknown_fee_and_menu_price_are_only_estimates(self):
        self.quotes[0]["delivery_fen"] = None
        self.quotes[1]["page"] = "menu"
        result = self.compare()
        self.assertEqual(result["cheapest_ids"], [])
        self.assertEqual(result["status"], "handoff")
        self.assertEqual({row["level"] for row in result["quotes"]}, {"estimated"})

    def test_unknown_requested_note_does_not_qualify(self):
        self.request["note"] = "饭和配菜分装"
        self.assertEqual(self.reason(), "missing_delivery_or_price_evidence")
        self.quotes[0]["note"] = "混在一起"
        self.assertEqual(self.reason(), "mismatch_note")

    def test_conditional_coupon_cannot_reduce_total(self):
        self.quotes[0]["total_fen"] -= 800
        self.assertEqual(self.reason(), "inconsistent_total")

    def test_budget_and_latest_arrival_are_enforced(self):
        self.request["budget_fen"] = 4000
        self.assertEqual(self.reason(), "over_budget")
        self.request["latest_arrival_at"] = self.now + 2000
        self.assertEqual(self.reason(), "arrival_after_deadline")

    def test_stale_and_future_quotes_not_ranked(self):
        for observed in (self.now - 120, self.now + 1):
            with self.subTest(observed=observed):
                self.quotes[0]["observed_at"] = observed
                self.assertEqual(self.reason(), "stale_or_future_observation")

    def test_blocked_or_unchecked_platform_reported(self):
        del self.checks["meituan"]
        self.checks["taobao_flash"] = {"state": "blocked", "detail": "模拟：需要打开 App"}
        self.quotes.clear()
        result = self.compare()
        self.assertEqual(result["coverage"]["meituan"], {"state": "not_checked"})
        self.assertEqual(result["coverage"]["taobao_flash"]["state"], "blocked")

    def test_fixture_is_not_valid_live_observation(self):
        with self.assertRaises(InputError):
            compare(self.request, self.quotes, now=self.now)

    def test_preview_is_manual_checkout_only(self):
        result = self.verify(self.preview())
        self.assertEqual(result["status"], "prepared")
        self.assertEqual(result["total_fen"], 4180)
        self.assertFalse(result["ordered"])

    def test_preview_stops_when_order_already_exists_or_unknown(self):
        for state in (True, None):
            with self.subTest(state=state):
                self.assertEqual(self.verify({**self.preview(), "order_created": state})["reason"],
                                 "not_safe_checkout_preview")

    def test_reused_preview_identifier_is_rejected(self):
        preview = {**self.preview(), "observation_id": self.quotes[0]["observation_id"]}
        self.assertEqual(self.verify(preview)["reason"], "fresh_preview_required")

    def test_price_coupon_merchant_or_eta_change_rejects_preview(self):
        for changes, reason in (
            ({"delivery_fen": 500, "total_fen": 4380}, "price_or_discount_changed"),
            ({"merchant_id": "another-shop"}, "selection_changed"),
            ({"eta_latest": self.quotes[0]["eta_latest"] + 600}, "arrival_delayed"),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.verify({**self.preview(), **changes})["reason"], reason)
        preview = self.preview()
        preview["discounts"][0]["name"] = "同金额但不同优惠"
        self.assertEqual(self.verify(preview)["reason"], "price_or_discount_changed")
