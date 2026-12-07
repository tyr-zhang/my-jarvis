"""工具执行上下文：权限判定 + 确认挂起（contextvar 注入，避免工具签名污染）。"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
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
    send: Callable[[Any], Awaitable[None]]  # 发 OutboundMessage
    confirm_timeout_min: int = 10
    msg_id: str = ""
    workspace_id: str = ""
    dry_run: bool = False  # 演练：只跑只读内容，夜间窗口不把演练卡成挂起确认
    # 实际风险为 readonly 的调用不受夜间窗口影响（工作流节点用：声明与内容都只读的
    # 脚本 / 快捷指令在夜里照常跑，写操作仍按夜间窗口确认）
    readonly_at_night: bool = False
    # destructive 类的确认窗口：None → 取配置 confirm.destructive_timeout_min；
    # 无人值守场景（定时任务）显式给一个短窗口
    destructive_timeout_min: int | None = None


CURRENT_CTX: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar(
    "jarvis_ctx", default=None
)

# 当前执行的子 agent 名（None = Orchestrator 自己的工具调用）。由子 agent 装配层在进入
# 嵌套 run 时设置、结束时复位，供审计与调试日志标注"这条调用是哪个子 agent 发起的"。
# 它定义在工具层而不是 subagents 包里，避免 tools.context → subagents 的循环依赖。
CURRENT_SUBAGENT: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "jarvis_subagent", default=None
)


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
    if ctx.dry_run:  # 演练只执行内容可核验为只读的步骤
        return rehearsal_now()
    # 夜间窗口的本意是拦无人值守的写操作：声明 + 内容都只读的节点不在其列。
    # 风险等级由引擎按内容算出（`_exact`），自报 readonly 而内容是写操作的仍按夜间确认。
    if ctx.readonly_at_night and ctx.engine.risk_of(tool_call) == RiskLevel.readonly:
        return rehearsal_now()
    return None


async def guard(tool_call: dict[str, Any], summary: str) -> int | None:
    """权限求值；confirm 则挂起等待用户批准（异步队列语义）。

    返回审计行 id（无 Gateway 上下文时 None），供执行结果回填 audit_set_result。
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:  # 无 Gateway 上下文（如测试直跑）→ 收紧
        raise PermissionDenied("no gateway context")

    v: Verdict = ctx.engine.judge(
        tool_call, ctx.entrance, now=_judged_at(ctx, tool_call)
    )
    risk = ctx.engine.risk_of(tool_call)

    # 会话/运行级豁免：用户在确认弹窗点过「本次会话/运行允许」。destructive
    # always 是硬约束，豁免不越过（防止一次批准后 rm 类操作静默放行）。
    if v.decision == Decision.confirm and not ctx.engine.always_confirms(risk):
        from my_jarvis.gateway import allowlist

        src = allowlist.is_allowed(ctx.session_id, ctx.msg_id, tool_call)
        if src:
            v = Verdict(Decision.allow, f"{src}-allow", f"{src} allowlist hit")

    params = audit_params(tool_call)
    subagent = CURRENT_SUBAGENT.get()
    if subagent:
        params["subagent"] = subagent  # 审计里标明由哪个子 agent 发起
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

    # 调试模式：把判定轨迹推到对话里（排障用），非 reply 类型，前端弱化展示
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
        except Exception:  # 轨迹失败不影响主流程
            pass

    if v.decision == Decision.deny:
        raise PermissionDenied(f"denied by {v.matched_rule}")

    if v.decision == Decision.confirm:
        if ctx.send is None:
            # 没有确认通道（无人值守 / 直调测试）就没有批准者：按未批准处理，
            # 不建挂起项（建了也永远等不到决定，只会留一条 pending 垃圾）
            raise PermissionDenied(
                "需要确认，但本次运行没有确认通道（无人值守），按未批准处理"
            )
        timeout = ctx.confirm_timeout_min
        if ctx.engine.always_confirms(risk):
            # destructive 给更长的窗口：删库类的操作值得多想一会儿
            from my_jarvis.gateway.sysconfig import confirm_cfg

            configured = ctx.destructive_timeout_min
            if configured is None:
                configured = confirm_cfg().get("destructive_timeout_min")
            try:
                timeout = max(1, int(configured or timeout))
            except (TypeError, ValueError):
                pass  # 配置写坏了 → 沿用普通窗口
        action_id = ctx.store.add_pending(
            ctx.session_id,
            ctx.entrance,
            tool_call.get("tool", "unknown"),
            params,
            risk,
            summary,
            timeout,
        )
        # 登记 pending → (session, msg_id)，供「本次运行允许」定位运行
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
        # 等待批准（/api/confirm 会 set 对应 event）
        from .confirmbus import wait_approved

        approved = await wait_approved(action_id, timeout_min=timeout)
        allowlist.clear_pending(action_id)
        ctx.store.finish(action_id, approved)  # 状态机收尾：done / rejected
        if not approved:
            raise PermissionDenied("用户拒绝或确认超时")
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
