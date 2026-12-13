"""脚本注册器：独立于工作流的单动作脚本（manifest.yaml + entry 本体）。

v2.2 起**脚本不再注册为工作流**：
- 工作流经 script 节点（kind=builtin）直接调用脚本文件（引擎按
  用户配置目录 → 随包内置库 顺序解析，同相对路径用户覆盖内置）
- agent 经 run_script 工具直接执行脚本（合成单节点工作流过引擎，
  复用权限判定/审计/参数校验，但不再占用工作流注册表）
- 脚本清单独立维护（/api/scripts、提示词「脚本」一节、脚本库分组）

加载来源（同 id 用户覆盖内置，与快捷指令同策略）：
  ~/.my-jarvis/scripts/     用户配置目录（自建脚本、被禁用内置的用户副本）
  <repo>/scripts/           随包内置库

manifest 结构（entry 型单动作脚本）：
  id / version / description / trigger_examples / params
  permissions: {category: readonly|write|...}   # 节点风险声明来源
  timeout / entry / status: active|disabled / created_from
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from agents import function_tool

from my_jarvis.workflow.registry import (
    WorkflowDef,
    builtin_scripts_root,
    delete_workflow,
    write_workflow,
)

__all__ = ["ScriptDef", "load_scripts", "get_script", "set_script_status",
           "delete_script", "match_script", "build_script_tools",
           "promote_candidate", "candidate_from_session", "run_script_def",
           "delete_sop"]

_SCRIPT_KINDS = ("readonly", "write", "destructive", "network")


@dataclass
class ScriptDef:
    manifest: dict[str, Any]
    root: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def kind(self) -> str:
        return "script"

    @property
    def description(self) -> str:
        return self.manifest.get("description") or ""

    @property
    def trigger_examples(self) -> list:
        return self.manifest.get("trigger_examples") or []

    @property
    def params(self) -> dict:
        return self.manifest.get("params") or {}

    @property
    def risk(self) -> str:
        cat = str((self.manifest.get("permissions") or {}).get("category") or "write")
        return cat if cat in _SCRIPT_KINDS else "write"

    @property
    def timeout(self) -> int:
        return int(self.manifest.get("timeout") or 120)

    @property
    def status(self) -> str:
        return self.manifest.get("status", "active")

    @property
    def entry(self) -> str:
        return str(self.manifest.get("entry") or "")

    @property
    def entry_path(self) -> Path | None:
        """entry 本体：必须位于脚本目录内（manifest 可手改，防 ../ 逃逸）。"""
        entry = self.entry
        if not entry:
            return None
        try:
            path = (self.root / entry).resolve()
        except OSError:
            return None
        return path if path.is_relative_to(self.root.resolve()) and path.is_file() else None

    def is_active(self) -> bool:
        return self.status == "active"

    def fill_defaults(self, given: dict) -> dict:
        merged = {}
        for name, spec in self.params.items():
            if name in given:
                merged[name] = given[name]
            elif isinstance(spec, dict) and "default" in spec:
                merged[name] = spec["default"]
        return merged

    def missing_required(self, given: dict) -> list[str]:
        return [n for n, s in self.params.items()
                if isinstance(s, dict) and s.get("required")
                and n not in given and "default" not in s]

    # ── 展示兼容（_flow_brief / UI 卡片按工作流形态渲染） ──

    @property
    def nodes(self) -> list:
        """展示/执行共用的合成单节点图（与 _synthesize_single_action 同构）。"""
        return [
            {"id": "start", "type": "start", "next": "main"},
            {"id": "main", "type": "script", "next": "end", "script": {
                "kind": "entry", "risk": self.risk, "text": self.entry}},
            {"id": "end", "type": "end"},
        ]

    @property
    def steps(self) -> list:
        return self.nodes

    @property
    def on(self) -> dict:
        return {}

    @property
    def on_failure(self) -> str:
        return "abort"


def script_source_dirs() -> list[Path]:
    """加载来源：用户配置目录优先（同 id 覆盖），内置库兜底。"""
    from my_jarvis.gateway import paths
    return [paths.SCRIPTS_DIR, builtin_scripts_root()]


def _script_from_dir(root: Path) -> ScriptDef | None:
    mf = root / "manifest.yaml"
    if not mf.is_file():
        return None
    try:
        m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(m, dict) or m.get("kind") not in (None, "script", "workflow"):
        return None
    m.setdefault("id", root.name)
    m.setdefault("kind", "script")
    return ScriptDef(manifest=m, root=root)


def load_scripts() -> list[ScriptDef]:
    """加载全部脚本：用户配置目录同 id 覆盖内置（每个 id 只出现一次）。"""
    out: list[ScriptDef] = []
    seen: set[str] = set()
    for base in script_source_dirs():
        if not base.exists():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            s = _script_from_dir(d)
            if s and s.id not in seen:
                seen.add(s.id)
                out.append(s)
    return out


def get_script(script_id: str) -> ScriptDef | None:
    return next((s for s in load_scripts() if s.id == script_id), None)


def set_script_status(script_id: str, status: str) -> ScriptDef | None:
    """启用/禁用脚本：用户配置目录直接改 manifest；内置则拷贝用户副本再改。"""
    if status not in ("active", "disabled"):
        raise ValueError(f"invalid status: {status}")
    import shutil

    from my_jarvis.gateway import paths

    s = get_script(script_id)
    if s is None:
        return None
    if s.root.parent != paths.SCRIPTS_DIR:
        target = paths.SCRIPTS_DIR / script_id
        target.mkdir(parents=True, exist_ok=True)
        for f in s.root.iterdir():
            if f.is_file():
                shutil.copy2(f, target / f.name)
        s = _script_from_dir(target) or s
    merged = {**s.manifest, "status": status}
    (s.root / "manifest.yaml").write_text(
        yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return get_script(script_id)


def delete_script(script_id: str) -> bool:
    """删除用户配置目录下的脚本（内置不可删，只能禁用）。"""
    import shutil

    from my_jarvis.gateway import paths

    s = get_script(script_id)
    if s is None or s.root.parent != paths.SCRIPTS_DIR:
        return False
    shutil.rmtree(s.root)
    return True


def delete_sop(script_id: str) -> bool:
    """兼容别名：删除用户目录工作流（内置不可删，只能禁用）。"""
    return delete_workflow(script_id)


def match_script(text: str, scripts: list) -> ScriptDef | None:
    """命中优先：description + trigger_examples 关键词粗匹配。"""
    best, best_score = None, 0
    for s in scripts:
        if not s.is_active():
            continue
        words = {w.strip("，。！？.,!?") for w in s.manifest.get("trigger_examples", [])}
        words.add(s.description)
        score = sum(1 for w in words if w and w in text)
        if score > best_score:
            best, best_score = s, score
    return best


def run_script_def(s: ScriptDef, params: dict | None = None) -> dict:
    """同步执行脚本的兼容入口：内部起事件循环跑 arun_script_def。

    已有运行中事件循环时不可用（用 arun_script_def）。
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("已有事件循环：请在 async 上下文用 arun_script_def")
    return asyncio.run(arun_script_def(s, params))


