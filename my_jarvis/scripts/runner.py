"""脚本执行器：合成单节点工作流交给引擎 runner。

复用引擎的权限判定（节点 risk = permissions.category）、审计与参数校验；
entry 文件的执行面限定在脚本目录内（_entry_path 同源逻辑）。
脚本不再持久注册为工作流——这里每次执行时在内存里合成，跑完即弃。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from my_jarvis.scripts.registry import ScriptDef


async def arun_script_def(s: ScriptDef, params: dict | None = None) -> dict:
    """执行一个脚本，返回 {ok, output, status}。"""
    from my_jarvis.tools.context import CURRENT_CTX
    from my_jarvis.workflow.registry import WorkflowDef
    from my_jarvis.workflow.runner import make_runner

    manifest = {**s.manifest, "kind": "workflow", "nodes": s.nodes,
                "start": "start", "status": s.status}
    wf = WorkflowDef(manifest, s.root)
    ctx = CURRENT_CTX.get()
    runner = make_runner(
        store=ctx.store if ctx else None, send=ctx.send if ctx else None,
        entrance=ctx.entrance.value if ctx else "web", on_failure="abort",
        engine=ctx.engine if ctx else None,
        confirm_timeout_min=ctx.confirm_timeout_min if ctx else 10)
    record = await runner.run(wf, s.fill_defaults(params or {}), "full")
    ok = record.get("status") in ("succeeded", "completed_with_errors")
    lines = [f"脚本 {s.id} 运行 {record.get('status')}："]
    for st in record.get("steps") or []:
        icon = {"ok": "✔", "failed": "✘", "skipped": "⏭"}.get(st.get("status"), "?")
        lines.append(f"{icon} {st.get('id')}: {(st.get('output') or '')[:600]}")
    if record.get("error"):
        lines.append(f"中止: {record['error']}")
    return {"ok": ok, "output": "\n".join(lines), "status": record.get("status")}
