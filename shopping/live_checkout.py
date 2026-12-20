"""Read the visible final button and its amount on a task's real checkout tabs.

python -m shopping.live_checkout --session <shopping-task-group>
No clicks, addresses, payment instruments, cookies, URL queries or page dumps.
Never infer an order receipt (or permission to submit) from a checkout URL.
"""

import argparse
from decimal import Decimal
import json
import re
from urllib.parse import urlsplit

from .voice_reader import Browser, ReadError


PAGES = {
    ("mobile.yangkeduo.com", "/order_checkout.html"): "pdd",
    ("trade.jd.com", "/shopping/order/getOrderInfo.action"): "jd",
    ("buy.tmall.com", "/order/confirm_order.htm"): "taobao",
}

# Each total comes from the payment bar inspected on the live site, not the
# product price, advertisement or crossed-out original price elsewhere.
READ = r"""(() => {
  const path=location.pathname, host=location.hostname, visible=e=>e?.getClientRects().length>0;
  const one=(sel,predicate=()=>true)=>{const a=[...document.querySelectorAll(sel)].filter(e=>visible(e)&&predicate(e));return a.length===1?a[0]:null};
  if(location.protocol!=='https:' || location.port) return null;
  let label='', amount='';
  if(host==='trade.jd.com' && path==='/shopping/order/getOrderInfo.action'){
    label=one('.payment-action-submit button')?.innerText||'';
    amount=one('.payment-action-total .price')?.innerText||'';
  }else{
    let box=null;
    if(host==='buy.tmall.com' && path==='/order/confirm_order.htm')
      box=one('[class*=btnBox] [class^=btn--]');
    if(host==='mobile.yangkeduo.com' && path==='/order_checkout.html')
      box=one('.shWEAXYF .K27TCS0o',e=>e.innerText.replace(/\s/g,'').startsWith('立即支付'));
    const m=(box?.innerText||'').replace(/\s/g,'').match(/^(立即支付|国家补贴后实付款)[￥¥]([\d,.]+)(?:[￥¥][\d,.]+)?$/);
    if(m&&(m[1]==='立即支付'||host==='buy.tmall.com')){label=m[1];amount=m[2]}
  }
  return {host,path,label:label.trim(),amount:amount.trim()};
})()"""


def read_checkouts(browser, *, tab_ids=None):
    """Read only requested previews, before WebBridge can focus any other tab."""
    results = []
    for tab in browser.tabs():
        if tab_ids is not None and tab.get("tabId") not in tab_ids:
            continue
        u = urlsplit(tab.get("url", ""))
        site = PAGES.get((u.hostname, u.path))
        if not site or u.scheme != "https" or type(tab.get("tabId")) is not int:
            continue
        row = {"platform": site, "tab": tab["tabId"], "status": "not_verified"}
        try:
            data = browser._call("evaluate", {"tabId": tab["tabId"], "code": READ}).get("value")
            if (isinstance(data, dict) and (data.get("host"), data.get("path")) == (u.hostname, u.path)
                    and (data.get("label") == "立即支付" or
                         (site == "taobao" and data.get("label") == "国家补贴后实付款"))):
                raw = str(data.get("amount", ""))
                if re.fullmatch(r"(?:0|[1-9]\d{0,6}|[1-9]\d{0,2}(?:,\d{3}){1,2})(?:\.\d{1,2})?", raw):
                    row.update(status="payment_control", total_fen=int(Decimal(raw.replace(",", ""))*100))
        except ReadError:
            pass
        results.append(row)
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session", required=True)
    args = p.parse_args()
    print(json.dumps(read_checkouts(Browser(session=args.session)), ensure_ascii=False))
