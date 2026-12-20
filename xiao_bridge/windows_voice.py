"""Explicit foreground USB/Windows microphone mode; no Xiaomi audio or cloud speech."""

import argparse
import asyncio
import math
from pathlib import Path
import sys

from .codex_session import CodexSession, CodexUnavailable
from .dialogue import DialogueVoice, EXIT, OPEN_REPLY, clean_text
from .jobs import Jobs
from .legacy_threads import legacy_thread


ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".xiao-local"


async def audio(mode, seconds=10, text=""):
    process = await asyncio.create_subprocess_exec(
        "powershell.exe", "-NoProfile", "-NonInteractive", "-File",
        str(Path(__file__).with_name("windows_audio.ps1")), "-Mode", mode, "-Seconds", str(seconds),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(seconds + 5 if mode == "listen" else 30):
            out, _ = await process.communicate(text.encode("utf-8"))
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise RuntimeError(f"Windows 语音操作失败：{mode}")
    return out.decode("utf-8").strip()


async def run(codex, voice, io=audio, *, display=print):
    voice.receive("进入生活助手")
    try:
        await io("speak", text=OPEN_REPLY)
        voice.extend_after_greeting(0)
        while voice.is_active():
            # Check finished shopping between capture windows, never during TTS.
            reply = voice.take_reply()
            job = voice.pop_exchange()
            if job:
                try:
                    with voice.model_tools(job):
                        answer = await codex.exchange(job, lambda: voice.may_submit(job))
                except (CodexUnavailable, OSError, TimeoutError):
                    answer = None
                voice.receive_answer(job, answer)
                reply = voice.take_reply() or reply
            if reply:
                await io("speak", text=reply)
            if not voice.is_active():
                break
            seconds = min(5, max(1, math.ceil(voice.deadline - voice.clock())))
            try:
                query = await io("listen", seconds)
            except TimeoutError:
                continue
            if query and voice.is_active():
                display("识别：" + query)
                reply = voice.receive(query)
                if reply:
                    if clean_text(query) in EXIT:
                        reply = "已退出生活助手。"
                    await io("speak", text=reply)
    finally:
        voice.close()


async def main(args):
    thread = legacy_thread("voice")
    if not thread:
        raise ValueError("请在 .xiao-local/legacy-threads.json 配置自己的 voice 会话 ID")
    db = LOCAL / "voice-jobs.sqlite3"
    codex = CodexSession(args.codex_exe, ROOT, thread, owner_status=LOCAL / "codex-owner.json",
                         shopping_db=db)
    print(await audio("check"))
    await codex.check()
    print("固定语音会话及购物工具已通过连接检查。")
    if args.check:
        return
    if not sys.stdin.isatty():
        raise ValueError("请前台运行：须由本人按回车后才会开始录音")
    input("确认 Windows 默认输入是 USB 麦克风，并关闭音箱自己的麦克风。按回车进入；Ctrl+C 回原模式。")
    await run(codex, DialogueVoice(Jobs(db)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-exe", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="no microphone and no playback")
    asyncio.run(main(parser.parse_args()))
