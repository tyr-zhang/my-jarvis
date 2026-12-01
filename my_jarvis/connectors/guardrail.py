"""连接器工具调用的权限闸口。

两条调用路径，共用同一个判定函数 `guard_mcp_call`：

1. **agent 调用**：SDK 会把 MCPServer 上配置的 tool_input_guardrails 挂到该 server
   暴露的每一个工具上（agents/mcp/util.py），因此 guardrail 是 agent 侧的唯一必经
   之路——无需改 run_agent 的结构。
2. **工作流 connector 节点**：引擎直接调 MANAGER.call_tool，**绕过** SDK 的工具
   包装层，所以那条路径必须自己调 guard_mcp_call，否则对外调用既不判定也不留审计。

判定不在本模块硬编码：照常调 tools.context.guard()，风险归入 network 类别。
默认 permissions.yaml 中 network 为 confirm，效果即"MCP 调用统一确认"；需要为
某个高频只读工具放行时，在 permissions.yaml 里加一条 `type: mcp` 规则即可，
不必改代码。
"""
from __future__ import annotations
import logging

from agents.tool_guardrails import ToolGuardrailFunctionOutput, ToolInputGuardrail

log = logging.getLogger("jarvis.connectors")

_MAX_ARG_CHARS = 2000


def _summary(name: str, tool: str, args: str) -> str:
    shown = args if len(args) <= 300 else args[:300] + "…"
    return f"连接器《{name}》调用外部工具 {tool}\n参数: {shown}"


def tool_call_for(connector_id: str, tool: str, args: str) -> dict:
    return {
        "tool": f"mcp:{connector_id}/{tool}",
        "kind": "mcp",
        "mcp_server": connector_id,
        "mcp_tool": tool,
        "command": f"mcp {connector_id} {tool}",
        "arguments": args[:_MAX_ARG_CHARS],
        "risk": "network",
    }


async def guard_mcp_call(connector_id: str, connector_name: str, tool: str,
                         args: str) -> None:
    """判定一次 MCP 工具调用：放行则返回，否则抛 PermissionDenied。

    审计由 guard() 落库；MCP 调用不经本地进程，退出码记 0 表示"已放行"。
    """
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard
    args = (args or "")[:_MAX_ARG_CHARS]
    if CURRENT_CTX.get() is None:
        # 无 Gateway 上下文（直跑/测试）→ 收紧，不放行对外调用
        raise PermissionDenied(
            f"连接器 {connector_id} 的工具 {tool} 需要在 Gateway 上下文中调用")
    row_id = await guard(tool_call_for(connector_id, tool, args),
                         _summary(connector_name, tool, args))
    ctx = CURRENT_CTX.get()
    if ctx is not None and row_id:
        try:
            ctx.store.audit_set_result(row_id, 0, 0)
        except Exception:  # noqa: BLE001
            log.debug("audit result backfill skipped", exc_info=True)


def make_tool_guardrail(connector_id: str, connector_name: str) -> ToolInputGuardrail:
    """为一个连接器生成 agent 侧的权限闸口（该连接器所有工具共用）。"""

    async def _guard_mcp_call(data) -> ToolGuardrailFunctionOutput:
        from my_jarvis.tools.context import PermissionDenied
        tool = getattr(data.context, "tool_name", "") or "unknown"
        args = getattr(data.context, "tool_arguments", "") or ""
        try:
            await guard_mcp_call(connector_id, connector_name, tool, args)
        except PermissionDenied as e:
            log.info("mcp call denied: %s/%s (%s)", connector_id, tool, e)
            return ToolGuardrailFunctionOutput.reject_content(
                f"权限系统拒绝调用 {connector_id}/{tool}：{e}。请如实告知用户，不要尝试绕过。")
        except Exception as e:  # noqa: BLE001
            log.warning("mcp guard failed for %s/%s", connector_id, tool, exc_info=True)
            return ToolGuardrailFunctionOutput.reject_content(
                f"权限判定失败，未执行 {connector_id}/{tool}：{e}")
        return ToolGuardrailFunctionOutput.allow()

    return ToolInputGuardrail(guardrail_function=_guard_mcp_call,
                              name=f"jarvis-permission:{connector_id}")

