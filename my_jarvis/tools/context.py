"""工具执行上下文：权限判定 + 确认挂起（contextvar 注入，避免工具签名污染）。"""
from __future__ import annotations
import asyncio
import contextvars
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

from my_jarvis.gateway.permission import Decision, PermissionEngine, Verdict
from my_jarvis.gateway.protocol import Entrance, RiskLevel
from my_jarvis.gateway.store import Store


@dataclass
class ToolContext:
    entrance: Entrance
    session_id: str
    engine: PermissionEngine
    store: Store
    send: Callable[[Any], Awaitable[None]]      # 发 OutboundMessage
    confirm_timeout_min: int = 10
    msg_id: str = ""
    workspace_id: str = ""


CURRENT_CTX: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar("jarvis_ctx", default=None)


class PermissionDenied(Exception):
    pass


async def guard(tool_call: dict[str, Any], summary: str) -> int | None:
    """权限求值；confirm 则挂起等待用户批准（异步队列语义）。

    返回审计行 id（无 Gateway 上下文时 None），供执行结果回填 audit_set_result。
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:  # 无 Gateway 上下文（如测试直跑）→ 收紧
        raise PermissionDenied("no gateway context")

    v: Verdict = ctx.engine.judge(tool_call, ctx.entrance)
    risk = ctx.engine._risk_of(tool_call)
    row_id = ctx.store.audit(ctx.entrance.value, ctx.session_id, tool_call.get("tool", "unknown"),
                             tool_call, v.decision.value, v.matched_rule, msg_id=ctx.msg_id,
                             workspace_id=ctx.workspace_id)

    if v.decision == Decision.deny:
        raise PermissionDenied(f"denied by {v.matched_rule}")

    if v.decision == Decision.confirm:
        timeout = ctx.confirm_timeout_min
        action_id = ctx.store.add_pending(
            ctx.session_id, ctx.entrance,
            tool_call.get("tool", "unknown"), tool_call, risk, summary, timeout)
        from my_jarvis.gateway.protocol import ConfirmRequest, OutboundMessage, OutboundType
        await ctx.send(OutboundMessage(
            session_id=ctx.session_id, type=OutboundType.confirm_request,
            text=f"需要确认：{summary}\n（回复「确认」批准 /「拒绝」取消，或在管理台处理）",
            confirm=ConfirmRequest(
                action_id=action_id, summary=summary, risk_level=risk,
                expires_at=datetime.now() + timedelta(minutes=timeout)),
            entrance=ctx.entrance))
        # 等待批准（/api/confirm 会 set 对应 event）
        from .confirmbus import wait_approved
        approved = await wait_approved(action_id, timeout_min=timeout)
        ctx.store.finish(action_id, approved)  # 状态机收尾：done / rejected
        if not approved:
            raise PermissionDenied("用户拒绝或确认超时")
    return row_id


async def exec_guarded(tool_call: dict[str, Any], summary: str, spec) :
    """guard → 执行 → 结果回填审计。返回 ExecResult。"""
    from my_jarvis.tools.base import run_spec
    row_id = await guard(tool_call, summary)
    result = await run_spec(spec)
    ctx = CURRENT_CTX.get()
    if ctx is not None:
        ctx.store.audit_set_result(row_id, result.exit_code, result.duration_ms)
    return result
