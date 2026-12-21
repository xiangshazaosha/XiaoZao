"""Thin adapter for xiaogpt 3.24. Import only in live commands."""

import asyncio
import json
import logging
import re
import sqlite3
import ssl
import time
import unicodedata

import certifi
from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector
from xiaogpt.xiaogpt import MiGPT

from .bridge import LINK_PROBE, SetupError
from .codex_session import CodexNotReady, CodexUnavailable
from .dialogue import EXIT, OPEN, OPEN_REPLY, STOP_PURCHASE, clean_text


LOG = logging.getLogger(__name__)
INTERRUPT_TIMEOUT = 0.75
GREETING_PLAYBACK_SECONDS = 2.5
POLL_TIMEOUT = 8.0
MAX_RECORD_AGE_MS = 15_000
WAKE_RETRY_DELAY = 0.65
STATUS_TIMEOUT = 0.4
STATUS_RECHECK = 0.55


def playback_seconds(text):
    """An estimate, not a playback acknowledgement. Don't cut long replies at 15 s."""
    if text == OPEN_REPLY:
        return GREETING_PLAYBACK_SECONDS
    compact = "".join(text.split())
    return max(1.3, .35 + .21 * len(compact) + .12 * len(re.findall(r"[。！？；]", compact)))


def speech_key(text):
    # Ignore ASR punctuation, but keep decimal separators in prices.
    return re.sub(r"[\s、。!?:;]+|(?<!\d)[.,]|[.,](?!\d)", "", unicodedata.normalize("NFKC", text))


def choose_device(devices, hardware, did):
    # Xiaogpt's conversation request is scoped by account + model; the
    # outgoing TTS by device ID. Reject an ambiguous input-to-output mapping.
    if not isinstance(devices, list):
        raise SetupError("没有读到设备列表，请检查小米登录和网络")
    matches = [d for d in devices if str(d.get("hardware", "")).upper() == hardware]
    if len(matches) != 1:
        raise SetupError("账号中必须恰有一台该型号的小爱音箱")
    device = matches[0]
    if str(device.get("miotDID")) != did or not device.get("deviceID"):
        raise SetupError("设备型号和 DID 不匹配")
    return device["deviceID"]


def has_native_greeting(record):
    """Skip duplicate TTS only when Xiaomi reports the exact welcome as its reply."""
    answers = record.get("answers")
    if not isinstance(answers, list) or len(answers) != 1 or not isinstance(answers[0], dict):
        return False
    tts = answers[0].get("tts")
    if not isinstance(tts, dict) or not isinstance(tts.get("text"), str):
        return False
    return speech_key(tts["text"]) == speech_key(OPEN_REPLY)


def preceding_control(rows, watermark, latest):
    """Recover a just-missed mode switch, never an older question or order."""
    if len(rows) < 2 or not isinstance(rows[1], dict):
        return None
    earlier = rows[1]
    timestamp = earlier.get("time")
    if type(timestamp) is not int or not watermark < timestamp < latest:
        return None
    command = clean_text(earlier.get("query"))
    if command in EXIT or command in STOP_PURCHASE:
        return earlier
    if command in OPEN and latest - timestamp <= 5000:
        return earlier
    return None


