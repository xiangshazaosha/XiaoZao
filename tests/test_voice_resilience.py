"""Offline listener regressions. No microphone, account, shopping or network."""

import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from xiao_bridge import __main__ as cli
from xiao_bridge.dialogue import DialogueVoice, OPEN_REPLY
from xiao_bridge.jobs import Jobs
from xiao_bridge.owner_launch import owner_lock

try:
    from xiao_bridge import speaker as audio
    from xiao_bridge.miot_wake import wake_outcome
except ModuleNotFoundError as exc:
    reason = f"optional xiaogpt dependencies not installed ({exc.name})"
else:
    reason = ""


class ListenerLockTest(unittest.TestCase):
    def test_foreground_cannot_compete_with_background(self):
        with TemporaryDirectory() as root:
            history = Path(root) / "voice-history.sqlite3"
            errors = io.StringIO()
            with (owner_lock(history) as acquired, patch.object(cli, "VOICE_HISTORY", history),
                  patch.object(cli, "live_args", return_value={}), patch.object(cli, "live") as live,
                  redirect_stdout(io.StringIO()), redirect_stderr(errors)):
                self.assertTrue(acquired)
                with self.assertRaises(SystemExit):
                    cli.main(["listen", "--hardware", "LX06"])
                self.assertIn("已有语音监听", errors.getvalue())
                live.assert_not_called()


@unittest.skipIf(bool(reason), reason)
class PollTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.speaker = object.__new__(audio.Speaker)
        self.speaker.last_timestamp = 0
        self.speaker.mi_session = object()

    def poll(self, *rows):
        with patch.object(audio.time, "time", return_value=100):
            return self.speaker._get_last_query({"data": json.dumps({"records": rows})})

    def test_stale_duplicate_and_future_records_never_replay(self):
        self.assertIsNone(self.poll())
        with self.assertLogs(audio.LOG, level="WARNING"):
            self.assertIsNone(self.poll({"query": "过期请求", "time": 80_000}))
        with self.assertRaises(ValueError):
            self.poll({"time": 200_000, "query": "未来记录"})
        fresh = {"time": 99_000, "query": "打开小灶"}
        self.assertIsNone(self.poll(dict(fresh, query=" ")))
        self.assertEqual(self.poll(fresh)["query"], fresh["query"])
        self.assertIsNone(self.poll(fresh))
        self.assertIsNone(self.poll({"time": 98_000, "query": "乱序记录"}))

    def test_only_fresh_unseen_control_can_precede_latest_question(self):
        opening = {"time": 90_000, "query": "打开小造"}
        question = {"time": 92_000, "query": "查一下价格"}
        self.assertEqual(self.poll(question, opening)["prior_control"], opening)
        self.assertIsNone(self.poll(dict(question, time=93_000), opening)["prior_control"])
        self.assertIsNone(self.poll(dict(question, time=95_000), {"time": 94_000, "query": "帮我买一台"})["prior_control"])
        self.speaker.last_timestamp = 0
        self.assertIsNone(self.poll(dict(question, time=99_000), opening)["prior_control"])

    async def test_silence_is_not_an_outage_and_bad_responses_are_detected(self):
        async def silence(_):
            return self.poll()

        self.speaker.get_latest_ask_from_xiaoai = silence
        self.assertIsNone(await self.speaker.next_record())
        self.speaker.get_latest_ask_from_xiaoai = AsyncMock(return_value=None)
        with self.assertRaises(OSError):
            await self.speaker.next_record()
        for payload in (None, {}, {"data": "not json"}, {"data": {"records": "invalid"}},
                        {"code": 401, "data": {"records": []}}, {"data": {"records": [None]}}):
            with self.assertRaises(ValueError):
                self.speaker._get_last_query(payload)

    async def test_poll_has_a_deadline(self):
        async def blocked(_):
            await asyncio.Future()

        self.speaker.get_latest_ask_from_xiaoai = blocked
        with patch.object(audio, "POLL_TIMEOUT", .01), self.assertRaises(TimeoutError):
            await self.speaker.next_record()

    async def test_pinned_client_returns_each_command_once_with_a_fake_transport(self):
        now = int(time.time() * 1000)
        rows = [{"time": now, "query": "再加五呢"}, {"time": now - 800, "query": "打开小灶"}]
        response = SimpleNamespace(json=AsyncMock(return_value={"code": 0, "data": json.dumps({"records": rows})}))
        self.speaker.config = SimpleNamespace(hardware="LX06")
        self.speaker.mi_session = SimpleNamespace(get=AsyncMock(return_value=response))
        item = await self.speaker.next_record()
        self.assertEqual(item["query"], "再加五呢")
        self.assertEqual(item["prior_control"]["query"], "打开小灶")
        self.assertIsNone(await self.speaker.next_record())
        self.assertEqual(self.speaker.mi_session.get.await_count, 2)


