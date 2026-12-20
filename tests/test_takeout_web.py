from unittest import TestCase

from takeout.web import BridgeError, FLASH_READ_JS, KimiBridge, inspect_snapshot, read_web, web_status


class FakeBridge:
    def __init__(self, tabs=(), snapshot=None, value=None):
        self.tabs, self.snapshot, self.value = list(tabs), snapshot, value
        self.calls = []

    def call(self, action, args=None):
        self.calls.append((action, args))
        return {"list_tabs": {"tabs": self.tabs}, "snapshot": self.snapshot,
                "evaluate": {"value": self.value}}.get(action, {})


class TakeoutWebTest(TestCase):
    def test_login_state_does_not_return_the_query_or_visible_page_data(self):
        snapshot = {
            "url": "https://passport.meituan.com/useraccount/ilogin?token=example",
            "tree_text": "请输入手机号",
        }
        self.assertEqual(inspect_snapshot("meituan", snapshot),
                         {"url": "https://passport.meituan.com/useraccount/ilogin", "state": "login_required"})

    def test_meituan_city_is_not_a_menu_and_404_is_an_explicit_block(self):
        city = {"url": "https://i.waimai.meituan.com/city", "tree_text": "选择城市"}
        self.assertEqual(inspect_snapshot("meituan", city)["state"], "choose_city")
        missing = {"url": "https://i.waimai.meituan.com/static/html/404.html", "tree_text": "找不到此页面"}
        self.assertEqual(inspect_snapshot("meituan", missing)["state"], "consumer_route_unavailable")

    def test_consumer_routes_are_not_the_marketing_or_merchant_sites(self):
        for url in ("https://taobaoshangou.ele.me/", "https://shop.ele.me/",
                    "https://h5.ele.me.example.com/", "https://h5.ele.me@shop.ele.me/"):
            with self.subTest(url=url):
                self.assertEqual(inspect_snapshot("taobao_flash", {"url": url})["state"], "unexpected_page")

    def test_no_open_status_does_not_navigate_but_open_uses_consumer_url(self):
        bridge = FakeBridge(snapshot={"url": "https://h5.ele.me/login/", "title": "淘宝闪购-登录"})
        self.assertEqual(web_status("taobao_flash", bridge=bridge)["state"], "not_open")
        self.assertEqual([name for name, _ in bridge.calls], ["list_tabs"])
        result = web_status("taobao_flash", bridge=bridge, open_if_missing=True)
        self.assertEqual(result["state"], "login_required")
        self.assertEqual(bridge.calls[2][1]["url"], "https://h5.ele.me/")

    def test_menu_read_reuses_tab_and_cannot_produce_a_verified_payable_quote(self):
        url = "https://h5.ele.me/123/pages/ele-takeout-index/ele-takeout-index?latitude=example"
        bridge = FakeBridge(
            tabs=[{"tabId": 10, "url": url}, {"tabId": 11, "url": "https://h5.ele.me/wakeup/"}],
            snapshot={"url": url, "tree_text": "点餐\n选规格"},
            value={"state": "menu_read", "branch": "示例奶茶店", "items": [{"name": "红茶"}]},
        )
        result = read_web("taobao_flash", bridge=bridge)
        self.assertEqual(result["reading"]["branch"], "示例奶茶店")
        self.assertFalse(result["ordered"])
        self.assertFalse(result["payable_verified"])
        self.assertNotIn("latitude", result["url"])
        self.assertEqual(bridge.calls[1], ("attach_tab", {"tabId": 10}))
        self.assertEqual(bridge.calls[-1], ("evaluate", {"code": FLASH_READ_JS}))

    def test_nearby_is_not_a_menu_and_login_is_not_readable(self):
        nearby = {"url": "https://h5.ele.me/minisite/", "tree_text": "为你推荐附近的商家"}
        self.assertEqual(inspect_snapshot("taobao_flash", nearby)["state"], "nearby_page")
        url = "https://h5.ele.me/login/"
        bridge = FakeBridge(tabs=[{"tabId": 10, "url": url}], snapshot={"url": url})
        self.assertEqual(read_web("taobao_flash", bridge=bridge)["state"], "login_required")
        self.assertNotIn("evaluate", [name for name, _ in bridge.calls])

    def test_bridge_refuses_remote_daemon_and_arbitrary_page_actions(self):
        for url in ("http://192.168.1.3:10086", "https://127.0.0.1:10086", "http://127.0.0.1:10086/path"):
            with self.subTest(url=url), self.assertRaises(BridgeError):
                KimiBridge(url)
        bridge = KimiBridge()
        for action, args in (("click", {"selector": "#buy"}), ("evaluate", {"code": "1"}),
                             ("navigate", {"url": "https://shop.ele.me/"})):
            with self.subTest(action=action), self.assertRaises(BridgeError):
                bridge.call(action, args)
