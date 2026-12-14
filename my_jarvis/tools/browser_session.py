"""结构化浏览器会话工具：agent-browser 接续登录快捷指令的会话。"""

from __future__ import annotations

import json

from agents import function_tool

from my_jarvis.tools.base import ExecSpec
from my_jarvis.tools.context import PermissionDenied, exec_guarded

_READ_COMMANDS = {"snapshot", "get", "wait"}
_WRITE_COMMANDS = {"click", "fill", "press", "scroll", "tab", "close"}
_NAV_COMMANDS = {"open", "reload", "back", "forward"}
_ALLOWED = _READ_COMMANDS | _WRITE_COMMANDS | _NAV_COMMANDS | {"screenshot"}


def _risk(command: str, args: list[str]) -> str:
    if command in _WRITE_COMMANDS:
        return "write"
    if command in _NAV_COMMANDS:
        return "network"
    if command == "screenshot" and args:
        return "write"
    return "readonly"


async def _browser_session_impl(
    session: str, command: str, args_json: str = "[]"
) -> str:
    """在已声明的命名浏览器会话中执行 agent-browser 命令。

    session: 快捷指令 manifest 的 browser.session，例如 ceb-portal
    command: open | snapshot | get | click | fill | press | scroll |
             screenshot | wait | reload | back | forward | tab | close
    args_json: agent-browser 命令参数数组。open 必须提供 URL；
              eval/auth/connect/set/download 不允许。
    """
    from my_jarvis.browser_sessions import (
        BrowserSessionError,
        acquire_session,
        command_lock,
        load_session,
        release_session,
        url_allowed,
    )
    from my_jarvis.tools.shell import denial_text

    try:
        args = json.loads(args_json or "[]")
    except json.JSONDecodeError as e:
        return f"args_json 解析失败: {e}"
    if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
        return "args_json 必须是字符串数组"
    if command not in _ALLOWED:
        return f"browser_session 不允许命令 {command}；eval/auth/connect/set/download 请改用受控快捷指令"
    if command == "close" and args:
        return "close 不接受额外参数"
    if command == "open" and len(args) != 1:
        return "open 必须且只能提供一个 URL"
    try:
        config = load_session(session)
    except BrowserSessionError as e:
        return str(e)
    if command == "open" and not url_allowed(config, args[0]):
        return f"URL 不在会话 {session} 的 allow_domains 白名单内"
    try:
        acquire_session(config, "agent-browser")
    except BrowserSessionError as e:
        return str(e)

    import shutil

    binary = shutil.which("agent-browser")
    if not binary:
        release_session(config.name, "agent-browser")
        return "agent-browser CLI 未安装"
    argv = [
        binary,
        "--session",
        config.name,
        "--profile",
        str(config.profile),
        command,
        *args,
    ]
    spec = ExecSpec(
        kind="argv",
        script_text="",
        argv=argv,
        timeout=120,
        env={"AGENT_BROWSER_IDLE_TIMEOUT_MS": str(config.idle_timeout_sec * 1000)},
    )
    risk = _risk(command, args)
    tool_call = {
        "tool": "browser_session",
        "kind": "command",
        "command": f"agent-browser {command} [{session}]",
        "risk": risk,
        "browser_session": config.name,
    }
    try:
        async with command_lock(config.name):
            result = await exec_guarded(
                tool_call,
                f"浏览器会话 {session}: {command} {' '.join(args)[:160]}",
                spec,
            )
    except PermissionDenied as e:
        release_session(config.name, "agent-browser")
        return denial_text(e)
    except Exception:
        release_session(config.name, "agent-browser")
        raise
    if command == "close":
        release_session(config.name, "agent-browser")
    return json.dumps(
        {
            "ok": result.ok,
            "session": config.name,
            "command": command,
            "exit_code": result.exit_code,
            "output": result.brief(limit=12000),
        },
        ensure_ascii=False,
    )


browser_session = function_tool(_browser_session_impl, name_override="browser_session")
