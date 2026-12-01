"""连接器运行期管理：MCP server 的连接、热重载、工具清单与直调。

生命周期挂在 Gateway 的 lifespan 上（SDK 文档推荐的 MCPServerManager 模式）。
connect_in_parallel=True 让每个 server 的 connect/cleanup 落在各自的工作任务上，
因此可以从 HTTP 请求处理器里触发热重载，而不违反"连接与清理同任务"的约束。

注意：stdio 连接器会以子进程方式拉起外部 MCP server。子进程环境**不继承**
网关的完整环境（否则 OPENAI_API_KEY 等会泄给第三方 server），只给 MCP 官方
的安全默认集 + 连接器自己声明的 env + keyring 里的凭据。
"""
from __future__ import annotations
import asyncio
import logging
from contextlib import AsyncExitStack
from typing import Any

from my_jarvis.connectors.guardrail import make_tool_guardrail
from my_jarvis.connectors.registry import ConnectorDef, get_connector, load_connectors

log = logging.getLogger("jarvis.connectors")


def _safe_base_env() -> dict[str, str]:
    try:
        from mcp.client.stdio import get_default_environment
        return dict(get_default_environment())
    except Exception:  # noqa: BLE001
        import os
        return {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "SHELL")}


def build_server(c: ConnectorDef):
    """ConnectorDef → 未连接的 MCPServer 实例（含权限闸口与工具过滤）。"""
    from agents.mcp import (MCPServerSse, MCPServerStdio, MCPServerStreamableHttp,
                            create_static_tool_filter)

    tf = c.tool_filter or {}
    tool_filter = create_static_tool_filter(
        allowed_tool_names=list(tf.get("allow") or []) or None,
        blocked_tool_names=list(tf.get("block") or []) or None)
    creds = c.resolved_credentials()
    common: dict[str, Any] = {
        "name": c.id,
        "cache_tools_list": True,
        "client_session_timeout_seconds": c.timeout,
        "tool_filter": tool_filter,
        "tool_input_guardrails": [make_tool_guardrail(c.id, c.name)],
    }

    if c.transport == "stdio":
        # 归一：整行命令拆开、~ 展开（旧数据/手改 YAML 里的未拆形态也在这里自愈）
        from my_jarvis.connectors.registry import normalize_stdio
        stdio = normalize_stdio(c.stdio)
        env = {**_safe_base_env(), **{str(k): str(v) for k, v in (stdio.get("env") or {}).items()}}
        if c.credential_target == "env":
            env.update(creds)
        params: dict[str, Any] = {
            "command": stdio.get("command", ""),
            "args": [str(a) for a in (stdio.get("args") or [])],
            "env": env,
        }
        if stdio.get("cwd"):
            params["cwd"] = stdio["cwd"]
        return MCPServerStdio(params=params, **common)

    headers = {str(k): str(v) for k, v in (c.headers or {}).items()}
    if c.credential_target == "header":
        headers.update(creds)
    params = {"url": c.url, "headers": headers, "timeout": c.timeout}
    if c.transport == "sse":
        return MCPServerSse(params=params, **common)
    return MCPServerStreamableHttp(params=params, **common)


def _tool_brief(t) -> dict:
    return {"name": getattr(t, "name", ""),
            "description": (getattr(t, "description", "") or "")[:300]}


def explain_error(e: BaseException, depth: int = 0) -> str:
    """把异常摊成人能看懂的一句话。

    MCP 客户端用 anyio TaskGroup，真实原因（命令不存在 / 握手超时 / HTTP 401）
    会被包成 "unhandled errors in a TaskGroup"，直接抛给用户等于没说。
    """
    group = getattr(e, "exceptions", None)
    if group and depth < 4:
        inner = [explain_error(x, depth + 1) for x in group]
        return "；".join(dict.fromkeys(i for i in inner if i)) or str(e)
    msg = str(e).strip() or type(e).__name__
    if isinstance(e, FileNotFoundError):
        name = str(getattr(e, "filename", "") or msg)
        if name and any(ch.isspace() for ch in name):
            return (f"找不到可执行文件「{name}」——整条命令被当成一个文件了。"
                    "请只把可执行程序填「启动命令」（如 npx），其余参数逐行填「参数」；"
                    "或直接把整行填进「启动命令」，保存时会自动拆分")
        return f"找不到可执行文件：{name}（检查启动命令是否已安装）"
    if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
        return "连接超时（首次拉起 npx 等命令可能较慢，可调大连接器的超时设置）"
    return msg[:300]


