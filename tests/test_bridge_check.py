"""Exercise installation checks without starting a service or opening a browser."""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from shopping import bridge_check


READY = {"running": True, "port": 12086, "extension_connected": True,
         "skills": [{"agent": "Codex", "path": "private-local-path"}]}


class BridgeCheckTest(unittest.TestCase):
    def setUp(self):
        self.installed = self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.curl = self.enterContext(patch.object(bridge_check.shutil, "which", return_value="curl"))
        self.run = self.enterContext(patch.object(bridge_check, "_run", return_value=json.dumps(READY)))

    def actions(self):
        return [call.args[1] for call in self.run.call_args_list]

    def test_missing_install_points_to_official_page_without_running_anything(self):
        self.installed.return_value = False
        result = bridge_check.check(start=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "not_installed")
        self.assertEqual(result["help"], bridge_check.INSTALL)
        self.run.assert_not_called()

    def test_status_only_is_read_only(self):
        self.run.return_value = '{"running":false}'
        self.assertEqual(bridge_check.check()["state"], "stopped")
        self.assertEqual(self.actions(), ["status"])

    def test_start_only_if_stopped_then_verify_and_use_real_port(self):
        self.run.side_effect = ['{"running":false}', b"starting", json.dumps(READY)]
        result = bridge_check.check(start=True, agent="codex")
        self.assertEqual(self.actions(), ["status", "start", "status"])
        self.assertEqual(result["state"], "ready")
        self.assertTrue(result["started"] and result["skill_installed"])
        self.assertEqual(result["port"], 12086)
        self.assertNotIn("private-local-path", json.dumps(result))

    def test_already_running_is_not_restarted_or_upgraded(self):
        self.run.return_value = json.dumps(dict(READY, update_available={"command": "private notice"}))
        result = bridge_check.check(start=True, agent="Codex")
        self.assertTrue(result["ok"])
        self.assertFalse(result["started"])
        self.assertEqual(result["notices"], ["update_available"])
        self.assertNotIn("private notice", json.dumps(result))
        self.assertEqual(self.actions(), ["status"])

    def test_component_gaps_are_not_reported_as_ready(self):
        for changes, state in (
            ({"extension_connected": False}, "extension_disconnected"),
            ({"skills": [{"agent": "other"}]}, "skill_unconfirmed"),
            ({"version_mismatch": {"command": "do not run"}}, "version_mismatch"),
            ({"skill_mismatch": {"command": "do not run"}}, "version_mismatch"),
            ({"port": 99999}, "invalid_status"),
            ({"extension_connected": "true"}, "invalid_status"),
        ):
            with self.subTest(changes=changes):
                self.run.reset_mock()
                self.run.return_value = json.dumps(dict(READY, **changes))
                result = bridge_check.check(start=True, agent="Codex")
                self.assertFalse(result["ok"])
                self.assertEqual(result["state"], state)
                self.assertEqual(self.actions(), ["status"])
        self.curl.return_value = None
        self.run.return_value = json.dumps(READY)
        self.assertEqual(bridge_check.check()["state"], "curl_missing")

    def test_invalid_status_or_timeout_never_triggers_start(self):
        self.run.side_effect = [b"not JSON", b"{}", b'{"running":0}', subprocess.TimeoutExpired("status", 12)]
        for _ in range(4):
            self.assertEqual(bridge_check.check(start=True)["state"], "status_failed")
        self.assertEqual(self.actions(), ["status"] * 4)

    def test_failed_start_does_not_repeat(self):
        self.run.side_effect = ['{"running":false}', OSError("private diagnostics")]
        result = bridge_check.check(start=True)
        self.assertEqual(result["state"], "start_failed")
        self.assertNotIn("private diagnostics", json.dumps(result))
        self.assertEqual(self.actions(), ["status", "start"])
