"""Project-local shopping display policy. Does not start tasks or navigate pages."""

import os
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit


SETTING = Path(__file__).with_name("display_mode.txt")


def mode():
    override = os.environ.get("SHOPPING_DISPLAY")
    setting = override if override is not None else SETTING.read_text(encoding="utf-8-sig")
    value = setting.strip().lower()
    if value not in {"foreground", "background"}:
        raise ValueError("购物显示模式只支持 foreground / background")
    return value


def _window(title):
    # Pass untrusted page text only as data. Don't send keys or focus by browser name alone.
    if os.name != "nt" or len(title.strip()) < 2:
        return
    script = r"""
$wins = @(Get-Process msedge,chrome -ErrorAction SilentlyContinue | Where-Object {
    $_.MainWindowHandle -and $_.MainWindowTitle.StartsWith($env:SHOP_TAB_TITLE,[StringComparison]::Ordinal) -and
        ($_.MainWindowTitle.Substring($env:SHOP_TAB_TITLE.Length) -match '^(?:$| - | 和另外 \d+ 个页面| and \d+ more)')
})
if ($wins.Count -ne 1) { exit 1 }
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ShopWindow {
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
}
'@
$h = $wins[0].MainWindowHandle
if ([ShopWindow]::IsIconic($h)) {
    [void][ShopWindow]::ShowWindowAsync($h,9)
    Start-Sleep -Milliseconds 250
}
[void][ShopWindow]::SetForegroundWindow($h)
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   env={**os.environ, "SHOP_TAB_TITLE": title}, timeout=8,
                   creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)


def follow(request, tab_id):
    """Use the current session only. Never replay an action to recover focus."""
    if mode() == "background":
        return
    from .voice_reader import ReadError

    def tab():
        rows = request("list_tabs", {}).get("tabs", [])
        row = next((t for t in rows if type(tab_id) is int and t.get("tabId") == tab_id), None)
        if not row or row.get("borrowed") or urlsplit(row.get("url", "")).scheme != "https":
            raise ReadError("当前页不属于本次购物任务或不是 HTTPS 网页")
        return row

    def visible():
        return request("evaluate", {"tabId": tab_id, "code":
                       "document.visibilityState==='visible' && document.hasFocus()"}).get("value") is True

    def cdp(method, **params):
        request("cdp", {"tabId": tab_id, "method": method, "params": params})

    def activate():
        # Reassert this exact tab even when "active" only means selected
        # in an unfocused window. Never replay the calling browser action.
        try:
            cdp("Emulation.setFocusEmulationEnabled", enabled=True)
            cdp("Page.bringToFront")
        finally:
            cdp("Emulation.setFocusEmulationEnabled", enabled=False)
        time.sleep(.35)

    row = tab()
    if row.get("active"):
        cdp("Emulation.setFocusEmulationEnabled", enabled=False)
    else:
        activate()
        row = tab()
    if row.get("active") and visible():
        return

    # A newly opened tab may have finished loading since the first attempt.
    # Recheck ownership before retrying focus, not navigation or clicks.
    tab()
    activate()
    row = tab()
    if row.get("active"):
        if visible():
            return
        try:
            _window(row.get("title", ""))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReadError("无法切换浏览器窗口；请核对原任务标签，不要重试已执行的操作") from exc
        for _ in range(4):
            time.sleep(.25)
            if tab().get("active") and visible():
                return
    raise ReadError("前台焦点未确认；请核对原任务标签，不要重试已执行的操作")
