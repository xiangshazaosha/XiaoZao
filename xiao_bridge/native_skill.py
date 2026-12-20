"""Native XiaoAI skill transport core. No listener, cloud poller or secondary TTS.

handle_verified is an internal boundary: a separately authenticated HTTPS
adapter must verify the original request and timestamp before calling it.
"""

import asyncio
from collections import OrderedDict
import time

from .dialogue import EXIT, OPEN_REPLY, clean_text


def speech(text, *, end=False):
    return {"version": "1.0", "is_session_end": end,
            "response": {"open_mic": not end, "not_understand": False,
                         "to_speak": {"type": 0, "text": text}}}


class NativeSkill:
    """Single authorized user's skill session; ask() returns the fixed chat answer."""

    def __init__(self, app_id, user_id, device_id, ask, *, clock=time.monotonic):
        if not all((app_id, user_id, device_id)):
            raise ValueError("skill app, user and device binding required")
        self.app_id, self.user_id, self.device_id = app_id, user_id, device_id
        self.ask, self.clock = ask, clock
        self.session, self.until = None, 0
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()

    async def handle_verified(self, payload):
        s, r = payload["session"], payload["request"]
        if (s["application"]["app_id"], s["user"]["user_id"], payload.get("context", {}).get("device_id")) != (
                self.app_id, self.user_id, self.device_id):
            raise PermissionError("request outside authorized skill/user/device")
        sid, rid, kind = s["session_id"], r["request_id"], r["type"]
        if not all(isinstance(i, str) and 0 < len(i) <= 256 for i in (sid, rid)) or type(kind) is not int:
            raise ValueError("invalid skill event")
        async with self.lock:
            now = self.clock()
            key = sid, rid
            entry = self.cache.get(key)
            if entry and now < entry[0]:
                return entry[1]
            if kind == 0:
                self.session, self.until = sid, now + 45
                result = speech(OPEN_REPLY)
            elif kind == 2 or sid != self.session or now >= self.until:
                if sid == self.session:
                    self.session = None
                result = speech("已退出生活助手。", end=True)
            elif kind == 1:
                raw = payload.get("query")
                if r.get("no_response") or clean_text(raw) in EXIT or not clean_text(raw):
                    self.session = None
                    result = speech("已退出生活助手。", end=True)
                else:
                    self.until = now + 45
                    answer = await self.ask(raw)
                    end = self.clock() >= self.until
                    result = speech(answer or "这次没有收到电脑的回答。", end=end)
                    if end:
                        self.session = None
            else:
                raise ValueError("unsupported skill event")
            self.cache[key] = (now + 45, result)
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
            return result
