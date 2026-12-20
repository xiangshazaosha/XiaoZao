"""Private XiaoAI skill callback, to be mounted behind a separately configured TLS proxy.

No service is started on import. The route only accepts signed POSTs on one
fixed path and host. No access to audio, credentials, RPC methods or TTS.
"""
import base64
from email.utils import parsedate_to_datetime
import hashlib
import hmac
import json
import time

from aiohttp import web


PATH = "/xiao/skill"


class Signature:
    def __init__(self, host, key_id, secret_b64, *, clock=time.time):
        self.key = base64.b64decode(secret_b64, validate=True)
        if not self.key or not key_id or not host or any(c in host for c in "/?#\r\n"):
            raise ValueError("invalid skill signature configuration")
        self.host, self.key_id, self.clock = host, key_id, clock

    def verify(self, headers, body):
        def one(name):
            vals = headers.getall(name, [])
            if len(vals) > 1:
                raise ValueError("ambiguous header")
            return vals[0] if vals else ""

        try:
            host = one("X-Original-Host") or one("Host")
            date = one("X-Xiaomi-Date") or one("Date")
            stamp = parsedate_to_datetime(date)
            if stamp.tzinfo is None or abs(stamp.timestamp() - self.clock()) > 30:
                return False
            content_type = one("Content-Type")
            if host != self.host or content_type.split(";")[0].strip().lower() != "application/json":
                return False
            # Some senders omit Content-MD5 as a header but sign its value.
            # Never accept a signature that does not authenticate the JSON body.
            digest = base64.b64encode(hashlib.md5(body, usedforsecurity=False).digest()).decode("ascii")
            if one("Content-MD5") not in ("", digest):
                return False
            canonical = "\n".join(("POST", PATH, "", date, host, content_type, digest, ""))
            mac = hmac.new(self.key, canonical.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(one("Authorization"), f"MIAI-HmacSHA256-V1 {self.key_id}::{mac}")
        except (ValueError, TypeError, OverflowError):
            return False


def application(skill, signature):
    app = web.Application(client_max_size=32 * 1024)

    async def callback(req):
        if req.raw_path != PATH or req.headers.get("Content-Encoding"):
            raise web.HTTPBadRequest()
        body = await req.read()
        if not signature.verify(req.headers, body):
            raise web.HTTPUnauthorized()
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict) or payload.get("version") != "1.0":
                raise ValueError("invalid envelope")
            result = await skill.handle_verified(payload)
        except PermissionError:
            raise web.HTTPForbidden()
        except (KeyError, AttributeError, IndexError, TypeError, ValueError):
            raise web.HTTPBadRequest()
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    app.router.add_post(PATH, callback)
    return app
