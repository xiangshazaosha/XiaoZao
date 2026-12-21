"""Voice routing and reply rendering; no speaker or browser dependency."""

import logging
import re
import time
import unicodedata

from shopping.compare import InputError, compare


LOG = logging.getLogger(__name__)
MAX_BODY = 1_048_576
PREFIX = re.compile(r"^(?:小爱同学[，,、：:\s]*)?生活助[手理][，,、：:\s]*购物[，,、：:\s]*")
WAKE_PREFIX = re.compile(r"^小爱同学[，,、：:。.!！?？\s]*")
LINK_PROBE = "生活助手购物已连接。这次没有查询商品。"
ORDER = re.compile(r"下单|付款|代付|直接支付|支付订单|加购|(?:加入|放进|加到)购物车|提交订单|"
                   r"确认购买|直接买|立即购买|买下来|代购|领券|拍下")
BUY_PREFIX = r"(?:(?:我|我们)?(?:想(?:要)?|要|准备|打算)|(?:帮|给|替)我|帮忙)"
BARE_BUY = re.compile(rf"(?:{BUY_PREFIX}[\s，,]*)?购?买(?:点|些|个|一点)?(?:东西|商品)?")
SUBMITTED = "购物比价请求已交给电脑。"
SHOP_QUOTE_QUEUED = "好，已交给购物助手排队，查到会告诉你。"
EMPTY = {"", "查价", "比价", "帮我查价", "帮我比价", "帮我查一下", "我要买", "我想买"}
PLATFORM_NAME = {"taobao": "淘宝天猫", "jd": "京东", "pdd": "拼多多"}
ASK_AGAIN = {
    "product": "还需要明确商品型号。请说：生活助手购物，加上完整商品型号。",
    "variant": "还需要明确商品规格。请说：生活助手购物，加上商品和具体规格。",
    "destination": "还需要确认配送城市。请说：生活助手购物，加上商品、规格和城市，不用说详细地址。",
}


class SetupError(ValueError):
    """Local device configuration error whose message is safe to show."""


def handoff_message(request, purchase):
    if not purchase or not request:
        return SHOP_QUOTE_QUEUED
    model = " ".join(request["model"].split())
    variant = request.get("variant", "")
    if re.fullmatch(r"大疆\s*(?:DJI\s*)?(?:Osmo\s*)?Action\s*6(?:\s*运动相机)?", model, re.I):
        model = "大疆 Osmo Action 6"
        if variant == "全新标准套装":
            variant = "标准套装"
    spoken_product = " ".join(part for part in (model, variant) if part and part != "未指定")[:58]
    return f"{spoken_product}已提交比价，我会找券和凑单优惠。"


def route(text):
    if not isinstance(text, str) or len(text) > 4000:
        return None
    # Normalize punctuation and spacing, not the meaning of model names.
    clean = " ".join(unicodedata.normalize("NFKC", text).split())
    probe = re.sub(r"[\s，,、。.!！?？:：]+", "", WAKE_PREFIX.sub("", clean))
    if probe in {"购物测试", "购物测试连接", "生活助手测试连接", "生活助理测试连接",
                 "生活助手测试链接", "生活助理测试链接"}:
        return "reply", LINK_PROBE
    match = PREFIX.match(clean)
    if not match:
        return None
    query = clean[match.end():].strip(" ，,。.!！?？:：")
    if query in {"测试连接", "测试链接", "测试连结"}:
        return "reply", LINK_PROBE
    if ORDER.search(query):
        return "reply", "语音入口只做比价，不领券、不加购、不下单。"
    if query in EMPTY or BARE_BUY.fullmatch(query) or not any(c.isalnum() for c in query):
        return "reply", "你想查哪件商品？请说：生活助手购物，加上商品型号和规格。"
    if len(query) > 240 or any(unicodedata.category(c).startswith("C") for c in query):
        return "reply", "请只说要查询的商品、型号和规格，不用提供个人信息。"
    return "compare", query


def compare_observation(data, *, now=None):
    if not isinstance(data, dict) or data.get("data_source") != "browser" or "now" in data:
        raise InputError("live replies require data_source=browser and no fixed now")
    return compare(data.get("request"), data.get("offers"), checks=data.get("checks"), now=now)


def yuan(fen):
    return f"{fen // 100}.{fen % 100:02d}元" if fen % 100 else f"{fen // 100}元"


