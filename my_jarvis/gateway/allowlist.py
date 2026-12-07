"""确认豁免缓存：「本次会话允许」/「本次运行允许」的免确认判定。

内存态，网关重启即失效——这正是语义本身（用户授予的是当下这次工作的信任，
不是持久规则；持久放行走「始终允许」→ permissions.auto.yaml）。

不越过硬约束：destructive 且 categories.destructive.always=true 的调用由
guard() 在咨询本模块之前拦下，这里不做重复判断。
"""
from __future__ import annotations

_SESSION_ALLOW: dict[str, set[str]] = {}
_RUN_ALLOW: set[tuple[str, str]] = set()
# action_id → (session_id, msg_id)：「本次运行允许」授予的是发起该 pending 的
# 那次 agent 运行；confirm 端点拿不到 msg_id，由 guard 建 pending 时登记
_PENDING_RUN: dict[str, tuple[str, str]] = {}
_MAX_SESSIONS = 512
_MAX_RUNS = 512


def fingerprint(tool_call: dict) -> str:
    """工具调用的放行指纹：同类调用共享一次批准。

    command 取首 token（批一次 `mv` → 本次会话所有 `mv ...` 放行）；
    shortcut/mcp/script 按 id；其余按工具名。
    """
    if tool_call.get("shortcut_id"):
        return f"shortcut:{tool_call['shortcut_id']}"
    if tool_call.get("mcp_server"):
        return f"mcp:{tool_call['mcp_server']}/{tool_call.get('mcp_tool') or '*'}"
    if tool_call.get("script_id"):
        return f"script:{tool_call['script_id']}"
    cmd = (tool_call.get("command") or "").strip()
    if cmd:
        return f"cmd:{cmd.split()[0]}"
    return f"tool:{tool_call.get('tool', 'unknown')}"


def grant_session(session_id: str, tool_call: dict) -> str:
    if len(_SESSION_ALLOW) >= _MAX_SESSIONS:
        # 插入序逐出最旧一半（豁免缓存不该无界增长）
        for sid in list(_SESSION_ALLOW)[: _MAX_SESSIONS // 2]:
            _SESSION_ALLOW.pop(sid, None)
    fp = fingerprint(tool_call)
    _SESSION_ALLOW.setdefault(session_id, set()).add(fp)
    return fp


def register_pending(action_id: str, session_id: str, msg_id: str) -> None:
    if len(_PENDING_RUN) >= _MAX_RUNS:      # 没有等待者接手的登记（如流程 human 节点）不留垃圾
        for key in list(_PENDING_RUN)[: _MAX_RUNS // 2]:
            _PENDING_RUN.pop(key, None)
    _PENDING_RUN[action_id] = (session_id, msg_id or "")


def clear_pending(action_id: str) -> None:
    _PENDING_RUN.pop(action_id, None)


def grant_run(action_id: str) -> bool:
    """「本次运行允许」：按 pending 登记的运行标识授予。返回是否成功定位到运行。"""
    key = _PENDING_RUN.get(action_id)
    if key is None:
        return False
    if len(_RUN_ALLOW) >= _MAX_RUNS:
        for old in list(_RUN_ALLOW)[: _MAX_RUNS // 2]:
            _RUN_ALLOW.discard(old)
    _RUN_ALLOW.add(key)
    return True


def finish_run(session_id: str, msg_id: str) -> None:
    """一次 agent 运行结束：撤销它的「本次运行允许」——豁免只属于这次运行。"""
    if msg_id:
        _RUN_ALLOW.discard((session_id, msg_id))


def is_allowed(session_id: str, msg_id: str, tool_call: dict) -> str:
    """命中豁免返回来源（"session" | "run"），否则空串。"""
    if fingerprint(tool_call) in _SESSION_ALLOW.get(session_id, ()):
        return "session"
    if (session_id, msg_id or "") in _RUN_ALLOW:
        return "run"
    return ""


def reset() -> None:
    """测试用：清空全部豁免状态。"""
    _SESSION_ALLOW.clear()
    _RUN_ALLOW.clear()
    _PENDING_RUN.clear()
