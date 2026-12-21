"""Install-free offline demo and local Xiaomi shopping voice listener."""

import argparse
import asyncio
from getpass import getpass
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from shopping.compare import compare

from .bridge import ASK_AGAIN, MAX_BODY, SetupError, VoiceBridge, route, spoken_result
from .codex_session import CodexSession, CodexUnavailable
from .dialogue import DialogueVoice
from .jobs import Jobs


ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".xiao-local"
DEFAULT_DB = LOCAL / "voice-jobs.sqlite3"
VOICE_HISTORY = LOCAL / "voice-history.sqlite3"


def load(path):
    with path.open("rb") as handle:
        raw = handle.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        raise ValueError("observation file exceeds size limit")
    return json.loads(raw.decode("utf-8-sig"))


def demo():
    text = "小爱同学，生活助手购物，查示例 A100 黑色 256GB"
    print("模拟识别：" + text)
    print("送给购物模块：" + route(text)[1])
    data = load(ROOT / "examples" / "compare.fixture.json")
    result = compare(data["request"], data["offers"], checks=data["checks"],
                     now=data["now"], data_source="fixture")
    print("模拟播报：" + spoken_result(result))


async def live(config_args, *, command, wait_seconds, db, dialog_seconds=None, codex=None, wake_after_reply=False,
               owner_starter=None, auto_shop=False, disabled_mcp=(), records=None):
    from xiaogpt.config import Config, HARDWARE_COMMAND_DICT
    from .speaker import Speaker, run_bridge

    config = Config(**config_args)
    if config.use_command and config.hardware not in HARDWARE_COMMAND_DICT:
        raise SetupError("未知型号的 MIoT 播报命令，请先不用 --use-command 测试")
    # Silence upstream request diagnostics; do not print account config or transcripts.
    if not logging.getLogger("miservice").handlers:
        logging.getLogger("miservice").disabled = True
    speaker = await Speaker.open(config)
    speaker.log.disabled = True
    try:
        if command == "devices":
            await speaker.login_miboy()
            devices = await speaker.mina_service.device_list()
            if not isinstance(devices, list):
                raise SetupError("没有读到设备列表，请检查小米登录和网络")
            print(json.dumps([{"hardware": d.get("hardware"), "did": d.get("miotDID")}
                              for d in devices], ensure_ascii=False, indent=2))
        else:
            await speaker.init_all_data()
            if command == "probe":
                await speaker.say("小爱音箱播报测试。现在没有查询商品。")
                print("已发送测试播报，请以音箱实听为准。")
            else:
                jobs = Jobs(db)
                shopping_chat = None
                if auto_shop:
                    from .shopping_chat import ShoppingChat
                    shopping_chat = ShoppingChat(codex.argv[0], ROOT, jobs, disabled=disabled_mcp, live=True)
                voice = (DialogueVoice(jobs, seconds=dialog_seconds,
                                       wait_seconds=max(wait_seconds, 420) if auto_shop else wait_seconds,
                                       auto_shop=auto_shop)
                         if dialog_seconds is not None else VoiceBridge(jobs, wait_seconds=wait_seconds))
                speaker.last_timestamp = int(time.time() * 1000)
                logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
                if dialog_seconds is None:
                    print("正在监听「小爱同学，生活助手购物，……」；按 Ctrl+C 停止。", flush=True)
                else:
                    print(f"正在监听「打开小造」或「进入生活助手」；{dialog_seconds}秒没收到识别文字或说「退出小造」切回小爱。"
                          "音箱的麦克风仍由小爱控制。", flush=True)
                await run_bridge(speaker, voice, mute=config.mute_xiaoai, codex=codex,
                                 wake_after_reply=wake_after_reply, owner_starter=owner_starter,
                                 shopping_chat=shopping_chat, records=records)
    finally:
        try:
            await speaker.close()
        finally:
            close = getattr(codex, "close", None)
            if callable(close):
                await close()


