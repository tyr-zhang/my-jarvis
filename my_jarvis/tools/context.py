"""工具执行上下文：权限判定 + 确认挂起（contextvar 注入，避免工具签名污染）。"""

from __future__ import annotations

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
    send: Callable[[Any], Awaitable[None]]
    confirm_timeout_min: int = 10
    msg_id: str = ""
    workspace_id: str = ""
    workspace_workdir: str = ""
    dry_run: bool = False
    readonly_at_night: bool = False
    destructive_timeout_min: int | None = None
    tainted: bool = False
    approved_scopes: set[str] = field(default_factory=set)


CURRENT_CTX: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar(
    "jarvis_ctx", default=None
)

CURRENT_SUBAGENT: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "jarvis_subagent", default=None
)


def mark_tainted(source: str = "") -> None:
    """L2 输入污染：本轮读入外部不可信内容后标记，后续写/出站动作需人工确认。"""
    ctx = CURRENT_CTX.get()
    if ctx is not None:
        ctx.tainted = True


class PermissionDenied(Exception):
    pass


def audit_params(tool_call: dict[str, Any]) -> dict[str, Any]:
    """落库用的调用参数：以 `_` 开头的键只参与判定，不进审计/确认队列
    （`_classify` 是真实执行体——脚本里可能写着密钥，不该长期留在库里）。"""
    return {k: v for k, v in tool_call.items() if not k.startswith("_")}


def rehearsal_now() -> datetime:
    """ "今天中午"：不受夜间窗口影响的求值时刻。演练、以及已核验为只读的调用用它；
    规则的 expires 仍按当天判断。"""
    return datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)


def _judged_at(ctx: ToolContext, tool_call: dict[str, Any]) -> datetime | None:
    """这次判定用哪个时刻：None = 墙上时钟（夜间窗口生效）。"""
    if ctx.dry_run:
        return rehearsal_now()
    if ctx.readonly_at_night and ctx.engine.risk_of(tool_call) == RiskLevel.readonly:
        return rehearsal_now()
    return None


