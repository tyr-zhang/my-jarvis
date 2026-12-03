"""快捷指令执行：guard（权限 + 确认 + 审计）→ run_spec → 结果回填。

参数传递：
- 文本类（shell / applescript / jxa）：脚本文本按 {{params.x}} 插值后执行
- 文件类（python / playwright）：JARVIS_PARAMS 环境变量传 JSON（脚本用
  PARAMS 字典读）；**同时**支持 {{params.x}} 占位——录制清洗（secrets.scrub）
  产出的就是这种占位符。有占位替换时把渲染结果写临时文件执行（含参数值的
  脚本不落指令目录，跑完即删），无替换则直接执行原文件。

`run_spec` 不转发 ExecSpec.env，故文件类沿用工作流 entry 节点的做法：
把环境变量前缀拼进 shell 命令（engine.py 同款，平台方言见 file_run_command）。
"""
from __future__ import annotations
import os
import tempfile
from pathlib import Path

from my_jarvis.shortcuts.registry import ShortcutDef
from my_jarvis.tools.base import ExecSpec, file_run_command
from my_jarvis.workflow.engine import render

_FILE_KINDS = ("python", "playwright")


def prepared_spec(sc: ShortcutDef, params: dict) -> tuple[ExecSpec, str | None]:
    """构造执行 spec。返回 (spec, 待清理临时文件路径或 None)。

    文件类脚本的 {{params.x}} 渲染与临时文件语义见模块 docstring。
    """
    kind = sc.script_kind
    variables = {f"params.{k}": v for k, v in params.items()}
    if kind not in _FILE_KINDS:
        return ExecSpec(kind=kind, script_text=render(sc.script_text(), variables),
                        timeout=sc.timeout), None
    text = sc.script_text()
    rendered = render(text, variables)
    path = sc.script_path
    tmp: str | None = None
    if rendered != text:
        fd, tmp = tempfile.mkstemp(suffix=path.suffix, prefix="jarvis-run-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(rendered)
        path = Path(tmp)
    return ExecSpec(kind="shell", script_text=file_run_command(path, params),
                    timeout=sc.timeout), tmp


def cleanup_prepared(tmp: str | None) -> None:
    if tmp:
        try:
            os.unlink(tmp)
        except OSError:
            pass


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
    spec, tmp = prepared_spec(sc, given)
    try:
        result = await exec_guarded(
            tool_call_for(sc, given),
            f"执行快捷指令《{sc.name}》（{sc.description}）",
            spec)
    finally:
        cleanup_prepared(tmp)
    return {"ok": result.ok, "output": result.brief(limit=4000),
            "exit_code": result.exit_code, "duration_ms": result.duration_ms}
