from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shopping.voice_reader import ReadError, observe, work_once
from xiao_bridge.bridge import VoiceBridge
from xiao_bridge.dialogue import (
    DialogueVoice, SHOP_CHECKOUT, SHOP_COUPON, SHOP_PURCHASE_STARTED, SHOP_QUEUED, SHOP_STARTED,
)
from xiao_bridge.jobs import Jobs
from xiao_bridge.shopping_mcp import request


class ShoppingWorkerTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.jobs = Jobs(Path(folder.name) / "queue.sqlite3")
        self.wall = 1_796_620_000
        self.mono = 10
        self.voice = DialogueVoice(self.jobs, auto_shop=True, clock=lambda: self.mono,
                                   wall_clock=lambda: self.wall)

    def queue(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("买大疆 Action 6")
        turn = self.voice.pop_exchange()
        with self.voice.model_tools(turn):
            result = request(self.jobs, "大疆 Osmo Action 6 运动相机", now=self.wall)
        self.voice.receive_answer(turn, "已提交，未获取报价。")
        self.assertEqual("queued", result["status"])
        return result["request_id"]

    def test_model_owns_routing_and_immediate_queue_ack(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("帮我买一个大家的X六")
        turn = self.voice.pop_exchange()
        self.assertEqual("帮我买一个大家的X六", turn.text)
        self.assertEqual(self.jobs.pending(self.wall), [])
        with self.voice.model_tools(turn):
            outcome = request(self.jobs, "大疆 Osmo Action 6", now=self.wall, _purchase=True)
            self.assertEqual(outcome["intent"], "purchase")
            self.assertEqual(outcome["message"], "大疆 Osmo Action 6 标准套装已提交比价，我会找券和凑单优惠。")
            self.assertEqual(self.voice.take_playback(), (outcome["message"], False))
            self.assertIsNone(self.voice.take_reply())
        self.voice.receive_answer(turn, "已交给购物助手排队。")
        ident, item = self.jobs.claim_web(self.wall)
        self.assertEqual(outcome["request_id"], ident)
        self.assertTrue(self.jobs.start_web(ident, self.wall, "search"))
        self.assertEqual(self.voice.take_reply(), SHOP_PURCHASE_STARTED)
        self.assertTrue(self.jobs.start_web(ident, self.wall, "checkout"))
        self.voice.receive("什么时候下单？")
        followup = self.voice.pop_exchange()
        self.assertEqual(followup.shopping_context["stage"], "checkout")
        self.assertEqual(followup.shopping_context["request"], item)
        self.assertEqual(followup.shopping_context["request_id"], ident)

    def test_idle_stops_input_but_accepted_shopping_announces_evidence_and_timeout_once(self):
        job = self.queue()
        self.assertEqual(self.voice.take_reply(), SHOP_QUEUED)
        self.assertEqual(self.jobs.claim_web(self.wall)[0], job)
        self.mono += 55
        self.wall += 55
        self.assertFalse(self.voice.accepts("讲个笑话"))
        self.jobs.start_web(job, self.wall, "coupon")
        self.assertEqual(self.voice.take_reply(), SHOP_COUPON)
        self.jobs.start_web(job, self.wall, "search")
        self.assertIsNone(self.voice.take_reply())
        self.jobs.start_web(job, self.wall, "checkout")
        self.assertEqual(self.voice.take_reply(), SHOP_CHECKOUT)
        self.assertIsNone(self.voice.take_reply())
        self.jobs.complete(job, "shopping_chat_timeout", None, self.wall)
        self.assertIsNone(self.voice.take_reply())
        result = self.voice.pop_exchange()
        self.voice.receive_answer(result, "不要用模型自造价格")
        self.assertIn("超时", self.voice.take_reply())
        self.assertIsNone(self.voice.take_reply())

    def test_only_model_action_and_live_purchase_authorization_create_job(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("帮我查大疆 Action 6 多少钱，不买")
        event = self.voice.pop_exchange()
        with self.voice.model_tools(event):
            self.assertEqual("purchase_not_authorized",
                             request(self.jobs, "大疆 Action 6", now=self.wall,
                                     _purchase=True)["status"])
            quote = request(self.jobs, "大疆 Action 6", now=self.wall)
            self.assertEqual(quote["intent"], "quote")
            self.assertEqual("already_queued", request(self.jobs, "大疆 Action 6", now=self.wall)["status"])
        self.assertFalse(self.jobs.allows_purchase(quote["request_id"], self.wall))

    def test_model_cannot_queue_after_exit(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("买大疆 Action 6")
        event = self.voice.pop_exchange()
        self.voice.receive("退出生活助手")
        with self.voice.model_tools(event):
            self.assertEqual("voice_session_inactive", request(self.jobs, "大疆 Action 6", now=self.wall)["status"])
        self.assertIsNone(self.jobs.claim_web(self.wall))

    def test_claim_once_and_send_start_and_result_without_blocking_conversation(self):
        job_id = self.queue()
        self.assertEqual(self.voice.take_playback(), (SHOP_QUEUED, False))  # no wake on progress
        test = self

        class Browser:
            def tabs(self):
                return []

            def search(self, platform, query, tabs, on_start):
                if platform == "taobao":
                    raise ReadError("no_readable_results")
                test.assertIsNone(test.jobs.claim_web(test.wall))  # already claimed
                on_start()
                test.assertEqual(SHOP_STARTED, test.voice.take_reply())
                test.assertIsNone(test.voice.take_reply())
                test.voice.receive("讲个笑话")
                turn = test.voice.pop_exchange()
                test.assertEqual("talk", turn.kind)
                test.voice.receive_answer(turn, "一个简短的笑话。")
                test.assertEqual(("一个简短的笑话。", True), test.voice.take_playback())
                return "https://search.jd.com/Search", [
                    {"id": "123456", "domain": "item.jd.com", "price": "¥ 2548 . 3",
                     "store": "示例店", "label": "国补领后价", "title": "大疆 Action 6 运动相机 标准版"},
                    {"id": "234567", "domain": "item.jd.com", "price": "¥ 9",
                     "title": "适用大疆 Action 6 标准版 保护壳"},
                    {"id": "345678", "domain": "item.jd.com", "price": "¥ 99",
                     "title": "大疆 Action 6 运动相机 畅拍套装"},
                ]

        self.assertTrue(work_once(self.jobs, Browser(), clock=lambda: self.wall))
        self.assertFalse(work_once(self.jobs, Browser(), clock=lambda: self.wall))
        self.mono += 50
        self.assertIsNone(self.voice.take_reply())  # receipt is queued for the chat
        event = self.voice.pop_exchange()
        self.assertEqual("shop_result", event.kind)
        self.assertIn("京东页面显示2548.30元（优惠条件未核实）", event.receipt)
        self.assertIn("仅供参考", event.receipt)
        self.assertIn("淘宝天猫、拼多多未能完成核验", event.receipt)
        self.assertNotIn("99元", event.receipt)
        self.voice.receive_answer(event, "测试模型幻觉：一块钱")
        self.assertEqual((event.receipt, False), self.voice.take_playback())  # idle expiry
        self.assertFalse(self.jobs.start_web(job_id, self.wall))

    def test_reference_receipt_never_replaces_a_verified_checkout(self):
        for totals, reference in [({}, True), ({"taobao": 299800}, False)]:
            job = self.queue()
            receipt = {"totals": totals, "references": {"jd": 249900}, "ordered": False}
            voice = VoiceBridge(self.jobs, clock=lambda: self.wall)
            voice.active = job
            self.jobs.complete(job, "browser_report", receipt, self.wall)
            reply = voice.take_reply()
            self.assertIn("未下单", reply)
            if reference:
                self.assertIn("页面参考价2499元", reply)
                self.assertIn("未核实结算", reply)
            else:
                self.assertIn("结算显示2998元", reply)
                self.assertNotIn("2499元", reply)

    def test_extension_disconnected_returns_result_without_starting(self):
        self.queue()
        self.assertEqual(self.voice.take_reply(), SHOP_QUEUED)

        class Offline:
            def tabs(self):
                raise ReadError("extension_not_connected")

        self.assertTrue(work_once(self.jobs, Offline(), clock=lambda: self.wall))
        self.assertIsNone(self.voice.take_reply())
        event = self.voice.pop_exchange()
        self.assertIn("未能完成核验", event.receipt)
        self.assertNotIn("正在", event.receipt)
        self.assertFalse(work_once(self.jobs, Offline(), clock=lambda: self.wall))

    def test_explicit_exit_keeps_result_in_chat_without_broadcast(self):
        job_id = self.queue()
        self.voice.receive("退出生活助手")
        self.jobs.complete(job_id, "unavailable", None, self.wall)
        self.assertIsNone(self.voice.take_reply())
        event = self.voice.pop_exchange()
        self.voice.receive_answer(event, "假的")
        self.assertIsNone(self.voice.take_reply())

    def test_only_unverified_platform_does_not_open_browser(self):
        class NoBrowser:
            pass

        result = observe({"model": "大疆 Osmo Action 6", "variant": "全新标准套装",
                          "quantity": 1, "platforms": ["pdd"]},
                         NoBrowser(), lambda: self.fail("unexpected start"))
        self.assertEqual("unavailable", result["checks"]["pdd"]["state"])
        self.assertEqual([], result["offers"])
