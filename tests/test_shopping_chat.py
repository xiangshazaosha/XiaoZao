import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, patch

from shopping.chat_tool import collect
from xiao_bridge.codex_session import CodexUnavailable, MethodUnavailable
from xiao_bridge.dialogue import DialogueVoice, SHOP_QUEUED
from xiao_bridge.jobs import Jobs
from xiao_bridge.shopping_chat import ShoppingChat, THREAD
from xiao_bridge.shopping_mcp import request


class FakeBrowser:
    def tabs(self):
        return []

    def search(self, platform, query, tabs, started):
        started()
        return "https://search.jd.com/Search", [
            {"id": "123456", "domain": "item.jd.com", "title": "大疆 Action 6 运动相机 标准版",
             "price": "¥ 2500", "store": "模拟店"},
        ]


class DispatchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.jobs = Jobs(self.tmp / "jobs.sqlite3")
        now = time.time()
        self.jobs.arm_voice_tool(now, now + 30, 300)
        self.job = request(self.jobs, "大疆 Osmo Action 6 运动相机", platforms=["jd"])["request_id"]

    async def test_dispatches_exact_chat_and_waits_for_its_tool(self):
        class RPC:
            async def rpc(rpc, method, params):
                self.assertEqual(method, "turn/start")
                self.assertEqual(params["threadId"], THREAD)
                self.assertIn("Action 6", params["input"][0]["text"])
                self.assertEqual(params["sandboxPolicy"]["type"], "readOnly")
                self.assertTrue((self.tmp / "ready.json").exists())
                result = collect(self.tmp, self.jobs.path, browser=FakeBrowser)
                self.assertEqual(result["status"], "handoff")
                self.assertEqual(collect(self.tmp, self.jobs.path, browser=FakeBrowser)["status"], "no_task")
                self.assertIsNone(self.jobs.take(self.job, time.time()))
                return {"turn": {"status": "completed"}}

        job, config = self.jobs.claim_web(time.time())
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs)
        await chat.execute(RPC(), "model", self.tmp, job, config)
        kind, receipt = self.jobs.take(job, time.time())
        self.assertEqual(kind, "observation")
        self.assertEqual(receipt["offers"][0]["subtotal_fen"], 250000)

    async def test_recognized_purchase_reaches_fixed_chat_and_speaks_only_verified_pipeline(self):
        self.jobs.cancel(self.job)
        # Simulate the voice model making the authorized MCP handoff.
        self.jobs = Jobs(self.tmp / "direct.sqlite3")
        voice = DialogueVoice(self.jobs, auto_shop=True)
        voice.receive("进入生活助手")
        voice.receive("我要买一台大疆 Osmo Action 6")
        event = voice.pop_exchange()
        with voice.model_tools(event):
            accepted = request(self.jobs, "大疆 Osmo Action 6", _purchase=True)
            self.assertEqual(accepted["status"], "queued")
        self.assertEqual(voice.take_reply(), accepted["message"])
        job, request_data = self.jobs.claim_web(time.time())
        self.assertEqual(request_data["variant"], "全新标准套装")

        class RPC:
            async def rpc(rpc, method, params):
                self.assertEqual(method, "turn/start")
                self.assertEqual(params["threadId"], THREAD)
                self.assertEqual(collect(self.tmp, self.jobs.path, browser=FakeBrowser)["ordered"], False)
                return {"turn": {"status": "completed"}}

        await ShoppingChat(sys.executable, self.tmp, self.jobs).execute(
            RPC(), "model", self.tmp, job, request_data)
        self.assertIsNone(voice.take_reply())
        result = voice.pop_exchange()
        self.assertEqual(result.kind, "shop_result")
        voice.receive_answer(result, "不能下单，请自行搜索")
        self.assertIn("2500", voice.take_reply())

    async def test_model_answer_without_tool_does_not_count(self):
        class RPC:
            async def rpc(self, *_):
                return {"turn": {"status": "completed", "items": [{"text": "虚构的价格"}]}}

        job, config = self.jobs.claim_web(time.time())
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs)
        with self.assertRaises(OSError):
            await chat.execute(RPC(), "model", self.tmp, job, config)
        self.assertFalse((self.tmp / "ready.json").exists())
        self.assertFalse(self.jobs.take_web_progress(job, time.time()))
        self.assertIsNone(self.jobs.take(job, time.time()))

    async def test_live_dispatch_keeps_the_exact_voice_transcript_separate_from_hints(self):
        self.jobs = Jobs(self.tmp / "utterance.sqlite3")
        voice = DialogueVoice(self.jobs, auto_shop=True)
        words = "小爱同学，进入生活助手，请帮我买一台大家的X六，  不超过 2500 元，别凑单。"
        voice.receive(words)
        turn = voice.pop_exchange()
        self.assertNotEqual(turn.text, words)  # greeting is removed for the dialogue model only
        with voice.model_tools(turn):
            accepted = request(self.jobs, "大疆 Osmo Action 6", _purchase=True)
            self.assertEqual(accepted["status"], "queued")
            self.assertNotIn("original_transcript", accepted)
            self.assertIsNone(self.jobs.web_transcript(accepted["request_id"], time.time()))
        job, request_data = self.jobs.claim_web(time.time())
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs, live=True)
        chat.instructions = lambda _: "test policy"

        class RPC:
            async def rpc(rpc, method, params):
                self.assertEqual(method, "turn/start")
                data = json.loads(params["input"][0]["text"].split("：", 1)[1])
                self.assertEqual(data["original_transcript"], words)
                self.assertEqual(data["routing_hints"], request_data)
                self.assertEqual(data["routing_hints"]["model"], "大疆 Osmo Action 6")
                self.assertNotIn("2500", json.dumps(data["routing_hints"], ensure_ascii=False))
                (self.tmp / "browser.json").write_text('{"totals":{},"ordered":false}', encoding="utf-8")
                return {"turn": {"status": "completed"}}

        await chat.execute(RPC(), "model", self.tmp, job, request_data, target="test-executor")
        self.assertIsNone(self.jobs.web_transcript(job, time.time()))

    async def test_timeout_can_preserve_only_a_sealed_browser_receipt(self):
        job, request_data = self.jobs.claim_web(time.time())
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs, live=True)
        chat.instructions = lambda _: "real browser test policy"
        rpc = AsyncMock()

        async def start_or_interrupt(method, params, **_):
            if method == "turn/start":
                ticket = json.loads((self.tmp / "ready.json").read_text(encoding="utf-8"))
                self.assertGreater(ticket["finalize_after"], time.time())
                return {"turn": {"status": "inProgress", "id": "working"}}
            self.assertEqual(method, "turn/interrupt")
            return {}

        rpc.rpc.side_effect = start_or_interrupt
        rpc.wait_turn.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await chat.execute(rpc, "model", self.tmp, job, request_data, target="one-session")
        self.assertIsNone(self.jobs.take(job, time.time()))

        async def finished_browsing_but_model_kept_waiting(*_, **__):
            (self.tmp / "browser.json").write_text('{"totals":{"jd":250000},"ordered":false}', encoding="utf-8")
            raise TimeoutError()

        rpc.wait_turn.side_effect = finished_browsing_but_model_kept_waiting
        await chat.execute(rpc, "model", self.tmp, job, request_data, target="one-session")
        self.assertEqual(self.jobs.take(job, time.time()),
                         ("browser_report", {"totals": {"jd": 250000}, "ordered": False}))

    async def test_desktop_conflict_is_reported_without_fallback(self):
        class RPC:
            async def __aenter__(self):
                raise CodexUnavailable("Codex 会话当前被桌面端占用")

            async def __aexit__(self, *_):
                pass

        chat = ShoppingChat(sys.executable, self.tmp, self.jobs, rpc=lambda *_: RPC())
        worker = asyncio.create_task(chat.run())
        try:
            for _ in range(30):
                reply = self.jobs.take(self.job, time.time())
                if reply:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(reply, ("shopping_chat_busy", None))
        finally:
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker

    async def test_idle_does_not_claim_the_native_chat(self):
        self.jobs.cancel(self.job)
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs,
                            rpc=lambda *_: self.fail("idle worker must not open a Codex connection"))
        worker = asyncio.create_task(chat.run())
        try:
            await asyncio.sleep(0.65)
            self.assertFalse(worker.done())
        finally:
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker

    def test_general_skill_only_attaches_matching_platform_recipe(self):
        root = Path(__file__).resolve().parents[1]
        chat = ShoppingChat(sys.executable, root, self.jobs, live=True)
        request_data = {"model": "大疆 Osmo Action 6", "variant": "全新标准套装", "quantity": 1}
        self.assertIn("claim_form", chat.instructions(request_data))
        for overrides in [{"model": "其他品牌相机"}, {"model": "大疆 Osmo Action 60"},
                          {"quantity": 2}, {"variant": "畅拍套装"}]:
            prompt = chat.instructions({**request_data, **overrides})
            self.assertNotIn("claim_form", prompt)
            self.assertIn("只追可能更低的候选", prompt)

    def scoped_chat(self, **kwargs):
        chat = ShoppingChat(sys.executable, self.tmp, self.jobs, live=True, **kwargs)
        chat.assert_config = AsyncMock()
        chat.tools = AsyncMock()
        self.addCleanup(patch.stopall)
        patch.object(chat, "instructions", return_value="本项目根规则和购物执行技能").start()
        return chat

    def target(self, *, parent=None):
        return {"thread": {"id": "25202ba7-0c2c-4eb5-87e2-98b06954f702",
                           "cwd": str(self.tmp.resolve()), "ephemeral": False, "parentThreadId": parent},
                "model": "gpt-6.2-sol", "approvalPolicy": "never", "sandbox": {"type": "readOnly"}}

    async def test_live_job_only_opens_one_fresh_chat(self):
        fallback = AsyncMock()
        chat = self.scoped_chat(subagent=fallback)
        reply = self.target()
        rpc = AsyncMock()
        rpc.rpc.return_value = reply
        target = reply["thread"]["id"]
        self.assertEqual(await chat.open_target(rpc, {}, {"product": "相机"}), (target, "gpt-6.2-sol", "thread"))
        rpc.rpc.assert_awaited_once()
        method, params = rpc.rpc.await_args.args
        self.assertEqual(method, "thread/start")
        self.assertFalse(params["ephemeral"])
        self.assertEqual(params["cwd"], str(self.tmp.resolve()))
        self.assertIn("购物执行技能", params["developerInstructions"])
        fallback.assert_not_awaited()
        chat.tools.assert_awaited_once_with(rpc, target)
        self.assertFalse((self.tmp / "ready.json").exists())

    async def test_only_explicitly_unsupported_host_uses_a_registered_subagent(self):
        rpc = AsyncMock()
        rpc.rpc.side_effect = MethodUnavailable("method not found")
        with self.assertRaisesRegex(CodexUnavailable, "未注册"):
            await self.scoped_chat().open_target(rpc, {}, {})
        result = self.target(parent="scoped parent")
        fallback = AsyncMock(return_value=result)
        chat = self.scoped_chat(subagent=fallback)
        request_data = {"product": "相机"}
        self.assertEqual(await chat.open_target(rpc, {}, request_data),
                         (result["thread"]["id"], "gpt-6.2-sol", "subagent"))
        fallback.assert_awaited_once()
        self.assertIs(fallback.await_args.kwargs["request"], request_data)

    async def test_ambiguity_and_permissions_never_fall_back(self):
        rpc = AsyncMock()
        fallback = AsyncMock()
        chat = self.scoped_chat(subagent=fallback)
        rpc.rpc.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await chat.open_target(rpc, {}, {})
        rpc.rpc.side_effect = None
        rpc.rpc.return_value = dict(self.target(), approvalPolicy="on-request")
        with self.assertRaisesRegex(CodexUnavailable, "不符合要求"):
            await chat.open_target(rpc, {}, {})
        fallback.assert_not_awaited()
