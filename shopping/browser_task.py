"""Task-scoped WebBridge controls. No shell, arbitrary JS, payment or credentials."""

import json
import re
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .compare import QUOTE_TTL_SECONDS
from .live_checkout import PAGES, read_checkouts
from .subsidy import subsidy_action
from .voice_reader import Browser, ENTRIES, READ_JS, ReadError, _display_fen, _offer, _used


GROUP = "小爱购物 · 真实商城"
ORIGINS = {
    "s.taobao.com": ("taobao", r"/search"),
    "item.taobao.com": ("taobao", r"/item\.htm"),
    "detail.tmall.com": ("taobao", r"/item\.htm"),
    "cart.taobao.com": ("taobao", r"/"),
    "buy.tmall.com": ("taobao", r"/order/confirm_order\.htm"),
    "search.jd.com": ("jd", r"/Search"),
    "item.jd.com": ("jd", r"/[0-9]{5,22}\.html"),
    "cart.jd.com": ("jd", r"/(?:cart\.action|cart_index)"),
    "trade.jd.com": ("jd", r"/shopping/order/getOrderInfo\.action"),
    "mobile.yangkeduo.com": ("pdd", r"/(?:|index\.html|relative_goods\.html|search_result\.html|search\.html|goods\.html|order_checkout\.html)"),
}
SAFE_LINES = re.compile(r"Action|大疆|标准|畅拍|官方标配|型号|全新|二手|激活|租赁|套装|库存|运费|包邮|券|补贴|优惠|"
                        r"支付|结算|购物车|库存|商品总|合计|应付|规格|搜索|已选|数量|拼单|确定|¥|￥|^[- ]*text: \d", re.I)
PRIVATE = re.compile(r"收货人|收货地址|详细地址|所在街道|手机号|手机号码|银行卡|储蓄卡|信用卡|姓名|账号|身份证|验证码|密码|"
                     r"(?:1[3-9]\d{9}|\d{3}\*{3,}\d{2,})|(?:\d号|幢|栋|弄|单元|室)(?:\d|\s|$)")


def page(url):
    try:
        u = urlsplit(url)
        row = ORIGINS.get(u.hostname)
        if u.scheme == "https" and u.port is None and not u.username and not u.password and row and re.fullmatch(row[1], u.path):
            return row[0], u
    except ValueError:
        pass
    return None


def item_url(platform, sku, taobao_domain="detail.tmall.com"):
    if not re.fullmatch(r"[0-9]{5,22}", sku):
        raise ValueError("只接受商城商品数字 ID")
    if platform == "jd":
        return f"https://item.jd.com/{sku}.html"
    if platform == "taobao" and taobao_domain in {"item.taobao.com", "detail.tmall.com"}:
        return f"https://{taobao_domain}/item.htm?id={sku}"
    if platform == "pdd":
        return f"https://mobile.yangkeduo.com/goods.html?goods_id={sku}"
    raise ValueError("不支持的商城")


def clean_snapshot(raw):
    out, seen = [], set()
    for line in raw.splitlines():
        if not line.strip() or PRIVATE.search(line) or not SAFE_LINES.search(line):
            continue
        line = re.sub(r"(?:https?:\/\/|www\.)\S+", "[链接省略]", line)
        line = line[:245]
        # Don't collapse identical numeric rows (e.g. amount/quantity pairs).
        if len(line) > 60 and line in seen:
            continue
        seen.add(line)
        out.append(line)
        if len(out) >= 160:
            break
    return "\n".join(out)


