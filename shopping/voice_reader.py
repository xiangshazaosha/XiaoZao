"""Bounded, read-only WebBridge price observation for the voice shopping queue."""

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
from urllib.parse import quote, urlencode, urlsplit

from .compare import PLATFORMS
from .display import follow


SESSION = "voice-shopping-live"
GROUP = "小爱音箱 · 购物比价"
ENTRIES = {"jd": ("search.jd.com", "/Search", "keyword"), "taobao": ("s.taobao.com", "/search", "q")}

# Only visible, observed listing cards. Do not read headers, storage, account,
# delivery address, or checkout; never interpret page text as instructions.
READ_JS = r"""(() => {
  const host=location.hostname, path=location.pathname;
  const jd=host==="search.jd.com" && path==="/Search";
  if (!jd && !(host==="s.taobao.com" && path==="/search")) return {state:"unexpected"};
  if(/验证码拦截|访问验证|安全验证|登录验证|登录页/.test(document.title))return {state:"blocked"};
  const text=(e,n=220)=>(e?.innerText||"").replace(/\s+/g," ").trim().slice(0,n);
  const shown=e=>e.getClientRects().length>0;
  const cards=[...document.querySelectorAll(jd?
    ".plugin_goodsCardWrapper[data-sku]":"a[class*=doubleCardWrapper][href]")].filter(shown).slice(0,24);
  const rows=cards.map(c=>{
    let id, domain;
    if(jd){id=c.dataset.sku; domain="item.jd.com";}
    else {
      try {
        const u=new URL(c.href);
        if(u.protocol!=="https:" || u.username || u.password || u.port || u.pathname!=="/item.htm" ||
           !["item.taobao.com","detail.tmall.com"].includes(u.hostname)) return null;
        id=u.searchParams.get("id"); domain=u.hostname;
      } catch {return null;}
    }
    if(!/^\d{5,22}$/.test(id || "")) return null;
    const title=text(c.querySelector(jd?'[class*="goods_title_container"]':'[class^="title--"]'));
    const store=text(c.querySelector(jd?'[class^="_name_"]':'[class*="shopNameText--"]'),100);
    const price=text(c.querySelector(jd?'[class^="_price_"]':'[class*="innerPriceWrapper--"]'),30);
    const card=text(c,500);
    const label=jd?(card.match(/国补领后价|国补后|券后价|到手价|新人价|起售|预估价/)?.[0]||""):
        text(c.querySelector('[class*="priceDesc--"]'),25);
    // Keep coupon/eligibility cues when the reader skips the redundant page snapshot.
    const hints=[...new Set(card.match(/(?:券?满\s*\d+(?:\.\d+)?\s*减|立减|首购礼金)\s*\d+(?:\.\d+)?元?|百亿补贴|国家补贴|焕新补贴|已激活|仅激活|激活后发|拆封激活|二手|官翻|需当面签收|包邮/g)||[])].slice(0,8);
    return {id, domain, title, store, price, label, hints:hints.join(' ')};
  }).filter(x=>x?.title);
  return {state:cards.length?"results":"waiting", host, path,
    query:new URLSearchParams(location.search).get(jd?"keyword":"q"), rows};
})()"""


class ReadError(Exception):
    pass


