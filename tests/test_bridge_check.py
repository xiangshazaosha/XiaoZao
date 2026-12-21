"""Exercise installation checks without starting a service or opening a browser."""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import call, patch
from urllib.parse import unquote, urlsplit

from shopping import bridge_check


READY = {"running": True, "port": 12086, "extension_connected": True,
         "skills": [{"agent": "Codex", "path": "private-local-path"}]}


class BridgeCheckTest(unittest.TestCase):
    def setUp(self):
        self.installed = self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.curl = self.enterContext(patch.object(bridge_check.shutil, "which", return_value="curl"))
        self.run = self.enterContext(patch.object(bridge_check, "_run", return_value=json.dumps(READY)))
        self.sleep = self.enterContext(patch.object(bridge_check.time, "sleep"))

    def actions(self):
        return [call.args[1] for call in self.run.call_args_list]

    def test_missing_install_links_to_the_right_copy_button_in_all_guides(self):
        self.installed.return_value = False
        root = Path(__file__).resolve().parents[1]
        for platform, os_name, language, shortcut in (("win32", "Windows", "PowerShell", "Ctrl+F"),
                                                      ("darwin", "macOS", "Bash", "⌘F")):
            with self.subTest(platform=platform), patch.object(bridge_check.sys, "platform", platform):
                result = bridge_check.check(start=True)
                self.assertFalse(result["ok"])
                self.assertEqual(result["state"], "not_installed")
                url = urlsplit(result["help"])
                self.assertEqual((url.scheme, url.netloc), ("https", "www.kimi.com"))
                self.assertTrue(url.path.endswith("/kimi-browser-extension-introduction"))
                phrase = f"如果你是 {os_name} 用户"
                self.assertIn(":~:text=" + phrase, unquote(url.fragment))
                for token in (result["help"], language, phrase, shortcut, "复制代码", "粘贴回"):
                    self.assertIn(token, result["user_prompt"])
                for file in ("AGENTS.md", "README.md", "shopping/WEBBRIDGE.md"):
                    self.assertIn(f"({result['help']})", (root / file).read_text(encoding="utf-8"))
        self.run.assert_not_called()

    def test_unknown_host_does_not_point_to_a_different_platforms_installer(self):
        self.installed.return_value = False
        with patch.object(bridge_check.sys, "platform", "linux"):
            result = bridge_check.check(start=True)
        self.assertEqual(result["state"], "not_installed")
        self.assertNotIn("user_prompt", result)
        self.assertIn("WSL", result["next"])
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
        self.sleep.assert_not_called()

    def test_delayed_extension_can_connect_after_cold_start_without_user_action(self):
        waiting = json.dumps(dict(READY, extension_connected=False))
        self.run.side_effect = ['{"running":false}', b"starting", '{"running":false}', waiting, json.dumps(READY)]
        result = bridge_check.check(start=True, agent="Codex")
        self.assertEqual(result["state"], "ready")
        self.assertNotIn("user_prompt", result)
        self.assertEqual(self.actions(), ["status", "start", "status", "status", "status"])
        self.assertEqual(self.sleep.call_args_list, [call(1), call(2)])

    def test_unconnected_extension_gets_the_observed_port_after_bounded_wait(self):
        waiting = json.dumps(dict(READY, extension_connected=False))
        self.run.side_effect = ['{"running":false}', b"starting"] + [waiting] * 4
        result = bridge_check.check(start=True)
        self.assertEqual(result["state"], "extension_disconnected")
        self.assertIn("ws://127.0.0.1:12086/ws", result["next"])
        self.assertIn("去连接", result["user_prompt"])
        self.assertNotIn("10086", str(result))
        self.assertEqual(self.actions(), ["status", "start"] + ["status"] * 4)
        self.assertEqual(self.sleep.call_args_list, [call(1), call(2), call(3)])

    def test_connection_wait_does_not_mask_invalid_response_or_repeat_start(self):
        invalid = json.dumps(dict(READY, port=False, extension_connected=False))
        self.run.side_effect = ['{"running":false}', b"starting", invalid]
        result = bridge_check.check(start=True)
        self.assertEqual(result["state"], "invalid_status")
        self.assertEqual(self.actions(), ["status", "start", "status"])
        self.sleep.assert_not_called()

    def test_skill_name_needs_to_match_the_specific_local_agent(self):
        self.run.return_value = json.dumps(dict(READY, skills=[{"agent": "Claude Code"}]))
        self.assertTrue(bridge_check.check(agent=" claude code ")["skill_installed"])
        for agent in ("Claude", "Codex", ""):
            self.assertEqual(bridge_check.check(agent=agent)["state"], "skill_unconfirmed")
        self.assertNotIn("skill_installed", bridge_check.check())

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
                self.sleep.assert_not_called()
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

    def test_failures_give_a_hint_without_disclosing_raw_diagnostics(self):
        for error, reason in (
            (PermissionError("private"), "access_denied"),
            (subprocess.TimeoutExpired("private", 12), "timeout"),
            (subprocess.CalledProcessError(1, "private", stderr=b"Port 10086 is most likely held by another program"),
             "port_conflict_hint"),
            (OSError("private"), "command_failed"),
        ):
            with self.subTest(reason=reason):
                self.run.reset_mock()
                self.run.side_effect = ['{"running":false}', error]
                result = bridge_check.check(start=True)
                self.assertEqual(result["reason"], reason)
                self.assertTrue(result["start_attempted"])
                self.assertFalse(result["ok"])
                self.assertNotIn("private", json.dumps(result))
                self.assertEqual(self.actions(), ["status", "start"])