# 异步实现在 runner 模块（脚本 → 引擎 runner 的桥）；此处 re-export 供工具层引用
from my_jarvis.scripts.runner import arun_script_def


def candidate_from_session(store, session_id: str) -> dict | None:
    """从审计库提炼候选：该会话执行成功的命令 → 多步候选（转正为工作流）。"""
    rows = store.conn.execute(
        "SELECT * FROM audit_log WHERE session_id=? AND tool_name IN "
        "('run_command','run_applescript') AND exit_code=0 ORDER BY id",
        (session_id,)).fetchall()
    if not rows:
        return None
    steps = []
    for r in rows:
        try:
            params = json.loads(r["params_json"] or "{}")
        except Exception:
            params = {}
        script = params.get("command") or params.get("script_text") or ""
        if not script:
            continue
        steps.append({"id": (r["tool_name"] + "-" + str(len(steps) + 1)),
                      "inline": {"type": "applescript" if r["tool_name"] == "run_applescript" else "shell",
                                 "script_text": script, "risk": "write"}})
    if not steps:
        return None
    cid = store.add_candidate("session_capture", "\n".join(
        s["inline"]["script_text"] for s in steps),
        f"从会话 {session_id} 提炼（{len(steps)} 步）",
        created_from_session=session_id, steps=steps, params={}, kind="workflow")
    return store.candidate(cid)


def _candidate_steps_to_wf(steps: list) -> list:
    """候选步骤 → 工作流步骤。兼容两种形态：已是 inline 形态直通；v1.1 name/kind/script_text 映射。"""
    out = []
    for i, st in enumerate(steps):
        if "inline" in st:
            sid = st.get("id") or f"step-{i+1}"
            out.append({"id": sid, "inline": st["inline"]})
            continue
        sid = "".join(c if c.isalnum() or c in "-_" else "-" for c in (st.get("name") or f"step-{i+1}"))
        out.append({"id": f"{sid}-{i+1}", "inline": {
            "type": st.get("kind", "shell"), "script_text": st.get("script_text", ""),
            "risk": st.get("risk", "write")}})
    return out


