import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from shopping import display
from shopping.voice_reader import Browser, ReadError


class ShoppingDisplayTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.setting = Path(tmp.name, "display_mode.txt")
        self.setting.write_text("foreground\n", encoding="utf-8")
        self.enterContext(patch.object(display, "SETTING", self.setting))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("SHOPPING_DISPLAY", None)
        self.enterContext(patch.object(display.time, "sleep"))
        self.window = self.enterContext(patch.object(display, "_window"))
        self.browser = Browser(session="mock-shopping")
        self.row = {"tabId": 12, "active": False, "url": "https://item.jd.com/123456.html",
                    "title": "Example product"}
        self.visible = True
        self.log = []
        self.browser._request = self.request

    def request(self, action, args):
        self.log.append((action, args))
        if action == "list_tabs":
            return {"tabs": [self.row]}
        if action == "cdp" and args["method"] == "Page.bringToFront":
            self.row["active"] = True
        if action == "evaluate":
            return {"value": self.visible}
        return {"tabId": 12}

    def test_navigation_and_return_follow_before_click(self):
        self.browser._call("navigate", {"url": self.row["url"]})
        self.row["active"] = False
        self.browser._call("click", {"tabId": 12, "selector": "@e1"})
        self.assertEqual([a["method"] for op, a in self.log if op == "cdp"],
                         ["Emulation.setFocusEmulationEnabled", "Page.bringToFront",
                          "Emulation.setFocusEmulationEnabled"] * 2)
        self.assertEqual([a["params"]["enabled"] for op, a in self.log
                          if op == "cdp" and "enabled" in a["params"]], [True, False] * 2)
        self.assertEqual(self.log[-1][0], "click")
        self.window.assert_not_called()

    def test_background_and_task_override(self):
        self.setting.write_text("background", encoding="utf-8")
        self.browser._call("navigate", {})
        self.browser._call("snapshot", {"tabId": 12})
        self.assertEqual([op for op, _ in self.log], ["navigate", "snapshot"])
        with patch.dict(os.environ, SHOPPING_DISPLAY="foreground"):
            self.browser.follow(12)
            self.assertTrue(self.row["active"])
        self.assertEqual(display.mode(), "background")

    def test_hidden_window_stops_before_write(self):
        self.row["active"] = True
        self.visible = False
        with self.assertRaises(ReadError):
            self.browser._call("click", {"tabId": 12})
        self.window.assert_called_once_with("Example product")
        self.assertNotIn("click", [op for op, _ in self.log])

    def test_active_but_unfocused_reasserts_exact_tab_before_single_click(self):
        self.row["active"] = True
        self.visible = False

        def recover(action, args):
            if action == "cdp" and args["method"] == "Page.bringToFront":
                self.visible = True
            return self.request(action, args)

        self.browser._request = recover
        self.browser._call("click", {"tabId": 12, "selector": "@e1"})
        self.assertEqual([op for op, _ in self.log if op in {"click", "navigate"}], ["click"])
        self.assertEqual(self.log[-1][0], "click")
        self.assertTrue(all(a["tabId"] == 12 for op, a in self.log if op != "list_tabs"))
        self.assertEqual([a["method"] for op, a in self.log if op == "cdp"].count("Page.bringToFront"), 1)
        emulated = None
        checks = []
        for op, args in self.log:
            if op == "cdp" and args["method"] == "Emulation.setFocusEmulationEnabled":
                emulated = args["params"]["enabled"]
            if op == "evaluate":
                checks.append(emulated)
        self.assertEqual(checks, [False, False])
        self.window.assert_not_called()

    def test_temporary_background_does_not_touch_focus_or_change_default(self):
        self.visible = False
        with patch.dict(os.environ, SHOPPING_DISPLAY="background"):
            self.browser.follow(12)
            self.browser._call("snapshot", {"tabId": 12})
        self.assertEqual(self.log, [("snapshot", {"tabId": 12})])
        self.window.assert_not_called()
        self.assertEqual(display.mode(), "foreground")

    def test_no_other_tab_or_duplicate_navigation(self):
        with self.assertRaises(ReadError):
            self.browser.follow(99)
        self.browser._request = Mock(side_effect=[{"tabId": 12}, ReadError("bridge_unavailable")])
        with self.assertRaisesRegex(ReadError, "无法确认前台"):
            self.browser._call("navigate", {})
        self.assertEqual(self.browser._request.call_count, 2)
