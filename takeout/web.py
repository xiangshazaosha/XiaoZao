"""Read-only bridge to the verified consumer web entrances, using Kimi WebBridge."""

import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit


ENTRYPOINTS = {
    "meituan": "https://i.waimai.meituan.com/",
    "taobao_flash": "https://h5.ele.me/",
}
SESSION = "takeout-live-pages"
GROUP_TITLE = "点外卖 · 真实页面接入"
DEFAULT_DAEMON = "http://127.0.0.1:10086"

FLASH_READ_JS = r"""(() => {
  const isFlashPage = location.hostname === "h5.ele.me";
  const path = location.pathname;
  const txt = (e, max = 150) => (e?.innerText || "").replace(/\s+/g, " ").trim().slice(0, max) || null;
  const pick = (e, s) => txt(e?.querySelector(s));
  const shown = (e) => e && e.getClientRects().length > 0;
  const moneyLabel = (s) => s?.match(/[¥￥]\s*\d+(?:\s*\.\s*\d{1,2})?(?:\s*起)?/)?.[0] || null;
  if (!isFlashPage) return {state:"unexpected_page"};
  if (path.startsWith("/minisite/")) {
    const shops = [...document.querySelectorAll('[data-aspm-c="shopList"] .card-takeaway__title')]
      .filter(shown).slice(0, 12).map(e => {
        const text = txt(e.closest(".card-takeaway-big"), 220);
        const match = (regex) => text?.match(regex)?.[0] || null;
        return {name:txt(e), eta_label:match(/\d+\s*分钟/),
          minimum_label:match(/起送\s*[¥￥]\s*\d+(?:\.\d+)?/),
          delivery_label:match(/满\s*\d+(?:\.\d+)?\s*免配送费|(?:满\s*\d+(?:\.\d+)?\s*)?配送约?\s*[¥￥]\s*\d+(?:\.\d+)?/)};
      }).filter(row => row.name);
    return shops.length ? {state:"nearby_list_read", shops} : {state:"no_visible_shops"};
  }
  if (!/\/pages\/ele-takeout-index\/ele-takeout-index\/?$/.test(path)) return {state:"unexpected_page"};
  const shop = [...document.querySelectorAll(".shic2-shop-name")].find(shown);
  const rows = [...document.querySelectorAll(".menuItem")].filter(shown).slice(0, 25).map(e => {
    return {name:pick(e,".menuItem--info-title"),
      menu_price_label:moneyLabel(pick(e,".menuItem--info-bottom")),
      estimated_coupon_price_label:moneyLabel(pick(e,".menuItem--info-useCouponPrice")),
      options_visible_on_menu:pick(e,".menuItem--info-bottom")?.includes("选规格") ?? false};
  }).filter(row => row.name && row.menu_price_label);
  if (!shop || !rows.length) return {state:"no_visible_menu"};
  const sku = document.querySelector('[role="dialog"].sku__wrapper');
  const options = shown(sku) && pick(sku,".sku--header-title") ?
    {name:pick(sku,".sku--header-title"), current_selection:pick(sku,".sku--header-selected-wrap"),
      menu_price_label:moneyLabel(pick(sku,".sku--header-priceLine")),
      estimated_coupon_price_label:moneyLabel(pick(sku,".sku--header-coupon")),
      groups:[...sku.querySelectorAll(".sku--group")].slice(0,8).map(g=>({
        name:pick(g,".sku--body_h2"), options:txt(g.querySelector(".sku--option-list"),260)
      })).filter(g=>g.name && g.options)} : null;
  const storeId = new URLSearchParams(location.search).get("shopId");
  const minimum = pick(document,".cart__settle");
  const eta = txt(shop.closest(".shic2-root"), 400);
  return {state:"menu_read", branch:txt(shop),
    merchant_id:/^E\d{4,30}$/.test(storeId || "") ? storeId : null,
    eta_label:eta?.match(/约\s*\d+\s*分钟/)?.[0] || null,
    minimum_label:minimum?.match(/[¥￥]\s*\d+(?:\.\d+)?\s*起送/)?.[0] || null,
    delivery_estimate_label:pick(document,".cart__delivery--text")?.match(/配送费约\s*[¥￥]\s*\d+(?:\.\d+)?/)?.[0] || null,
    items:rows, open_options:options};
})()"""


