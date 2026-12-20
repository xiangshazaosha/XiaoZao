"""Start the dedicated Codex owner on demand from the lightweight listener."""

import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .codex_session import CodexNotReady


@contextmanager
def owner_lock(status):
    """Exclusive process-lifetime lock; an OS close always releases it."""
    path = Path(status).with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def process_alive(pid):
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
        if not handle:
            return ctypes.get_last_error() == 5  # do not race a protected process
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OverflowError):
        return False


class OwnerStarter:
    def __init__(self, workspace, exe, thread, status, *, disabled=(), shopping_db=None):
        self.root, self.status, self.thread = Path(workspace), Path(status).resolve(), thread
        self.argv = [sys.executable, "-E", "-m", "xiao_bridge.shared_owner", "--exe", str(exe),
                     "--thread", thread, "--status-file", str(self.status)]
        if shopping_db is not None:
            self.argv += ["--shopping-db", str(Path(shopping_db).resolve())]
        for name in disabled:
            self.argv += ["--disable-mcp", name]
        self.child = None
        self.last_start = float("-inf")

    def state(self):
        try:
            with self.status.open(encoding="utf-8") as source:
                marker = json.loads(source.read(8193))
        except (OSError, ValueError):
            return None
        if (isinstance(marker, dict) and marker.get("thread") == self.thread
                and process_alive(marker.get("pid"))):
            return marker.get("state")
        return None

    def start(self):
        if (self.state() in ("starting", "ready", "waiting_for_desktop", "validating")
                or (self.child is not None and self.child.poll() is None)
                or time.monotonic() - self.last_start < 3):
            return False
        self.last_start = time.monotonic()
        self.status.parent.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("MI_", "XIAO_", "XIAOGPT_"))}
        with self.status.with_name("codex-owner-autostart.log").open("ab") as log:
            self.child = subprocess.Popen(
                self.argv, cwd=self.root, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=os.name != "nt")
        return True

    async def wait_ready(self, still_allowed, *, seconds=15):
        loop = asyncio.get_running_loop()
        until = loop.time() + seconds
        while still_allowed():
            state = self.state()
            if state == "ready":
                return
            if state == "waiting_for_desktop":
                raise CodexNotReady("Codex 会话当前被桌面端占用")
            try:
                self.start()
            except OSError as exc:
                raise CodexNotReady("无法启动专用 Codex 后端") from exc
            remaining = until - loop.time()
            if remaining <= 0:
                raise CodexNotReady("电脑语音后端未及时就绪")
            await asyncio.sleep(min(.25, remaining))