def spoken_result(result):
    recommended = set(result["recommended_offer_ids"])
    best = [row for row in result["offers"] if row["id"] in recommended]
    speech = "这是模拟数据。" if result["data_source"] == "fixture" else ""
    if best:
        names = "、".join(dict.fromkeys(PLATFORM_NAME[row["platform"]] for row in best))
        speech += f"本次查到且核实的最低实付是{names}，{yuan(best[0]['comparable_fen'])}。"
        if len(best) > 1:
            speech += "有同价报价。"
    else:
        speech += "本次没有核实到符合条件的实付价，不能报最低价。"
    estimates = [row for row in result["offers"] if row["level"] == "estimated"]
    if estimates:
        listing = [r for r in estimates if r["stage"] == "listing" and r["subtotal_fen"] is not None]
        row = next((r for r in estimates if r["stage"] != "listing"), estimates[0])
        price = row["subtotal_fen"]
        if row["stage"] == "listing" and listing:
            references = {}
            for item in listing:
                label = "（优惠条件未核实）" if any(word in item["evidence"] for word in
                                              ("国补", "补贴后", "券后", "到手价")) else ""
                references.setdefault(item["platform"], f"{PLATFORM_NAME[item['platform']]}页面显示"
                                       f"{yuan(item['subtotal_fen'])}{label}")
            speech += "；".join(references.values()) + "，仅供参考。"
        else:
            display = f"商品小计{yuan(price)}，" if price is not None else ""
            speech += f"{PLATFORM_NAME[row['platform']]}{display}只有参考报价，实付未核实。"
    if not estimates and not best and any(check.get("state") == "searched" and
                                          "同规格" in check.get("detail", "")
                                          for check in result["coverage"].values()):
        speech += "已搜索，但没有读到能确认是同规格的展示价。"
    verified = {row["platform"] for row in result["offers"] if row["level"] == "verified"}
    missing = [PLATFORM_NAME[p] for p, check in result["coverage"].items()
               if check["state"] != "searched" and p not in verified]
    if missing:
        speech += f"{'、'.join(missing)}未能完成核验。"
    if best and result["data_source"] == "browser":
        speech += "请在手机上核对订单金额，再付款。"
    return speech


class VoiceBridge:
    """One in-flight task per listener; only this listener can consume its reply."""

    def __init__(self, jobs, *, wait_seconds=300, clock=time.time):
        self.jobs = jobs
        self.wait_seconds = wait_seconds
        self.clock = clock
        self.active = None
        self.last_observation = None

    def accepts(self, text):
        return route(text) is not None

    def receive(self, text):
        intent = route(text)
        if intent is None:
            return None
        kind, value = intent
        if kind == "reply":
            return value
        if self.active is not None:
            return "上一条比价还在处理中，请稍等。"
        self.active = self.jobs.submit(value, int(self.clock()), self.wait_seconds)
        return SUBMITTED

    def take_reply(self):
        self.last_observation = None
        if self.active is None:
            return None
        now = int(self.clock())
        response = self.jobs.take(self.active, now)
        if response is None:
            return None
        self.active = None
        kind, data = response
        if kind == "expired":
            return "电脑没有在时限内返回比价结果，请稍后再试。"
        if kind == "unavailable":
            return "电脑这次没能取得报价，请稍后再试。"
        if kind == "shopping_chat_busy":
            return "购物聊天被 Codex 桌面端占用，这次没有开始查价。"
        if kind == "shopping_chat_failed":
            return "购物聊天没有返回可核实的查价结果，这次不报价格。"
        if kind == "shopping_chat_timeout":
            return "购物查价超时，这次没核实到结算价，也没有下单。"
        if kind == "clarify":
            return ASK_AGAIN[data]
        if kind == "browser_report":
            if not data["totals"]:
                if data.get("references"):
                    name, price = min(data["references"].items(), key=lambda row: row[1])
                    return f"{PLATFORM_NAME[name]}页面参考价{yuan(price)}，未核实结算，未下单。"
                return "这次没有核实到结算金额，未下单。"
            name, total = min(data["totals"].items(), key=lambda row: row[1])
            return f"已读到{PLATFORM_NAME[name]}结算显示{yuan(total)}，未下单、未付款。"
        try:
            result = compare_observation(data, now=now)
            speech = spoken_result(result)
            self.last_observation = (data, result)
            return speech
        except (ValueError, TypeError, KeyError):
            LOG.warning("购物回执格式无效")
            return "电脑返回的报价无法核验，这次不报价格。"

    def close(self):
        if self.active is not None:
            self.jobs.cancel(self.active)
            self.active = None
