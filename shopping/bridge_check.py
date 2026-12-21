"""Check the local Kimi WebBridge connection without reading any browser tabs."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


INSTALL = "https://www.kimi.com/products/kimi-browser-extension"
HELP = "https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-faq"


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


def check(*, start=False, agent=None):
    name = "kimi-webbridge.exe" if os.name == "nt" else "kimi-webbridge"
    executable = Path.home() / ".kimi-webbridge" / "bin" / name
    result = {"ok": False, "started": False}
    if not executable.is_file():
        return {**result, "state": "not_installed", "help": INSTALL,
                "next": "按官网安装扩展，在「本地 Agent 远程控制 → 去连接」复制官方配置指令给本机 Agent。"}
    step = "status"
    try:
        status = _status(executable)
        if start and not status["running"]:
            step = "start"
            _run(executable, "start")
            step = "status"
            status = _status(executable)
            result["started"] = status["running"]
    except (OSError, ValueError, subprocess.SubprocessError):
        return {**result, "state": f"{step}_failed", "help": HELP,
                "next": "未能核实本地服务，请按官方说明检查；不要重复安装或强制重启。"}

    # Do not forward raw status: it contains user paths and other agent details.
    result["running"] = status["running"]
    if not status["running"]:
        return {**result, "state": "stopped", "help": HELP,
                "next": "本地服务未运行。请用 --start 启动后复查。" if not start else "启动未确认，请检查官方连接指引。"}
    port = status.get("port")
    if type(port) is not int or not 1 <= port <= 65535 or type(status.get("extension_connected")) is not bool:
        return {**result, "state": "invalid_status", "help": HELP}

    result.update(port=port, extension_connected=status["extension_connected"],
                  curl_available=shutil.which("curl.exe" if os.name == "nt" else "curl") is not None)
    if agent:
        skills = status.get("skills")
        result["skill_installed"] = isinstance(skills, list) and any(
            isinstance(item, dict) and isinstance(item.get("agent"), str)
            and item["agent"].casefold() == agent.casefold() for item in skills
        )
    result["notices"] = [key for key in ("version_mismatch", "skill_mismatch", "update_available")
                         if status.get(key)]
    if not status["extension_connected"]:
        return {**result, "state": "extension_disconnected", "help": HELP,
                "next": "打开已启用扩展的 Chrome 或 Edge，在扩展设置里点击「去连接」并确认连接地址。"}
    if status.get("version_mismatch") or status.get("skill_mismatch"):
        return {**result, "state": "version_mismatch", "help": HELP,
                "next": "请本人核对官方 status 中的版本提示；本命令不会自动更新或重启。"}
    if agent and not result["skill_installed"]:
        return {**result, "state": "skill_unconfirmed", "help": HELP,
                "next": "未确认指定 Agent 的技能，请按扩展「去连接」的官方指引完成配置。"}
    if not result["curl_available"]:
        return {**result, "state": "curl_missing", "next": "网页读取还需要可用的 curl 命令。"}
    return {**result, "ok": True, "state": "ready"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", action="store_true", help="start an installed but stopped local service once")
    parser.add_argument("--agent", help="also check skill registration for this local agent, e.g. Codex")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = check(start=args.start, agent=args.agent)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
