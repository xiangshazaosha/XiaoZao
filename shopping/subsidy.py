"""Exact official subsidy frame only; never enter credentials or invoke payment."""

from urllib.parse import urlsplit


FRAMES = {
    "taobao": ("pages.tmall.com", "/wow/tbiz/pegasus-project/gov-subsidy/pop"),
    "jd": ("gov-subsidy.jd.com", "/pages/details/index"),
}

FRAME_JS = r"""(host,path,claim)=>{
 if(location.origin!=='https://'+host||location.pathname!==path)return 'frame_changed';
 const t=document.body?.innerText||'';
 if(/前方人数太多|当前地址无法享受补贴|当前地址暂无补贴|补贴已领完|名额已用完/.test(t))return 'unavailable';
 if(t.split(/\n/).some(s=>/^(?:已领取|领取成功)$/.test(s.trim())))return 'claimed';
 if(/请输入验证码|请先登录|请先实名认证|请完成实名认证|验证身份/.test(t))return 'manual_verification';
 if(!/补贴\s*15\s*%/.test(t))return 'terms_unverified';
 if(!claim)return 'claim_form';
 const a=[...document.querySelectorAll('body *')].filter(x=>!x.children.length&&x.getClientRects().length&&
   x.innerText?.trim()==='立即领取'&&x.getAttribute('aria-disabled')!=='true'&&!x.disabled);
 if(a.length!==1)return 'ambiguous_or_inactive';
 a[0].click();return 'claim_clicked';
}"""


def subsidy_action(browser, tab, platform, *, claim=False):
    import json

    fields = FRAMES.get(platform)
    if not fields or (claim and platform != "taobao"):
        return "claim_not_supported"
    expected = fields

    def cdp(method, **params):
        return browser._call("cdp", {"tabId": tab, "method": method, "params": params})

    # The normal WebBridge API cannot click inside a frame. Keep DevTools
    # private to the host, with a constant evaluator and a pinned frame.
    tree = cdp("Page.getFrameTree").get("frameTree", {})
    frames = []

    def walk(node):
        f = node.get("frame", {})
        u = urlsplit(f.get("url", ""))
        if (u.hostname, u.path) == expected and u.scheme == "https" and f.get("id"):
            frames.append(f["id"])
        for child in node.get("childFrames", []):
            walk(child)

    for frame in tree.get("childFrames", []):
        walk(frame)
    if len(frames) != 1:
        return "open_subsidy_details_first"
    ctx = cdp("Page.createIsolatedWorld", frameId=frames[0], worldName="shopping-subsidy").get("executionContextId")
    if type(ctx) is not int:
        return "frame_unavailable"
    expression = "(" + FRAME_JS + ")(..." + json.dumps([*expected, claim]) + ")"
    result = cdp("Runtime.evaluate", expression=expression, contextId=ctx, returnByValue=True)
    value = result.get("result", {}).get("value")
    return value if isinstance(value, str) else "frame_unavailable"
