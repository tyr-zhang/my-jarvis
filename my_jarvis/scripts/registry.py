"""scripts 兼容门面：统一加载技能 + 工作流，供 agent 工具注册 / CLI / 命中匹配复用。

v2 起真正的注册逻辑在 my_jarvis.skills 与 my_jarvis.workflow 包；
本模块保留 v1.1 的对外接口（load_scripts / build_script_tools / match_script /
promote_candidate / candidate_from_session / set_script_status），
SkillDef 与 WorkflowDef 均满足原 ScriptDef duck-type 接口。
"""
from __future__ import annotations
import json
from pathlib import Path

import yaml
from agents import function_tool

from my_jarvis.skills.registry import (SkillDef, delete_skill, get_skill, load_skills,
                                       update_skill, validate_skill, write_skill)
from my_jarvis.workflow.registry import (WorkflowDef, delete_workflow, get_workflow,
                                         load_workflows, update_workflow,
                                         validate_workflow, write_workflow)

__all__ = ["load_scripts", "build_script_tools", "match_script", "promote_candidate",
           "candidate_from_session", "set_script_status", "delete_sop",
           "SkillDef", "WorkflowDef"]


def load_scripts() -> list:
    """统一加载：技能 + 工作流（同 id 时用户目录优先，由各包内部保证）。"""
    out, seen = [], set()
    for s in [*load_skills(), *load_workflows()]:
        if s.id not in seen:
            seen.add(s.id)
            out.append(s)
    return out


def match_script(text: str, scripts: list) -> object | None:
    """命中优先：description + trigger_examples 关键词粗匹配（语义匹配后续升级）。"""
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


def set_script_status(script_id: str, status: str):
    """启用/禁用：用户目录内改 manifest；内置/legacy 则按分类拷贝副本到对应新目录。"""
    if status not in ("active", "disabled"):
        raise ValueError(f"invalid status: {status}")
    import shutil
    import my_jarvis.gateway.paths as paths

    for loader, writer, dirs in (
            (get_skill, write_skill, (paths.SKILLS_DIR,)),
            (get_workflow, write_workflow, (paths.WORKFLOWS_DIR,))):
        s = loader(script_id)
        if s is None:
            continue
        if s.root.parent in (*dirs, paths.SCRIPTS_DIR):
            merged = {**s.manifest, "status": status}
            return writer(script_id, merged)
        # 内置/legacy：拷贝到用户目录后改状态（同 id 用户副本覆盖）
        return writer(script_id, {**_copy_files(s, paths), "status": status})
    return None


def _copy_files(s, paths) -> dict:
    """把 manifest 与附属文件拷到用户目录对应位置，返回 manifest 数据。"""
    import shutil
    kind = s.kind
    target = (paths.SKILLS_DIR if kind == "skill" else paths.WORKFLOWS_DIR) / s.id
    target.mkdir(parents=True, exist_ok=True)
    for f in s.root.iterdir():
        if f.is_file():
            shutil.copy2(f, target / f.name)
    return {**s.manifest}


def delete_sop(script_id: str) -> bool:
    """删除用户目录技能/工作流（内置不可删，只能禁用）。"""
    return delete_skill(script_id) or delete_workflow(script_id)


def candidate_from_session(store, session_id: str) -> dict | None:
    """从审计库提炼候选：该会话执行成功的命令 → 多步候选（转正时分流为工作流）。"""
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
        steps.append({"name": r["tool_name"],
                      "kind": "applescript" if r["tool_name"] == "run_applescript" else "shell",
                      "script_text": script, "risk": "write"})
    if not steps:
        return None
    cid = store.add_candidate("session_capture", "\n".join(s["script_text"] for s in steps),
                              f"从会话 {session_id} 提炼（{len(steps)} 步）",
                              created_from_session=session_id,
                              steps=steps, params={}, kind="workflow")
    return store.candidate(cid)