class Speaker(MiGPT):
    @classmethod
    async def open(cls, config):
        # Keep TLS verification enabled. Python's Windows trust store can
        # select a local root that rejects an otherwise valid Xiaomi chain.
        tls = ssl.create_default_context(cafile=certifi.where())
        speaker = cls(config)
        await speaker.mi_session.close()
        speaker.mi_session = ClientSession(
            connector=TCPConnector(ssl=tls), timeout=ClientTimeout(total=35, connect=10)
        )
        return speaker

    async def _init_data_hardware(self):
        devices = await self.mina_service.device_list()
        self.device_id = choose_device(devices, self.config.hardware, self.config.mi_did)

    def _get_last_query(self, data):
        # xiaogpt 3.24 calls this only on a decoded response. We consume the
        # newest item directly: no second copy in its unused one-slot queue.
        payload = data.get("data") if isinstance(data, dict) else None
        if isinstance(payload, str):
            payload = json.loads(payload)
        rows = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or data.get("code", 0) != 0:
            raise ValueError("invalid conversation response")
        self._poll_received = True
        if not rows:
            return None
        record = rows[0]
        timestamp = record.get("time") if isinstance(record, dict) else None
        if type(timestamp) is not int:
            raise ValueError("invalid conversation record")
        if timestamp <= self.last_timestamp:
            return None
        if not isinstance(record.get("query"), str):
            raise ValueError("invalid conversation text")
        if not record["query"].strip():
            return None  # don't consume the timestamp before ASR has text
        now = int(time.time() * 1000)
        age = now - timestamp
        if age < -5000:
            raise ValueError("check local clock")
        watermark, self.last_timestamp = self.last_timestamp, timestamp
        if age > MAX_RECORD_AGE_MS:
            LOG.warning("已跳过延迟到达的旧语音，不重放口令或购物请求。")
            return None
        # The upstream API returns two rows, newest first. A quick question
        # can otherwise hide "打开小灶" (or an exit) in the same poll.
        prior = preceding_control(rows, max(watermark, now - MAX_RECORD_AGE_MS), timestamp)
        return dict(record, prior_control=prior)

    async def next_record(self):
        self._poll_received = False
        async with asyncio.timeout(POLL_TIMEOUT):
            record = await self.get_latest_ask_from_xiaoai(self.mi_session)
        # Upstream returns None both for silence and after exhausting retries.
        if not self._poll_received:
            raise OSError("conversation poll failed")
        return record

    async def rearm(self):
        if self.config.hardware != "LX06":
            return None
        from .miot_wake import request_lx06_wake

        return await request_lx06_wake(self.mi_session, self.config.mi_did, self.mina_service.account.token)

    async def interrupt_native_reply(self):
        # The media status RPC is slow on LX06, and status is not a reliable
        # indication that the native voice assistant is talking. Send one
        # pause on a routed utterance only. Never retry after starting TTS.
        ok = await self.mina_service.player_pause(self.device_id)
        if ok is not True:
            raise SetupError("音箱未确认暂停")

    async def say(self, text):
        if self.config.use_command:
            iid = tuple(int(part) for part in self.config.tts_command.split("-", 1))
            code = await asyncio.wait_for(self.miio_service.miot_action(self.config.mi_did, iid, [text]), 12)
            accepted = type(code) is int and code == 0
        else:
            accepted = await asyncio.wait_for(self.mina_service.text_to_speech(self.device_id, text), 12)
        if accepted is not True:
            raise SetupError("音箱服务没有接受播报请求，请核对型号和播报模式")


async def ready_to_wake(speaker):
    # Media status can lag or omit TTS on LX06. Use it only as a short
    # additional *busy* signal after the estimate, never before the pause.
    status = getattr(getattr(speaker, "mina_service", None), "player_get_status", None)
    if not callable(status):
        return True
    for check in range(3):
        if check:
            await asyncio.sleep(STATUS_RECHECK)
        try:
            async with asyncio.timeout(STATUS_TIMEOUT):
                data = await status(speaker.device_id)
        except Exception:
            return check == 0  # fall back to the estimate unless known busy
        state = data.get("status") if isinstance(data, dict) else None
        if type(state) is not int:
            return check == 0
        if state != 1:
            return True
    return False


async def wake_after_playback(speaker, delay, allowed):
    await asyncio.sleep(delay)
    for attempt in range(2):
        if not allowed():
            return
        if not await ready_to_wake(speaker):
            LOG.info("音箱仍在播放，本次跳过续听。")
            return
        if not allowed():
            return
        try:
            accepted = await speaker.rearm()
        except Exception as exc:
            LOG.warning("小爱续听请求未确认：%s；不重发。", type(exc).__name__)
            return
        if accepted is True:
            LOG.info("小米已接受续听唤醒请求。")
            return
        if accepted is not False or attempt:
            LOG.warning("小米未确认续听，可重新叫小爱同学。")
            return
        # Only a definite device rejection allows one retry. Never repeat
        # an ambiguous request, a spoken answer, or a shopping action.
        await asyncio.sleep(WAKE_RETRY_DELAY)