@unittest.skipIf(bool(reason), reason)
class WakeTest(unittest.IsolatedAsyncioTestCase):
    def test_long_speech_and_native_greeting(self):
        self.assertGreater(audio.playback_seconds("这是长回复。" * 20), 15)
        self.assertNotEqual(audio.speech_key("价格为20.99元。"), audio.speech_key("价格为2099元。"))
        self.assertTrue(audio.has_native_greeting({"answers": [{"tts": {"text": "小爱，乐意为您效劳！"}}]}))
        self.assertFalse(audio.has_native_greeting({"answers": [{"tts": {"text": OPEN_REPLY + "还有一件事"}}]}))

    def test_distinguish_device_rejection_from_unknown_result(self):
        self.assertIs(wake_outcome({"code": 0, "result": {"code": 0}}), True)
        self.assertIs(wake_outcome({"code": 0, "result": {"code": -1}}), False)
        for result in (None, {}, {"code": -1}, {"code": 0, "result": {"code": False}}):
            self.assertIsNone(wake_outcome(result))

    async def test_retry_only_on_confirmed_rejection_and_at_most_once(self):
        with patch.object(audio, "WAKE_RETRY_DELAY", 0):
            for outcomes, expected in (([False, True], 2), ([False, False], 2), ([None], 1), ([TimeoutError()], 1)):
                speaker = SimpleNamespace(rearm=AsyncMock(side_effect=outcomes))
                with self.assertLogs(audio.LOG, level="INFO"):
                    await audio.wake_after_playback(speaker, 0, lambda: True)
                self.assertEqual(speaker.rearm.await_count, expected)

    async def test_expiry_during_status_check_or_before_retry(self):
        allowed = True

        async def expire(*_):
            nonlocal allowed
            allowed = False
            return {"status": 0}

        service = SimpleNamespace(player_get_status=AsyncMock(side_effect=expire))
        speaker = SimpleNamespace(device_id="test", mina_service=service, rearm=AsyncMock())
        await audio.wake_after_playback(speaker, 0, lambda: allowed)
        speaker.rearm.assert_not_awaited()
        allowed = True

        async def reject():
            await expire()
            return False

        speaker = SimpleNamespace(rearm=AsyncMock(side_effect=reject))
        with patch.object(audio, "WAKE_RETRY_DELAY", 0):
            await audio.wake_after_playback(speaker, 0, lambda: allowed)
        speaker.rearm.assert_awaited_once()

    async def test_busy_speaker_delays_or_skips_wake_and_timeout_falls_back(self):
        with patch.object(audio, "STATUS_RECHECK", 0):
            busy, quiet = {"status": 1}, {"status": 0}
            for states, expected in (([busy, quiet], 1), ([busy] * 3, 0), ([busy, None], 0), ([TimeoutError()], 1)):
                service = SimpleNamespace(player_get_status=AsyncMock(side_effect=states))
                speaker = SimpleNamespace(device_id="test", mina_service=service, rearm=AsyncMock(return_value=True))
                await audio.wake_after_playback(speaker, 0, lambda: True)
                self.assertEqual(speaker.rearm.await_count, expected)
                self.assertEqual(service.player_get_status.await_count, len(states))


