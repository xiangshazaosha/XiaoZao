"""Check the local Kimi WebBridge connection without reading any browser tabs."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import quote


INSTALL = "https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-2--s57pvc"
HELP = "https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-faq#-agent--alws2i"
RECHECK_DELAYS = (1, 2, 3)


def _install_help(platform):
    """Point to the official copy button, never download or embed an installer."""
    targets = {"win32": ("Windows", "PowerShell", "Ctrl+F"), "darwin": ("macOS", "Bash", "⌘F")}
    if platform not in targets:
        return {"help": HELP,
                "next": "先确认正在浏览器所在电脑的本机系统执行。不要在云端、容器或 WSL 中替另一台系统安装。"}
    system, block, shortcut = targets[platform]
    label = f"如果你是 {system} 用户"
    link = f"{INSTALL}:~:text={quote(label)}"
    return {
        "help": link,
        "next": "当前用户目录下没有找到本地桥接程序。先核对执行环境；不能据此断定浏览器缺扩展。",
        "user_prompt": (
            f"还缺电脑上的连接程序。请点 [Kimi 官方 {system} 安装指令]({link})，"
            f"点「{label}」下方 {block} 框右上角的「复制代码」，直接粘贴回这个本机 Agent 对话，不用自己运行。"
            f"若没跳到对应位置，按 {shortcut} 搜「{label}」。"
        ),
    }


def _failure_help(exc):
    # A local CLI error may contain paths and diagnostics. Return only a known category.
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout", "命令超时，先只查一次 status 确认服务是否已启动，不重复启动。"
    if isinstance(exc, PermissionError):
        return "access_denied", "请核对当前系统用户和本机命令执行权限，不要关闭安全防护。"
    if isinstance(exc, ValueError):
        return "invalid_response", "本地服务返回的不是有效状态，请核对官方程序路径和 status 输出。"
    if isinstance(exc, subprocess.CalledProcessError):
        message = f"{exc.stderr} {exc.stdout}".lower()
        if "held by another program" in message or "address already in use" in message:
            return "port_conflict_hint", "可能有端口冲突，请核对本地服务提示；不要结束其他进程或擅自改端口。"
    return "command_failed", "请用官方程序的完整路径检查 status 和本次报错，不要重复安装或强制重启。"


def _run(executable, action):
    # No shell, downloaded scripts, upgrades, or commands taken from status output.
    return subprocess.run(
        [str(executable), action], stdin=subprocess.DEVNULL, capture_output=True,
        check=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def _status(executable):
    status = json.loads(_run(executable, "status"))
    if not isinstance(status, dict) or type(status.get("running")) is not bool:
        raise ValueError("invalid WebBridge status")
    return status


def _valid_connection(status):
    port = status.get("port")
    return type(port) is int and 1 <= port <= 65535 and type(status.get("extension_connected")) is bool


def check(*, start=False, agent=None):
    name = "kimi-webbridge.exe" if os.name == "nt" else "kimi-webbridge"
    result = {"ok": False, "started": False}
    step = "status"
    try:
        executable = Path.home() / ".kimi-webbridge" / "bin" / name
        if not executable.is_file():
            return {**result, "state": "not_installed", **_install_help(sys.platform)}
        status = _status(executable)
        if start and not status["running"]:
            step = "start"
            result["start_attempted"] = True
            _run(executable, "start")
            step = "status"
            status = _status(executable)
            # The extension reconnects asynchronously. Only a cold start gets
            # this grace period; never repeat start or poll a malformed reply.
            for delay in RECHECK_DELAYS:
                if status["running"] and (not _valid_connection(status) or status["extension_connected"]):
                    break
                time.sleep(delay)
                status = _status(executable)
            result["started"] = status["running"]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        reason, hint = _failure_help(exc)
        return {**result, "state": f"{step}_failed", "help": HELP,
                "reason": reason, "next": hint}

    # Do not forward raw status: it contains user paths and other agent details.
    result["running"] = status["running"]
    if not status["running"]:
        return {**result, "state": "stopped", "help": HELP,
                "next": "本地服务未运行。请用 --start 启动后复查。" if not start else "启动未确认，请检查官方连接指引。"}
    if not _valid_connection(status):
        return {**result, "state": "invalid_status", "help": HELP,
                "next": "端口或扩展状态字段无效，不能判定已连接。请核对官方 status，不猜端口。"}

    port = status["port"]
    result.update(port=port, extension_connected=status["extension_connected"],
                  curl_available=shutil.which("curl.exe" if os.name == "nt" else "curl") is not None)
    if agent is not None:
        skills = status.get("skills")
        target = agent.strip().casefold()
        result["skill_installed"] = bool(target) and isinstance(skills, list) and any(
            isinstance(item, dict) and isinstance(item.get("agent"), str)
            and item["agent"].strip().casefold() == target for item in skills
        )
    result["notices"] = [key for key in ("version_mismatch", "skill_mismatch", "update_available")
                         if status.get(key)]
    if not status["extension_connected"]:
        return {**result, "state": "extension_disconnected", "help": HELP,
                "next": f"服务已运行，不要重装。若连接失败，请核对扩展地址是否为 ws://127.0.0.1:{port}/ws。",
                "user_prompt": "请打开平时用的 Chrome 或 Edge，点 Kimi 图标 → 设置 → 本地 Agent 远程控制 → 去连接。"
                               "看到「已连接」后告诉我，我来复查；没有图标就告诉我「没看到 Kimi」。"}
    if status.get("version_mismatch") or status.get("skill_mismatch"):
        component = "连接程序与扩展" if status.get("version_mismatch") else "Agent 技能与扩展"
        return {**result, "state": "version_mismatch", "help": HELP,
                "next": f"{component}版本不匹配。请核对官方 status 中的版本提示；不自动更新或重启。"}
    if result.get("skill_installed") is False:
        return {**result, "state": "skill_unconfirmed", "help": HELP,
                "next": "扩展已连接。先核对 --agent 与官方 status 中的技能名称，再按需补装技能，不重装浏览器扩展。"}
    if not result["curl_available"]:
        return {**result, "state": "curl_missing", "next": "网页读取还需要可用的 curl 命令。"}
    return {**result, "ok": True, "state": "ready"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", action="store_true", help="start a stopped service once; allow time for reconnection")
    parser.add_argument("--agent", help="also check skill registration for this local agent, e.g. Codex")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = check(start=args.start, agent=args.agent)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
