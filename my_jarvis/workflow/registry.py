"""工作流注册器：流程定义（JBPM 风格 nodes + 连线）的加载、校验、落盘。

manifest 结构：
  id / version / description / params
  nodes: [ {id, type, ...}, ... ]        # 节点（graph.NODE_TYPES）
  start: <node id>                       # 缺省取 type=start 的节点
  on_failure: abort|continue|notify
  on: {schedule, entrance}               # 定时触发器（同步到 scheduler）
  status: candidate|active|disabled

旧 v2 的 steps[] 在加载时经 graph.normalize_manifest 自动转换为等价节点图。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from my_jarvis.workflow.graph import (
    RISK_LEVELS,
    normalize_manifest,
    validate_process,
)

ON_FAILURE = ("abort", "continue", "notify")

# 与 gateway 的 _valid_flow_id 同一规则（id 与技能共用路由命名空间）
_WF_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{2,63}")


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
    def nodes(self) -> list:
        return self.manifest.get("nodes") or []

    @property
    def steps(self) -> list:
        return self.manifest.get("nodes") or self.manifest.get("steps") or []

    @property
    def kind(self) -> str:
        return "workflow"

    @property
    def on(self) -> dict:
        return self.manifest.get("on") or {}

    @property
    def on_failure(self) -> str:
        return self.manifest.get("on_failure", "abort")

    @property
    def risk(self) -> str:
        """显式入口风险级；空串表示旧版工作流，保持原入口行为。"""
        value = self.manifest.get("risk")
        if value in RISK_LEVELS:
            return str(value)
        return "write" if value else ""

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


def _wf_source_dirs() -> list[Path]:
    """工作流加载来源：只有用户工作流目录。

    v2.2 起脚本不再注册为工作流——脚本走 my_jarvis.scripts 注册器
    （用户配置目录 + 随包内置库），工作流经 script 节点 kind=builtin
    直接调用脚本文件。
    """
    import my_jarvis.gateway.paths as paths
    return [paths.WORKFLOWS_DIR]


def builtin_scripts_root() -> Path:
    """随包内置脚本库（repo scripts/）：单动作脚本（manifest + entry）与
    script 节点 kind=builtin 的统一执行面。"""
    return Path(__file__).parent.parent.parent / "scripts"


def builtin_scripts_catalog() -> list[dict]:
    """内置脚本清单（供 NL 流程设计器等引用）：id / 相对脚本路径 / 一句话说明。"""
    root = builtin_scripts_root()
    if not root.exists():
        return []
    out: list[dict] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        item = _builtin_catalog_entry(d)
        if item:
            out.append(item)
    return out


def _builtin_catalog_entry(d: Path) -> dict | None:
    mf = d / "manifest.yaml"
    if not mf.is_file():
        return None
    try:
        m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    entry = str(m.get("entry") or "")
    if not entry or not (d / entry).is_file():
        return None
    return {"id": str(m.get("id") or d.name),
            "path": f"{d.name}/{entry}",
            "description": str(m.get("description") or "")}


def _synthesize_single_action(m: dict) -> dict | None:
    """v2.0 exec 单动作 / v1.1 entry manifest → 单节点流程。"""
    if m.get("nodes") or m.get("steps"):
        return None
    ex = m.get("exec")
    if ex:
        script = {**{"kind": "shell", "risk": "write"}, **ex}
        if "script_text" in script:
            script["text"] = script.pop("script_text")
        return {**m, "kind": "workflow", "nodes": [
            {"id": "start", "type": "start", "next": "main"},
            {"id": "main", "type": "script", "script": script, "next": "end"},
            {"id": "end", "type": "end"}], "start": "start"}
    if m.get("entry"):
        risk = str(m.get("risk") or (m.get("permissions") or {}).get("category")
                   or "write")
        return {**m, "kind": "workflow", "nodes": [
            {"id": "start", "type": "start", "next": "main"},
            {"id": "main", "type": "script", "next": "end", "script": {
                "kind": "entry", "risk": risk if risk in RISK_LEVELS else "write",
                "text": m["entry"]}},
            {"id": "end", "type": "end"}], "start": "start"}
    return None


def load_workflows() -> list[WorkflowDef]:
    out, seen = [], set()
    for base in _wf_source_dirs():
        if not base.exists():
            continue
        for mf in sorted(base.glob("*/manifest.yaml")):
            try:
                m = yaml.safe_load(mf.read_text(encoding="utf-8"))
                if not m or m.get("id") in seen:
                    continue
                if not (m.get("nodes") or m.get("steps")):
                    m = _synthesize_single_action(m)
                    if m is None:
                        continue
                if m.get("kind") not in (None, "workflow"):
                    continue
                seen.add(m.get("id"))
                out.append(WorkflowDef(normalize_manifest(m), mf.parent))
            except Exception:
                continue
    return out


def get_workflow(wf_id: str) -> WorkflowDef | None:
    return next((w for w in load_workflows() if w.id == wf_id), None)


_STEP_ACTIONS = ("inline", "agent", "confirm", "if", "parallel", "entry", "builtin")


def validate_workflow(data: dict) -> list[str]:
    if not data.get("nodes") and data.get("steps"):
        bad = [st for st in data["steps"]
               if not isinstance(st, dict)
               or not any(k in st for k in _STEP_ACTIONS)]
        if bad:
            return [f"未知步骤动作（支持 {'/'.join(_STEP_ACTIONS)}）: {bad[0]!r}"[:200]]
        data = normalize_manifest(data)
    errs = validate_process(data)
    if data.get("on_failure") and data["on_failure"] not in ON_FAILURE:
        errs.append(f"on_failure 须为 {'/'.join(ON_FAILURE)}")
    if data.get("risk") and data["risk"] not in RISK_LEVELS:
        errs.append(f"risk 须为 {'/'.join(RISK_LEVELS)}")
    on = data.get("on") or {}
    if on.get("schedule"):
        try:
            from apscheduler.triggers.cron import CronTrigger
            CronTrigger.from_crontab(on["schedule"])
        except Exception:
            errs.append(f"on.schedule 非法 cron: {on['schedule']}")
    return errs


def write_workflow(wf_id: str, data: dict) -> WorkflowDef:
    import my_jarvis.gateway.paths as paths
    if not data.get("nodes") and data.get("steps"):
        data = {**data, **normalize_manifest(data)}
    target = paths.WORKFLOWS_DIR / wf_id
    target.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": wf_id,
        "kind": "workflow",
        "version": int(data.get("version", 1)),
        "description": data.get("description", ""),
        "params": data.get("params") or {},
        "nodes": data.get("nodes") or [],
        "start": data.get("start") or "start",
        "on": data.get("on") or {},
        "on_failure": data.get("on_failure", "abort"),
        "timeout": int(data.get("timeout", 1800)),
        "status": data.get("status", "candidate"),
        "created_from": data.get("created_from", "manual"),
    }
    if data.get("risk"):
        manifest["risk"] = data["risk"]
    (target / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return get_workflow(wf_id) or WorkflowDef(manifest, target)


def update_workflow(wf_id: str, data: dict) -> WorkflowDef | None:
    w = get_workflow(wf_id)
    if w is None:
        return None
    merged = {**w.manifest, **{k: v for k, v in data.items() if v is not None},
              "id": wf_id, "version": int(w.manifest.get("version", 1)) + 1}
    merged.pop("steps", None)
    errs = validate_workflow(merged)
    if errs:
        raise ValueError("; ".join(errs))
    return write_workflow(wf_id, merged)


def rename_workflow(old_id: str, new_id: str) -> WorkflowDef | None:
    """重命名用户工作流（改 id = 目录名）：校验查重 → 迁移目录 → 改 manifest id。

    运行历史仍挂在旧 id 下（审计口径不变）；定时任务由调用方随后
    sync_workflow_triggers 自愈（wf:<旧> 任务删除、wf:<新> 按 manifest 重建）。
    返回新 WorkflowDef；找不到/不可重命名返回 None，校验失败抛 ValueError。
    """
    import shutil

    from my_jarvis.gateway import paths

    new_id = str(new_id or "").strip()
    if not _WF_ID_RE.match(new_id):
        raise ValueError("新 id 须为 3-64 位小写字母/数字/连字符/下划线，字母或数字开头")
    w = get_workflow(old_id)
    if w is None or w.root.parent != paths.WORKFLOWS_DIR:
        return None
    if new_id == old_id:
        return w
    if get_workflow(new_id) is not None:
        raise ValueError(f"工作流 {new_id} 已存在")
    from my_jarvis.skills.registry import get_skill
    if get_skill(new_id) is not None:
        raise ValueError(f"id {new_id} 与技能撞名（共用路由命名空间）")
    new_root = paths.WORKFLOWS_DIR / new_id
    shutil.move(str(w.root), str(new_root))
    mf = new_root / "manifest.yaml"
    m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    m["id"] = new_id
    mf.write_text(
        yaml.safe_dump(m, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return get_workflow(new_id)


def delete_workflow(wf_id: str) -> bool:
    import shutil

    import my_jarvis.gateway.paths as paths
    w = get_workflow(wf_id)
    if w is None or w.root.parent != paths.WORKFLOWS_DIR:
        return False
    shutil.rmtree(w.root)
    return True


WORKFLOW_EXPORT_FORMAT = "jarvis-workflows"
WORKFLOW_EXPORT_VERSION = 1


def export_workflows(ids: list[str] | None = None) -> dict:
    """导出为可搬运的 JSON 载荷（ids=None 全量；否则只导指定 id）。

    每条 = 规整后的 manifest 全字段（旧 steps[] 已转 nodes，脚本内联在
    node.script.text 里）。内置（随包 scripts/）工作流一并导出，导入端
    写入用户目录成为用户副本。
    """
    items = load_workflows()
    if ids is not None:
        wanted = {str(i) for i in ids}
        items = [w for w in items if w.id in wanted]
    return {
        "format": WORKFLOW_EXPORT_FORMAT,
        "version": WORKFLOW_EXPORT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "workflows": [dict(w.manifest) for w in items],
    }


def import_workflows(items: list, mode: str = "skip") -> dict:
    """把导出载荷里的条目写入用户目录（write_workflow 只落 WORKFLOWS_DIR）。

    mode: skip——同 id 已存在则跳过；overwrite——覆盖。逐条校验
    （validate_workflow），单条失败不阻断其余；id 与已有技能冲突的条目
    单独报失败（流程与技能共用路由命名空间）。含 on.schedule 的 active
    流程导入后需 sync_workflow_triggers 才会真正挂上定时（API 层负责）。
    """
    if mode not in ("skip", "overwrite"):
        raise ValueError("mode 须为 skip/overwrite")
    created: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []
    failed: list[dict] = []
    for raw in items:
        if not isinstance(raw, dict):
            failed.append({"id": "", "error": "条目须为对象"})
            continue
        data = dict(raw)
        wf_id = str(data.get("id") or "")
        if not _WF_ID_RE.fullmatch(wf_id or ""):
            failed.append({"id": wf_id,
                           "error": "id 须为 3-64 位小写字母/数字/连字符/下划线"})
            continue
        try:
            errs = validate_workflow(data)
            if errs:
                failed.append({"id": wf_id, "error": "; ".join(errs)})
                continue
            if data.get("status") not in (None, "candidate", "active", "disabled"):
                failed.append({"id": wf_id, "error": f"status 非法: {data['status']}"})
                continue
            from my_jarvis.skills.registry import get_skill
            if get_skill(wf_id) is not None:
                failed.append({"id": wf_id, "error": f"id 与已有技能冲突: {wf_id}"})
                continue
            exists = get_workflow(wf_id) is not None
            if exists and mode == "skip":
                skipped.append(wf_id)
                continue
            write_workflow(wf_id, data)
            (updated if exists else created).append(wf_id)
        except Exception as e:  # noqa: BLE001
            failed.append({"id": wf_id, "error": str(e)})
    return {"created": created, "updated": updated,
            "skipped": skipped, "failed": failed}
