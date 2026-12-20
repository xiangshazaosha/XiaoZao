from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from xiao_bridge.codex_session import CodexUnavailable, voice_instructions
from xiao_bridge.private_voice import PrivateVoiceSession, VoiceRecords, read_records


class PrivateVoiceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.history = self.root / "local records #1.sqlite3"

    def backend(self, *, ephemeral=True):
        session = PrivateVoiceSession(sys.executable, self.root, history=self.history)
        session.validate_backend = AsyncMock(return_value=({"model": "gpt-6.2-sol"}, set()))
        session._assert_tools = AsyncMock()
        rpc = AsyncMock()
        rpc.rpc.return_value = {
            "thread": {"cwd": str(self.root), "ephemeral": ephemeral, "id": str(uuid4())},
            "model": "gpt-6.2-sol", "approvalPolicy": "never", "sandbox": {"type": "readOnly"},
        }
        return session, rpc

    async def test_private_fresh_session_is_lazy_and_reused(self):
        session, rpc = self.backend()
        self.assertIsNone(session.thread)
        self.assertEqual(await session.prepare(rpc), "gpt-6.2-sol")
        self.assertEqual(await session.prepare(rpc), "gpt-6.2-sol")
        rpc.rpc.assert_awaited_once()
        method, params = rpc.rpc.await_args.args
        self.assertEqual(method, "thread/start")
        self.assertIs(params["ephemeral"], True)
        self.assertNotIn("threadId", params)
        self.assertIn("stdio://", session.argv)

    async def test_not_allowed_to_use_a_persistent_desktop_chat(self):
        session, rpc = self.backend(ephemeral=False)
        with self.assertRaises(CodexUnavailable):
            await session.prepare(rpc)
        self.assertIsNone(session.thread)
        session._assert_tools.assert_not_awaited()

    async def test_records_are_passive_and_pending_words_are_not_restored(self):
        self.assertEqual(read_records(self.history), [])
        self.assertFalse(self.history.exists())
        records = VoiceRecords(self.history)
        records.append("you", "之前已处理")
        records.append("spoken", "已播报结果")
        records.append("you", "尚未处理文本")
        content = self.history.read_bytes()
        self.assertEqual(read_records(self.history)[1], ("spoken", "已播报结果"))
        self.assertEqual(self.history.read_bytes(), content)
        front, rpc = self.backend()
        await front.prepare(rpc)
        restored = front.restored_context()
        self.assertIn("不重做历史购物", restored)
        self.assertIn("已播报结果", restored)
        self.assertNotIn("尚未处理文本", restored)
        self.assertEqual(front.restored_context(), "")

    def test_dialogue_without_shopping_does_not_advertise_an_executor(self):
        instructions = voice_instructions(False)
        self.assertIn("未接入购物执行器", instructions)
        self.assertNotIn("request_comparison", instructions)