@unittest.skipIf(bool(reason), reason)
class ListenerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.voice = DialogueVoice(Jobs(Path(root) / "jobs.sqlite3"))
        self.inputs, self.outputs = asyncio.Queue(), asyncio.Queue()
        self.speaker = SimpleNamespace(next_record=self.inputs.get, say=self.outputs.put,
                                       rearm=AsyncMock(return_value=True), interrupt_native_reply=AsyncMock())
        self.codex = SimpleNamespace(exchange=AsyncMock(return_value="二十五。"))
        self.enterContext(patch.object(audio, "GREETING_PLAYBACK_SECONDS", .02))

    async def start(self):
        task = asyncio.create_task(audio.run_bridge(self.speaker, self.voice, interval=.003,
                                                    codex=self.codex, wake_after_reply=True))

        async def stop():
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.addAsyncCleanup(stop)

    async def hear(self):
        return await asyncio.wait_for(self.outputs.get(), 2)

    async def test_recover_after_disconnection_without_rebroadcast(self):
        first = True

        async def interrupted():
            nonlocal first
            if first:
                first = False
                raise OSError("private remote diagnostic")
            return await self.inputs.get()

        self.speaker.next_record = interrupted
        self.inputs.put_nowait({"query": "打开小灶"})
        with self.assertLogs(audio.LOG, level="INFO") as logs:
            await self.start()
            self.assertEqual(await self.hear(), OPEN_REPLY)
        self.assertNotIn("private remote diagnostic", str(logs.output))
        self.assertIn("恢复", str(logs.output))
        self.speaker.interrupt_native_reply.assert_awaited_once()

    async def test_no_wake_between_combined_greeting_and_answer(self):
        self.inputs.put_nowait({"query": "小爱同学，打开小灶，18 加 7"})
        await self.start()
        self.assertEqual(await self.hear(), OPEN_REPLY)
        self.assertEqual(await self.hear(), "二十五。")
        self.speaker.rearm.assert_not_awaited()
        self.codex.exchange.assert_awaited_once()
        self.inputs.put_nowait({"query": "退出小造"})
        self.assertIn("切回小爱", await self.hear())
        self.assertFalse(self.voice.is_active())

    async def test_two_utterances_in_one_poll_and_exit_before_native_command(self):
        self.inputs.put_nowait({"query": "18 加 7", "prior_control": {"query": "打开小灶"}})
        await self.start()
        self.assertEqual(await self.hear(), OPEN_REPLY)
        self.assertEqual(await self.hear(), "二十五。")
        self.assertEqual(self.codex.exchange.await_args.args[0].original_transcript, "18 加 7")
        self.inputs.put_nowait({"query": "放音乐", "prior_control": {"query": "退出小灶"}})
        await asyncio.sleep(.05)
        self.assertFalse(self.voice.is_active())
        self.speaker.interrupt_native_reply.assert_awaited_once()
        self.codex.exchange.assert_awaited_once()
        self.assertTrue(self.outputs.empty())

    async def test_speaker_echo_does_not_start_a_turn_or_pause_twice(self):
        await self.start()
        self.inputs.put_nowait({"query": "打开小灶"})
        self.assertEqual(await self.hear(), OPEN_REPLY)
        self.inputs.put_nowait({"query": "小爱，乐意为您效劳！"})
        self.inputs.put_nowait({"query": "退出小灶"})
        self.assertIn("切回小爱", await self.hear())
        self.assertEqual(self.speaker.interrupt_native_reply.await_count, 2)
        self.codex.exchange.assert_not_awaited()
        self.speaker.rearm.assert_not_awaited()
