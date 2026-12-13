"""工作流运行器（兼容层）：v2 的 make_runner/WorkflowRunner API → ProcessEngine。

执行语义见 engine.py（节点图遍历：任务/排他网关/并行网关/人工任务）。
"""
from __future__ import annotations

from my_jarvis.workflow.engine import ProcessEngine, eval_condition, make_engine, render

WorkflowRunner = ProcessEngine


def workflow_entry_call(w) -> dict:
    """工作流入口权限调用；不传递或改变任何节点的独立判定。"""
    if not w.risk:
        return {
            "tool": "run_script", "kind": "script", "script_id": w.id,
            "workflow_id": w.id, "command": f"run_script {w.id}",
        }
    return {
        "tool": "run_workflow", "kind": "workflow", "script_id": w.id,
        "workflow_id": w.id, "risk": w.risk, "command": f"run_script {w.id}",
    }


def make_runner(store, send=None, entrance="web", on_failure="abort",
                confirm_timeout_min: int = 10, engine=None,
                destructive_timeout_min: int | None = None) -> ProcessEngine:
    return make_engine(store=store, send=send, entrance=entrance, engine=engine,
                       confirm_timeout_min=confirm_timeout_min, on_failure=on_failure,
                       destructive_timeout_min=destructive_timeout_min)


__all__ = [
    "WorkflowRunner", "make_runner", "make_engine", "render", "eval_condition",
    "workflow_entry_call",
]