CONTROL = r"""(host,path,op,label,product)=>{
 const norm=s=>(s||'').replace(/\s+/g,'').toLowerCase();
 if(location.protocol!=='https:'||location.hostname!==host||location.pathname!==path)return 'page_changed';
 const visible=e=>e?.getClientRects().length>0 && !e.closest('[hidden],[aria-hidden=true]');
 const shown=[...document.querySelectorAll('body *')].filter(visible);
 const choose=(selector,text)=>[...document.querySelectorAll(selector)].filter(e=>visible(e)&&norm(e.innerText)===norm(text));
 const leaf=text=>shown.filter(e=>!e.children.length&&norm(e.innerText)===norm(text));
 // 京东新版购物车数量框省略了 type 属性；DOM 默认仍是 text。
 const oneUnit=row=>{
   const boxes=[...row.querySelectorAll('input')].filter(e=>e.type==='text'||e.type==='number');
   return boxes.length===1&&boxes[0].value==='1';
 };
 let a=[];
 if(op==='pdd_search_box'&&(/^\/$|index.html/.test(path))) a=shown.filter(e=>e.matches('._2fnObgNt._215Ua8G9'));
 if(op==='pdd_search_go'&&(/search|relative_goods/.test(path))) a=leaf('搜索');
 if(op==='pdd_search_open'&&path==='/search_result.html'){
   const model=norm(product);
   a=shown.filter(e=>e.matches('._1iyBHIt5')&&norm(e.innerText).startsWith(norm(label))
       &&((model.length>=2&&norm(e.innerText).includes(model))
          ||(/action6(?![a-z0-9])/.test(model)&&/(?:大疆|DJI)/i.test(e.innerText))));
 }
 if(op==='option'&&/item\.htm$|\.html$/.test(path)&&!/order|search/.test(path)){
   a=leaf(label);
 }
 if(op==='pdd_sku'&&path==='/goods.html'){
   a=shown.filter(e=>e.matches('.AANc1tSj [role=button]')&&/发起拼单/.test(e.innerText)&&e.innerText.length<52);
 }
 if(op==='pdd_preview'&&path==='/goods.html'){
   const dialog=document.querySelector('[role=dialog]');
   if(dialog && /已选[:：]\s*(?:Action\s*6\s*标准版|标准套装)/i.test(dialog.innerText)
      && dialog.querySelector('[aria-label*="当前数量为1件"]'))
       a=[...dialog.querySelectorAll('[role=button],button')].filter(e=>visible(e)&&norm(e.innerText)==='确定');
 }
 if(op==='offer_details'&&path==='/order_checkout.html')
   a=shown.filter(e=>e.matches('span.a_xjyF5e')&&/^领券[-−]\d+(?:\.\d+)?元$/.test(e.innerText));
 if(op==='offer_details'&&/item\.htm$/.test(path))
   a=choose('[class^=csActionText--]','立即领取').filter(e=>/领取(?:国家|政府)补贴/.test(e.parentElement?.parentElement?.parentElement?.innerText||''));
 if(op==='offer_details'&&host==='item.jd.com')
   a=shown.filter(e=>e.matches('.activity-banner .pay-right-text')&&/领后减.+立即领取/.test(e.innerText));
 if(op==='coupon'&&path==='/order_checkout.html'){
   a=leaf('领取').filter(e=>{
     let section=e.parentElement?.parentElement;
     const t=section?.innerText||'';
     return t.length>0&&t.length<180&&/店铺券|满\d+减|无门槛/.test(t)
       &&!/(涂抹|SN码|开箱|签收|实名|验证码|先用后付|免密|分期|开通|会员|协议|押金|支付|购买|下单)/i.test(t);
   });
 }
 if(op==='cart_add'&&(host==='item.jd.com'||host==='detail.tmall.com'||host==='item.taobao.com')){
   const quantity=[...document.querySelectorAll('input')].filter(e=>visible(e)&&e.value==='1').length;
   const selected=[...document.querySelectorAll('[class^=valueItem--][class*=isSelected]')].filter(visible);
   const skuOK=host==='item.jd.com'
     ? /Action\s*6\s*标准版\s+官方标配/i.test(document.querySelector('.page-right-wrap')?.innerText||'')
     : selected.length===2&&/^(?:✅️?)?标准套装(?:\s|$|丨送【[^】]{1,12}礼包】)/.test(selected[0].innerText)&&norm(selected[1].innerText)==='官方标配';
   if(quantity===1&&skuOK&&/action\s*6/i.test(document.title)&&!/99新|激活后发|拆封激活|涂抹SN|开箱验机/i.test(document.title+selected.map(e=>e.innerText).join('')))
     a=leaf('加入购物车');
 }
 if(op==='cart_select'&&(host==='cart.jd.com'||host==='cart.taobao.com')){
   const rows=[...document.querySelectorAll(host==='cart.jd.com'?'.good-refactor':'.trade-cart-item-info')];
   const sku=label; const target=rows.filter(r=>r.querySelector('a[href*="'+sku+'"]') &&
      /Action\s*6/i.test(r.innerText) && /标准(?:版|套装)/.test(r.innerText) &&
      /官方标配/.test(r.innerText)&&oneUnit(r));
   if(target.length!==1||rows.some(r=>r!==target[0]&&r.querySelector('input[type=checkbox]:checked')))return 'cart_not_isolated';
   const checkbox=target[0].querySelector('input[type=checkbox]');
   if(checkbox?.checked)return 'already_selected';
   if(checkbox)a=[checkbox];
 }
 if(op==='cart_preview'&&(host==='cart.jd.com'||host==='cart.taobao.com')){
   const rows=[...document.querySelectorAll(host==='cart.jd.com'?'.good-refactor':'.trade-cart-item-info')];
   const selected=rows.filter(r=>r.querySelector('input[type=checkbox]:checked'));
   if(selected.length!==1||!selected[0].querySelector('a[href*="'+label+'"]')||
      !oneUnit(selected[0]))return 'cart_not_isolated';
   a=choose(host==='cart.jd.com'?'[class^=_submitBtn_]':'[class^=btn--]',host==='cart.jd.com'?'去结算(1)':'结算(1)');
 }
 if(a.length!==1) return a.length?'ambiguous':'blocked_or_not_found';
 const el=a[0], text=el.innerText||'';
 if(/立即支付|确认支付|立即付款|确认付款|提交订单|先用后付|先享后付|免密支付/.test(text)||
    el.disabled || el.getAttribute('aria-disabled')==='true')return 'payment_or_disabled';
 if(op==='option'||op==='pdd_sku')el.scrollIntoView({block:'center',inline:'nearest'});
 el.click();return 'clicked';
}"""

