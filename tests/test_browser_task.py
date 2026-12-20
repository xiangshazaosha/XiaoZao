from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import Mock

from shopping.browser_task import TaskBrowser, clean_snapshot, page
from xiao_bridge.jobs import Jobs
from xiao_bridge.shopping_mcp import request


class BrowserTaskTests(TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.jobs = Jobs(Path(td.name) / "jobs.db")

    def queue(self, purchase):
        now = time.time()
        token = self.jobs.arm_voice_tool(now, now + 45, 300, purchase_allowed=purchase)
        r = request(self.jobs, "大疆 Osmo Action 6", _purchase=purchase, now=now)
        self.jobs.finish_voice_tool(token)
        job, payload = self.jobs.claim_web(now)
        self.assertEqual(r["request_id"], job)
        return job, payload

    def test_read_only_and_revoked_cannot_mutate(self):
        for purchase in (False, True):
            job, payload = self.queue(purchase)
            tab = 4

            class Browser:
                def tabs(self):
                    return [{"tabId": tab, "url": "https://cart.jd.com/cart.action"}]

                def _call(self, *args):
                    raise AssertionError("unauthorized click reached bridge")

            b = TaskBrowser({"job": job, "request": payload}, self.jobs, browser=Browser())
            b.tabs[tab] = "jd"
            if purchase:
                self.assertTrue(self.jobs.allows_purchase(job, time.time()))
                self.jobs.revoke_purchase(job)
            self.assertEqual(b.operate("cart_select", tab=tab, value="10196595910958"),
                             {"status": "purchase_not_authorized"})
            with self.assertRaises(ValueError):
                b.operate("pay", tab=tab)
            self.jobs.cancel(job)

    def test_cannot_use_payment_origin_or_unrelated_tab(self):
        self.assertIsNone(page("https://pays.jd.com/checkout"))
        self.assertIsNone(page("https://trade.jd.com.example.test/shopping/order/getOrderInfo.action"))
        self.assertNotIn("12345678901", clean_snapshot("- text: 收货人 12345678901\n- text: 立即支付"))

    def scoped(self, site, url, *, purchase=False):
        job, payload = self.queue(purchase)
        browser = Mock()
        browser.tabs.return_value = [{"tabId": 4, "url": url}]
        task = TaskBrowser({"job": job, "request": payload}, self.jobs, browser=browser)
        task.tabs[4] = site
        return task, browser

    def test_cards_use_one_read_rank_dedupe_keep_coupon_terms_and_page_only_on_demand(self):
        task, browser = self.scoped("jd", "https://search.jd.com/Search?keyword=大疆+Osmo+Action+6")
        rows = [{"id": str(123450+i), "domain": "item.jd.com", "title": "大疆 Osmo Action 6 标准套装",
                 "price": str(2600-i), "hints": "券满1500减100"} for i in range(12)]
        rows.extend([rows[0], {**rows[0], "price": "1000", "hints": "激活后发"},
                     {**rows[0], "title": "大疆 Osmo Action 6 标准套装 13800002222"}])
        browser._call.return_value = {"value": {"state": "results", "host": "search.jd.com", "path": "/Search",
                                               "query": "大疆 Osmo Action 6", "rows": rows}}
        first = task.operate("inspect", tab=4)
        self.assertEqual([call.args[0] for call in browser._call.call_args_list], ["evaluate"])
        self.assertNotIn("text", first)
        self.assertEqual(first["remaining"], 5)
        self.assertEqual(first["links"][0]["price"], "2589")
        self.assertEqual(first["links"][0]["hints"], "券满1500减100")
        self.assertEqual(len(task.listings), 12)
        self.assertEqual(task.receipt()["references"], {"jd": 258900})
        rest = task.operate("inspect", tab=4, value="more")
        self.assertEqual(rest["remaining"], 0)
        self.assertEqual(len(rest["links"]), 5)
        self.assertEqual(browser._call.call_count, 1)
        browser.follow.assert_called_once_with(4)
        self.assertNotIn("13800002222", str(rest))
        self.assertFalse(any(r in first["links"] for r in rest["links"]))
        browser._call.return_value = {"tree_text": "- text: 运费待核实"}
        self.assertIn("运费", task.operate("inspect", tab=4, value="text")["text"])
        self.assertEqual(browser._call.call_args.args[0], "snapshot")

    def test_continuation_cannot_cross_pages_or_make_stale_evidence_fresh(self):
        task, browser = self.scoped("pdd", "https://mobile.yangkeduo.com/search_result.html?x=1")
        clock = [time.time()]
        task.clock = lambda: clock[0]
        browser._call.return_value = {"value": [f"大疆 ¥{x}" for x in range(100, 110)]}
        task.operate("inspect", tab=4)
        browser.tabs.return_value[0]["url"] = "https://mobile.yangkeduo.com/search_result.html?x=2"
        browser._call.return_value = {"value": [f"大疆 ¥{x}" for x in range(200, 210)]}
        changed = task.operate("inspect", tab=4, value="more")
        self.assertEqual(changed["cards"][0], "大疆 ¥200")
        clock[0] += 121
        browser._call.return_value = {"value": ["大疆 ¥300"]}
        fresh = task.operate("inspect", tab=4, value="more")
        self.assertEqual(fresh["cards"], ["大疆 ¥300"])
        self.assertEqual(browser._call.call_count, 3)

    def test_empty_cards_fall_back_but_verification_does_not_retry(self):
        task, browser = self.scoped("taobao", "https://s.taobao.com/search?q=大疆+Osmo+Action+6")
        browser._call.side_effect = [{"value": {"state": "waiting"}}, {"tree_text": "- text: 搜索"},
                                     {"value": {"state": "blocked"}}]
        self.assertIn("搜索", task.operate("inspect", tab=4)["text"])
        self.assertEqual(task.operate("inspect", tab=4)["status"], "verification_required")
        self.assertEqual(browser._call.call_count, 3)

    def test_pdd_cards_are_not_checkout_evidence(self):
        task, browser = self.scoped("pdd", "https://mobile.yangkeduo.com/search_result.html")
        cards = ["大疆 仅激活 ¥79", "大疆 配件 ¥5"] + [f"大疆 ¥{x}" for x in range(120, 129)]
        browser._call.return_value = {"value": cards + ["大疆 ¥100", "大疆 ¥100"]}
        result = task.operate("inspect", tab=4)
        self.assertEqual(result["cards"][:2], ["大疆 ¥100", "大疆 ¥120"])
        self.assertEqual(result["remaining"], 4)
        self.assertEqual(browser._call.call_count, 1)
        self.assertEqual(task.receipt(), {"ordered": False, "totals": {}})

    def test_no_unspecified_variant_in_pdd_search(self):
        task, browser = self.scoped("pdd", "https://mobile.yangkeduo.com/relative_goods.html")
        task.req.update(model="演示机 A100", variant="未指定")
        browser._call.side_effect = [{"tree_text": "- searchbox [ref=e123]"}, {"success": True}]
        task.operate("pdd_fill", tab=4)
        self.assertEqual(browser._call.call_args.args[1]["value"], "演示机 A100")

    def test_tmall_frame_from_first_snapshot_is_reused(self):
        task, browser = self.scoped("taobao", "https://detail.tmall.com/item.htm?id=123456")
        browser._call.side_effect = [
            {"tree_text": "- text: 大疆", "frames": [{"url": "https://pages.tmall.com/", "frame": "#f1"}]},
            {"text": "已选: 私人收货信息\n补贴已领"}]
        info = task.operate("inspect", tab=4)
        self.assertEqual([c.args[0] for c in browser._call.call_args_list], ["snapshot", "read_page"])
        self.assertEqual(info["subsidy"], "补贴已领")

    def test_current_preview_only_then_scoped_final_recheck(self):
        task, browser = self.scoped("jd", "https://trade.jd.com/shopping/order/getOrderInfo.action")
        browser.tabs.return_value.extend([
            {"tabId": 8, "url": "https://mobile.yangkeduo.com/order_checkout.html"},
            {"tabId": 9, "url": "https://buy.tmall.com/order/confirm_order.htm"}])
        task.tabs[8] = "pdd"
        task.previews.update({4, 8})
        browser._call.side_effect = [
            {"tree_text": "- text: 立即支付"},
            {"value": {"host": "trade.jd.com", "path": "/shopping/order/getOrderInfo.action",
                       "label": "立即支付", "amount": "2499"}},
            {"value": {"host": "trade.jd.com", "path": "/shopping/order/getOrderInfo.action",
                       "label": "立即支付", "amount": "2500"}},
            {"value": {"host": "mobile.yangkeduo.com", "path": "/order_checkout.html",
                       "label": "立即支付", "amount": "2380"}}]
        self.assertEqual(task.operate("inspect", tab=4)["checkout"][0]["total_fen"], 249900)
        self.assertEqual([c.args[1]["tabId"] for c in browser._call.call_args_list], [4, 4])
        self.assertEqual(task.receipt()["totals"], {"jd": 250000, "pdd": 238000})
        self.assertEqual([c.args[1]["tabId"] for c in browser._call.call_args_list], [4, 4, 4, 8])

    def test_reuse_only_own_exact_still_open_page(self):
        task, browser = self.scoped("jd", "https://item.jd.com/123456.html")
        task.opened["https://item.jd.com/123456.html"] = 4
        result = task.operate("item", platform="jd", value="123456")
        self.assertTrue(result["reused"])
        browser.follow.assert_called_once_with(4)
        browser._call.assert_not_called()
        browser.tabs.return_value[0]["url"] = "https://item.jd.com/654321.html"
        browser._call.side_effect = [{"tabs": []}, {"tabId": 8}]
        self.assertEqual(task.operate("item", platform="jd", value="123456")["tab"], 8)

    def test_coupon_cannot_be_repeated_by_changing_label(self):
        task, browser = self.scoped("pdd", "https://mobile.yangkeduo.com/order_checkout.html", purchase=True)
        self.assertEqual(task.operate("coupon", tab=4)["status"], "preview_not_verified")
        task.previews.add(4)
        browser._call.return_value = {"value": "clicked"}
        self.assertEqual(task.operate("coupon", tab=4)["status"], "clicked")
        self.assertEqual(task.operate("coupon", tab=4, value="再领")["status"], "already_attempted")
        self.assertEqual(browser._call.call_count, 1)

    def test_listing_reference_is_tied_to_matching_product_query_and_freshness(self):
        job, payload = self.queue(False)
        clock = [time.time()]

        class Browser:
            query = "大疆 Osmo Action 6"

            def tabs(self):
                return [{"tabId": 4, "url": "https://search.jd.com/Search?keyword=大疆+Osmo+Action+6"}]

            def _call(self, action, args):
                if action == "snapshot":
                    return {"tree_text": ""}
                if action != "evaluate":
                    raise AssertionError(action)
                return {"value": {"state": "results", "host": "search.jd.com", "path": "/Search",
                                  "query": self.query, "rows": [
                    {"domain": "item.jd.com", "id": "123456", "title": "大疆 Osmo Action 6 全新标准套装", "price": "2500"},
                    {"domain": "item.jd.com", "id": "123457", "title": "大疆 Osmo Action 6 畅拍套装", "price": "2000"},
                    {"domain": "item.jd.com", "id": "123458", "title": "大疆 Osmo Action 6 标准套装 二手", "price": "1000"},
                ]}}

        browser = Browser()
        b = TaskBrowser({"job": job, "request": payload}, self.jobs, browser=browser, clock=lambda: clock[0])
        b.tabs[4] = "jd"
        browser.query = "上一个搜索"
        self.assertNotIn("links", b.operate("inspect", tab=4))
        self.assertEqual(b.receipt(), {"totals": {}, "ordered": False})
        browser.query = "大疆 Osmo Action 6"
        self.assertIn("links", b.operate("inspect", tab=4))
        self.assertEqual(b.receipt(), {"totals": {}, "references": {"jd": 250000}, "ordered": False})
        clock[0] += 121
        self.assertEqual(b.receipt(), {"totals": {}, "ordered": False})
