"""Read saved turns from the fixed chat without becoming its writer."""

import argparse
import asyncio
from pathlib import Path
import sys

from .codex_session import CodexUnavailable, StdioRPC, command
from .legacy_threads import legacy_thread


ROOT = Path(__file__).resolve().parents[1]


async def history(exe, limit):
    thread = legacy_thread("voice")
    if not thread:
        raise CodexUnavailable("请在 .xiao-local/legacy-threads.json 配置自己的 voice 会话 ID")
    async with StdioRPC(command(exe, ("chatcut_desktop", "codex-claude-agent", "node_repl")), ROOT) as rpc:
        response = await rpc.rpc("thread/read", {"threadId": thread, "includeTurns": False})
        t = response["thread"]
        if t.get("id") != thread or Path(t.get("cwd", "")).resolve() != ROOT:
            raise CodexUnavailable("不是当前项目的语音会话")
        result = await rpc.rpc("thread/turns/list", {"threadId": thread, "limit": limit,
                                                   "sortDirection": "desc", "itemsView": "full"})
        for turn in reversed(result["data"]):
            for item in turn.get("items", []):
                if item["type"] == "userMessage":
                    message = "\n".join(x["text"] for x in item.get("content", [])
                                        if x.get("type") == "text" and isinstance(x.get("text"), str))
                    if message:
                        yield "你", message
                elif (item["type"] == "agentMessage" and item.get("phase") in (None, "final_answer")
                      and isinstance(item.get("text"), str)):
                    yield "生活助手", item["text"]


async def main(exe, limit, check):
    count = 0
    async for speaker, text in history(exe, limit):
        count += 1
        if not check:
            # Recorded chat can contain terminal escape sequences: display text only.
            visible = "".join(c for c in text if c == "\n" or c.isprintable())
            print(f"{speaker}：{visible}\n")
    if check:
        print(f"只读历史可加载（{count} 条消息）。")
    elif count == 0:
        print("没有可显示的已保存问答。")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--codex-exe", type=Path, required=True)
    p.add_argument("--limit", type=int, choices=range(1, 21), default=8)
    p.add_argument("--check", action="store_true", help="check readability without displaying transcripts")
    args = p.parse_args()
    try:
        asyncio.run(main(args.codex_exe, args.limit, args.check))
    except (CodexUnavailable, OSError, TimeoutError, KeyError):
        sys.exit("无法读取固定会话的保存记录。")