PDD_READ = r"""(() => [...document.querySelectorAll('._1iyBHIt5')].filter(e=>e.getClientRects().length)
 .slice(0,25).map(e=>e.innerText.trim().slice(0,140)))()"""


def _card_order(text, price):
    # Ranking hint only. A cheap accessory, used device or deposit must not
    # crowd out an actual product from the first short view.
    mismatch = _used(text) or bool(re.search(r"适用|配件|保护壳|租赁|定金|订金|首付|每期|月供", text))
    return mismatch, price is None, price


def _pdd_order(text):
    m = re.search(r"[¥￥]\s*\d+(?:\s*\.\s*\d{1,2})?", text)
    return _card_order(text, _display_fen(m[0]) if m else None)


def action6_standard(request):
    return (bool(re.search(r"action\s*6(?!\d|[a-z]|\s*pro\b)", request["model"], re.I))
            and request["quantity"] == 1
            and request["variant"] in {"标准套装", "全新标准套装", "标准版", "全新标准版", "标准款", "全新标准款"})


class TaskBrowser:
    def __init__(self, ticket, jobs, browser=None, clock=time.time):
        self.ticket, self.jobs, self.clock = ticket, jobs, clock
        self.req = ticket["request"]
        self.browser = browser or Browser(session="xiao-shop-" + ticket["job"])
        self.tabs = {}
        self.opened = {}
        self.remainders = {}
        self.previews = set()
        self.listings = {}
        self.mutations = set()
        self.operations = 0

    def _call(self, action, **args):
        return self.browser._call(action, args)

    def _open(self, url, platform):
        info = page(url)
        if not info or info[0] != platform:
            raise ValueError("不是该商城的受支持页面")
        # Only reuse the exact page opened by this job, never an unrelated tab
        # or another entry for the same SKU. Prices are always inspected anew.
        previous = self.opened.get(url)
        if previous is not None and any(t.get("tabId") == previous and not t.get("borrowed")
                                        and t.get("url") == url for t in self.browser.tabs()):
            self.browser.follow(previous)
            return {"tab": previous, "platform": platform, "reused": True}
        existing = {t.get("tabId") for t in self._call("list_browser_tabs").get("tabs", [])}
        try:
            tab = self._call("navigate", url=url, newTab=True, group_title=GROUP).get("tabId")
        except ReadError as exc:
            if str(exc) != "bridge_unavailable":
                raise
            matches = [t["tabId"] for t in self._call("list_browser_tabs").get("tabs", [])
                       if t.get("url") == url and t.get("tabId") not in existing]
            if len(matches) != 1:
                raise
            tab = matches[0]
            self._call("attach_tab", tabId=tab)
            self.browser.follow(tab)
        if type(tab) is not int:
            raise ReadError("no_tab")
        self.tabs[tab] = platform
        self.opened[url] = tab
        self.jobs.start_web(self.ticket["job"], self.clock(), "search")
        return {"tab": tab, "platform": platform}

    def _tab(self, tab):
        site = self.tabs.get(tab)
        if not site:
            raise ValueError("只能操作本次任务打开的标签")
        rows = [x for x in self.browser.tabs() if x.get("tabId") == tab]
        info = page(rows[0]["url"]) if len(rows) == 1 else None
        if not info or info[0] != site:
            raise ValueError("商城页面已改变或需要登录")
        return info

    def _short_view(self, tab, u, data, field, cards):
        data.update({field: cards[:8], "remaining": max(0, len(cards) - 8)})
        if data["remaining"]:
            self.remainders[tab] = (u.geturl(), self.clock(), field, cards[8:])
        return True

    def _cards(self, site, u, tab, data, more):
        """One structured read; the short view never limits the underlying evidence."""
        # A continuation is part of the original observation, never a renewal
        # of its freshness. A changed page or an expired result starts afresh.
        cached = self.remainders.pop(tab, None)
        if more and cached:
            url, observed, field, rest = cached
            if u.geturl() == url and 0 <= self.clock() - observed < QUOTE_TTL_SECONDS:
                self.browser.follow(tab)
                data.update({field: rest, "remaining": 0})
                return True
        if site == "pdd" and u.path == "/search_result.html":
            raw = self._call("evaluate", tabId=tab, code=PDD_READ).get("value")
            if isinstance(raw, list):
                cards = sorted(dict.fromkeys(s for s in raw[:25] if isinstance(s, str)
                                             and s.strip() and not PRIVATE.search(s)), key=_pdd_order)
                if cards:
                    return self._short_view(tab, u, data, "cards", cards)
            return False
        if site not in ENTRIES or (u.hostname, u.path) != ENTRIES[site][:2]:
            return False
        listing = self._call("evaluate", tabId=tab, code=READ_JS).get("value")
        if isinstance(listing, dict) and listing.get("state") == "blocked":
            data["status"] = "verification_required"
            return True
        if not (isinstance(listing, dict) and listing.get("state") == "results"
                and (listing.get("host"), listing.get("path")) == (u.hostname, u.path)
                and listing.get("query") == self._query()
                and parse_qs(u.query).get(ENTRIES[site][2]) == [self._query()]
                and isinstance(listing.get("rows"), list)):
            return False
        now = int(self.clock())
        req = {**self.req, "condition": "全新"}
        self.listings = {k: v for k, v in self.listings.items() if v["platform"] != site}
        domains = {"item.jd.com"} if site == "jd" else {"item.taobao.com", "detail.tmall.com"}
        seen, ranked = set(), []
        for item in listing["rows"][:30]:
            if not isinstance(item, dict) or not isinstance(item.get("domain"), str) or item["domain"] not in domains:
                continue
            fields = ("id", "domain", "title", "store", "price", "label", "hints")
            row = {k: item[k][:220] for k in fields if isinstance(item.get(k), str) and item[k]}
            key = tuple(row.items())
            if (not re.fullmatch(r"[0-9]{5,22}", row.get("id", "")) or key in seen
                    or any(PRIVATE.search(v) for k, v in row.items() if k != "id")):
                continue
            seen.add(key)
            offer = _offer(site, req, row, u.geturl(), now)
            if offer and (offer["id"] not in self.listings or
                          offer["subtotal_fen"] < self.listings[offer["id"]]["subtotal_fen"]):
                self.listings[offer["id"]] = offer
            signals = " ".join(row.get(k, "") for k in ("title", "hints", "label"))
            amount = offer["subtotal_fen"] if offer else _display_fen(row.get("price", ""))
            ranked.append((_card_order(signals, amount), row))
        if not ranked:
            return False
        ranked.sort(key=lambda pair: pair[0])
        return self._short_view(tab, u, data, "links", [row for _, row in ranked])

    def operate(self, operation, platform="", tab=0, value="", domain=""):
        if self.operations >= 110 or not self.jobs.web_active(self.ticket["job"], self.clock()):
            return {"status": "task_closed"}
        self.operations += 1
        if operation in {"search", "item", "cart"}:
            if platform not in self.req["platforms"]:
                raise ValueError("不在本次比价平台范围")
            if operation == "item":
                return self._open(item_url(platform, value, domain or "detail.tmall.com"), platform)
            if operation == "cart":
                return self._open({"jd": "https://cart.jd.com/cart.action", "taobao": "https://cart.taobao.com/"}[platform], platform)
            if platform == "pdd":
                return self._open("https://mobile.yangkeduo.com/", platform)
            host, path, field = ENTRIES[platform]
            return self._open(f"https://{host}{path}?"+urlencode({field: self._query()}, quote_via=quote), platform)
        site, u = self._tab(tab)
        if operation != "inspect" or value != "more":
            self.remainders.pop(tab, None)
        if operation in {"subsidy_status", "claim_subsidy"}:
            allowed_origin = {"jd": "item.jd.com", "taobao": "detail.tmall.com"}.get(site)
            if u.hostname != allowed_origin or not self._supported_purchase():
                return {"status": "subsidy_not_supported"}
            if isinstance(self.browser, Browser):
                self.browser.follow(tab)
            if operation == "subsidy_status":
                status = subsidy_action(self.browser, tab, site)
                if status != "open_subsidy_details_first":
                    self.jobs.start_web(self.ticket["job"], self.clock(), "coupon")
                return {"status": status}
            if site != "taobao" or not self.jobs.allows_purchase(self.ticket["job"], self.clock()):
                return {"status": "claim_not_authorized_or_not_supported"}
            key = ("government_subsidy",)
            status = subsidy_action(self.browser, tab, site)
            if status != "claim_form":
                return {"status": status}
            if key in self.mutations:
                return {"status": "already_attempted_check_status"}
            self.mutations.add(key)
            return {"status": subsidy_action(self.browser, tab, site, claim=True)}
        if operation == "inspect":
            data = {"platform": site, "page": u.hostname+u.path}
            if value != "text" and self._cards(site, u, tab, data, value == "more"):
                return data
            raw = self._call("snapshot", tabId=tab, format="aria", max_chars=48000)
            data["text"] = clean_snapshot(raw.get("tree_text", ""))
            if (u.hostname, u.path) in PAGES:
                data["checkout"] = self.checkouts(tab)
            # Only expose the subsidy frame's eligibility cues, never its URL, name, address or credentials.
            frames = []
            if u.hostname == "detail.tmall.com":
                frame_info = raw if "frames" in raw else self._call("snapshot", tabId=tab)
                frames = frame_info.get("frames", [])
            for f in frames:
                if urlsplit(f.get("url", "")).hostname not in {"pages.tmall.com", "pages.taobao.com"}:
                    continue
                ftext = self._call("read_page", tabId=tab, frame=f["frame"]).get("text", "")
                # This iframe prints the recipient's name after "已选:" on
                # its own line. Only return eligibility/rule lines, not the address block.
                rules = [line for line in ftext.splitlines() if re.search(
                    r"领取|补贴|资格|已领|认证|验证码|支付宝|云闪付", line)
                    and not re.search(r"^\s*(?:已选|当前收货|Source:)", line)]
                data["subsidy"] = clean_snapshot("\n".join(rules))
            return data
        if operation == "pdd_fill" and site == "pdd" and u.path == "/relative_goods.html":
            snap = self._call("snapshot", tabId=tab, format="aria", max_chars=5500)
            refs = re.findall(r"searchbox \[ref=(e\d+)", snap.get("tree_text", ""))
            if len(refs) != 1:
                return {"status": "search_not_found"}
            variant = self.req["variant"]
            query = self._query()
            if variant and variant != "未指定" and variant not in query:
                query += " " + variant
            return self._call("fill", tabId=tab, selector="@"+refs[0], value=query)
        writes = {"cart_add", "cart_select", "cart_preview", "coupon"}
        if operation in writes:
            if not self.jobs.allows_purchase(self.ticket["job"], self.clock()) or not self._supported_purchase():
                return {"status": "purchase_not_authorized"}
        if operation in {"cart_select", "cart_preview"} and not re.fullmatch(r"\d{5,22}", value):
            raise ValueError("购物车只接受精确商品 ID")
        if operation == "option" and not re.fullmatch(r"(?:全新)?(?:Action 6\s*)?(?:标准套装|标准版|官方标配(?:（内置50G内存）)?|畅拍套装)|(?:✅️?)?标准套装丨送【[\w]{1,12}礼包】", value, re.I):
            raise ValueError("该选项未进本次安全列表")
        if operation not in writes | {"option", "pdd_search_box", "pdd_search_go", "pdd_search_open",
                                      "pdd_sku", "pdd_preview", "offer_details"}:
            raise ValueError("未提供该商城操作，支付和提交按钮不可代点")
        if operation.startswith("pdd_") and site != "pdd":
            raise ValueError("拼多多操作不可跨平台")
        if operation in {"pdd_sku", "pdd_preview"} and not re.search(r"action\s*6", self.req["model"], re.I):
            raise ValueError("本规格预览仅适配 Action 6")
        if operation == "pdd_search_open" and (not value or len(value) > 100 or PRIVATE.search(value)):
            raise ValueError("请传入网页中可辨识且唯一的结果卡片开头")
        if operation in {"cart_add", "coupon"}:
            # A label or tracking parameter is not a new authorization.
            if operation == "coupon" and tab not in self.previews:
                return {"status": "preview_not_verified"}
            item = parse_qs(u.query).get("id", [""])[0] if site == "taobao" else u.path
            key = (site, operation, item)
            if key in self.mutations:
                return {"status": "already_attempted"}
            self.mutations.add(key)
        code = "(" + CONTROL + ")(..." + json.dumps([u.hostname, u.path, operation, value, self.req["model"]], ensure_ascii=False) + ")"
        result = self._call("evaluate", tabId=tab, code=code).get("value")
        if operation in {"cart_preview", "pdd_preview"} and result == "clicked" and self._supported_purchase():
            self.previews.add(tab)
            self.jobs.start_web(self.ticket["job"], self.clock(), "checkout")
        elif operation in {"offer_details", "coupon"} and result == "clicked":
            self.jobs.start_web(self.ticket["job"], self.clock(), "coupon")
        return {"status": result}

    def _supported_purchase(self):
        return action6_standard(self.req)

    def _query(self):
        return "大疆 Osmo Action 6" if re.search(r"action\s*6", self.req["model"], re.I) else self.req["model"]

    def checkouts(self, tab=None):
        selected = self.previews if tab is None else self.previews.intersection({tab})
        return read_checkouts(self.browser, tab_ids=selected) if selected else []

    def receipt(self):
        totals = {}
        try:
            checked = self.checkouts() if self.previews else []
        except ReadError:
            if not self.listings:
                raise
            checked = []
        for row in checked:
            if row["status"] == "payment_control" and 0 < row["total_fen"] <= 100_000_000:
                key = row["platform"]
                totals[key] = min(row["total_fen"], totals.get(key, row["total_fen"]))
        now = int(self.clock())
        references = {}
        for offer in self.listings.values():
            if 0 <= now - offer["observed_at"] < QUOTE_TTL_SECONDS:
                key, amount = offer["platform"], offer["subtotal_fen"]
                references[key] = min(amount, references.get(key, amount))
        return {"totals": totals, "ordered": False, **({"references": references} if references else {})}
