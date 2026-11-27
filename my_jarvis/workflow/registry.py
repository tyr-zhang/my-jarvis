"""工作流注册器：多步骤编排（inline 命令 / agent 步骤 / 条件 / 并行 / 确认闸门）。

manifest.steps 每步为以下之一：
- {"id", "inline": {type, script_text, risk}}            内联命令（确定性；单条固化命令即单步工作流）
- {"id", "agent": "<提示词>", "output": "<变量名>"}        agentic 步骤（LLM）
- {"id", "confirm": "<说明>"}                             人工闸门（确认队列）
- {"id", "if": "<条件>", "then": [...], "else": [...]}    条件分支
- {"id", "parallel": [...]}                               并行组
- {"id", "entry": "run.py"}                               legacy 单文件执行（JARVIS_PARAMS 注入）
技能（SKILL.md 方法论）不属于工作流步骤；旧 v2.0 exec 单动作 manifest 在加载时
自动合成为单步 inline 工作流。
触发器内聚于 manifest.on：{schedule, manual, agent, entrance}。
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from my_jarvis.skills.registry import EXEC_TYPES, RISK_LEVELS


def _wf_source_dirs() -> list[Path]:
    """工作流加载源：用户工作流目录 + legacy 脚本目录（v2.0 exec 单动作合成）。"""
    import my_jarvis.gateway.paths as paths
    builtin = Path(__file__).parent.parent.parent / "scripts"
    return [paths.WORKFLOWS_DIR, paths.SCRIPTS_DIR, builtin]


def _synthesize_single_action(m: dict, root: Path) -> dict | None:
    """v2.0 exec 单动作 manifest → 单步 inline 工作流 manifest（加载期合成，不改盘）。"""
    if m.get("steps"):
        return None
    ex = m.get("exec")
    if ex:
        m = {**m, "kind": "workflow", "steps": [{"id": "main", "inline": dict(ex)}]}
        return m
    if m.get("entry"):
        m = {**m, "kind": "workflow", "steps": [{"id": "main", "entry": m["entry"]}]}
        return m
    return None

ON_FAILURE = ("abort", "continue", "notify")


@dataclass
class WorkflowDef:
    manifest: dict[str, Any]
    root: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    @property
    def params(self) -> dict:
        return self.manifest.get("params", {})

    @property
    def steps(self) -> list:
        return self.manifest.get("steps") or []

    @property
    def kind(self) -> str:
        return "workflow"

    @property
    def on(self) -> dict:
        return self.manifest.get("on") or {}

    @property
    def on_failure(self) -> str:
        return self.manifest.get("on_failure", "abort")

    def is_active(self) -> bool:
        return self.manifest.get("status") == "active"

    def fill_defaults(self, given: dict) -> dict:
        merged = {}
        for name, spec in self.params.items():
            if name in given:
                merged[name] = given[name]
            elif "default" in spec:
                merged[name] = spec["default"]
        return merged

    def missing_required(self, given: dict) -> list[str]:
        return [n for n, s in self.params.items()
                if s.get("required") and n not in given and "default" not in s]


def load_workflows() -> list[WorkflowDef]:
    out, seen = [], set()
    for base in _wf_source_dirs():
        if not base.exists():
            continue
        for mf in sorted(base.glob("*/manifest.yaml")):
            try:
                m = yaml.safe_load(mf.read_text())
                if not m or m.get("id") in seen:
                    continue
                if not m.get("steps"):
                    m = _synthesize_single_action(m, mf.parent)
                    if m is None:
                        continue  # 无 steps 且非单动作（如已被 skills 目录吸收的文档形态）
                if m.get("kind") not in (None, "workflow"):
                    continue
                seen.add(m.get("id"))
                out.append(WorkflowDef(m, mf.parent))
            except Exception:
                continue
    return out


def get_workflow(wf_id: str) -> WorkflowDef | None:
    return next((w for w in load_workflows() if w.id == wf_id), None)


def _validate_step(st: dict, errs: list, path: str, seen_ids: set) -> None:
    if not isinstance(st, dict):
        errs.append(f"{path} 须为对象")
        return
    sid = st.get("id")
    if not sid or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", sid):
        errs.append(f"{path}.id 必填（字母数字下划线连字符）")
    elif sid in seen_ids:
        errs.append(f"{path}.id 重复: {sid}")
    else:
        seen_ids.add(sid)
    n_keys = sum(1 for k in ("agent", "confirm", "if", "parallel", "inline", "entry")
                 if k in st)
    if n_keys == 0:
        errs.append(f"{path} 须含 inline/agent/confirm/if/parallel/entry 之一")
    if n_keys > 1:
        errs.append(f"{path} 只能含一种动作（inline/agent/confirm/if/parallel/entry 互斥）")
    if "inline" in st:
        inline = st["inline"]
        if not isinstance(inline, dict) or inline.get("type") not in EXEC_TYPES:
            errs.append(f"{path}.inline.type 须为 {'/'.join(EXEC_TYPES)}")
        elif not inline.get("script_text"):
            errs.append(f"{path}.inline.script_text 必填")
        elif inline.get("risk") and inline.get("risk") not in RISK_LEVELS:
            errs.append(f"{path}.inline.risk 须为 {'/'.join(RISK_LEVELS)}")
    if "entry" in st and not re.fullmatch(r"[A-Za-z0-9_.-]+", str(st.get("entry", ""))):
        errs.append(f"{path}.entry 须为文件名")
    if "if" in st:
        if not st.get("if"):
            errs.append(f"{path}.if 条件必填")
        for i, sub in enumerate(st.get("then") or []):
            _validate_step(sub, errs, f"{path}.then[{i}]", seen_ids)
        for i, sub in enumerate(st.get("else") or []):
            _validate_step(sub, errs, f"{path}.else[{i}]", seen_ids)
    if "parallel" in st:
        if not st.get("parallel"):
            errs.append(f"{path}.parallel 须为非空数组")
        for i, sub in enumerate(st["parallel"]):
            _validate_step(sub, errs, f"{path}.parallel[{i}]", seen_ids)


def validate_workflow(data: dict) -> list[str]:
    errs = []
    if not data.get("description"):
        errs.append("description 必填")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        errs.append("steps 须为非空数组")
    else:
        _validate_step({"id": "__root__", "parallel": steps}, errs, "steps", set())
        errs = [e for e in errs if "__root__" not in e]  # 去掉占位根节点
    if data.get("on_failure") and data["on_failure"] not in ON_FAILURE:
        errs.append(f"on_failure 须为 {'/'.join(ON_FAILURE)}")
    on = data.get("on") or {}
    if on.get("schedule"):
        try:
            from apscheduler.triggers.cron import CronTrigger
            CronTrigger.from_crontab(on["schedule"])
        except Exception:
            errs.append(f"on.schedule 非法 cron: {on['schedule']}")
    for name, spec in (data.get("params") or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            errs.append(f"参数名 {name!r} 不合法")
    return errs


def write_workflow(wf_id: str, data: dict) -> WorkflowDef:
    import my_jarvis.gateway.paths as paths
    target = paths.WORKFLOWS_DIR / wf_id
    target.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": wf_id,
        "kind": "workflow",
        "version": int(data.get("version", 1)),
        "description": data.get("description", ""),
        "trigger_examples": data.get("trigger_examples") or [],
        "params": data.get("params") or {},
        "steps": data.get("steps") or [],
        "on": data.get("on") or {},
        "on_failure": data.get("on_failure", "abort"),
        "timeout": int(data.get("timeout", 1800)),
        "status": data.get("status", "candidate"),
        "created_from": data.get("created_from", "manual"),
    }
    (target / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
    return get_workflow(wf_id) or WorkflowDef(manifest, target)


def update_workflow(wf_id: str, data: dict) -> WorkflowDef | None:
    w = get_workflow(wf_id)
    if w is None:
        return None
    merged = {**w.manifest, **{k: v for k, v in data.items() if v is not None},
              "id": wf_id, "version": int(w.manifest.get("version", 1)) + 1}
    errs = validate_workflow(merged)
    if errs:
        raise ValueError("; ".join(errs))
    return write_workflow(wf_id, merged)


def delete_workflow(wf_id: str) -> bool:
    import shutil
    import my_jarvis.gateway.paths as paths
    w = get_workflow(wf_id)
    if w is None or w.root.parent not in (paths.WORKFLOWS_DIR, paths.SCRIPTS_DIR):
        return False
    shutil.rmtree(w.root)
    return True
