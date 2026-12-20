"""Thin adapter for xiaogpt 3.24. Import only in live commands."""

import asyncio
import logging
import sqlite3
import ssl
import time
import unicodedata

import certifi
from aiohttp import ClientSession, ClientTimeout, TCPConnector
from xiaogpt.xiaogpt import MiGPT

from .bridge import LINK_PROBE, SetupError
from .codex_session import CodexNotReady, CodexUnavailable
from .dialogue import OPEN_REPLY


LOG = logging.getLogger(__name__)
GREETING_INTERRUPT_TIMEOUT = 0.75
GREETING_PLAYBACK_SECONDS = 2.5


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
    return unicodedata.normalize("NFKC", tts["text"]).strip().rstrip("。.!！") == OPEN_REPLY.rstrip("。")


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

    async def next_record(self):
        record = await self.get_latest_ask_from_xiaoai(self.mi_session)
        if record is not None:
            # The upstream method both returns and enqueues the same record.
            self.last_record.get_nowait()
        return record

    async def rearm(self):
        if self.config.hardware != "LX06":
            return False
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


async def run_bridge(speaker, voice, *, mute=True, interval=1.0, codex=None, wake_after_reply=False,
                     owner_starter=None, shopping_chat=None, records=None):
    """Poll cloud and desktop independently so a slow cloud poll cannot hide a reply."""
    playback = asyncio.Lock()
    greeting_until = 0.0
    wake_task = None

    def record(kind, text):
        if records is not None:
            try:
                records.append(kind, text)
            except (OSError, sqlite3.Error):
                LOG.warning("语音记录暂不可写，继续播报。")

    def cancel_wake():
        if wake_task is not None and not wake_task.done():
            wake_task.cancel()

    def schedule_wake(group, text):
        nonlocal wake_task
        if not wake_after_reply or not voice.is_active():
            return
        cancel_wake()
        generation = voice.session
        delay = min(15.0, max(GREETING_PLAYBACK_SECONDS, len(text) * .21))

        async def wake_once():
            await asyncio.sleep(delay)
            if not voice.is_active() or voice.session != generation:
                return
            # No late retries and no periodic rearming of the microphone.
            try:
                accepted = await speaker.rearm()
            except Exception as exc:
                LOG.warning("小爱续听请求失败：%s。", type(exc).__name__)
            else:
                if accepted:
                    LOG.info("小米已接受一次续听唤醒请求。")
                else:
                    LOG.warning("小米未接受续听请求，可重新叫小爱同学。")

        wake_task = group.create_task(wake_once(), name="xiao-wake-once")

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
        nonlocal greeting_until

        def greeting_playing():
            nonlocal greeting_until
            greeting_until = time.monotonic() + GREETING_PLAYBACK_SECONDS
            voice.extend_after_greeting(GREETING_PLAYBACK_SECONDS)

        while True:
            started = time.monotonic()
            utterance = await speaker.next_record()
            text = utterance.get("query") if utterance else None
            if voice.accepts(text):
                cancel_wake()
                async with playback:
                    reply = voice.receive(text)
                    if reply is None:
                        continue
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
                        greeting_playing()
                        schedule_wake(group, reply)
                    elif mute:
                        try:
                            # Bound the pause, particularly on the entry greeting.
                            timeout = GREETING_INTERRUPT_TIMEOUT if is_greeting else 5
                            await asyncio.wait_for(speaker.interrupt_native_reply(), timeout=timeout)
                        except TimeoutError:
                            if is_greeting:
                                LOG.info("短时打断未完成，立即发送欢迎语。")
                            else:
                                LOG.warning("无法打断小爱原生回答：TimeoutError")
                        except Exception as exc:
                            LOG.warning("无法打断小爱原生回答：%s", type(exc).__name__)
                    if reply and not native_greeting and await say(reply) and is_greeting:
                        # MiNA acknowledges the request before playback ends.
                        # Leave room for the greeting before a fast model reply.
                        greeting_playing()
                        schedule_wake(group, reply)
            await asyncio.sleep(max(0, interval - (time.monotonic() - started)))

    async def deliver(group):
        while True:
            async with playback:
                if time.monotonic() >= greeting_until:
                    reply = voice.take_reply()
                    if reply is not None:
                        cancel_wake()
                        if await say(reply):
                            schedule_wake(group, reply)
            await asyncio.sleep(interval)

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
