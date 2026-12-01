"""快捷指令工具（主 agent）：按 id 执行一条已注册的快捷指令。

与 run_script（工作流）并列：run_shortcut 是单脚本一步到位，
查表在调用时进行，故无需随注册变化重建工具。
"""
from __future__ import annotations
import json

from agents import function_tool


async def _run_shortcut_impl(shortcut_id: str, params_json: str = "{}") -> str:
    """执行一条已注册的快捷指令（单脚本固化操作）。

    shortcut_id: 快捷指令 id（见系统提示词中的清单）
    params_json: 参数 JSON 字符串，如 {"keep_days": 7}
    """
    from my_jarvis.shortcuts.registry import get_shortcut
    from my_jarvis.shortcuts.runner import run_shortcut_def
    from my_jarvis.tools.context import PermissionDenied

    sc = get_shortcut(shortcut_id)
    if sc is None:
        return f"快捷指令 {shortcut_id} 不存在"
    if not sc.is_active():
        return f"快捷指令 {shortcut_id} 已禁用"
    try:
        given = json.loads(params_json or "{}")
    except json.JSONDecodeError as e:
        return f"params_json 解析失败: {e}"
    if not isinstance(given, dict):
        return "params_json 须为 JSON 对象"

    missing = sc.missing_required(given)
    if missing:
        return f"缺少必填参数: {', '.join(missing)}（请向用户询问后补充）"
    try:
        res = await run_shortcut_def(sc, given)
    except PermissionDenied as e:
        return f"权限系统拒绝执行《{sc.name}》：{e}"
    head = "✔" if res["ok"] else "✘"
    return f"{head} 快捷指令《{sc.name}》\n{res['output']}"


# function_tool 包装（agent 调用面）；实现体供测试直调。
# name_override 必须与提示词里写的工具名一致，否则模型照提示词调会找不到工具。
run_shortcut = function_tool(_run_shortcut_impl, name_override="run_shortcut")
