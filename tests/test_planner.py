from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from unittest import TestCase

from shopping.compare import InputError
from shopping.planner import CHINA, plan


class ShoppingPlanTests(TestCase):
    def setUp(self):
        fixture = Path(__file__).resolve().parents[1] / "examples" / "plan.fixture.json"
        self.data = json.loads(fixture.read_text(encoding="utf-8"))
        self.request = self.data["request"]
        self.leads = self.data["leads"]
        self.preview = self.data["offers"][0]

    def test_research_is_the_queue_not_another_search_or_a_verified_price(self):
        self.data["offers"].clear()
        self.leads.append({**self.leads[0], "entry": "搜索卡+限时券", "price_fen": 205000})
        before = deepcopy(self.data)
        result = plan(self.data)
        self.assertEqual(self.data, before)
        self.assertEqual([r["price_fen"] for r in result["queue"]], [205000, 211900, 219900])
        self.assertEqual(result["missing"], ["pdd"])
        self.assertIsNone(result["best_checkout"])
        self.assertIsNone(result["timing"]["gap_fen"])
        self.assertFalse(result["ordered"])

    def test_failure_blocks_repost_not_new_entry_or_other_platform(self):
        self.data["offers"].clear()
        self.leads.append({**self.leads[0], "entry": "补贴卡", "price_fen": 220000})
        self.leads[0]["failed"] = "券已领完"
        self.data["checks"] = {"pdd": {"state": "blocked", "detail": "需登录"}}
        result = plan(self.data)
        self.assertEqual([r["entry"] for r in result["queue"]], ["百亿补贴", "补贴卡"])
        self.assertEqual(result["blocked"], {"pdd": "需登录"})
        self.assertEqual(result["missing"], [])
        self.data["checks"]["taobao"] = {"state": "blocked", "detail": "验证码"}
        self.assertEqual([r["entry"] for r in plan(self.data)["queue"]], ["补贴卡"])

    def test_new_quote_updates_same_route_but_cheaper_path_still_matters(self):
        self.leads.append({**self.leads[0], "platform": "pdd", "sku": "demo-03",
                           "entry": "商品页", "price_fen": 150000})
        result = plan(self.data)
        self.assertEqual(result["best_checkout"]["total_fen"], 209900)
        self.assertEqual(result["queue"], [])
        self.assertEqual(result["deferred"], 2)
        self.leads.append({**self.leads[-1], "entry": "拼团活动"})
        result = plan(self.data)
        self.assertEqual([r["entry"] for r in result["queue"]], ["拼团活动"])
        self.assertIn("先核实", result["timing"]["advice"])

    def test_only_latest_official_result_for_route_is_used(self):
        newer = {**self.preview, "id": "new", "observed_at": self.data["now"],
                 "shipping_fen": 5000, "total_fen": 214900}
        self.data["offers"].append(newer)
        result = plan(self.data)
        self.assertEqual(result["best_checkout"]["total_fen"], 214900)
        self.assertEqual([r["platform"] for r in result["queue"]], ["jd"])
        newer["in_stock"] = False
        self.assertIsNone(plan(self.data)["best_checkout"])

    def test_pending_coupon_can_justify_a_check_but_not_a_second_deduction(self):
        lead = self.leads[0]
        lead["url"] = "https://pro.jd.com/activity"
        self.leads[1]["url"] = lead["url"]
        promo = {"name": "满减券", "state": "conditional", "amount_fen": 20000, "evidence": "门槛待核"}
        item = {**self.preview, "id": "item", "stage": "item", "platform": "jd",
                "sku": lead["sku"], "entry": lead["entry"], "url": "https://item.jd.com/",
                "evidence_url": "https://item.jd.com/", "total_fen": None, "promotions": [promo]}
        self.data["offers"].append(item)
        result = plan(self.data)
        self.assertEqual(result["best_checkout"]["total_fen"], 209900)
        self.assertEqual(result["queue"][0]["price_fen"], 211900)
        self.assertEqual(result["queue"][0]["url"], lead["url"])
        self.assertIn("满减券", result["queue"][0]["pending"])
        promo["amount_fen"] = 500
        self.assertEqual(plan(self.data)["queue"], [])

    def test_same_second_newer_price_replaces_even_when_old_price_is_lower(self):
        self.data["offers"].append({**self.preview, "id": "later", "shipping_fen": 4000,
                                    "total_fen": 213900})
        self.assertEqual(plan(self.data)["best_checkout"]["total_fen"], 213900)

    def test_unverified_incomplete_or_expired_is_not_a_checkout(self):
        for change in ({"stage": "cart"}, {"stage": "item"}, {"shipping_fen": None},
                       {"observed_at": self.data["now"]-120}, {"observed_at": self.data["now"]+1},
                       {"total_fen": 500}, {"address_alias": "其他"}):
            with self.subTest(change=change):
                self.data["offers"] = [{**self.preview, **change}]
                self.assertIsNone(plan(self.data)["best_checkout"])
        self.request["budget_fen"] = 200000
        self.data["offers"] = [self.preview]
        self.assertIsNone(plan(self.data)["best_checkout"])
        self.assertEqual(plan(self.data)["queue"], [])
        self.request["budget_fen"] = 211900
        self.data["offers"] = []
        self.assertEqual([r["platform"] for r in plan(self.data)["queue"]], ["jd"])

    def test_missing_or_wrong_item_history_cannot_drive_advice(self):
        for change in ({"same_item": False}, {"condition": "二手"}, {"quantity": 2},
                       {"variant": "其他"}, {"date": "2026-12-09"}, {"eligible": False}):
            with self.subTest(change=change):
                self.data["leads"] = [*self.leads[:3], {**self.leads[3], **change}]
                result = plan(self.data)["timing"]
                self.assertIsNone(result["history"])
                self.assertIsNone(result["gap_fen"])
                self.assertIn("缺少", result["advice"])

    def test_same_date_history_conditions_and_near_calendar_separated(self):
        timing = plan(self.data)["timing"]
        self.assertEqual(timing["history"]["price_fen"], 189900)
        self.assertEqual(timing["conditional_history"]["price_fen"], 169900)
        self.assertEqual(timing["gap_fen"], 20000)
        self.assertEqual(timing["event"]["days"], 5)
        self.assertTrue(timing["event"]["calendar_only"])
        self.assertIn("未确认", timing["advice"])
        self.request["urgent"] = True
        self.assertIn("急用", plan(self.data)["timing"]["advice"])
        self.request.update(urgent=False, wait_days=3)
        self.assertIsNone(plan(self.data)["timing"]["event"])
        self.leads[3]["price_fen"] = 209000
        self.assertIn("可买", plan(self.data)["timing"]["advice"])

    def test_only_applicable_official_dates_beat_calendar(self):
        event = {"platform": "jd", "name": "年终促销", "date": "2026-12-09",
                 "source": "https://item.jd.com/", "applicable": True}
        self.data["events"] = [event, {**event, "date": "2026-12-08", "applicable": False},
                              {**event, "date": "2026-12-06"}]
        timing = plan(self.data)["timing"]
        self.assertEqual(timing["event"]["days"], 2)
        self.assertIn("不保证", timing["advice"])
        event["source"] = "https://jd.com.example.net/"
        with self.assertRaises(InputError):
            plan(self.data)

    def test_china_dates_today_past_and_new_year(self):
        def at(iso):
            self.data["now"] = int(datetime.fromisoformat(iso).replace(tzinfo=CHINA).timestamp())
            self.preview["observed_at"] = self.data["now"]
            self.data["checks"] = {p: {"state": "searched", "detail": "测试"} for p in ("jd", "taobao")}
            return plan(self.data)["timing"]

        self.assertEqual(at("2026-12-12T00:01")["event"]["days"], 0)
        self.assertIsNone(at("2026-12-13T00:01")["event"])
        self.data["events"] = [{"platform": "jd", "name": "元旦活动", "date": "2027-01-01",
                                "source": "https://item.jd.com/", "applicable": True}]
        self.assertEqual(at("2026-12-29")["event"]["days"], 3)
        self.assertEqual(at("2027-06-04")["event"]["name"], "618")
        self.assertEqual(at("2027-11-05")["event"]["name"], "双11")

    def test_ineligible_stale_future_or_unrequested_lead_never_queued(self):
        self.data["offers"] = []
        self.request["platforms"] = ["jd"]
        for change in ({"eligible": False}, {"same_item": False}, {"date": "2026-12-05"},
                       {"date": "2026-12-09"}, {"until": "2026-12-06"}, {"model": "异款"}):
            with self.subTest(change=change):
                self.data["leads"] = [{**self.leads[0], **change}, self.leads[2]]
                result = plan(self.data)
                self.assertEqual(result["queue"], [])
                self.assertEqual(result["missing"], ["jd"])

    def test_plan_deal_inline_no_unapproved_filler_or_second_discount(self):
        coupon = {"id": "满三百减五十", "eligible": True, "threshold_fen": 30000,
                  "discount_fen": 5000, "eligible_subtotal_fen": 30100}
        base = {"id": "单买", "filler_total_fen": 0, "shipping_fen": 0, "fees_fen": 0}
        extra = {**base, "id": "凑单", "filler_total_fen": 1200, "coupon_bundles": [[coupon]]}
        row = {**self.leads[0], "deal": {"product_subtotal_fen": 28900, "baskets": [base, extra]}}
        self.data["leads"] = [row]
        with self.assertRaises(InputError):
            plan(self.data)
        del row["price_fen"]
        self.assertEqual(plan(self.data)["queue"][0]["price_fen"], 28900)
        self.request["allow_filler"] = True
        candidate = plan(self.data)["queue"][0]
        self.assertEqual((candidate["price_fen"], candidate["coupons_to_check"]), (25100, ["满三百减五十"]))
        self.assertEqual(plan(self.data)["best_checkout"]["total_fen"], 209900)
        coupon["eligible"] = False
        self.assertEqual(plan(self.data)["queue"][0]["price_fen"], 28900)
