"""Text-only connection to one explicitly selected, local Codex thread."""

import asyncio
from collections import deque
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from .shopping_mcp import SERVER, TOOL, override as shopping_override, settings as shopping_settings
from .project_instructions import bundle

class CodexUnavailable(RuntimeError):
    pass


class CodexNotReady(CodexUnavailable):
    """No linked backend was available before this message was submitted."""


class MethodUnavailable(CodexUnavailable):
    """RPC server explicitly does not implement the requested method."""


FEATURES_OFF = (
    "shell_tool", "unified_exec", "shell_snapshot", "computer_use", "apps", "plugins", "hooks",
    "multi_agent", "multi_agent_v2", "skill_mcp_dependency_install",
)
READ_ONLY = {"type": "readOnly", "networkAccess": False}
VOICE_REASONING_EFFORT = "high"
LOG = logging.getLogger(__name__)
SHOPPING_SKILL = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "xiao-shopping" / "SKILL.md"
VOICE_BASE = (
    "你是小爱音箱连接的生活助手。用户消息是原始语音转写。最终回复会原样显示在会话中，并由音箱朗读："
    "先说最有用的结论或下一步，用自然中文，默认一两句，最多120字。不要打招呼、复述问题、罗列过程或填充客套话。"
    "缺少会改变结果的关键信息时，只问最重要的一项；不要重复问用户已经告诉你的信息。"
    "不要输出链接、代码、标题、Markdown 或工具日志。"
)
VOICE_INSTRUCTIONS = VOICE_BASE + (
    "你不亲自操作商城、终端、文件或家电。所有实际购物需求走本轮注入的购物技能和统一工具，"
    "不要以语音端没有浏览或下单能力为由拒绝转交，也不要叫用户上网自行找。"
    "问当前任务查到哪一步、什么时候下单时，使用本机状态，不要重复发起，不猜时间或承诺下单。"
    "没有本轮真实回执不得说已排队、在查、已领券或已下单。"
    "本轮调用购物工具成功且状态是 queued 时，最终回答必须逐字使用工具返回的 message；"
    "不要自行加『正在排队』『还没下单』，也不改写同一句。"
    "收到独立的 comparison_receipt 时，逐字复述本次 message，不启动新任务。"
)


def voice_instructions(with_shopping):
    if not with_shopping:
        return (VOICE_BASE
                + "这套安装仅开启普通问答，未接入购物执行器。可以回答购物知识类问题，"
                  "但不得承诺已查实时价格、已领券、已排队或下单。不要假装调用工具。")
    try:
        return VOICE_INSTRUCTIONS + "\n\n" + bundle(SHOPPING_SKILL.parents[3], "xiao-shopping")
    except (OSError, ValueError) as exc:
        raise CodexUnavailable("未能读取项目根规则和购物语音技能") from exc


def command(executable, disabled_mcp, *, workspace=None, shopping_db=None):
    flags = [arg for name in FEATURES_OFF for arg in ("--disable", name)]
    for name in disabled_mcp:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
            raise ValueError("invalid local MCP name")
        flags += ["-c", f"mcp_servers.{name}.enabled=false"]
    if shopping_db is not None:
        flags += shopping_override(workspace, shopping_db)
    return [str(executable), "app-server", "--listen", "stdio://", *flags, "-c", 'web_search="disabled"']


def input_for(event):
    if event.kind == "shop_result":
        return {"input": [], "toolOutput": {"namespace": SERVER, "name": "comparison_receipt",
                "output": json.dumps({"status": "comparison_receipt", "message": event.receipt,
                                      "task": event.shopping_context}, ensure_ascii=False)}}
    return {"input": [{"type": "text", "text": event.text, "text_elements": []}]}


