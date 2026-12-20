import copy
import json
from pathlib import Path
from unittest import TestCase

from shopping.compare import InputError, compare, verify_handoff


class ShoppingTest(TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "compare.fixture.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.request, self.offers = data["request"], data["offers"]
        self.now, self.checks = data["now"], data["checks"]

    def compare(self):
        return compare(self.request, self.offers, now=self.now, checks=self.checks, data_source="fixture")

    def preview(self):
        return {**copy.deepcopy(self.offers[0]), "stage": "checkout_preview", "observed_at": self.now}

    def test_only_verified_total_is_ranked(self):
        result = self.compare()
        self.assertEqual(result["recommended_offer_ids"], ["demo-tb"])
        self.assertEqual(result["offers"][0]["comparable_fen"], 219900)
        self.assertEqual(result["offers"][1]["level"], "estimated")
        self.assertEqual(result["coverage"]["pdd"]["state"], "blocked")
        self.assertEqual(result["data_source"], "fixture")
        self.assertFalse(result["ordered"])

    def test_coupon_without_verified_eligibility_does_not_reduce_price(self):
        self.offers[0]["total_fen"] -= 5000
        result = self.compare()
        self.assertEqual(result["recommended_offer_ids"], [])
        self.assertIn("inconsistent_total", {row["reason"] for row in result["offers"]})

    def test_lower_price_wrong_variant_is_excluded(self):
        self.offers[0]["variant"] = "黑色 128GB"
        self.assertEqual(self.compare()["recommended_offer_ids"], [])

    def test_mismatched_address_quantity_and_stock(self):
        original = self.offers[0]
        for field, value, reason in [
            ("address_alias", "公司", "mismatch_address"),
            ("quantity", 2, "mismatch_quantity"),
            ("in_stock", False, "unavailable"),
            ("deliverable", False, "unavailable"),
        ]:
            with self.subTest(field=field):
                self.offers[0] = {**original, field: value}
                self.assertIn(reason, {row["reason"] for row in self.compare()["offers"]})

    def test_unknown_platform_coverage_and_estimated_only(self):
        result = compare(self.request, self.offers[1:], now=self.now, data_source="fixture")
        self.assertEqual(result["coverage"]["pdd"], {"state": "not_checked"})
        self.assertEqual(result["status"], "handoff")

    def test_lookalike_domain_is_refused(self):
        self.offers[0]["evidence_url"] = "https://cart.taobao.com.example.com/"
        with self.assertRaises(InputError):
            self.compare()

    def test_stale_quotes_and_quotes_over_budget_are_not_recommended(self):
        self.request["budget_fen"] = 200000
        self.assertIn("over_budget", {row["reason"] for row in self.compare()["offers"]})
        self.now += 121
        self.assertIn("stale_or_future_observation", {row["reason"] for row in self.compare()["offers"]})
        self.assertEqual(self.compare()["recommended_offer_ids"], [])

    def test_checkout_preview_is_only_a_manual_handoff(self):
        result = verify_handoff(self.request, self.offers[0], self.preview(), now=self.now)
        self.assertEqual(result["status"], "prepared")
        self.assertEqual(result["reason"], "manual_checkout_only")
        self.assertFalse(result["ordered"])

    def test_price_change_stops_handoff(self):
        preview = self.preview()
        preview["shipping_fen"] = 500
        preview["total_fen"] += 500
        self.assertEqual(verify_handoff(self.request, self.offers[0], preview, now=self.now)["reason"], "price_changed")

    def test_other_variant_or_non_checkout_cannot_prepare(self):
        selected, preview = self.offers[0], self.preview()
        preview["sku"] = "another-seller-sku"
        self.assertEqual(verify_handoff(self.request, selected, preview, now=self.now)["reason"], "selection_changed")
        result = verify_handoff(self.request, selected, selected, now=self.now)
        self.assertEqual(result["reason"], "not_checkout_preview")

    def test_changed_coupon_with_same_total_stops_handoff(self):
        preview = self.preview()
        preview["promotions"][0]["name"] = "另一张券"
        self.assertEqual(verify_handoff(self.request, self.offers[0], preview, now=self.now)["reason"], "promotions_changed")
