import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

from xiao_bridge.dialogue import DialogueVoice
from xiao_bridge.jobs import Jobs
from xiao_bridge.windows_voice import run


class WindowsVoiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_two_turns_without_xiao_wake_then_exit(self):
        inputs = iter(["第一问", "第二问", "退出生活助手"])
        spoken = []

        async def audio(mode, seconds=10, text=""):
            if mode == "listen":
                return next(inputs)
            spoken.append(text)

        with TemporaryDirectory() as directory:
            voice = DialogueVoice(Jobs(Path(directory) / "voice.db"))
            codex = type("CodexMock", (), {})()
            codex.exchange = AsyncMock(side_effect=["第一个答案。", "第二个答案。"])
            await run(codex, voice, audio, display=lambda _: None)
            self.assertEqual([call.args[0].text for call in codex.exchange.await_args_list],
                             ["第一问", "第二问"])
            self.assertEqual(spoken, ["小爱乐意为您效劳。", "第一个答案。", "第二个答案。",
                                      "已退出生活助手。"])
            self.assertFalse(voice.is_active())

    async def test_idle_stops_without_sending_anything(self):
        now = [0]
        playback = []

        async def audio(mode, seconds=10, text=""):
            if mode == "listen":
                now[0] += seconds
                return "这句太迟了" if now[0] >= 45 else ""
            playback.append(text)

        with TemporaryDirectory() as directory:
            voice = DialogueVoice(Jobs(Path(directory) / "voice.db"), clock=lambda: now[0])
            codex = type("CodexMock", (), {})()
            codex.exchange = AsyncMock()
            await run(codex, voice, audio, display=lambda _: None)
            self.assertEqual(now[0], 45)
            self.assertEqual(playback, ["小爱乐意为您效劳。"])
            codex.exchange.assert_not_awaited()
