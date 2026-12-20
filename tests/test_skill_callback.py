import base64
import hashlib
import hmac
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

try:
    from aiohttp.test_utils import TestClient, TestServer
    from xiao_bridge.skill_callback import application, Signature
except ImportError:
    TestClient = None
from unittest import skipUnless
from xiao_bridge.native_skill import NativeSkill


@skipUnless(TestClient, "aiohttp not installed")
class CallbackTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ask = AsyncMock(side_effect=["第一句。", "第二句。"])
        self.clock = 0
        self.sig = Signature("test.invalid", "key", "a2V5", clock=lambda: self.clock)
        self.client = TestClient(TestServer(application(NativeSkill("a", "u", "d", self.ask), self.sig)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, kind, rid, text="", *, tamper=False, user="u", path="/xiao/skill"):
        body = json.dumps({"version": "1.0", "session": {"session_id": "s", "application": {"app_id": "a"},
                           "user": {"user_id": user}}, "context": {"device_id": "d"}, "query": text,
                           "request": {"type": kind, "request_id": rid}}).encode()
        date = "Thu, 01 Jan 1970 00:00:00 GMT"
        digest = base64.b64encode(hashlib.md5(body).digest()).decode()
        canonical = f"POST\n/xiao/skill\n\n{date}\ntest.invalid\napplication/json\n{digest}\n"
        auth = hmac.new(b"key", canonical.encode(), hashlib.sha256).hexdigest()
        return await self.client.post(path, data=body + (b" " if tamper else b""), headers={
            "X-Original-Host": "test.invalid", "Content-Type": "application/json", "X-Xiaomi-Date": date,
            "Authorization": "MIAI-HmacSHA256-V1 key::" + auth})

    async def test_signed_two_turns_and_exit(self):
        for kind, rid, query, expected in [(0,"1","","小爱乐意为您效劳。"), (1,"2","一","第一句。"),
                                            (1,"2","一","第一句。"), (1,"3","二","第二句。"),
                                            (1,"4","退出","已退出生活助手。")]:
            resp = await self.post(kind, rid, query)
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertEqual(data["response"]["to_speak"]["text"], expected)
            self.assertEqual(data["response"]["open_mic"], query != "退出")
        self.assertEqual(self.ask.await_count, 2)

    async def test_tampered_stale_unknown_or_other_path_never_reaches_chat(self):
        self.assertEqual((await self.post(0,"1",tamper=True)).status, 401)
        self.assertEqual((await self.post(0,"1",user="another")).status, 403)
        self.assertEqual((await self.post(0,"1",path="/xiao/skill?extra=1")).status, 400)
        self.clock = 1000
        self.assertEqual((await self.post(0,"1")).status, 401)
        self.ask.assert_not_awaited()