def _steps_to_workflow_steps(steps: list) -> list:
    """v1.1 SOP steps（name/kind/script_text/risk）→ v2 工作流步骤（内联匿名技能）。"""
    wf_steps = []
    for i, st in enumerate(steps):
        sid = st.get("name") or f"step-{i + 1}"
        sid = "".join(c if c.isalnum() or c in "-_" else "-" for c in sid)
        wf_steps.append({"id": f"{sid}-{i + 1}", "inline": {
            "type": st.get("kind", "shell"), "script_text": st.get("script_text", ""),
            "risk": st.get("risk", "write")}})
    return wf_steps


def promote_candidate(store, cid: str):
    """候选转正：有 steps → 工作流（步骤转内联）；单命令 → 技能。"""
    row = store.promote_candidate(cid)
    if row is None:
        raise KeyError(f"candidate {cid} not found")

    sid = _slugify(row["description"] or f"candidate-{cid[:8]}")
    steps = row.get("steps_json") or []
    if steps:
        data = {
            "id": sid, "description": row["description"],
            "trigger_examples": [row["description"]],
            "params": row.get("params_json") or {},
            "steps": _steps_to_workflow_steps(steps),
            "on": {}, "on_failure": "abort",
            "status": "active", "created_from": f"candidate:{cid}",
        }
        s = write_workflow(sid, data)
    else:
        data = {
            "id": sid, "description": row["description"],
            "trigger_examples": [row["description"]],
            "params": row.get("params_json") or {},
            "exec": {"type": "shell", "script_text": row["script_text"], "risk": "write"},
            "status": "active", "created_from": f"candidate:{cid}",
        }
        s = write_skill(sid, data)
    if s is None:
        raise RuntimeError(f"promoted {sid} not found after write")
    return s


def _slugify(text: str) -> str:
    import hashlib
    import re
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:32]
    digest = hashlib.md5(text.encode()).hexdigest()[:6]
    return f"{ascii_part or 'script'}-{digest}"


def build_script_tools(scripts: list) -> list:
    """把 active 技能/工作流包装成 function tools（经 run_script 权限路径）。"""
    by_id = {s.id: s for s in scripts if s.is_active()}

    @function_tool
    async def run_script(script_id: str, params_json: str = "{}") -> str:
        """执行一个已注册的技能（原子能力）或工作流（多步骤流程）。

        script_id: 技能/工作流 id
        params_json: 参数 JSON 字符串
        """
        from my_jarvis.tools.context import CURRENT_CTX, guard
        s = by_id.get(script_id)
        if not s:
            return f"技能/工作流 {script_id} 不存在或未转正"
        given = json.loads(params_json or "{}")
        miss = s.missing_required(given)
        if miss:
            return f"缺少必填参数: {miss}（请向用户询问后补充）"
        row_id = await guard({"tool": "run_script", "kind": "script", "script_id": script_id,
                              "command": f"run_script {script_id}"},
                             f"执行 {s.kind} {script_id}({s.description})")
        ctx = CURRENT_CTX.get()
        if ctx is not None and row_id:
            ctx.store.audit_set_result(row_id, 0, 0)

        if s.kind == "workflow":
            from my_jarvis.workflow.runner import make_runner
            runner = make_runner(
                store=ctx.store if ctx else None,
                send=ctx.send if ctx else None,
                entrance=ctx.entrance.value if ctx else "web",
                on_failure=s.on_failure, engine=ctx.engine if ctx else None,
                confirm_timeout_min=ctx.confirm_timeout_min if ctx else 10)
            record = await runner.run(s, given, mode="full")
            if record.get("error"):
                return record["error"]
            lines = [f"工作流 {script_id} 运行 {record['status']}："]
            for st in record["steps"]:
                icon = {"ok": "✔", "failed": "✘", "skipped": "⏭"}.get(st["status"], "?")
                lines.append(f"{icon} {st['id']}: {(st.get('output') or '')[:400]}")
            if record.get("error"):
                lines.append(f"中止: {record['error']}")
            return "\n".join(lines)

        from my_jarvis.skills.registry import execute_skill
        r = await execute_skill(s, given, mode="full")
        if ctx is not None and row_id:
            ctx.store.audit_set_result(row_id, r.get("exit_code", 0),
                                       r.get("duration_ms", 0))
        return r["output"]

    return [run_script]
