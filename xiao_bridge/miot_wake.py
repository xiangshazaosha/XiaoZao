"""Send the authenticated LX06 wake-up action over Xiaomi's MIoT RC4 transport.

Unlike a raw microphone stream, the action only asks stock XiaoAi for one
normal wake cycle. HTTPS remains verified by the caller's aiohttp session.
"""

from base64 import b64decode, b64encode
from hashlib import sha1, sha256
import json
import os
import time

from aiohttp import ClientTimeout
from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
from cryptography.hazmat.primitives.ciphers import Cipher


_ACTION = "/miotspec/action"
_URL = "https://api.io.mi.com/app" + _ACTION
_HEADERS = {
    "User-Agent": "Android-7.1.1-1.0.0-ONEPLUS A3010-136-ABCDEF APP/xiaomi.smarthome APPV/62830",
    "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
    "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
}


def _b64(raw):
    return b64encode(raw).decode("ascii")


def _rc4(key, raw):
    enc = Cipher(ARC4(key), mode=None).encryptor()
    enc.update(bytes(1024))
    return enc.update(raw) + enc.finalize()


def _signature(key, fields):
    pieces = ["POST", _ACTION, *(f"{k}={v}" for k, v in fields.items()), _b64(key)]
    return _b64(sha1("&".join(pieces).encode()).digest())


def _request(did, ssecurity, nonce):
    key = sha256(b64decode(ssecurity) + nonce).digest()
    form = {"data": json.dumps({"params": {"did": did, "siid": 5, "aiid": 3, "in": []}})}
    form["rc4_hash__"] = _signature(key, form)
    encrypted = {k: _b64(_rc4(key, value.encode())) for k, value in form.items()}
    signature = _signature(key, encrypted)
    return key, dict(encrypted, signature=signature, ssecurity=ssecurity, _nonce=_b64(nonce))


def wake_outcome(result):
    """True = accepted, False = explicit device rejection, None = unconfirmed."""
    if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != 0:
        return None
    action = result.get("result")
    if isinstance(action, dict) and type(action.get("code")) is int:
        return action["code"] == 0
    return None


async def request_lx06_wake(session, did, token):
    if not isinstance(token, dict) or not token.get("xiaomiio") or not did:
        return None
    ssecurity, service_token = token["xiaomiio"][:2]
    cookies = {"userId": str(token["userId"]), "PassportDeviceId": str(token["deviceId"]),
               "serviceToken": service_token, "yetAnotherServiceToken": service_token,
               "locale": "zh_CN", "timezone": "GMT+08:00", "is_daylight": "0",
               "dst_offset": "0", "channel": "MI_APP_STORE"}
    nonce = os.urandom(8) + int(time.time() / 60).to_bytes(4, "big")
    key, form = _request(did, ssecurity, nonce)
    async with session.post(_URL, data=form, cookies=cookies, headers=_HEADERS,
                            timeout=ClientTimeout(total=6), allow_redirects=False) as response:
        if response.status != 200:
            return None
        raw = await response.text()
        try:
            result = json.loads(_rc4(key, b64decode(raw, validate=True)))
        except ValueError:
            result = json.loads(raw)
    return wake_outcome(result)
