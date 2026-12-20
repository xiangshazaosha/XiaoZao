import unittest
from unittest.mock import AsyncMock

from xiao_bridge.native_skill import NativeSkill


def event(n, kind, text=""):
    return {"version": "1.0", "context": {"device_id": "speaker"}, "query": text, "session": {"session_id": "s",
            "application": {"app_id": "skill"}, "user": {"user_id": "speaker-user"}},
            "request": {"request_id": str(n), "type": kind}}


class NativeSkillTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_skill_speaks_twice_then_gives_back_control(self):
        ask = AsyncMock(side_effect=["第一个回答。", "第二个回答。"])
        skill = NativeSkill("skill", "speaker-user", "speaker", ask)
        greet = await skill.handle_verified(event(1, 0))
        self.assertEqual(greet["response"]["to_speak"]["text"], "小爱乐意为您效劳。")
        for n, q in [(2, "第一问"), (3, "第二问")]:
            e = event(n, 1, q)
            reply = await skill.handle_verified(e)
            self.assertTrue(reply["response"]["open_mic"])
            self.assertEqual(await skill.handle_verified(e), reply)
        self.assertEqual([x.args[0] for x in ask.await_args_list], ["第一问", "第二问"])
        bye = await skill.handle_verified(event(4, 1, "退出生活助手"))
        self.assertTrue(bye["is_session_end"])
        self.assertFalse(bye["response"]["open_mic"])
        await skill.handle_verified(event(5, 1, "不应转发"))
        self.assertEqual(ask.await_count, 2)

    async def test_expired_or_other_user_cannot_write(self):
        now = [0]
        skill = NativeSkill("skill", "speaker-user", "speaker", AsyncMock(), clock=lambda: now[0])
        await skill.handle_verified(event(1, 0))
        now[0] = 45
        self.assertTrue((await skill.handle_verified(event(2, 1, "过时了")))["is_session_end"])
        e = event(3, 0)
        e["session"]["user"]["user_id"] = "other"
        with self.assertRaises(PermissionError):
            await skill.handle_verified(e)
        skill.ask.assert_not_awaited()
