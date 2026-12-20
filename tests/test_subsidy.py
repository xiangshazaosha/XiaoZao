from unittest import TestCase

from shopping.subsidy import FRAMES, subsidy_action


class SubsidyTests(TestCase):
    def test_subsidy_uses_exact_child_frame_and_never_clicks_jd(self):
        class ReadOnlyBrowser:
            def _call(self, *args):
                raise AssertionError("JD claim is not enabled")

        self.assertEqual(subsidy_action(ReadOnlyBrowser(), 5, "jd", claim=True), "claim_not_supported")

        class Browser:
            def _call(self, action, args):
                self_test.assertEqual(action, "cdp")
                self_test.assertEqual(args["tabId"], 5)
                host, path = FRAMES["taobao"]
                if args["method"] == "Page.getFrameTree":
                    return {"frameTree": {"childFrames": [
                        {"frame": {"id": "lookalike", "url": f"https://{host}.evil.test{path}"}},
                        {"frame": {"id": "approved", "url": f"https://{host}{path}"}}]}}
                if args["method"] == "Page.createIsolatedWorld":
                    self_test.assertEqual(args["params"]["frameId"], "approved")
                    return {"executionContextId": 95}
                self_test.assertEqual(args["method"], "Runtime.evaluate")
                self_test.assertEqual(args["params"]["contextId"], 95)
                self_test.assertIn('false])', args["params"]["expression"])
                return {"result": {"value": "claimed"}}
        self_test = self
        self.assertEqual(subsidy_action(Browser(), 5, "taobao"), "claimed")
