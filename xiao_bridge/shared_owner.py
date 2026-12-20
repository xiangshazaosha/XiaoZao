"""Own one fixed Codex thread and expose it only to authenticated loopback clients."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

from .codex_session import CodexSession, CodexUnavailable, LoopbackRPC, command
from .dialogue import Exchange
from .owner_launch import owner_lock


ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".xiao-local" / "codex-owner.json"


def publish(path, state, **fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + str(os.getpid()) + ".tmp")
    temp.write_text(json.dumps({"state": state, "pid": os.getpid(), **fields}, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def local_port():
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return reserved.getsockname()[1]


async def owner(exe, thread, disabled, status, *, smoke=False, wait_seconds=None, shopping_db=None):
    from aiohttp import ClientError

    thread = str(UUID(thread))
    exe = Path(exe).resolve(strict=True)
    port = local_port()
    address = f"ws://127.0.0.1:{port}"
    private = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "XiaoVoiceBridge"
    private.mkdir(parents=True, exist_ok=True)
    publish(status, "starting", thread=thread)
    with TemporaryDirectory(prefix="codex-", dir=private) as temp:
        token_file = Path(temp) / "control.token"
        fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(40))
        args = command(exe, disabled, workspace=ROOT, shopping_db=shopping_db)
        args[3] = address
        args += ["--ws-auth", "capability-token", "--ws-token-file", str(token_file)]
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MI_", "XIAO_", "XIAOGPT_"))}
        process = await asyncio.create_subprocess_exec(
            *args, cwd=ROOT, env=env, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for _ in range(40):
                if process.returncode is not None:
                    raise CodexUnavailable("本机共享后端启动即退出")
                keeper = LoopbackRPC(address, token_file, ROOT)
                try:
                    await keeper.__aenter__()
                    break
                except (ClientError, OSError, TimeoutError):
                    await asyncio.sleep(0.25)
            else:
                raise CodexUnavailable("未能连接本机共享后端")
            try:
                session = CodexSession(exe, ROOT, thread, disabled_mcp=disabled,
                                       control_url=address, token_file=token_file, shopping_db=shopping_db)
                loop = asyncio.get_running_loop()
                deadline = None if wait_seconds is None else loop.time() + wait_seconds
                waiting = False
                delay = 3
                preflight_timeouts = 0
                while True:
                    try:
                        await session.prepare(keeper)
                        break
                    except TimeoutError:
                        # Safe to retry read/resume during startup, before
                        # the voice listener can submit a user turn.
                        preflight_timeouts += 1
                        if preflight_timeouts >= 3:
                            raise
                        publish(status, "validating", thread=thread)
                        await asyncio.sleep(1)
                    except CodexUnavailable as exc:
                        if (str(exc) != "Codex 会话当前被桌面端占用"
                                or (deadline is not None and loop.time() >= deadline)):
                            raise
                        if not waiting:
                            waiting = True
                            publish(status, "waiting_for_desktop", thread=thread)
                        await asyncio.sleep(delay if deadline is None else min(delay, max(0, deadline - loop.time())))
                        delay = min(30, delay * 2)
                smoke_answer = None
                if smoke:
                    publish(status, "validating", thread=thread)
                    smoke_answer = await session.exchange(Exchange(
                        "talk", 0, "这是语音桥接的系统验收（模拟输入）。请只回答：语音会话已接通。"))
                    if not smoke_answer or "已接通" not in smoke_answer:
                        raise CodexUnavailable("原会话写入验收未返回预期回复")
                publish(status, "ready", thread=thread, url=address, token_file=str(token_file),
                        test_answer=smoke_answer, shopping_tool=shopping_db is not None)
                # Keep the same App Server and its thread subscription alive. The
                # reader also drains notifications when the other client speaks.
                while process.returncode is None:
                    try:
                        await keeper.read(loop.time() + 10)
                    except TimeoutError:
                        pass
                raise CodexUnavailable("共享后端已退出")
            finally:
                await keeper.__aexit__()
        finally:
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
            await process.wait()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--thread", required=True)
    p.add_argument("--disable-mcp", action="append", default=[])
    p.add_argument("--status-file", type=Path, default=STATE)
    p.add_argument("--shopping-db", type=Path, help="enable one read-only comparison tool against this queue")
    p.add_argument("--smoke", action="store_true", help="write one clearly marked synthetic acceptance turn")
    args = p.parse_args(argv)
    with owner_lock(args.status_file) as acquired:
        if not acquired:
            return 0  # another owner already holds this exact binding
        try:
            asyncio.run(owner(args.exe, args.thread, args.disable_mcp, args.status_file,
                              smoke=args.smoke, shopping_db=args.shopping_db))
        except KeyboardInterrupt:
            publish(args.status_file, "stopped", thread=args.thread)
        except (CodexUnavailable, ValueError, OSError, RuntimeError) as exc:
            publish(args.status_file, "failed", thread=args.thread,
                    reason=str(exc) if isinstance(exc, (CodexUnavailable, TimeoutError)) and str(exc)
                    else type(exc).__name__)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