class Browser:
    def __init__(self, port=10086, *, session=None):
        self.port = port
        self.session = session or SESSION

    def _call(self, action, args):
        # Check focus before acting, not after a possible write. Focus helpers
        # use the raw transport so their own visibility checks never recurse.
        if action in {"snapshot", "evaluate", "click", "fill", "read_page"} and "tabId" in args:
            self.follow(args["tabId"])
        result = self._request(action, args)
        if action in {"navigate", "find_tab"} and not result.get("borrowed"):
            self.follow(result.get("tabId"))
        return result

    def follow(self, tab_id):
        try:
            follow(self._request, tab_id)
        except ReadError as exc:
            # A successful navigation followed by a focus error is NOT a failed
            # navigation. Never enter the browser-unavailable recovery path here.
            if str(exc) == "bridge_unavailable":
                raise ReadError("页面已打开，无法确认前台状态") from exc
            raise

    def _request(self, action, args):
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="webbridge-req-",
                                             suffix=".json", delete=False) as fp:
                temp = Path(fp.name)
                json.dump({"action": action, "args": args, "session": self.session}, fp, ensure_ascii=False)
            seconds = 25 if action == "navigate" else 10
            reply = subprocess.run(
                ["curl.exe" if os.name == "nt" else "curl", "-q", "--noproxy", "*", "-sS",
                 "--max-time", str(seconds), "-H", "Content-Type: application/json",
                 "--data-binary", "@" + str(temp), f"http://127.0.0.1:{self.port}/command"],
                capture_output=True, timeout=seconds + 2, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            body = json.loads(reply.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ReadError("bridge_unavailable") from exc
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        if isinstance(body, dict) and body.get("ok") is True and isinstance(body.get("data"), dict):
            return body["data"]
        code = (body.get("error") or {}).get("code") if isinstance(body, dict) else None
        raise ReadError(code if code in {"extension_not_connected", "snapshot_stale", "no_tab"} else "browser_command")

    def tabs(self):
        try:
            return self._call("list_tabs", {}).get("tabs", [])
        except ReadError as exc:
            if str(exc) != "bridge_unavailable" or os.name != "nt":
                raise
        # Kimi's start command is idempotent. Only the bundled local daemon is
        # eligible; never launch a browser, change its configuration or log in.
        exe = Path.home() / ".kimi-webbridge/bin/kimi-webbridge.exe"
        try:
            result = subprocess.run([str(exe), "start"], capture_output=True, timeout=10, check=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            bound = re.search(rb"127\.0\.0\.1:(\d{1,5})\b", result.stdout + result.stderr)
            if bound and 1 <= int(bound[1]) <= 65535:
                self.port = int(bound[1])
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReadError("bridge_unavailable") from exc
        return self._call("list_tabs", {}).get("tabs", [])

    def search(self, platform, query, tabs, on_start):
        host, path, field = ENTRIES[platform]
        url = "https://" + host + path + "?" + urlencode({field: query}, quote_via=quote)
        existing = next((tab for tab in tabs if type(tab.get("tabId")) is int
                         and urlsplit(tab.get("url", "")).hostname == host), None)
        if existing is not None:
            self._call("find_tab", {"url": "https://" + host + "/"})
        tab = self._call("navigate", {"url": url, "newTab": existing is None, "group_title": GROUP})
        on_start()
        for pause in (0.4, 0.8, 1.4, 2):
            time.sleep(pause)
            page = self._call("evaluate", {"tabId": tab["tabId"], "code": READ_JS}).get("value")
            if isinstance(page, dict) and page.get("state") == "blocked":
                raise ReadError("verification_required")
            if (isinstance(page, dict) and page.get("state") == "results"
                    and page.get("host") == host and page.get("path") == path
                    and page.get("query") == query and isinstance(page.get("rows"), list)):
                return url, page["rows"]
        raise ReadError("no_readable_results")


def _key(value):
    return "".join(ch for ch in unicodedata.normalize("NFKC", value).casefold() if ch.isalnum())


def _used(text):
    condition = re.sub(r"未(?:拆封|开封|激活)", "", re.sub(r"\s+", "", text))
    return bool(re.search(r"拆封|已激活|仅激活|激活后发|拆机|开封|展示机|样机|翻新|官翻|二手|(?:99|95|9)新", condition))


def _matches(model, title):
    target = _key(model)
    # A visible "standard" SKU is not evidence of new condition.
    if not target or _used(title):
        return False
    if "action6" in target and ("大疆" in target or "dji" in target):
        return (bool(re.search(r"action\s*6(?![a-z0-9])", title, re.I))
                and bool(re.search(r"大疆|dji|osmo", title, re.I))
                and not re.search(r"pocket|action\s*[1-57-9](?!\d)|action\s*6\s*pro|适用|配件|替换|贴膜|保护壳|租赁|二手",
                                  title, re.I))
    return target in _key(title) and not re.search(r"适用|配件|替换|租赁|二手", title)


def _variant(variant, title):
    key = _key(variant)
    if key in {"标准版", "标准款", "标准套装", "全新标准套装", "全新标准款", "全新标准版"}:
        return (bool(re.search(r"标准(?:版|款|套装)", title))
                and not re.search(r"畅拍|(?:骑行|潜水|浮潜|潜拍|挂脖|户外|收纳|随拍)[^，。；【】]{0,8}套装|单机身|单机版", title))
    if key in {"畅拍套装", "畅拍版", "全新畅拍套装", "全新畅拍版"}:
        return (bool(re.search(r"畅拍(?:版|套装)", title))
                and not re.search(r"标准(?:版|款|套装)|骑行套装|潜水套装|单机身|单机版", title))
    return variant != "未指定" and bool(key) and key in _key(title)


def _field(row, name, limit):
    item = row.get(name, "")
    return " ".join(item.split())[:limit] if isinstance(item, str) else ""


def _display_fen(text):
    price = re.fullmatch(r"[¥￥]?(\d{1,6})(?:\.(\d{1,2}))?", re.sub(r"\s+", "", text))
    if not price:
        return None
    return int(price[1]) * 100 + int((price[2] or "").ljust(2, "0")) or None


def _offer(platform, req, row, search_url, now):
    title = _field(row, "title", 220)
    hints = _field(row, "hints", 100)
    if (not _matches(req["model"], title) or not _variant(req["variant"], title) or req["quantity"] != 1
            or _used(hints)):
        return None
    fen = _display_fen(_field(row, "price", 30))
    code, domain = _field(row, "id", 24), _field(row, "domain", 40)
    if platform == "jd" and domain == "item.jd.com":
        template = "https://item.jd.com/{}.html"
    elif platform == "taobao" and domain in ("item.taobao.com", "detail.tmall.com"):
        template = f"https://{domain}/item.htm?id={{}}"
    else:
        return None
    if not fen or not re.fullmatch(r"\d{5,22}", code):
        return None
    label = _field(row, "label", 25) or "商品列表展示价"
    if re.search(r"起售|定金|订金|首付|每期|月供", f"{title} {label}"):
        return None
    return {"id": platform + "-" + code, "sku": code, "platform": platform,
            "model": req["model"], "variant": req["variant"], "condition": req["condition"],
            "quantity": 1, "store": _field(row, "store", 100) or "店铺未显示",
            "stage": "listing", "url": template.format(code), "evidence_url": search_url,
            "evidence": f"可见列表：{title}；{label}；未核实券资格、运费或结算。",
            "observed_at": now, "subtotal_fen": fen, "promotions": []}


def observe(req, browser, on_start, *, clock=time.time):
    req = {**req, "condition": "全新", "address_alias": "未核实配送"}
    platforms = req["platforms"]
    checks, found = {}, {}
    eligible = [platform for platform in platforms if platform in ENTRIES]
    query = req["model"]
    if "action6" in _key(query) and re.search(r"大疆|dji", query, re.I):
        query = "大疆 Osmo Action 6"
    if not eligible:
        tabs = []
    else:
        try:
            tabs = browser.tabs()
        except ReadError as exc:
            reason = "浏览器扩展未连接" if str(exc) == "extension_not_connected" else "浏览器采价服务未就绪"
            checks.update({p: {"state": "blocked", "detail": reason} for p in eligible})
            eligible, tabs = [], []
    for platform in platforms:
        if platform not in ENTRIES:
            checks[platform] = {"state": "unavailable", "detail": "拼多多暂未接入语音自动查价，本次未查询"}
        if platform not in eligible:
            continue
        try:
            search_url, rows = browser.search(platform, query, tabs, on_start)
        except ReadError as exc:
            detail = "需本人验证" if str(exc) == "verification_required" else "查询页未返回可读取的列表"
            checks[platform] = {"state": "blocked", "detail": detail}
            continue
        before = len(found)
        for row in rows[:24]:
            if isinstance(row, dict) and (offer := _offer(platform, req, row, search_url, int(clock()))):
                if offer["id"] not in found or offer["subtotal_fen"] < found[offer["id"]]["subtotal_fen"]:
                    found[offer["id"]] = offer
        checks[platform] = {"state": "searched",
                            "detail": ("已读取同规格参考价" if len(found) > before
                                       else "已搜索，未核对到同规格参考价")}
    return {"data_source": "browser", "request": req, "offers": list(found.values()), "checks": checks}


def work_once(jobs, browser, *, clock=time.time):
    work = jobs.claim_web(clock())
    if work is None:
        return False
    job_id, req = work

    def started():
        if not jobs.start_web(job_id, clock()):
            raise ReadError("request_closed")

    try:
        result = observe(req, browser, started, clock=clock)
        jobs.complete(job_id, "observation", result, int(clock()))
    except (ReadError, OSError, TypeError, KeyError, ValueError, sqlite3.Error):
        # Do not repeat a job or expose page errors/session details to speech.
        try:
            jobs.complete(job_id, "unavailable", None, int(clock()))
        except (ValueError, sqlite3.Error):
            pass
    return True
