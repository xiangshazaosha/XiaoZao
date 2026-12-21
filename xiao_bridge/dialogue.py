"""Explicit, expiring voice mode; native XiaoAi outside that mode."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, replace
import re
import sqlite3
import time
import unicodedata
from uuid import uuid4

from .bridge import PLATFORM_NAME, SHOP_QUOTE_QUEUED, WAKE_PREFIX, VoiceBridge, handoff_message, yuan
from shopping.unpaid_order import UnpaidOrders


OPEN = {"打开小灶", "打开小造", "进入生活助手", "进入生活助理", "进入生活助手模式", "开启生活助手", "打开生活助手模式"}
OPEN_REPLY = "小爱乐意为您效劳。"
SHOP_STARTED = "购物助手已经开始比价，查到会告诉你。"
SHOP_PURCHASE_STARTED = "我正在比价、找券，整单更便宜才凑单。"
SHOP_COUPON = "正在核对优惠，还没确认结算价。"
SHOP_CHECKOUT = "正在核对结算金额，还没有下单。"
SHOP_QUEUED = SHOP_QUOTE_QUEUED
SHOP_NOT_QUEUED = "这次没能交给购物比价，请稍后再试。"
EXIT = {"退出小灶", "退出小造", "退出生活助手", "退出生活助理", "退出生活助手模式", "结束生活助手", "退出"}
STOP_PURCHASE = {"不买了", "不要下单", "取消本次购买"}
MAX_REPLY_DELAY = 60
OPEN_WITH_QUESTION = re.compile(
    rf"^(?:{'|'.join(map(re.escape, sorted(OPEN, key=lambda x: (-len(x), x))))})"
    r"(?:[\s，,、：:。.!！；;]+|(?=请|帮我|给我))(?P<question>.+)$"
)
PURCHASE_OPENING = re.compile(r"^(?:请)?(?:帮我|给我|替我|我要)(?:直接)?(?:购买|买)")
PURCHASE_SIGNAL = re.compile(r"(?:买|下单|拍下|订购|采购|提交订单)")
PURCHASE_DENY = re.compile(r"不买|别买|别下单|不下单|取消|不要(?:买|下单)|先(?:查|比|别)|只(?:查|比|询)|仅(?:查|比)|"
                           r"多少钱|多少元|什么价|查价|比价|什么时候下单|下单了(?:没|吗)|还没下单")
MISROUTED_PURCHASE_REPLY = re.compile(r"不能替你下单|只能比价|(?:请|可以|建议你|自己去).{0,25}(?:搜索|京东搜|淘宝搜|拼多多搜)")


def clean_text(text):
    if not isinstance(text, str) or len(text) > 1000:
        return ""
    text = " ".join(unicodedata.normalize("NFKC", text).split())
    if any(unicodedata.category(c).startswith("C") for c in text):
        return ""
    return WAKE_PREFIX.sub("", text).strip(" ，,。.!！?？:：")


@dataclass(frozen=True)
class Exchange:
    kind: str   # talk or shop_result
    session: int
    text: str
    receipt: str = ""
    reply_until: float | None = None
    shopping_context: dict | None = None
    original_transcript: str | None = None


class DialogueVoice:
    def __init__(self, jobs, *, seconds=45, wait_seconds=300,
                 clock=time.monotonic, wall_clock=time.time, auto_shop=False, order_platforms=None):
        self.seconds, self.clock = seconds, clock
        self.shop = VoiceBridge(jobs, wait_seconds=wait_seconds, clock=wall_clock)
        self.session = 0
        self.deadline = 0
        self.inflight_shop = None
        self.auto_shop = auto_shop
        # The host, never a transcript or an MCP tool, supplies audited adapters.
        self.order_platforms = dict(order_platforms or {})
        self.order_desk = UnpaidOrders(jobs.path, wall_clock) if self.order_platforms else None
        self.order_scope = uuid4().hex
        self.purchase_job = None
        self.shopping_turn = None
        self.active_lease = None
        self.active_event = None
        self.handoff_job = None
        self.last_shop = None
        self.exchanges = deque()
        self.spoken = deque()

    def is_active(self):
        return self.clock() < self.deadline

    def extend_after_greeting(self, playback_seconds):
        # Keep the first listening window intact while the cloud accepts the
        # greeting and it starts playing. Never reopen an expired/exited mode.
        now = self.clock()
        if now < self.deadline:
            self.deadline = max(self.deadline, now + self.seconds + playback_seconds)

    def accepts(self, text):
        query = clean_text(text)
        return bool(query and (self.is_active() or query in OPEN or self._entry_question(text)
                               or (self.auto_shop and self.inflight_shop and query in EXIT)
                               or (self.auto_shop and self.purchase_job and query in STOP_PURCHASE)))

    @staticmethod
    def _entry_question(text):
        match = OPEN_WITH_QUESTION.match(WAKE_PREFIX.sub("", text.lstrip()))
        if match and clean_text(match["question"]):
            return match["question"]
        return None

    def _revoke_tools(self, *, cancel_purchase=False):
        if self.active_lease is not None:
            self.shop.jobs.revoke_voice_tool(self.active_lease, cancel_purchase=cancel_purchase)
            self.active_lease = None

    def _leave(self):
        if self.purchase_job:
            self.shop.jobs.revoke_purchase(self.purchase_job)
        self.purchase_job = None
        self.order_scope = uuid4().hex
        self.deadline = 0
        self.session += 1
        self._revoke_tools(cancel_purchase=True)
        self.spoken.clear()
        self.last_shop = None

    def _enqueue(self, event):
        if len(self.exchanges) >= 12:
            return False
        self.exchanges.append(event)
        return True

    def receive(self, text):
        query = clean_text(text)
        if not query:
            return None
        original_transcript = text
        question = self._entry_question(text) if query not in OPEN else None
        if query in OPEN or question is not None:
            if not self.is_active():
                self._leave()
            self.deadline = self.clock() + self.seconds
            if question is None:
                return OPEN_REPLY
            # Keep the greeting even when the question was captured in the
            # same utterance. Only the question goes to the fixed chat.
            text, query = question, clean_text(question)
        if question is None and query in EXIT and (self.is_active() or (self.auto_shop and self.inflight_shop)):
            self._leave()
            return "已退出生活助手，切回小爱。"
        if self.auto_shop and query in STOP_PURCHASE and self.purchase_job:
            self.shop.jobs.revoke_purchase(self.purchase_job)
            self.purchase_job = None
            return "已停止后续购买操作，只保留查价。"
        if not self.is_active():
            return None
        self.deadline = self.clock() + self.seconds
        # Normalize only for the two mode commands above. Every other accepted
        # transcript reaches the model verbatim, with no scripted acknowledgment.
        event = Exchange("talk", self.session, text, reply_until=self.clock() + max(self.seconds, MAX_REPLY_DELAY),
                         original_transcript=original_transcript)
        if not self._enqueue(event):
            busy = "电脑正忙，请稍后再试。"
            if question is None:
                return busy
            self.spoken.append((event.session, self.deadline, busy, False))
        return OPEN_REPLY if question is not None else ""

    def may_submit(self, event):
        return event.kind == "shop_result" or (self.is_active() and event.session == self.session)

    def pop_exchange(self):
        while self.exchanges:
            event = self.exchanges.popleft()
            if self.may_submit(event):
                if event.kind == "talk" and self.auto_shop:
                    status = self._shopping_status()
                    if status:
                        event = replace(event, shopping_context=status)
                return event
        return None

    def _shopping_status(self):
        if self.inflight_shop and self.inflight_shop[0] == self.session and self.shop.active:
            return self.shop.jobs.web_status(self.shop.active)
        return self.last_shop

    def _record_handoff(self, job_id, event):
        if not job_id or not event or job_id == self.handoff_job:
            return
        self.handoff_job = job_id
        self.shop.active = job_id
        self.inflight_shop = (event.session, event.text)
        if self.auto_shop:
            self.shopping_turn = event
            if event.session == self.session:
                status = self.shop.jobs.web_status(job_id) or {}
                purchase = bool(status.get("purchase_authorized"))
                if purchase and self.shop.jobs.allows_purchase(job_id, self.shop.clock()):
                    self.purchase_job = job_id
                self.spoken.append((event.session, self.clock() + MAX_REPLY_DELAY,
                                    handoff_message(status.get("request"), purchase), False))

    @contextmanager
    def model_tools(self, event):
        if event.kind != "talk" or not self.may_submit(event):
            yield
            return
        now = self.shop.clock()
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            yield
            return
        query = clean_text(event.text)
        # Never decides whether to route. This only bounds marketplace writes;
        # the model can still send an inquiry for any product.
        permission = bool(self.auto_shop and PURCHASE_SIGNAL.search(query) and not PURCHASE_DENY.search(query))
        token = self.shop.jobs.arm_voice_tool(now, now + remaining, self.shop.wait_seconds,
                                              purchase_allowed=permission,
                                              transcript=event.original_transcript or event.text)
        self.active_lease = token
        self.active_event = event
        try:
            yield
        finally:
            self.active_lease = None
            self.active_event = None
            job_id = self.shop.jobs.finish_voice_tool(token)
            self._record_handoff(job_id, event)

    def receive_answer(self, event, reply):
        if self.auto_shop and event is self.shopping_turn:
            # The saved chat retains the model's queued acknowledgement.
            # Out loud, status comes from the executor rather than the model.
            self.shopping_turn = None
            return
        if (event.kind == "talk" and self.auto_shop and reply
                and PURCHASE_OPENING.match(clean_text(event.text))
                and MISROUTED_PURCHASE_REPLY.search(reply)):
            # Without a queue receipt, don't read an invented redirect or
            # announce that a purchase was accepted. Clarifying questions are
            # still allowed for products we cannot safely identify locally.
            reply = SHOP_NOT_QUEUED
        # Idle expiry closes input, but a question already submitted may
        # finish shortly afterward. Explicit exit/re-entry changes session.
        cutoff = event.reply_until or self.deadline
        if self.clock() < cutoff and event.session == self.session:
            # A shopping receipt comes directly from the quote verifier. Do
            # not let model paraphrasing change a price in the spoken result.
            answer = event.receipt if event.kind == "shop_result" else reply
            self.spoken.append((event.session, cutoff, answer or "电脑会话暂未返回适合播报的回复。", True))

    def take_reply(self):
        return self.take_playback()[0]

    def take_playback(self) -> tuple[str | None, bool]:
        """Return speech and whether it invites a follow-up, not a progress ping."""
        if self.auto_shop and self.active_lease:
            self._record_handoff(self.shop.jobs.voice_tool_job(self.active_lease), self.active_event)
        job = self.shop.active
        status = self.shop.jobs.web_status(job) if job is not None and self.auto_shop else None
        reply = self.shop.take_reply()
        if reply is not None and self.inflight_shop:
            session, query = self.inflight_shop
            self.inflight_shop = None
            if self.purchase_job == job and job is not None:
                self.purchase_job = None
                observation = self.shop.last_observation
                if observation and self.session == session:
                    data, result = observation
                    best = result["recommended_offer_ids"]
                    selected = next((r for r in data["offers"] if len(best) == 1 and r["id"] == best[0]), None)
                    adapter = self.order_platforms.get(selected["platform"]) if selected else None
                    if not selected:
                        listings = [r for r in result["offers"] if r["level"] == "estimated"
                                    and r["stage"] == "listing" and r["subtotal_fen"] is not None]
                        row = min(listings, key=lambda r: r["subtotal_fen"]) if listings else None
                        prefix = f"{PLATFORM_NAME[row['platform']]}页面参考价{yuan(row['subtotal_fen'])}，" if row else ""
                        reply = prefix + "未选定已核实的结算方案，未下单。"
                    elif not adapter:
                        reply = "这次没有可安全提交的结算页，未下单。"
                    else:
                        req = data["request"]
                        try:
                            reply = self.order_desk.submit_once(job, self.order_scope, req, selected, adapter)
                        except (OSError, ValueError, sqlite3.Error, TimeoutError):
                            reply = "订单状态未核实，请查看我的订单，不要重复下单。"
            # Preserve an authoritative receipt even when speech has filled
            # the in-memory queue or the user has since exited voice mode.
            cutoff = self.clock() + MAX_REPLY_DELAY if self.auto_shop else None
            context = {**(status or {}), "stage": "finished", "message": reply}
            if session == self.session:
                self.last_shop = context
            self.exchanges.appendleft(Exchange("shop_result", session, query, reply, cutoff, context))
        while self.spoken:
            session, cutoff, text, follow_up = self.spoken.popleft()
            if session == self.session and self.clock() < cutoff:
                return text, follow_up and self.is_active()
        # A shopping operation can take longer than the microphone window.
        # Natural idle expiry stops new input, not updates for this accepted task.
        # Explicit exit or a new voice session still suppresses its announcements.
        if self.auto_shop and self.shop.active and self.inflight_shop and self.inflight_shop[0] == self.session:
            progress = self.shop.jobs.take_web_progress(self.shop.active, self.shop.clock())
            if progress == "search":
                return (SHOP_PURCHASE_STARTED if status and status.get("purchase_authorized") else SHOP_STARTED), False
            if progress == "coupon":
                return SHOP_COUPON, False
            if progress == "checkout":
                return SHOP_CHECKOUT, False
        if not self.is_active():
            self._revoke_tools()
        return None, False

    def close(self):
        self._leave()
        self.exchanges.clear()
        self.shop.close()