async def guard(tool_call: dict[str, Any], summary: str) -> int | None:
    """权限求值；confirm 则挂起等待用户批准（异步队列语义）。

    返回审计行 id（无 Gateway 上下文时 None），供执行结果回填 audit_set_result。
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        raise PermissionDenied("no gateway context")

    tc_eval = tool_call
    extra_meta: dict[str, Any] = {}
    if ctx.workspace_workdir and "_workspace_workdir" not in tool_call:
        extra_meta["_workspace_workdir"] = ctx.workspace_workdir
    if ctx.engine.platform and "_platform" not in tool_call:
        extra_meta["_platform"] = ctx.engine.platform
    if extra_meta:
        tc_eval = {**tool_call, **extra_meta}

    v: Verdict = ctx.engine.judge(
        tc_eval, ctx.entrance, now=_judged_at(ctx, tc_eval)
    )
    risk = ctx.engine.risk_of(tc_eval)
    critical = ctx.engine.is_critical(tc_eval, risk)
    hardline = ctx.engine.is_hardline(tc_eval, risk)

    # L2 输入污染：本轮读过外部内容后，写/网络/破坏性动作降级为需确认
    if (
        ctx.tainted
        and v.decision == Decision.allow
        and risk in (RiskLevel.write, RiskLevel.network, RiskLevel.destructive)
    ):
        v = Verdict(
            Decision.confirm,
            "tainted",
            "external content taint requires confirmation for mutating/outward action",
        )

    scope_key = ""
    if v.decision == Decision.confirm and not hardline:
        scope_key = ctx.engine.action_scope_key(tc_eval)
        if scope_key and scope_key in ctx.approved_scopes:
            v = Verdict(
                Decision.allow,
                "run-merged",
                f"merged with prior approval in same run: {scope_key}",
            )

    if v.decision == Decision.confirm and not critical:
        from my_jarvis.gateway import allowlist

        src = allowlist.is_allowed(ctx.session_id, ctx.msg_id, tc_eval)
        if src:
            v = Verdict(Decision.allow, f"{src}-allow", f"{src} allowlist hit")

    params = audit_params(tool_call)
    subagent = CURRENT_SUBAGENT.get()
    if subagent:
        params["subagent"] = subagent
    row_id = ctx.store.audit(
        ctx.entrance.value,
        ctx.session_id,
        tool_call.get("tool", "unknown"),
        params,
        v.decision.value,
        v.matched_rule,
        msg_id=ctx.msg_id,
        workspace_id=ctx.workspace_id,
    )

    from my_jarvis.gateway.sysconfig import debug_enabled

    if debug_enabled():
        try:
            from my_jarvis.gateway.protocol import OutboundMessage, OutboundType

            await ctx.send(
                OutboundMessage(
                    session_id=ctx.session_id,
                    type=OutboundType.debug,
                    text=(
                        f"🔧{'[' + subagent + '] ' if subagent else ''}"
                        f"{tool_call.get('tool', '?')} · {summary} · "
                        f"判定 {v.decision.value}（{v.matched_rule}）"
                    ),
                    entrance=ctx.entrance,
                )
            )
        except Exception:
            pass

    if v.decision == Decision.deny:
        raise PermissionDenied(f"denied by {v.matched_rule}")

    if v.decision == Decision.confirm:
        if ctx.send is None:
            raise PermissionDenied(
                "需要确认，但本次运行没有确认通道（无人值守），按未批准处理"
            )
        timeout = ctx.confirm_timeout_min
        if critical:
            from my_jarvis.gateway.sysconfig import confirm_cfg

            configured = ctx.destructive_timeout_min
            if configured is None:
                configured = confirm_cfg().get("destructive_timeout_min")
            try:
                timeout = max(1, int(configured or timeout))
            except (TypeError, ValueError):
                pass
        action_id = ctx.store.add_pending(
            ctx.session_id,
            ctx.entrance,
            tool_call.get("tool", "unknown"),
            params,
            risk,
            summary,
            timeout,
        )
        from my_jarvis.gateway import allowlist

        allowlist.register_pending(action_id, ctx.session_id, ctx.msg_id)
        from my_jarvis.gateway.protocol import (
            ConfirmRequest,
            OutboundMessage,
            OutboundType,
        )

        await ctx.send(
            OutboundMessage(
                session_id=ctx.session_id,
                type=OutboundType.confirm_request,
                text=f"需要确认：{summary}\n（回复「确认」批准 /「拒绝」取消，或在管理台处理）",
                confirm=ConfirmRequest(
                    action_id=action_id,
                    summary=summary,
                    risk_level=risk,
                    expires_at=datetime.now() + timedelta(minutes=timeout),
                ),
                entrance=ctx.entrance,
            )
        )
        from .confirmbus import wait_approved

        approved = await wait_approved(action_id, timeout_min=timeout)
        allowlist.clear_pending(action_id)
        ctx.store.finish(action_id, approved)
        if not approved:
            raise PermissionDenied("用户拒绝或确认超时")
        if not hardline and scope_key:
            ctx.approved_scopes.add(scope_key)
    return row_id


async def exec_guarded(tool_call: dict[str, Any], summary: str, spec):
    """guard → 执行 → 结果回填审计。返回 ExecResult。"""
    from my_jarvis.tools.base import run_spec

    row_id = await guard(tool_call, summary)
    result = await run_spec(spec)
    ctx = CURRENT_CTX.get()
    if ctx is not None:
        ctx.store.audit_set_result(row_id, result.exit_code, result.duration_ms)
        from my_jarvis.gateway.sysconfig import debug_enabled

        if debug_enabled():
            try:
                from my_jarvis.gateway.protocol import OutboundMessage, OutboundType

                tail = (result.stdout or "").strip()[-200:]
                text = f"✔ exit={result.exit_code} · {result.duration_ms}ms"
                if tail:
                    text += f" · {tail}"
                await ctx.send(
                    OutboundMessage(
                        session_id=ctx.session_id,
                        type=OutboundType.debug,
                        text=text,
                        entrance=ctx.entrance,
                    )
                )
            except Exception:
                pass
    return result