async def run_bridge(speaker, voice, *, mute=True, interval=1.0, codex=None, wake_after_reply=False,
                     owner_starter=None, shopping_chat=None, records=None):
    """Poll cloud and desktop independently so a slow cloud poll cannot hide a reply."""
    playback = asyncio.Lock()
    playback_until = echo_until = 0.0
    last_speech = ""
    wake_task = None
    dialogue = hasattr(voice, "take_playback")
    poll_healthy = True

    def record(kind, text):
        if records is not None:
            try:
                records.append(kind, text)
            except (OSError, sqlite3.Error):
                LOG.warning("语音记录暂不可写，继续播报。")

    def cancel_wake():
        if wake_task is not None and not wake_task.done():
            wake_task.cancel()

    def note_playback(group, text, *, greeting=False, allow_wake=True):
        nonlocal wake_task, playback_until, last_speech, echo_until
        if not dialogue:
            return
        delay = playback_seconds(text)
        now = time.monotonic()
        last_speech, echo_until = speech_key(text), now + delay + 1.0
        if greeting:
            voice.extend_after_greeting(delay)
        if greeting or wake_after_reply:
            playback_until = now + delay
        cancel_wake()
        if not wake_after_reply or not allow_wake or not voice.is_active():
            return
        generation = voice.session

        def allowed():
            return poll_healthy and voice.session == generation and voice.is_active()

        # Let a queued answer replace the wake before opening the mic.
        wake_task = group.create_task(
            wake_after_playback(speaker, delay + min(interval, .2), allowed), name="xiao-wake-once")

    def is_echo(text):
        if not dialogue or len(last_speech) < 6 or time.monotonic() >= echo_until:
            return False
        query = clean_text(text)
        return (query not in OPEN and query not in EXIT and query not in STOP_PURCHASE
                and speech_key(query) == last_speech)

    async def say(text):
        try:
            await speaker.say(text)
            LOG.info("音箱已接受生活助手播报请求。")
            record("spoken", text)
        except Exception as exc:
            LOG.warning("小爱播报出错：%s；不会自动重复播报。", type(exc).__name__)
            record("unconfirmed", text)
            return False
        return True

    async def receive(group):
        nonlocal playback_until, poll_healthy
        failures = 0
        while True:
            started = time.monotonic()
            try:
                utterance = await speaker.next_record()
            except SetupError:
                raise  # e.g. ambiguous device after reconnect: fail closed
            except (OSError, ClientError, ValueError) as exc:
                poll_healthy = False
                cancel_wake()
                failures += 1
                backoff = min(15, 2 ** min(failures - 1, 4))
                if failures in (1, 4) or failures % 20 == 0:
                    LOG.warning("读取音箱记录失败（%s），%s 秒后重试；持续失败请检查网络、时间和登录。",
                                type(exc).__name__, backoff)
                await asyncio.sleep(backoff)
                continue
            if failures:
                LOG.info("已恢复读取音箱记录。")
                failures = 0
                poll_healthy = True
            text = utterance.get("query") if utterance else None
            prior = utterance.get("prior_control") if dialogue and utterance else None
            prior_reply = None
            if prior and voice.accepts(prior["query"]):
                async with playback:
                    cancel_wake()
                    prior_reply = voice.receive(prior["query"])
                    if prior_reply:
                        record("you", prior["query"])
                # An exit must take effect before routing the latest command.
                # Never pause or talk over a subsequent native instruction.
                if prior_reply == OPEN_REPLY and has_native_greeting(prior):
                    note_playback(group, OPEN_REPLY, greeting=True, allow_wake=False)
                    record("spoken", OPEN_REPLY)
                    prior_reply = None
            if voice.accepts(text) and not is_echo(text):
                async with playback:
                    # A TTS acknowledgement can schedule a wake while we wait
                    # for the playback lock. Cancel it before routing new input.
                    cancel_wake()
                    reply = voice.receive(text)
                    if reply is None:
                        continue
                    if prior_reply == OPEN_REPLY and not reply:
                        reply = OPEN_REPLY
                    record("you", text)
                    if reply == LINK_PROBE:
                        LOG.info("已收到音箱连接测试指令。")
                    elif reply == OPEN_REPLY:
                        LOG.info("生活助手模式已开启。")
                        if owner_starter is not None:
                            try:
                                if owner_starter.start():
                                    LOG.info("已按需启动专用语音会话后端。")
                            except OSError as exc:
                                LOG.warning("不能启动专用语音会话后端：%s", type(exc).__name__)
                    elif reply.startswith(("已退出生活助手", "购物比价请求已交给电脑")):
                        LOG.info("%s", reply)
                    elif not reply:
                        LOG.info("模式内语音已识别，等待提交语音会话。")
                    is_greeting = reply == OPEN_REPLY
                    native_greeting = is_greeting and has_native_greeting(utterance)
                    if native_greeting:
                        LOG.info("小爱原生回复已包含欢迎语，电脑不再重复播报。")
                        record("spoken", reply)
                    elif mute:
                        try:
                            await asyncio.wait_for(speaker.interrupt_native_reply(), timeout=INTERRUPT_TIMEOUT)
                            playback_until = 0.0
                        except TimeoutError:
                            if is_greeting:
                                LOG.info("短时打断未完成，立即发送欢迎语。")
                            else:
                                LOG.warning("无法打断小爱原生回答：TimeoutError")
                        except Exception as exc:
                            LOG.warning("无法打断小爱原生回答：%s", type(exc).__name__)
                    if reply and (native_greeting or await say(reply)):
                        # A combined entry + question already has a reply on
                        # the way. Do not open the mic between those two.
                        note_playback(group, reply, greeting=is_greeting,
                                      allow_wake=is_greeting and clean_text(text) in OPEN)
            period = min(interval, .5) if dialogue and voice.is_active() else interval
            await asyncio.sleep(max(0, period - (time.monotonic() - started)))

    async def deliver(group):
        while True:
            async with playback:
                if time.monotonic() >= playback_until:
                    reply, follow_up = voice.take_playback() if dialogue else (voice.take_reply(), False)
                    if reply is not None:
                        cancel_wake()
                        if await say(reply):
                            note_playback(group, reply, allow_wake=follow_up)
            await asyncio.sleep(min(interval, .2) if dialogue and voice.is_active() else interval)

    async def exchange():
        while True:
            job = voice.pop_exchange()
            if job is None:
                await asyncio.sleep(0.2)
                continue
            reply = None
            completed = False
            if codex is not None:
                try:
                    if owner_starter is not None:
                        await owner_starter.wait_ready(lambda: voice.may_submit(job))
                        if not voice.may_submit(job):
                            continue
                    with voice.model_tools(job):
                        reply = await codex.exchange(job, lambda: voice.may_submit(job))
                        completed = reply is not None or job.kind == "shop_result"
                    if reply and job.kind == "talk":
                        LOG.info("语音会话已返回可播报的回答。")
                except CodexNotReady as exc:
                    LOG.warning("语音会话：%s。不会自动重发。", exc)
                    reply = ("电脑端还占用着固定语音会话，这句话没有发过去。"
                             if str(exc) == "Codex 会话当前被桌面端占用"
                             else "电脑语音会话还没连上，这句话没有发过去。")
                except CodexUnavailable as exc:
                    LOG.warning("语音会话：%s。不会自动重发。", exc)
                except (TimeoutError, OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                    LOG.warning("语音会话暂不可用：%s。不会自动重发。", type(exc).__name__)
            voice.receive_answer(job, reply)
            compact = getattr(codex, "compact", None)
            if completed and job.kind == "shop_result" and callable(compact):
                try:
                    # Delivery is independent: this does not delay the current
                    # speech or keep the voice shopping tool lease armed.
                    await compact()
                    LOG.info("语音会话本轮上下文压缩已完成。")
                except (CodexUnavailable, TimeoutError, OSError, ValueError, TypeError, KeyError):
                    LOG.warning("语音会话本轮压缩未确认；保留答复，不重发。")

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(receive(group), name="xiaogpt-receive")
            group.create_task(deliver(group), name="shopping-reply")
            if hasattr(voice, "pop_exchange"):
                group.create_task(exchange(), name="codex-voice-exchange")
            if shopping_chat is not None:
                group.create_task(shopping_chat.run(), name="voice-shopping-chat-router")
    finally:
        voice.close()