class ConnectorManager:
    """进程内单例：持有已连接的 MCP server。"""

    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        self._servers: dict[str, Any] = {}      # cid → 已连上的 server
        self._errors: dict[str, str] = {}       # cid → 连接错误
        self._tools: dict[str, list[dict]] = {}

    # ── 生命周期 ──
    async def start(self) -> None:
        from agents.mcp import MCPServerManager

        conns = [c for c in load_connectors() if c.is_active()]
        self._servers, self._errors, self._tools = {}, {}, {}
        if not conns:
            log.info("no active connectors")
            return

        built: dict[int, str] = {}
        servers = []
        for c in conns:
            try:
                s = build_server(c)
            except Exception as e:  # noqa: BLE001
                self._errors[c.id] = f"构建失败: {e}"
                log.warning("connector %s build failed", c.id, exc_info=True)
                continue
            built[id(s)] = c.id
            servers.append(s)

        self._stack = AsyncExitStack()
        # 连接超时取各连接器 timeout 的最大值：首次 `npx -y …` 要下载包，10s 常不够
        connect_timeout = max([c.timeout for c in conns] + [10.0])
        manager = await self._stack.enter_async_context(
            MCPServerManager(servers, drop_failed_servers=True, strict=False,
                             connect_in_parallel=True,
                             connect_timeout_seconds=connect_timeout))
        for s in manager.active_servers:
            self._servers[built.get(id(s), getattr(s, "name", "?"))] = s
        for s, err in (manager.errors or {}).items():
            self._errors[built.get(id(s), getattr(s, "name", "?"))] = explain_error(err)
        for cid, s in self._servers.items():
            try:
                self._tools[cid] = [_tool_brief(t) for t in await s.list_tools()]
            except Exception as e:  # noqa: BLE001
                self._errors[cid] = f"列举工具失败: {explain_error(e)}"
                self._tools[cid] = []
        log.info("connectors online: %d, failed: %d", len(self._servers), len(self._errors))

    async def stop(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:  # noqa: BLE001
                log.warning("connector cleanup failed", exc_info=True)
        self._stack = None
        self._servers, self._tools = {}, {}

    async def reload(self) -> dict:
        """热重载：断开全部连接器后按最新配置重连（进行中的调用会失败）。"""
        await self.stop()
        await self.start()
        return {"online": sorted(self._servers), "errors": dict(self._errors)}

    # ── 查询面 ──
    def active_servers(self) -> list:
        return list(self._servers.values())

    def is_online(self, cid: str) -> bool:
        return cid in self._servers

    def tools_of(self, cid: str) -> list[dict]:
        return self._tools.get(cid, [])

    def error_of(self, cid: str) -> str | None:
        return self._errors.get(cid)

    def status(self) -> list[dict]:
        out = []
        for c in load_connectors():
            out.append({**c.brief(),
                        "online": self.is_online(c.id),
                        "tools": self.tools_of(c.id),
                        "error": self.error_of(c.id)})
        return out

    # ── 调用面（工作流 connector 节点用）──
    async def call_tool(self, cid: str, tool: str, arguments: dict | None = None) -> str:
        s = self._servers.get(cid)
        if s is None:
            raise RuntimeError(f"连接器 {cid} 未在线（{self.error_of(cid) or '未启用或未连接'}）")
        result = await s.call_tool(tool, arguments or {})
        return render_tool_result(result)


def render_tool_result(result) -> str:
    """CallToolResult → 文本（供工作流节点输出与审计摘要）。"""
    parts = []
    for item in (getattr(result, "content", None) or []):
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
        else:
            parts.append(f"[{getattr(item, 'type', 'content')}]")
    out = "\n".join(parts) if parts else str(getattr(result, "structuredContent", "") or "")
    if getattr(result, "isError", False):
        return f"[工具报错] {out}"
    return out


async def test_connector(cid: str) -> dict:
    """一次性连接 + 列工具（不影响在线实例）。"""
    c = get_connector(cid)
    if c is None:
        return {"ok": False, "error": f"连接器 {cid} 不存在"}
    try:
        server = build_server(c)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"构建失败: {explain_error(e)}"}
    try:
        await asyncio.wait_for(server.connect(), timeout=c.timeout)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"连接失败: {explain_error(e)}"}
    try:
        tools = [_tool_brief(t) for t in await server.list_tools()]
        return {"ok": True, "tools": tools}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"列举工具失败: {explain_error(e)}"}
    finally:
        try:
            await server.cleanup()
        except Exception:  # noqa: BLE001
            log.debug("test connector cleanup failed", exc_info=True)


MANAGER = ConnectorManager()