class BridgeError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _daemon_endpoint(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme != "http" or not parts.hostname or not parts.port or parts.username
                or parts.password or "@" in parts.netloc or parts.path not in ("", "/")
                or parts.query or parts.fragment):
            raise ValueError
        if parts.hostname != "localhost" and not ipaddress.ip_address(parts.hostname).is_loopback:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise BridgeError("invalid_daemon_url", "Kimi WebBridge 必须是显式的本地回环 HTTP 地址和端口。") from exc
    return urlunsplit(("http", parts.netloc, "/command", "", ""))


class KimiBridge:
    """Only supports page navigation to fixed official entrances and reads; no click or fill."""

    def __init__(self, daemon_url=DEFAULT_DAEMON):
        self.endpoint = _daemon_endpoint(daemon_url)

    def call(self, action, args=None):
        if action not in ("list_tabs", "attach_tab", "navigate", "snapshot", "evaluate"):
            raise BridgeError("unsupported_action", "此外卖网页接入仅允许打开入口和读取页面状态。")
        args = args or {}
        if action == "evaluate" and args != {"code": FLASH_READ_JS}:
            raise BridgeError("unsupported_action", "只允许固定的淘宝闪购可见信息读取程序。")
        if action == "navigate" and args.get("url") not in ENTRYPOINTS.values():
            raise BridgeError("unsupported_url", "只允许打开已验证的官方消费者入口。")
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="webbridge-req-",
                                             suffix=".json", delete=False) as handle:
                path = Path(handle.name)
                json.dump({"action": action, "args": args, "session": SESSION}, handle, ensure_ascii=False)
            command = ["curl.exe" if os.name == "nt" else "curl", "-q", "--noproxy", "*", "-sS", "--fail",
                       "--max-time", "25", "-X", "POST", self.endpoint, "-H", "Content-Type: application/json",
                       "--data-binary", "@" + str(path)]
            reply = subprocess.run(command, capture_output=True, timeout=27, check=True)
            body = json.loads(reply.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise BridgeError("bridge_unavailable", "Kimi WebBridge 未响应或返回无效数据；请确认本地服务。") from exc
        finally:
            if path:
                path.unlink(missing_ok=True)
        if isinstance(body, dict) and body.get("ok") is True and isinstance(body.get("data"), dict):
            return body["data"]
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            code = body["error"].get("code")
            if code == "extension_not_connected":
                raise BridgeError(code, "Kimi WebBridge 浏览器扩展未连接。")
        raise BridgeError("bridge_command_failed", "Kimi WebBridge 未完成请求，页面状态未核实。")


def _parts(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.hostname and parts.port in (None, 443)
                and not parts.username and not parts.password and "@" not in parts.netloc):
            return parts
    except (TypeError, ValueError):
        pass
    return None


def _matching_tab(platform, url):
    p = _parts(url)
    if not p:
        return False
    if platform == "meituan":
        return (p.hostname == "i.waimai.meituan.com"
                or (p.hostname == "passport.meituan.com" and p.path.startswith("/useraccount/ilogin")))
    return p.hostname == "h5.ele.me" and not p.path.startswith(("/wakeup", "/legal-agreement"))


def inspect_snapshot(platform, snapshot):
    """Report only endpoint and stage labels; never include body text, account, or query string."""
    page = _parts(snapshot.get("url", ""))
    if not page or not _matching_tab(platform, snapshot.get("url", "")):
        return {"state": "unexpected_page"}
    url = urlunsplit(("https", page.hostname, page.path, "", ""))
    label = (snapshot.get("title") or "") if isinstance(snapshot.get("title"), str) else ""
    dom = (snapshot.get("tree_text") or "") if isinstance(snapshot.get("tree_text"), str) else ""
    text = label + "\n" + dom
    details = {"url": url}
    if any(key in text for key in ("安全验证", "环境异常", "请完成验证", "滑动验证")):
        return {**details, "state": "verification_required"}
    if (page.hostname == "passport.meituan.com" or page.path.startswith("/login")
            or "淘宝闪购-登录" in label or ("请输入手机号" in text and "请输入验证码" in text)):
        return {**details, "state": "login_required"}
    if any(key in text for key in ("请在美团App中打开", "请在美团外卖App内", "下载淘宝闪购 App", "打开淘宝闪购App")):
        return {**details, "state": "app_required"}
    if "找不到此页面" in dom or page.path == "/static/html/404.html":
        return {**details, "state": "consumer_route_unavailable"}
    if platform == "meituan" and page.path == "/city" and "选择城市" in dom:
        return {**details, "state": "choose_city"}
    if platform == "meituan" and page.path == "/searchAddress":
        return {**details, "state": "address_selection"}
    if page.path.startswith("/minisite") and not dom.strip():
        return {**details, "state": "loading"}
    if (platform == "taobao_flash" and page.path.startswith("/minisite/")
            and "为你推荐附近的商家" in dom):
        return {**details, "state": "nearby_page"}
    if (platform == "taobao_flash" and page.path.rstrip("/").endswith("/pages/ele-takeout-index/ele-takeout-index")
            and ("点餐" in dom or "选规格" in dom)):
        return {**details, "state": "menu_page"}
    if "搜索饿了么商家、商品名称" in dom:
        state = "location_pending" if "正在定位" in dom else "consumer_entry"
        return {**details, "state": state}
    return {**details, "state": "consumer_page_unverified"}


def web_status(platform, *, bridge, open_if_missing=False, wait_seconds=3):
    """Reuse the official consumer tab; observe its state without treating it as a quote."""
    if platform not in ENTRYPOINTS:
        raise BridgeError("unknown_platform", "仅支持美团外卖和淘宝闪购。")
    result = {"platform": platform, "entry_url": ENTRYPOINTS[platform], "ordered": False}
    listed = bridge.call("list_tabs").get("tabs", [])
    if not isinstance(listed, list):
        raise BridgeError("bridge_command_failed", "Kimi WebBridge 未返回标签页列表。")
    tabs = [tab for tab in listed if isinstance(tab, dict) and type(tab.get("tabId")) is int
            and _matching_tab(platform, tab.get("url", ""))]
    if tabs:
        bridge.call("attach_tab", {"tabId": tabs[-1]["tabId"]})
    elif open_if_missing:
        args = {"url": ENTRYPOINTS[platform], "newTab": True}
        if not listed:
            args["group_title"] = GROUP_TITLE
        bridge.call("navigate", args)
    else:
        return {**result, "state": "not_open"}
    deadline = time.monotonic() + wait_seconds
    while True:
        snapshot = bridge.call("snapshot", {"format": "aria", "max_chars": 4200})
        seen = inspect_snapshot(platform, snapshot)
        if seen["state"] not in ("loading", "location_pending", "consumer_page_unverified") or time.monotonic() >= deadline:
            return {**result, **seen}
        time.sleep(0.4)


def read_web(platform, *, bridge, wait_seconds=3):
    """Read visible listings/menu estimates only; never use them as payable quotes."""
    base = web_status(platform, bridge=bridge, wait_seconds=wait_seconds)
    if platform != "taobao_flash" or base["state"] not in ("nearby_page", "menu_page"):
        return base
    evaluated = bridge.call("evaluate", {"code": FLASH_READ_JS}).get("value")
    if not isinstance(evaluated, dict) or not isinstance(evaluated.get("state"), str):
        raise BridgeError("bridge_command_failed", "网页读取未返回可核对的数据。")
    return {**base, "reading": evaluated, "observed_at": int(time.time()), "payable_verified": False}