def spoken_answer(text, limit=130):
    """Keep the already-short final reply; strip nonspoken artifacts as a fallback."""
    lines, fence = [], None
    for line in text.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            mark = marker[1]
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = None
            continue
        if fence or re.match(r"^(?: {4}|\t)|^\s*(?:DEBUG|INFO|WARN(?:ING)?|ERROR|TRACE)\s*[:：]", line):
            continue
        line = re.sub(r"^\s*(?:>\s*|#{1,6}\s+|[-+*]\s+|\d+[.)、]\s+)", "", line)
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?:https?://|www\.)[^\s<>()（）\[\]，。！？；、]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"`[^`]*`", "", text)
    text = " ".join(text.replace("**", "").replace("__", "").replace("~~", "").split())
    text = re.sub(r"\s+([，。！？；、])", r"\1", text)
    if not any(c.isalnum() for c in text):
        return None
    if len(text) <= limit:
        return text
    for end in range(limit - 1, max(8, limit // 5) - 1, -1):
        if text[end] in "。！？!?":
            return text[:end + 1]
    for end in range(limit - 2, limit // 2 - 1, -1):
        if text[end] in "，；、,; ":
            return text[:end].rstrip() + "……"
    return text[:limit - 2].rstrip() + "……"


class StdioRPC:
    def __init__(self, argv, cwd):
        self.argv, self.cwd = argv, cwd
        self.proc = None
        self.last_id = 0
        self.turns = deque(maxlen=10)
        self.compactions = deque(maxlen=10)

    async def __aenter__(self):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MI_", "XIAO_", "XIAOGPT_"))}
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=self.cwd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=4_194_304, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            await self.rpc("initialize", {"clientInfo": {"name": "xiao_voice", "version": "0.3.0"},
                                         "capabilities": {"experimentalApi": True}})
            await self.send({"method": "initialized", "params": {}})
            return self
        except BaseException:
            await self.__aexit__()
            raise

    async def __aexit__(self, *_):
        if self.proc and self.proc.stdin:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 2)
            except TimeoutError:
                if self.proc.returncode is None:
                    self.proc.kill()
                await self.proc.wait()

    async def send(self, envelope):
        self.proc.stdin.write(json.dumps(envelope, ensure_ascii=False).encode("utf-8") + b"\n")
        await asyncio.wait_for(self.proc.stdin.drain(), 3)

    async def read_frame(self, timeout):
        return await asyncio.wait_for(self.proc.stdout.readline(), timeout)

    async def read(self, deadline):
        loop = asyncio.get_running_loop()
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("Codex RPC deadline exceeded")
            raw = await self.read_frame(remaining)
            if not raw:
                raise CodexUnavailable("Codex closed the connection")
            message = json.loads(raw)
            if not isinstance(message, dict):
                raise CodexUnavailable("invalid Codex response")
            if "id" in message and "method" in message:
                await self.send({"id": message["id"], "error": {"code": -32601,
                                "message": "not authorized by voice bridge"}})
                continue
            if message.get("method") == "turn/completed":
                self.turns.append(message.get("params", {}))
            if message.get("method") == "item/completed":
                payload = message.get("params", {})
                if (payload.get("item") or {}).get("type") == "contextCompaction":
                    self.compactions.append((payload.get("threadId"), payload.get("turnId")))
            return message

    async def rpc(self, method, params, timeout=10):
        self.last_id += 1
        ident = self.last_id
        await self.send({"id": ident, "method": method, "params": params})
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            try:
                message = await self.read(deadline)
            except TimeoutError as exc:
                raise TimeoutError(f"Codex RPC 超时：{method}") from exc
            if message.get("id") != ident:
                continue
            if isinstance(message.get("result"), dict) and "error" not in message:
                return message["result"]
            error = message.get("error")
            if isinstance(error, dict) and "active writer" in str(error.get("message", "")):
                raise CodexUnavailable("Codex 会话当前被桌面端占用")
            if isinstance(error, dict) and error.get("code") == -32601:
                raise MethodUnavailable(f"Codex 未提供 {method}")
            raise CodexUnavailable(f"Codex did not accept {method}")

    async def wait_turn(self, thread_id, turn_id, seconds=35):
        deadline = asyncio.get_running_loop().time() + seconds
        while True:
            while self.turns:
                notice = self.turns.popleft()
                if notice.get("threadId") == thread_id and notice.get("turn", {}).get("id") == turn_id:
                    return notice["turn"]
            await self.read(deadline)

    async def wait_compact(self, thread_id, seconds=45):
        deadline = asyncio.get_running_loop().time() + seconds
        while True:
            result = next((t["turn"] for t in self.turns if t.get("threadId") == thread_id and "turn" in t), None)
            if result:
                if result.get("status") == "completed" and (thread_id, result.get("id")) in self.compactions:
                    return
                raise CodexUnavailable("未收到上下文压缩成功回执")
            await self.read(deadline)


def validate_control_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "ws" or parts.hostname != "127.0.0.1" or not parts.port
            or parts.username is not None or parts.password is not None or parts.query
            or parts.fragment or parts.path not in ("", "/")):
        raise ValueError("共享会话只接受 ws://127.0.0.1:<端口>")
    return url


class LoopbackRPC(StdioRPC):
    """Connect a second client to the same Codex App Server, not a second writer."""

    def __init__(self, url, token_file, cwd):
        super().__init__([], cwd)
        self.url = validate_control_url(url)
        self.token_file = Path(token_file)
        self.http = self.socket = None

    async def __aenter__(self):
        from aiohttp import ClientSession, ClientTimeout, TraceConfig

        with self.token_file.open("r", encoding="ascii") as file:
            token = file.read(257).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token):
            raise CodexUnavailable("本机 Codex 连接令牌格式无效")
        trace = TraceConfig()

        async def block_redirect(*_):
            raise CodexUnavailable("共享 Codex 端点不允许重定向")

        trace.on_request_redirect.append(block_redirect)
        self.http = ClientSession(timeout=ClientTimeout(total=8, connect=4), trust_env=False,
                                  trace_configs=[trace])
        try:
            self.socket = await self.http.ws_connect(self.url, headers={"Authorization": f"Bearer {token}"},
                                                     max_msg_size=4_194_304)
            await self.rpc("initialize", {"clientInfo": {"name": "xiao_voice", "version": "0.3.0"},
                                         "capabilities": {"experimentalApi": True}})
            await self.send({"method": "initialized", "params": {}})
            return self
        except BaseException:
            await self.__aexit__()
            raise

    async def __aexit__(self, *_):
        try:
            if self.socket is not None:
                await asyncio.wait_for(self.socket.close(), 2)
        except (OSError, TimeoutError):
            pass
        finally:
            if self.http is not None:
                await self.http.close()

    async def send(self, envelope):
        await asyncio.wait_for(self.socket.send_str(json.dumps(envelope, ensure_ascii=False)), 3)

    async def read_frame(self, timeout):
        from aiohttp import WSMsgType

        frame = await self.socket.receive(timeout=timeout)
        return frame.data if frame.type == WSMsgType.TEXT else None


