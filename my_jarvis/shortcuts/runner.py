"""快捷指令执行：guard（权限 + 确认 + 审计）→ run_spec → 结果回填。

参数传递分两路：
- 文本类（shell / applescript / jxa）：脚本文本按 {{params.x}} 插值后执行
- 文件类（python / playwright）：脚本文件原样执行，参数经 JARVIS_PARAMS
  环境变量以 JSON 传入（不把参数拼进源码，避免注入）

`run_spec` 不转发 ExecSpec.env，故文件类沿用工作流 entry 节点的做法：
把环境变量前缀拼进 shell 命令（engine.py 同款）。
"""
from __future__ import annotations
import json
import shlex

from my_jarvis.shortcuts.registry import ShortcutDef
from my_jarvis.tools.base import ExecSpec
from my_jarvis.workflow.engine import render

_FILE_KINDS = ("python", "playwright")


def _spec_for(sc: ShortcutDef, params: dict) -> ExecSpec:
    kind = sc.script_kind
    if kind in _FILE_KINDS:
        path = sc.script_path
        env = f"JARVIS_PARAMS={shlex.quote(json.dumps(params, ensure_ascii=False))} "
        runner = f'python3 {shlex.quote(str(path))}' if path.suffix == ".py" else f'bash {shlex.quote(str(path))}'
        return ExecSpec(kind="shell", script_text=env + runner, timeout=sc.timeout)
    text = render(sc.script_text(), {f"params.{k}": v for k, v in params.items()})
    return ExecSpec(kind=kind, script_text=text, timeout=sc.timeout)


def tool_call_for(sc: ShortcutDef, params: dict) -> dict:
    """权限引擎入参。

    command 固定为调用式（可被 command 规则稳定命中），shortcut_id 供
    type=shortcut 规则精确匹配。**不带脚本正文**：风险等级由 manifest 显式给出，
    分类用不到正文，而审计表会长期保留——脚本里万一写了密钥不该跟着进库。
    """
    return {
        "tool": "run_shortcut",
        "kind": "shortcut",
        "shortcut_id": sc.id,
        "command": f"run_shortcut {sc.id}",
        "risk": sc.risk,
    }


async def run_shortcut_def(sc: ShortcutDef, params: dict | None = None,
                           dry: bool = False) -> dict:
    """执行一条快捷指令。返回 {ok, output, exit_code, duration_ms}。

    dry=True 时只放行 readonly（与工作流演练语义一致）。
    """
    given = sc.fill_defaults(params or {})
    missing = sc.missing_required(params or {})
    if missing:
        return {"ok": False, "output": f"缺少必填参数: {', '.join(missing)}",
                "exit_code": -1, "duration_ms": 0}
    if dry and sc.risk != "readonly":
        return {"ok": True, "output": f"[演练跳过 risk={sc.risk}] {sc.id}",
                "exit_code": 0, "duration_ms": 0}

    from my_jarvis.tools.context import exec_guarded
    result = await exec_guarded(
        tool_call_for(sc, given),
        f"执行快捷指令《{sc.name}》（{sc.description}）",
        _spec_for(sc, given))
    return {"ok": result.ok, "output": result.brief(limit=4000),
            "exit_code": result.exit_code, "duration_ms": result.duration_ms}
