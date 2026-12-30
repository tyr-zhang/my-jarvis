"""shell 工具（shell_agent）：命令执行 + 文件操作。"""
from __future__ import annotations

from agents import function_tool

from my_jarvis.tools.base import ExecResult, ExecSpec
from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, exec_guarded

MAX_TIMEOUT = 600


def denial_text(err: Exception) -> str:
    """权限拒绝回传给模型的文案：说明原因并明确不许绕过。

    SDK 默认只回 "An error occurred while running the tool."，模型既不知道被拒
    也不知道原因，容易换个工具再试一遍。
    """
    return (f"[权限系统拒绝，命令未执行] {err}。请把原因如实告诉用户；"
            "不要改写命令、换工具或换路径再试。")


async def run_guarded(command: str, timeout: int = 60) -> ExecResult:
    """run_command 的执行体（工具与调试端点共用）：判定 → 执行 → 回填审计。"""
    try:
        seconds = max(1, min(int(timeout or 60), MAX_TIMEOUT))
    except (TypeError, ValueError):
        seconds = 60
    return await exec_guarded(
        {"tool": "run_command", "kind": "command", "command": command},
        f"将执行命令: {command}",
        ExecSpec(kind="shell", script_text=command, timeout=seconds))


async def _run_command_impl(command: str, timeout: int = 60) -> str:
    """执行一条 shell 命令并返回结果。用于命令执行与文件管理类任务。

    command: 要执行的 shell 命令（macOS 为 zsh，Windows 为 PowerShell）
    timeout: 超时秒数（1–600），默认 60
    """
    command = str(command or "")
    if not command.strip():
        return "命令为空，未执行。"
    try:
        result = await run_guarded(command, timeout)
    except PermissionDenied as e:
        return denial_text(e)
    from my_jarvis.tools.offload import offload_if_large

    return offload_if_large(result.brief(), label="shell")


run_command = function_tool(_run_command_impl, name_override="run_command")


@function_tool
async def make_candidate(description: str, command: str) -> str:
    """将一次成功的命令操作沉淀为候选脚本模板（无执行权限，待人工在 Web 管理台审核转正）。

    description: 脚本用途描述（给用户审核与后续意图匹配用）
    command: 成功执行过的命令
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    from my_jarvis.assets.service import candidate_workspace
    workspace_id = candidate_workspace(ctx)
    if not workspace_id:
        return "当前执行上下文不属于有效工作区，未创建候选；请在工作区会话中提炼"
    ctx.store.add_candidate("run_command", command, description, workspace_id)
    return "已沉淀为候选模板，等待人工审核转正"