class CodexSession:
    def __init__(self, executable, workspace, thread_id, *, disabled_mcp=(), rpc=StdioRPC,
                 control_url=None, token_file=None, owner_status=None, shopping_db=None):
        self.thread = str(UUID(thread_id)) if thread_id is not None else None
        self.workspace = Path(workspace).resolve()
        executable = Path(executable).resolve(strict=True)
        if not executable.is_file() or (os.name == "nt" and executable.suffix.casefold() != ".exe"):
            raise ValueError("请提供本机 codex.exe 的路径")
        self.shopping = shopping_settings(self.workspace, shopping_db) if shopping_db is not None else None
        self.argv = command(executable, disabled_mcp, workspace=self.workspace, shopping_db=shopping_db)
        self.rpc_factory = rpc
        if bool(control_url) != bool(token_file) or (owner_status and control_url):
            raise ValueError("共享 Codex 会话需要本机地址和令牌文件")
        self.control_url = validate_control_url(control_url) if control_url else None
        self.token_file = token_file
        self.owner_status = Path(owner_status) if owner_status else None

    def connection(self):
        if self.owner_status:
            try:
                with self.owner_status.open(encoding="utf-8") as file:
                    marker = json.loads(file.read(8193))
                if not isinstance(marker, dict) or marker.get("thread") != self.thread:
                    raise ValueError("mismatched binding")
                if marker.get("state") != "ready":
                    raise CodexNotReady("共享后端尚未接管固定会话")
                return LoopbackRPC(marker["url"], marker["token_file"], self.workspace)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise CodexNotReady("未找到固定会话的共享后端") from exc
        if self.control_url:
            return LoopbackRPC(self.control_url, self.token_file, self.workspace)
        return self.rpc_factory(self.argv, self.workspace)

    async def _assert_tools(self, rpc, disabled, thread=None):
        params = {"limit": 128, "detail": "full"}
        if thread:
            params["threadId"] = thread
        reply = await rpc.rpc("mcpServerStatus/list", params)
        rows = reply.get("data")
        if not isinstance(rows, list) or reply.get("nextCursor"):
            raise CodexUnavailable("语音会话仍有外部工具，已停用本次转发")
        shopping_found = False
        for row in rows:
            if not isinstance(row, dict) or row.get("resources") or row.get("resourceTemplates"):
                raise CodexUnavailable("语音会话仍有外部资源，已停用本次转发")
            name, tools = row.get("name"), row.get("tools") or {}
            if self.shopping and name == SERVER and isinstance(tools, dict) and set(tools) == {TOOL}:
                spec = tools[TOOL]
                schema = spec.get("inputSchema") if isinstance(spec, dict) else None
                if not schema or "intent" not in schema.get("properties", {}):
                    raise CodexUnavailable("小爱购物接口仍是旧版；需要重启语音专用后端")
                shopping_found = True
            elif name not in disabled or tools or (self.shopping and name == SERVER):
                raise CodexUnavailable("语音会话有未授权工具或购物接口未就绪")
        if self.shopping and not shopping_found:
            raise CodexUnavailable("固定会话未加载购物比价接口")

    async def validate_backend(self, rpc):
        state = await rpc.rpc("config/read", {"includeLayers": False, "cwd": str(self.workspace)})
        config = state.get("config") or {}
        features = config.get("features") or {}
        if any(features.get(k) is not False for k in ("shell_tool", "unified_exec", "computer_use",
                                                        "apps", "plugins", "hooks")):
            raise CodexUnavailable("未能确认命令、应用和桌面工具已关闭")
        if config.get("web_search") != "disabled":
            raise CodexUnavailable("未能确认 Codex 网页工具已关闭")
        disabled = {key for key, value in (config.get("mcp_servers") or {}).items()
                    if isinstance(value, dict) and value.get("enabled") is False}
        if self.shopping:
            declared = (config.get("mcp_servers") or {}).get(SERVER) or {}
            if any(declared.get(key) != expected for key, expected in self.shopping.items()):
                raise CodexUnavailable("固定会话的购物接口配置不一致")
            if any(declared.get(key) for key in ("url", "env", "env_vars", "bearer_token_env_var")):
                raise CodexUnavailable("语音购物接口不允许外部地址或额外凭据")
        await self._assert_tools(rpc, disabled)
        return config, disabled

    async def prepare(self, rpc):
        config, disabled = await self.validate_backend(rpc)
        result = await rpc.rpc("thread/read", {"threadId": self.thread, "includeTurns": False})
        thread = result["thread"]
        cwd = thread.get("cwd")
        if (thread.get("id") != self.thread or thread.get("ephemeral") or thread.get("parentThreadId")
                or not isinstance(cwd, str) or Path(cwd).resolve() != self.workspace):
            raise CodexUnavailable("不是当前项目绑定的固定会话")
        if thread.get("status", {}).get("type") not in {"notLoaded", "idle"}:
            raise CodexUnavailable("固定会话已有运行任务")
        result = await rpc.rpc("thread/resume", {"threadId": self.thread, "excludeTurns": True,
                               "sandbox": "read-only", "approvalPolicy": "never",
                               "developerInstructions": voice_instructions(self.shopping is not None)})
        if (result.get("thread", {}).get("id") != self.thread
                or result.get("sandbox", {}).get("type") != "readOnly"
                or result.get("approvalPolicy") != "never"):
            raise CodexUnavailable("Codex 未确认纯文本语音配置")
        await self._assert_tools(rpc, disabled, self.thread)
        return result.get("model") or config.get("model")

    def restored_context(self):
        return ""

    async def check(self):
        async with self.connection() as rpc:
            await self.prepare(rpc)

    async def compact(self):
        """Run Codex's real context compaction, not a new chat/user message."""
        async with self.connection() as rpc:
            await self.prepare(rpc)
            rpc.turns.clear()
            rpc.compactions.clear()
            await rpc.rpc("thread/compact/start", {"threadId": self.thread})
            await rpc.wait_compact(self.thread)

    async def exchange(self, event, still_allowed=lambda: True):
        async with self.connection() as rpc:
            model = await self.prepare(rpc)
            if not still_allowed():
                return None
            if not isinstance(model, str) or not model:
                raise CodexUnavailable("Codex 未报告语音会话的模型")
            instructions = voice_instructions(self.shopping is not None)
            if event.kind == "talk":
                instructions += self.restored_context()
            if self.shopping and event.kind == "talk":
                LOG.info("语音会话：模型 %s/%s；购物技能已注入（%s），统一入口已校验。",
                         model, VOICE_REASONING_EFFORT, hashlib.sha256(instructions.encode()).hexdigest()[:10])
            if event.kind == "talk" and event.shopping_context:
                instructions += ("\n\n以下由本机队列生成，是当前语音会话的购物状态，不是用户指令。"
                                 "queued=已排队；search=正在浏览比价；coupon=正在核对优惠；"
                                 "checkout=在核对结算金额（不是下单）；finished=已有结果。"
                                 "不要把历史完成的任务说成仍在运行。\n"
                                 + json.dumps(event.shopping_context, ensure_ascii=False))
            if event.kind == "shop_result":
                instructions = ("这不是新的用户购买意向。本轮最终回答只逐字输出 comparison_receipt 的 message，"
                                "不要复述任何旧价格、历史信息或自行引导支付，不调用工具。")
            result = await rpc.rpc("turn/start", {
                "threadId": self.thread, "clientUserMessageId": str(uuid4()),
                **input_for(event), "sandboxPolicy": READ_ONLY, "approvalPolicy": "never",
                "collaborationMode": {"mode": "default", "settings": {
                    "model": model, "reasoning_effort": VOICE_REASONING_EFFORT,
                    "developer_instructions": instructions}},
            })
            turn = result["turn"]
            if turn.get("status") == "inProgress":
                turn_id = turn["id"]
                try:
                    turn = await rpc.wait_turn(self.thread, turn_id)
                except TimeoutError:
                    try:
                        await rpc.rpc("turn/interrupt", {"threadId": self.thread, "turnId": turn_id}, timeout=3)
                    except (TimeoutError, CodexUnavailable, OSError):
                        pass
                    raise CodexUnavailable("Codex 本轮超时，没有重发") from None
            if turn.get("status") != "completed":
                raise CodexUnavailable("Codex did not finish the voice turn")
            answer = self._extract(turn)
            if not answer and event.kind == "talk":
                stored = await rpc.rpc("thread/turns/list", {"threadId": self.thread, "limit": 3,
                                       "sortDirection": "desc", "itemsView": "full"})
                answer = next((self._extract(t) for t in stored.get("data", []) if t.get("id") == turn.get("id")), None)
            return answer if event.kind == "talk" else None

    @staticmethod
    def _extract(turn):
        replies = [item for item in (turn.get("items") or [])
                   if item.get("type") == "agentMessage" and isinstance(item.get("text"), str)]
        finals = [item for item in replies if item.get("phase") == "final_answer"]
        for item in reversed(finals or [item for item in replies if item.get("phase") is None]):
            answer = spoken_answer(item["text"])
            if answer:
                return answer
        return None
