import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from xiao_bridge.codex_session import CodexNotReady
from xiao_bridge.owner_launch import OwnerStarter, owner_lock


class OwnerLaunchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.status = root / "owner.json"
        self.starter = OwnerStarter(root, "codex.exe", "fixed", self.status, shopping_db=root / "jobs.db")

    def write(self, state, pid=55):
        self.status.write_text(json.dumps({"thread": "fixed", "state": state, "pid": pid}))

    async def test_stale_owner_is_replaced_once_then_ready(self):
        self.write("ready", 41)
        with patch("xiao_bridge.owner_launch.process_alive", side_effect=lambda pid: pid == 55), patch(
                "xiao_bridge.owner_launch.subprocess.Popen", return_value=Mock(poll=Mock(return_value=None))) as launch:
            self.assertTrue(self.starter.start())
            self.assertFalse(self.starter.start())
            self.write("ready")
            await self.starter.wait_ready(lambda: True)
            launch.assert_called_once()
            self.assertIn("fixed", launch.call_args.args[0])
            self.assertNotIn("--smoke", launch.call_args.args[0])

    async def test_desktop_lock_does_not_start_another_backend(self):
        self.write("waiting_for_desktop")
        with patch("xiao_bridge.owner_launch.process_alive", return_value=True), patch(
                "xiao_bridge.owner_launch.subprocess.Popen") as launch:
            self.assertFalse(self.starter.start())
            with self.assertRaisesRegex(CodexNotReady, "桌面端占用"):
                await self.starter.wait_ready(lambda: True)
            launch.assert_not_called()

    def test_only_one_owner_can_hold_a_status_file(self):
        with owner_lock(self.status) as first:
            self.assertTrue(first)
            with owner_lock(self.status) as second:
                self.assertFalse(second)
        with owner_lock(self.status) as reacquired:
            self.assertTrue(reacquired)