def promote_candidate(store, cid: str) -> WorkflowDef:
    """旧候选转正：完整校验、查重、写工作流成功后才翻转候选状态。"""
    row = store.candidate(cid)
    if row is None:
        raise KeyError(f"candidate {cid} not found")
    if row.get("status") != "candidate":
        raise ValueError("候选已发布")

    sid = _slugify(row["description"] or f"candidate-{cid[:8]}")
    steps = row.get("steps_json") or []
    if not steps:
        steps = [{"id": "main", "inline": {
            "type": "shell", "script_text": row["script_text"], "risk": "write"}}]
    from my_jarvis.skills.registry import get_skill
    from my_jarvis.workflow.graph import normalize_manifest
    from my_jarvis.workflow.registry import get_workflow, validate_workflow
    norm = normalize_manifest({"steps": _candidate_steps_to_wf(steps),
                               "description": row["description"]})
    data = {
        "id": sid, "description": row["description"],
        "trigger_examples": [row["description"]],
        "params": row.get("params_json") or {},
        "nodes": norm["nodes"], "start": norm.get("start", "start"),
        "on": {}, "on_failure": "abort", "risk": "write",
        "status": "active", "created_from": f"candidate:{cid}",
    }
    errs = validate_workflow(data)
    if errs:
        raise ValueError("发布前校验失败: " + "; ".join(errs[:8]))
    if get_workflow(sid) is not None or get_skill(sid) is not None:
        raise FileExistsError(f"工作流 {sid} 已存在")
    s = write_workflow(sid, data)
    if s is None:
        raise RuntimeError(f"promoted {sid} not found after write")
    store.promote_candidate(cid, f"workflow:{sid}")
    return s


def _slugify(text: str) -> str:
    import hashlib
    import re
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:32]
    digest = hashlib.md5(text.encode()).hexdigest()[:6]
    return f"{ascii_part or 'flow'}-{digest}"


def build_script_tools(scripts: list, workflows: list | None = None) -> list:
    """装配 agent 的 run_script 工具：脚本（单动作直执行）+ 工作流（多步编排）。

    scripts: 脚本注册表条目（ScriptDef）；workflows: 工作流注册表条目
    （WorkflowDef）。id 命名空间共用，脚本优先命中。
    """
    by_script = {s.id: s for s in scripts if s.is_active()}
    by_wf = {w.id: w for w in (workflows or []) if w.is_active()}

    @function_tool
    async def run_script(script_id: str, params_json: str = "{}") -> str:
        """执行一个已注册的脚本（单动作固化命令）或工作流（多步骤编排）。

        script_id: 脚本或工作流 id
        params_json: 参数 JSON 字符串
        """
        from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard
        s, w = by_script.get(script_id), by_wf.get(script_id)
        target = s or w
        if target is None:
            return f"脚本/工作流 {script_id} 不存在或未启用"
        try:
            given = json.loads(params_json or "{}")
        except ValueError:
            return "params_json 不是合法 JSON，未执行。"
        if not isinstance(given, dict):
            return "params_json 须为 JSON 对象，未执行。"
        miss = target.missing_required(given)
        if miss:
            return f"缺少必填参数: {miss}（请向用户询问后补充）"
        noun = "脚本" if s else "工作流"
        if s is not None:
            entry_call = {"tool": "run_script", "kind": "script", "script_id": script_id,
                          "command": f"run_script {script_id}"}
        else:
            from my_jarvis.workflow.runner import workflow_entry_call
            entry_call = workflow_entry_call(w)
        try:
            row_id = await guard(entry_call, f"执行{noun} {script_id}({target.description})")
        except PermissionDenied as e:
            return (f"[权限系统拒绝，未执行] {e}。请把原因如实告诉用户；"
                    "不要改参数或换目标绕过。")
        ctx = CURRENT_CTX.get()

        import time as _time

        t0 = _time.monotonic()
        res: dict = {"ok": False, "output": ""}
        record: dict = {"status": "failed"}
        if s is not None:
            from my_jarvis.scripts.runner import arun_script_def
            try:
                res = await arun_script_def(s, given)
            finally:
                if ctx is not None and row_id:
                    ctx.store.audit_set_result(
                        row_id, 0 if res.get("ok") else 1,
                        int((_time.monotonic() - t0) * 1000))
            return res["output"]
        try:
            record = await _run_workflow_tool(w, given, ctx)
        finally:
            if ctx is not None and row_id:
                status = record.get("status")
                ctx.store.audit_set_result(
                    row_id, 0 if status in ("succeeded", "completed_with_errors") else 1,
                    int((_time.monotonic() - t0) * 1000))
        if record.get("error"):
            return record["error"]
        lines = [f"工作流 {script_id} 运行 {record['status']}："]
        for st in record["steps"]:
            icon = {"ok": "✔", "failed": "✘", "skipped": "⏭"}.get(st["status"], "?")
            lines.append(f"{icon} {st['id']}: {(st.get('output') or '')[:400]}")
        if record.get("error"):
            lines.append(f"中止: {record['error']}")
        return "\n".join(lines)

    return [run_script]


async def _run_workflow_tool(w: WorkflowDef, given: dict, ctx) -> dict:
    from my_jarvis.workflow.runner import make_runner

    runner = make_runner(
        store=ctx.store if ctx else None, send=ctx.send if ctx else None,
        entrance=ctx.entrance.value if ctx else "web", on_failure=w.on_failure,
        engine=ctx.engine if ctx else None,
        confirm_timeout_min=ctx.confirm_timeout_min if ctx else 10)
    return await runner.run(w, given, mode="full")