def live_args(args):
    hardware = getattr(args, "hardware", None)
    did = getattr(args, "did", None) or os.getenv("MI_DID", "")
    if args.command != "devices" and (not re.fullmatch(r"[A-Z0-9]{2,16}", hardware or "")
                                     or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", did)):
        raise SetupError("需要设备型号和 DID；先使用 devices --login 查看设备")
    token = LOCAL / "mi.token"
    LOCAL.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("XIAOGPT_MI_TOKEN_PATH", str(token))
    user, password = os.getenv("MI_USER", ""), os.getenv("MI_PASS", "")
    if args.login:
        user = user or input("小米账号（仅在本机输入）：").strip()
        password = password or getpass("小米密码（不回显）：")
    if not Path(os.environ["XIAOGPT_MI_TOKEN_PATH"]).is_file() and not (user and password):
        raise SetupError("未配置小米登录；请在本机前台终端运行 devices --login")
    return dict(account=user, password=password, hardware=hardware or "LX06", mi_did=did,
                model="local:unused", tts="mi", use_command=getattr(args, "use_command", False),
                mute_xiaoai=not getattr(args, "no_mute", False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="local queue database")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="offline example, no account or hardware")
    sub.add_parser("pending", help="list shop requests awaiting a desktop reader")
    done = sub.add_parser("complete", help="return observed prices to the speaker")
    done.add_argument("id")
    done.add_argument("observation", type=Path)
    clarify = sub.add_parser("clarify", help="ask for a missing detail")
    clarify.add_argument("id")
    clarify.add_argument("field", choices=ASK_AGAIN)
    sub.add_parser("unavailable", help="report that prices could not be read").add_argument("id")
    check = sub.add_parser("codex-check", help="verify read-only access to the fixed local Codex thread")
    check.add_argument("--codex-thread", required=True)
    check.add_argument("--codex-exe", required=True, type=Path)
    check.add_argument("--disable-mcp", action="append", default=[])
    check.add_argument("--codex-control-url")
    check.add_argument("--codex-token-file", type=Path)
    check.add_argument("--codex-owner-status", type=Path)
    check.add_argument("--shopping-tools", action="store_true", help="require the local comparison MCP tool")
    for name in ("devices", "probe", "listen"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--login", action="store_true", help="ask for credentials in this terminal")
        if name != "devices":
            cmd.add_argument("--hardware", type=str.upper, required=True)
            cmd.add_argument("--did", help="explicit target device, or set MI_DID")
            cmd.add_argument("--use-command", action="store_true", help="use model-specific MIoT TTS")
        if name == "listen":
            cmd.add_argument("--wait-seconds", type=int, default=300, choices=range(30, 901), metavar="30..900")
            cmd.add_argument("--no-mute", action="store_true", help="do not try pausing the speaker's native reply")
            cmd.add_argument("--wake-after-reply", action="store_true", help="try one LX06 wake after a reply in dialogue mode")
            cmd.add_argument("--dialog-seconds", type=int, choices=range(15, 301), metavar="15..300",
                             help="use explicit mode switching, instead of single-shot shopping")
            cmd.add_argument("--codex-thread", help="fixed native Codex thread in this project")
            cmd.add_argument("--codex-exe", type=Path)
            cmd.add_argument("--private-dialog", action="store_true",
                             help="private model session with local read-only transcript viewing")
            cmd.add_argument("--disable-mcp", action="append", default=[])
            cmd.add_argument("--codex-control-url", help="authenticated loopback Codex App Server")
            cmd.add_argument("--codex-token-file", type=Path, help="local bearer-token file for the shared server")
            cmd.add_argument("--codex-owner-status", type=Path, help="ready marker from the dedicated shared owner")
            cmd.add_argument("--auto-start-owner", action="store_true",
                             help="launch the dedicated owner when entering voice mode if it is not running")
            cmd.add_argument("--shopping-tools", action="store_true", help="enable the local comparison MCP tool")
            cmd.add_argument("--auto-shop", action="store_true",
                             help="open an independent shopping chat per task on Codex")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        thread = getattr(args, "codex_thread", None)
        exe = getattr(args, "codex_exe", None)
        private = getattr(args, "private_dialog", False)
        if private and (thread or not exe):
            raise SetupError("后台独占模式只需要 --codex-exe，不绑定桌面 --codex-thread")
        dialog_seconds = getattr(args, "dialog_seconds", None)
        if not private and bool(thread) != bool(exe):
            raise SetupError("固定会话需要同时指定 --codex-thread 和 --codex-exe")
        if (thread or private) and args.command == "listen" and dialog_seconds is None:
            dialog_seconds = 45
        wake_after_reply = getattr(args, "wake_after_reply", False)
        if wake_after_reply and (args.hardware != "LX06" or dialog_seconds is None):
            raise SetupError("续听仅支持 LX06 的显式生活助手模式")
        url = getattr(args, "codex_control_url", None)
        key_file = getattr(args, "codex_token_file", None)
        owner_status = getattr(args, "codex_owner_status", None)
        shopping_db = args.db if getattr(args, "shopping_tools", False) else None
        auto_shop = getattr(args, "auto_shop", False)
        if auto_shop and (not (thread or private) or not shopping_db):
            raise SetupError("自动比价需要语音后端和 --shopping-tools")
        if (url or key_file or owner_status) and not thread:
            raise SetupError("共享 Codex 端点只能用于明确绑定的固定会话")
        if shopping_db and not (thread or private):
            raise SetupError("购物工具需要已配置的语音对话后端")
        owner_starter = None
        if getattr(args, "auto_start_owner", False):
            if not thread or not owner_status or url or key_file:
                raise SetupError("自动启动需要明确的固定会话及本机状态文件")
            from .owner_launch import OwnerStarter
            owner_starter = OwnerStarter(ROOT, exe, thread, owner_status, disabled=args.disable_mcp,
                                         shopping_db=shopping_db)
        codex = (CodexSession(exe, ROOT, thread, disabled_mcp=args.disable_mcp,
                              control_url=url, token_file=key_file, owner_status=owner_status,
                              shopping_db=shopping_db) if thread else None)
        if private:
            from .private_voice import PrivateVoiceSession
            codex = PrivateVoiceSession(exe, ROOT, history=VOICE_HISTORY, shopping_db=shopping_db,
                                        disabled_mcp=args.disable_mcp)
        if args.command == "demo":
            demo()
        elif args.command == "codex-check":
            asyncio.run(codex.check())
            print("固定 Codex 会话可接收只读语音问答。" + ("已验证购物比价工具。" if shopping_db else ""))
        elif args.command in {"devices", "probe", "listen"}:
            config_args = live_args(args)
            def run(records=None):
                asyncio.run(live(config_args, command=args.command, wait_seconds=getattr(args, "wait_seconds", 300),
                                 db=args.db, dialog_seconds=dialog_seconds, codex=codex, records=records,
                                 wake_after_reply=wake_after_reply, owner_starter=owner_starter, auto_shop=auto_shop,
                                 disabled_mcp=getattr(args, "disable_mcp", ())))
            if args.command == "listen":
                from .owner_launch import owner_lock
                with owner_lock(VOICE_HISTORY) as acquired:
                    if not acquired:
                        raise SetupError("本项目已有语音监听；请勿同时启动两种模式")
                    if private:
                        from .private_voice import VoiceRecords
                        run(VoiceRecords(VOICE_HISTORY))
                    else:
                        run()
            else:
                run()
        else:
            jobs = Jobs(args.db)
            now = int(time.time())
            if args.command == "pending":
                print(json.dumps(jobs.pending(now), ensure_ascii=False, indent=2))
            elif args.command == "complete":
                jobs.complete(args.id, "observation", load(args.observation), now)
            elif args.command == "clarify":
                jobs.complete(args.id, "clarify", args.field, now)
            else:
                jobs.complete(args.id, "unavailable", None, now)
            if args.command != "pending":
                print("回执已写入本地队列，等待音箱播报。")
    except ModuleNotFoundError:
        parser.exit(1, "缺少音箱依赖，请按 README 安装 requirements-xiao.txt。\n")
    except CodexUnavailable as exc:
        parser.exit(1, f"固定 Codex 会话暂不可用：{exc}\n")
    except (ValueError, OSError, sqlite3.Error) as exc:
        # Do not echo remote login errors or sensitive paths from live mode.
        if args.command in {"devices", "probe", "listen"} and not isinstance(exc, SetupError):
            parser.exit(1, f"音箱连接或本地配置失败：{type(exc).__name__}。\n")
        parser.exit(1, f"{exc}\n")
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        if args.command not in {"devices", "probe", "listen"}:
            raise
        logging.error("音箱连接失败：%s。请检查网络、登录和型号。", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
