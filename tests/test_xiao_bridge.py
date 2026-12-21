import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from shopping.compare import compare
from xiao_bridge.bridge import VoiceBridge, route, spoken_result
from xiao_bridge.codex_session import (
    CodexNotReady, CodexSession, CodexUnavailable, FEATURES_OFF, input_for,
    spoken_answer, validate_control_url, voice_instructions,
)
from xiao_bridge.dialogue import DialogueVoice, Exchange
from xiao_bridge.jobs import Jobs
from xiao_bridge.shopping_mcp import request as model_compare


FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "compare.fixture.json"
QUERY = "小爱同学，生活助手，购物：查示例 A100 黑色 256GB"


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def observed_test_data(now):
    data = fixture()
    data.pop("now")
    data["data_source"] = "browser"
    for row in data["offers"]:
        row["observed_at"] = now - 1
    return data


class VoiceTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        path = Path(self.folder.name) / "jobs.sqlite3"
        self.jobs, self.desk = Jobs(path), Jobs(path)
        self.now = 1_796_620_000
        self.voice = VoiceBridge(self.jobs, wait_seconds=300, clock=lambda: self.now)

    def test_prefix_and_read_only_scope(self):
        self.assertIsNone(self.voice.receive("小爱同学，明天天气如何"))
        self.assertIsNone(self.voice.receive("请问生活助手购物怎么连接"))
        self.assertIn("哪件商品", self.voice.receive("生活助理购物。"))
        self.assertIn("没有查询", self.voice.receive("生活助手购物测试连接"))
        self.assertIn("没有查询", self.voice.receive("小爱同学，购物测试。"))
        self.assertIn("没有查询", self.voice.receive("生活助手购物，测试链接"))
        self.assertIn("没有查询", self.voice.receive("生活助手测试连接"))
        self.assertIsNone(self.voice.receive("生活助手帮我查手机"))
        self.assertIsNone(self.voice.receive("我要对购物测试写文档"))
        self.assertIn("不领券、不加购、不下单", self.voice.receive("生活助手购物帮我下单"))
        self.assertEqual(self.desk.pending(self.now), [])
        self.assertEqual(route(QUERY), ("compare", "查示例 A100 黑色 256GB"))

    def test_round_trip_from_recognized_speech_to_broadcast(self):
        self.assertIn("已交给电脑", self.voice.receive(QUERY))
        self.assertIn("上一条", self.voice.receive(QUERY))
        job, = self.desk.pending(self.now)
        self.assertEqual(job["scope"], "read_only_shopping")
        self.assertEqual(job["query"], "查示例 A100 黑色 256GB")
        self.assertIsNone(self.voice.take_reply())
        data = observed_test_data(self.now)
        data["offers"][0]["evidence"] = "内部备注，不朗读"
        self.desk.complete(job["id"], "observation", data, self.now)
        self.assertEqual(self.desk.pending(self.now), [])
        with self.assertRaises(ValueError):
            self.desk.complete(job["id"], "unavailable", None, self.now)
        spoken = self.voice.take_reply()
        self.assertIn("本次查到且核实的最低实付是淘宝天猫，2199元", spoken)
        self.assertIn("京东商品小计2099元，只有参考报价，实付未核实", spoken)
        self.assertIn("拼多多未能完成核验", spoken)
        self.assertNotIn("内部备注", spoken)
        self.assertIsNone(self.voice.take_reply())

    def test_fixture_and_clock_override_are_not_accepted_by_live_listener(self):
        self.voice.receive(QUERY)
        job, = self.desk.pending(self.now)
        with self.assertRaises(ValueError):
            self.desk.complete(job["id"], "observation", fixture(), self.now)
        data = observed_test_data(self.now)
        data["now"] = self.now
        with self.assertRaises(ValueError):
            self.desk.complete(job["id"], "observation", data, self.now)
        self.assertIsNone(self.voice.take_reply())

    def test_stale_price_is_checked_again_at_playback(self):
        self.voice.receive(QUERY)
        self.desk.complete(self.voice.active, "observation", observed_test_data(self.now), self.now)
        self.now += 120
        spoken = self.voice.take_reply()
        self.assertIn("没有核实到", spoken)
        self.assertNotIn("2199元", spoken)

    def test_desktop_can_clarify_or_report_unavailable(self):
        self.voice.receive(QUERY)
        self.desk.complete(self.voice.active, "clarify", "variant", self.now)
        self.assertIn("明确商品规格", self.voice.take_reply())
        self.voice.receive(QUERY)
        self.desk.complete(self.voice.active, "unavailable", None, self.now)
        self.assertIn("没能取得报价", self.voice.take_reply())

    def test_expiry_rejects_late_or_unrelated_response(self):
        self.voice.receive(QUERY)
        with self.assertRaises(ValueError):
            self.desk.complete("wrong id", "unavailable", None, self.now)
        self.now += 300
        with self.assertRaises(ValueError):
            self.desk.complete(self.voice.active, "unavailable", None, self.now)
        self.assertEqual(self.desk.pending(self.now), [])
        self.assertIn("时限内", self.voice.take_reply())
        self.voice.receive(QUERY)
        self.voice.close()
        self.assertEqual(self.desk.pending(self.now), [])

    def test_fixture_is_marked_in_demo_voice(self):
        data = fixture()
        result = compare(data["request"], data["offers"], checks=data["checks"],
                         now=data["now"], data_source="fixture")
        self.assertTrue(spoken_result(result).startswith("这是模拟数据。"))


class DialogueTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.jobs = Jobs(Path(folder.name) / "queue.sqlite3")
        self.now = 20
        self.wall = 1_796_620_000
        self.voice = DialogueVoice(self.jobs, clock=lambda: self.now, wall_clock=lambda: self.wall)

    def test_outside_mode_does_not_proxy_any_native_command(self):
        for query in ("开灯", "现在几点", "帮我买一台小米 17", "生活助手购物，查手机多少钱", "生活助手测试连接", "退出生活助手"):
            self.assertFalse(self.voice.accepts(query))
            self.assertIsNone(self.voice.receive(query))
        self.assertEqual(self.jobs.pending(self.wall), [])
        self.assertIsNone(self.voice.pop_exchange())

    def test_explicit_entry_and_question_can_share_one_utterance(self):
        for sentence, expected in (
            ("小爱同学。打开小灶，帮我查一下这台相机。", "帮我查一下这台相机。"),
            ("打开小造帮我查 A100 的价格", "帮我查 A100 的价格"),
            ("小爱同学，进入生活助手，请帮我比价。", "请帮我比价。"),
            ("进入生活助手模式帮我查A100多少钱", "帮我查A100多少钱"),
        ):
            self.assertTrue(self.voice.accepts(sentence))
            self.assertEqual(self.voice.receive(sentence), "小爱乐意为您效劳。")
            turn = self.voice.pop_exchange()
            self.assertEqual((turn.text, turn.original_transcript), (expected, sentence))
            self.voice.receive("退出生活助手")
        for sentence in ("我想进入生活助手，请教我", "进入生活助手的方式有哪些", "小灶",
                         "打开小灶的方式", "怎样打开小造", "不要打开小灶，帮我查价"):
            self.assertFalse(self.voice.accepts(sentence))
            self.assertIsNone(self.voice.receive(sentence))

    def test_open_xiaozao_once_and_renew_only_on_valid_input(self):
        for name in ("小灶", "小造"):
            self.assertEqual(self.voice.receive(f"小爱同学，打开{name}。"), "小爱乐意为您效劳。")
            self.assertIsNone(self.voice.pop_exchange())
            for question in ("18 加 7", "再加 5 呢？"):
                self.now += 44
                self.assertEqual(self.voice.receive(question), "")
                self.assertEqual(self.voice.pop_exchange().text, question)
            self.now += 20
            self.assertIsNone(self.voice.receive("  "))
            self.now += 25
            self.assertFalse(self.voice.accepts("已经超时"))
            self.voice.receive("打开小灶")
            self.assertIn("切回小爱", self.voice.receive(f"退出{name}"))
            self.assertFalse(self.voice.accepts("下一句属于原生小爱"))

    def test_entry_follow_up_exit_and_inactivity(self):
        self.assertEqual("小爱乐意为您效劳。", self.voice.receive("小爱同学，进入生活助手。"))
        self.now += 44
        self.assertEqual("", self.voice.receive("介绍一下太阳系"))
        turn = self.voice.pop_exchange()
        self.assertEqual((turn.kind, turn.text), ("talk", "介绍一下太阳系"))
        self.now += 1
        self.voice.receive_answer(turn, "太阳系以太阳为中心。")
        self.assertEqual(self.voice.take_reply(), "太阳系以太阳为中心。")
        self.now += 44
        self.assertFalse(self.voice.accepts("继续说"))
        self.assertIsNone(self.voice.receive("继续说"))
        self.voice.receive("进入生活助手")
        self.voice.receive("昨天为什么下雨")
        turn = self.voice.pop_exchange()
        self.assertIn("切回小爱", self.voice.receive("退出生活助手"))
        self.voice.receive_answer(turn, "旧回答不能继续广播。")
        self.assertIsNone(self.voice.take_reply())

    def test_shopping_reuses_local_verified_result_and_journals_it(self):
        self.voice.receive("进入生活助手")
        spoken = "查一下示例 A100 黑色 256GB 多少钱"
        self.assertEqual("", self.voice.receive(spoken))
        start = self.voice.pop_exchange()
        self.assertEqual((start.kind, start.text), ("talk", spoken))
        self.assertEqual(self.jobs.pending(self.wall), [])
        with self.voice.model_tools(start):
            self.assertEqual(model_compare(self.jobs, "示例 A100", "黑色 256GB", now=self.wall)["status"], "queued")
        job, = self.jobs.pending(self.wall)
        self.jobs.complete(job["id"], "observation", observed_test_data(self.wall), self.wall)
        self.assertIsNone(self.voice.take_reply())
        report = self.voice.pop_exchange()
        self.assertIn("本次查到且核实", report.receipt)
        self.voice.receive_answer(report, "假报价1元")
        self.assertIn("2199元", self.voice.take_reply())
        self.assertEqual("", self.voice.receive("再看看京东"))
        followup = self.voice.pop_exchange()
        self.assertEqual(followup.text, "再看看京东")
        with self.voice.model_tools(followup):
            model_compare(self.jobs, "示例 A100", "黑色 256GB", platforms=["jd"], now=self.wall)
        next_job, = self.jobs.pending(self.wall)
        self.assertIn("示例 A100", next_job["query"])
        self.assertIn("平台：京东", next_job["query"])

    def test_after_expiry_only_the_thread_gets_already_requested_result(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("比价示例 A100 黑色 256GB")
        with self.voice.model_tools(self.voice.pop_exchange()):
            model_compare(self.jobs, "示例 A100", "黑色 256GB", now=self.wall)
        job, = self.jobs.pending(self.wall)
        self.now += 45
        self.jobs.complete(job["id"], "unavailable", None, self.wall)
        self.assertIsNone(self.voice.take_reply())
        self.assertIn("没能取得报价", self.voice.pop_exchange().receipt)

    def test_expired_session_cannot_send_queued_question(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("你好")
        self.now += 45
        self.assertIsNone(self.voice.pop_exchange())

    def test_greeting_wait_does_not_consume_first_input_window(self):
        self.voice.receive("进入生活助手")
        self.now += 11  # cloud takes this long to accept the greeting
        self.voice.extend_after_greeting(2.5)
        self.now += 46
        self.assertTrue(self.voice.accepts("继续说"))
        self.now += 2
        self.assertFalse(self.voice.accepts("继续说"))
        self.voice.extend_after_greeting(2.5)
        self.assertFalse(self.voice.accepts("继续说"))

    def test_accepted_answer_can_finish_after_idle_without_admitting_new_speech(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("今天出门带什么")
        turn = self.voice.pop_exchange()
        self.now += 47
        self.assertIsNone(self.voice.receive("音箱恢复原生后的新问题"))
        self.assertIsNone(self.voice.take_reply())
        self.voice.receive_answer(turn, "带伞就好。")
        self.assertEqual(self.voice.take_reply(), "带伞就好。")
        self.now += 14
        self.voice.receive_answer(turn, "太迟的回答。")
        self.assertIsNone(self.voice.take_reply())

    def test_reentering_drops_a_reply_from_the_previous_window(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("旧问题")
        turn = self.voice.pop_exchange()
        self.now += 46
        self.voice.receive("进入生活助手")
        self.voice.receive_answer(turn, "旧回答。")
        self.assertIsNone(self.voice.take_reply())

    def test_natural_buy_request_is_raw_and_does_not_route_itself(self):
        self.voice.receive("进入生活助手")
        sentence = "帮我买一台小米 17 黑色 256GB。"
        self.assertEqual("", self.voice.receive(sentence))
        self.assertEqual(self.voice.pop_exchange().text, sentence)
        self.assertEqual(self.jobs.pending(self.wall), [])

    def test_model_chooses_to_ask_for_details_then_calls_tool(self):
        self.voice.receive("进入生活助手")
        self.assertEqual("", self.voice.receive("我想买东西"))
        self.voice.receive_answer(self.voice.pop_exchange(), "你想买什么？")
        self.assertEqual(self.voice.take_reply(), "你想买什么？")
        self.assertEqual(self.jobs.pending(self.wall), [])
        self.assertEqual("", self.voice.receive("小米 17 黑色 256GB"))
        with self.voice.model_tools(self.voice.pop_exchange()):
            model_compare(self.jobs, "小米 17", "黑色 256GB", now=self.wall)
        job, = self.jobs.pending(self.wall)
        self.assertEqual(job["scope"], "read_only_shopping")

    def test_action_6_example_is_available_to_the_model_and_queues_read_only(self):
        prompt = voice_instructions(True)
        for phrase in ("大家的X六", "大疆的ACTION六", "大疆 DJI Osmo Action 6", 'intent="quote"', 'intent="purchase"'):
            self.assertIn(phrase, prompt)
        self.assertNotIn("买大疆 Action 6", voice_instructions(False))
        query = "帮我购买一个大江X六"
        self.voice.receive("进入生活助手")
        self.voice.receive(query)
        event = self.voice.pop_exchange()
        self.assertEqual(input_for(event)["input"][0]["text"], query)
        self.assertEqual(self.jobs.pending(self.wall), [])
        with self.voice.model_tools(event):
            result = model_compare(self.jobs, "大疆 DJI Osmo Action 6 运动相机", "全新标准套装", now=self.wall)
        self.assertEqual(result["status"], "queued")
        job, = self.jobs.pending(self.wall)
        self.assertEqual(job["scope"], "read_only_shopping")
        self.assertIn("规格：全新标准套装；数量：1", job["query"])

    def test_tool_cannot_order_or_act_after_voice_exit(self):
        self.voice.receive("进入生活助手")
        self.voice.receive("帮我买小米 17，直接付款")
        with self.voice.model_tools(self.voice.pop_exchange()):
            self.assertEqual(model_compare(self.jobs, "小米 17，直接付款", now=self.wall)["status"], "needs_details")
            self.voice.receive("退出生活助手")
            self.assertEqual(model_compare(self.jobs, "小米 17", now=self.wall)["status"], "voice_session_inactive")
        self.assertEqual(self.jobs.pending(self.wall), [])


class CodexCheckTest(unittest.IsolatedAsyncioTestCase):
    async def test_compact_uses_native_rpc_and_waits_for_receipt(self):
        from collections import deque
        from contextlib import asynccontextmanager

        session = object.__new__(CodexSession)
        session.thread = "00000000-0000-4000-8000-000000000001"
        session.prepare = AsyncMock(return_value="gpt-6.2-sol")
        rpc = SimpleNamespace(rpc=AsyncMock(return_value={}), wait_compact=AsyncMock(),
                              turns=deque(), compactions=deque())

        @asynccontextmanager
        async def connection():
            yield rpc

        session.connection = connection
        await session.compact()
        rpc.rpc.assert_awaited_once_with("thread/compact/start", {"threadId": session.thread})
        rpc.wait_compact.assert_awaited_once_with(session.thread)
    async def test_voice_turn_and_shopping_receipt_use_high_on_the_bound_model(self):
        from contextlib import asynccontextmanager

        session = object.__new__(CodexSession)
        session.thread = "00000000-0000-4000-8000-000000000001"
        session.shopping = True
        session.prepare = AsyncMock(return_value="gpt-6.2-sol")
        rpc = SimpleNamespace(rpc=AsyncMock(return_value={"turn": {"status": "completed", "items": [
            {"type": "agentMessage", "phase": "final_answer", "text": "测试答复。"}
        ]}}))

        @asynccontextmanager
        async def connection():
            yield rpc

        session.connection = connection
        self.assertEqual(await session.exchange(Exchange("talk", 1, "你好")), "测试答复。")
        self.assertIsNone(await session.exchange(Exchange("shop_result", 1, "买相机", "未取得报价。")))
        for call in rpc.rpc.await_args_list:
            method, params = call.args
            self.assertEqual(method, "turn/start")
            settings = params["collaborationMode"]["settings"]
            self.assertEqual(settings["model"], "gpt-6.2-sol")
            self.assertEqual(settings["reasoning_effort"], "high")
        talk, receipt = (call.args[1] for call in rpc.rpc.await_args_list)
        from xiao_bridge.shopping_chat import THREAD
        self.assertIn("每个有效任务才在同一项目新开购物执行会话",
                      talk["collaborationMode"]["settings"]["developer_instructions"])
        self.assertNotIn(THREAD, talk["collaborationMode"]["settings"]["developer_instructions"])
        self.assertEqual(receipt["input"], [])
        self.assertIn("未取得报价", receipt["toolOutput"]["output"])

    def test_shared_control_requires_a_literal_local_address(self):
        self.assertEqual(validate_control_url("ws://127.0.0.1:4567"), "ws://127.0.0.1:4567")
        for bad in ("ws://0.0.0.0:4567", "ws://127.0.0.1.example:4567", "ws://127.0.0.1:4567/path",
                    "ws://me:secret@127.0.0.1:4567", "ws://127.0.0.1:4567?auth=1", "http://127.0.0.1:4567"):
            with self.assertRaises(ValueError):
                validate_control_url(bad)

    async def test_only_fixed_workspace_and_disabled_empty_tool_rows(self):
        session = object.__new__(CodexSession)
        session.thread = "00000000-0000-4000-8000-000000000001"
        session.workspace = Path.cwd()
        session.shopping = None
        allowed = {"config/read": {"config": {"features": dict.fromkeys(FEATURES_OFF, False),
                   "web_search": "disabled", "mcp_servers": {"local": {"enabled": False}}}},
                   "mcpServerStatus/list": {"data": [{"name": "local", "tools": {}, "resources": []}]},
                   "thread/read": {"thread": {"id": session.thread, "cwd": str(session.workspace),
                                              "status": {"type": "idle"}}},
                   "thread/resume": {"thread": {"id": session.thread}, "sandbox": {"type": "readOnly"},
                                     "approvalPolicy": "never"}}
        rpc = SimpleNamespace(rpc=AsyncMock(side_effect=lambda name, *_: allowed[name]))
        await session.prepare(rpc)
        allowed["mcpServerStatus/list"]["data"][0]["tools"]["unexpected"] = {}
        with self.assertRaises(CodexUnavailable):
            await session.prepare(rpc)

    def test_shopping_receipt_is_tool_output_not_fake_user_input(self):
        event = Exchange("shop_result", 1, "帮我查2199是不是最低", "本次没有核实到实付价。")
        message = input_for(event)
        self.assertEqual(message["input"], [])
        self.assertEqual(json.loads(message["toolOutput"]["output"])["message"], event.receipt)
        self.assertEqual(input_for(Exchange("talk", 1, event.text))["input"][0]["text"], event.text)

    def test_speech_keeps_the_question_but_drops_code_urls_and_logs(self):
        raw = "**你要买哪个型号？**\n```bash\nprivate_command --argument\n```\nDEBUG: raw log\nhttps://example.com/path"
        self.assertEqual(spoken_answer(raw), "你要买哪个型号？")
        self.assertIsNone(spoken_answer("```python\nsecret_call()\n```"))
        self.assertEqual(spoken_answer("实付12.99元。"), "实付12.99元。")

    def test_speech_prefers_complete_sentences_and_only_final_messages(self):
        prefix = "建议选择适合你的配置，先核实实际到手价和所需容量，不必为了赠品升级预算。"
        long = prefix + "后续细节" * 50
        self.assertEqual(spoken_answer(long), prefix)
        turn = {"items": [
            {"type": "agentMessage", "phase": "commentary", "text": "正在处理"},
            {"type": "agentMessage", "phase": "partial_answer", "text": "未完"},
            {"type": "agentMessage", "phase": "final_answer", "text": "你更在意价格还是续航？"},
            {"type": "agentMessage", "text": "兼容格式中没有标记的附注。"},
        ]}
        self.assertEqual(CodexSession._extract(turn), "你更在意价格还是续航？")
        self.assertIsNone(CodexSession._extract({"items": turn["items"][:2]}))


try:
    from xiao_bridge.speaker import Speaker, choose_device, run_bridge
except ModuleNotFoundError as exc:
    reason = f"optional xiaogpt dependencies not installed ({exc.name})"
else:
    reason = ""


@unittest.skipIf(bool(reason), reason)
class AudioAdapterTest(unittest.IsolatedAsyncioTestCase):
    async def test_voice_entry_starts_owner_without_waiting_to_play_greeting(self):
        records, spoken = asyncio.Queue(), asyncio.Queue()
        ready, awaiting_owner = asyncio.Event(), asyncio.Event()

        async def wait_ready(still_allowed):
            if still_allowed():
                awaiting_owner.set()
                await ready.wait()

        starter = SimpleNamespace(start=Mock(return_value=True), wait_ready=AsyncMock(side_effect=wait_ready))
        speaker = SimpleNamespace(next_record=records.get, say=spoken.put)
        codex = SimpleNamespace(exchange=AsyncMock(return_value="回答。"))
        with TemporaryDirectory() as directory, patch("xiao_bridge.speaker.GREETING_PLAYBACK_SECONDS", .01):
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, mute=False, interval=.01, codex=codex,
                                                  owner_starter=starter))
            try:
                records.put_nowait({"query": "普通原生问题"})
                records.put_nowait({"query": "进入生活助手"})
                self.assertEqual(await asyncio.wait_for(spoken.get(), 2), "小爱乐意为您效劳。")
                starter.start.assert_called_once()
                records.put_nowait({"query": "启动期间的问题"})
                await asyncio.wait_for(awaiting_owner.wait(), 2)
                codex.exchange.assert_not_called()
                ready.set()
                self.assertEqual(await asyncio.wait_for(spoken.get(), 2), "回答。")
                codex.exchange.assert_awaited_once()
                self.assertEqual(codex.exchange.call_args.args[0].text, "启动期间的问题")
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_backend_not_ready_reports_unsent_and_next_question_recovers(self):
        records, spoken = asyncio.Queue(), asyncio.Queue()
        speaker = SimpleNamespace(next_record=records.get, say=spoken.put)
        codex = SimpleNamespace(exchange=AsyncMock(side_effect=[
            CodexNotReady("共享后端尚未接管固定会话"), "新的问题已收到。"]))
        with TemporaryDirectory() as directory, patch("xiao_bridge.speaker.GREETING_PLAYBACK_SECONDS", .01):
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, mute=False, interval=.01, codex=codex))
            try:
                records.put_nowait({"query": "进入生活助手"})
                self.assertEqual(await asyncio.wait_for(spoken.get(), 2), "小爱乐意为您效劳。")
                records.put_nowait({"query": "前一句"})
                self.assertIn("这句话没有发过去", await asyncio.wait_for(spoken.get(), 2))
                records.put_nowait({"query": "新一句"})
                self.assertEqual(await asyncio.wait_for(spoken.get(), 2), "新的问题已收到。")
                self.assertEqual([call.args[0].text for call in codex.exchange.await_args_list],
                                 ["前一句", "新一句"])
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_pause_hits_device_directly_without_reading_media_state(self):
        service = SimpleNamespace(player_pause=AsyncMock(return_value=True), player_get_status=AsyncMock())
        speaker = SimpleNamespace(mina_service=service, device_id="target")
        await Speaker.interrupt_native_reply(speaker)
        service.player_pause.assert_awaited_once_with("target")
        service.player_get_status.assert_not_awaited()

    async def test_rearm_once_in_active_mode_and_cancel_on_exit(self):
        sent = asyncio.Queue()
        records = asyncio.Queue()
        woke = asyncio.Event()

        async def rearm():
            woke.set()
            return True

        speaker = SimpleNamespace(next_record=records.get, say=sent.put, rearm=AsyncMock(side_effect=rearm))
        with TemporaryDirectory() as directory, patch("xiao_bridge.speaker.GREETING_PLAYBACK_SECONDS", .03):
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, interval=.001, mute=False, wake_after_reply=True))
            try:
                records.put_nowait({"query": "进入生活助手"})
                self.assertEqual(await asyncio.wait_for(sent.get(), 1), "小爱乐意为您效劳。")
                await asyncio.wait_for(woke.wait(), 3)
                speaker.rearm.assert_awaited_once()
                records.put_nowait({"query": "进入生活助手"})
                self.assertEqual(await asyncio.wait_for(sent.get(), 1), "小爱乐意为您效劳。")
                records.put_nowait({"query": "退出生活助手"})
                self.assertIn("切回小爱", await asyncio.wait_for(sent.get(), 1))
                await asyncio.sleep(.06)
                speaker.rearm.assert_awaited_once()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_slow_pause_cannot_hold_the_greeting_for_five_seconds(self):
        sent = asyncio.Queue()
        records = asyncio.Queue()
        records.put_nowait({"query": "进入生活助手"})

        async def hanging_pause():
            await asyncio.Future()

        pause = AsyncMock(side_effect=hanging_pause)
        speaker = SimpleNamespace(next_record=records.get, say=sent.put, interrupt_native_reply=pause)
        with TemporaryDirectory() as directory:
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, interval=.01))
            try:
                self.assertEqual(await asyncio.wait_for(sent.get(), 2), "小爱乐意为您效劳。")
                pause.assert_awaited_once()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_identical_native_greeting_still_opens_mode_without_replaying(self):
        polled_again = asyncio.Event()
        records = asyncio.Queue()
        records.put_nowait({"query": "进入生活助手", "answers": [{"tts": {"text": "小爱乐意为您效劳"}}]})

        async def next_record():
            if records.empty():
                polled_again.set()
            return await records.get()

        speaker = SimpleNamespace(next_record=next_record, say=AsyncMock(),
                                  interrupt_native_reply=AsyncMock())
        with TemporaryDirectory() as directory:
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, interval=.01))
            try:
                await asyncio.wait_for(polled_again.wait(), 2)
                self.assertTrue(voice.accepts("请帮我比价"))
                speaker.say.assert_not_awaited()
                speaker.interrupt_native_reply.assert_not_awaited()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    def test_fail_closed_on_wrong_or_ambiguous_speaker(self):
        device = {"deviceID": "xiao-1", "hardware": "LX06", "miotDID": "55"}
        self.assertEqual(choose_device([device], "LX06", "55"), "xiao-1")
        with self.assertRaises(ValueError):
            choose_device([device], "LX06", "56")
        with self.assertRaises(ValueError):
            choose_device([device, dict(device, deviceID="xiao-2", miotDID="56")], "LX06", "55")

    async def test_speaker_tts_uses_exact_device_and_checks_ack(self):
        speaker = SimpleNamespace(device_id="xiaoid", config=SimpleNamespace(use_command=False),
                                  mina_service=SimpleNamespace(text_to_speech=AsyncMock(return_value=False)))
        with self.assertRaises(ValueError):
            await Speaker.say(speaker, "连接测试")
        speaker.mina_service.text_to_speech.assert_awaited_once_with("xiaoid", "连接测试")
        speaker.config = SimpleNamespace(use_command=True, tts_command="5-1", mi_did="100")
        speaker.miio_service = SimpleNamespace(miot_action=AsyncMock(return_value=0))
        await Speaker.say(speaker, "连接 测试")
        speaker.miio_service.miot_action.assert_awaited_once_with("100", (5, 1), ["连接 测试"])

    async def test_round_trip_plays_even_when_speaker_poll_is_waiting(self):
        class FakeSpeaker:
            def __init__(self):
                self.input = asyncio.Queue()
                self.output = asyncio.Queue()
                self.mute_calls = 0

            async def next_record(self):
                return {"query": await self.input.get()}

            async def say(self, speech):
                await self.output.put(speech)

            async def interrupt_native_reply(self):
                self.mute_calls += 1

        with TemporaryDirectory() as directory:
            db = Path(directory) / "jobs.sqlite3"
            speaker = FakeSpeaker()
            voice = VoiceBridge(Jobs(db), clock=lambda: 1_796_620_000)
            task = asyncio.create_task(run_bridge(speaker, voice, interval=.01))
            try:
                speaker.input.put_nowait("小爱同学，放音乐")
                speaker.input.put_nowait(QUERY)
                self.assertIn("已交给电脑", await asyncio.wait_for(speaker.output.get(), 2))
                self.assertEqual(speaker.mute_calls, 1)
                Jobs(db).complete(voice.active, "observation", observed_test_data(1_796_620_000), 1_796_620_000)
                self.assertIn("2199元", await asyncio.wait_for(speaker.output.get(), 2))
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_dialogue_submits_only_recognized_questions_and_plays_model_answer(self):
        input_ = asyncio.Queue()
        output = asyncio.Queue()

        async def read():
            return {"query": await input_.get()}

        speaker = SimpleNamespace(next_record=read, say=output.put)
        codex = SimpleNamespace(exchange=AsyncMock(return_value="你想查哪个型号？"))
        with TemporaryDirectory() as directory:
            voice = DialogueVoice(Jobs(Path(directory) / "jobs.sqlite3"))
            task = asyncio.create_task(run_bridge(speaker, voice, mute=False, interval=.01, codex=codex))
            try:
                input_.put_nowait("现在几点")
                input_.put_nowait("进入生活助手")
                self.assertEqual(await asyncio.wait_for(output.get(), 2), "小爱乐意为您效劳。")
                codex.exchange.assert_not_awaited()

                sentence = "请帮我查小米平板多少钱。"
                input_.put_nowait(sentence)
                self.assertEqual(await asyncio.wait_for(output.get(), 4), "你想查哪个型号？")
                self.assertEqual(codex.exchange.await_args.args[0].text, sentence)
                self.assertEqual(codex.exchange.await_count, 1)

                input_.put_nowait("退出生活助手")
                self.assertIn("切回小爱", await asyncio.wait_for(output.get(), 2))
                input_.put_nowait("进入生活助手，" + sentence)
                self.assertEqual(await asyncio.wait_for(output.get(), 2), "小爱乐意为您效劳。")
                self.assertEqual(await asyncio.wait_for(output.get(), 4), "你想查哪个型号？")
                self.assertEqual(codex.exchange.await_args.args[0].text, sentence)
                self.assertEqual(codex.exchange.await_count, 2)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
