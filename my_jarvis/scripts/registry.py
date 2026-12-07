"""scripts 兼容门面：统一加载工作流（可执行单元）供 agent 工具注册 / CLI / 命中匹配。

v2.1 起：
- 技能 = SKILL.md 方法论文档（skills 包，agent 经 use_skill 按需加载）
- 工作流 = 可执行编排（workflow 包；v2.0 exec 单动作 manifest 加载期合成单步 inline 工作流）
- 本模块只负责工作流的统一视图与 run_script 工具
"""
from __future__ import annotations
import json

from agents import function_tool

from my_jarvis.skills.registry import (delete_skill_doc, load_skills, set_skill_status,
                                       skill_prompt_section, update_skill_doc,
                                       validate_skill_doc, write_skill_doc)
from my_jarvis.workflow.registry import (WorkflowDef, delete_workflow, get_workflow,
                                         load_workflows, update_workflow,
                                         validate_workflow, write_workflow)

__all__ = ["load_scripts", "build_script_tools", "match_script", "promote_candidate",
           "candidate_from_session", "set_script_status", "delete_sop"]


def load_scripts() -> list:
    """统一加载：工作流（可执行；含合成的单动作 legacy）。"""
    return load_workflows()


def match_script(text: str, scripts: list) -> object | None:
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


def set_script_status(script_id: str, status: str):
    """启用/禁用工作流：用户目录内改 manifest；内置/legacy 则拷贝副本到工作流目录。"""
    if status not in ("active", "disabled"):
        raise ValueError(f"invalid status: {status}")
    import shutil
    import my_jarvis.gateway.paths as paths

    w = get_workflow(script_id)
    if w is None:
        return None
    if w.root.parent in (paths.WORKFLOWS_DIR, paths.SCRIPTS_DIR):
        merged = {**w.manifest, "status": status}
        return write_workflow(script_id, merged)
    # 内置：整体拷贝到用户工作流目录（同 id 用户副本生效）
    target = paths.WORKFLOWS_DIR / script_id
    target.mkdir(parents=True, exist_ok=True)
    for f in w.root.iterdir():
        if f.is_file():
            shutil.copy2(f, target / f.name)
    return write_workflow(script_id, {**w.manifest, "status": status})


def delete_sop(script_id: str) -> bool:
    """删除用户目录工作流（内置不可删，只能禁用）。"""
    return delete_workflow(script_id)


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
    """候选转正：有步骤 → 工作流；单命令 → 单步 inline 工作流。"""
    row = store.promote_candidate(cid)
    if row is None:
        raise KeyError(f"candidate {cid} not found")

    sid = _slugify(row["description"] or f"candidate-{cid[:8]}")
    steps = row.get("steps_json") or []
    if not steps:
        steps = [{"id": "main", "inline": {
            "type": "shell", "script_text": row["script_text"], "risk": "write"}}]
    from my_jarvis.workflow.graph import normalize_manifest
    norm = normalize_manifest({"steps": _candidate_steps_to_wf(steps),
                               "description": row["description"]})
    data = {
        "id": sid, "description": row["description"],
        "trigger_examples": [row["description"]],
        "params": row.get("params_json") or {},
        "nodes": norm["nodes"], "start": norm.get("start", "start"),
        "on": {}, "on_failure": "abort",
        "status": "active", "created_from": f"candidate:{cid}",
    }
    s = write_workflow(sid, data)
    if s is None:
        raise RuntimeError(f"promoted {sid} not found after write")
    return s


def _slugify(text: str) -> str:
    import hashlib
    import re
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:32]
    digest = hashlib.md5(text.encode()).hexdigest()[:6]
    return f"{ascii_part or 'flow'}-{digest}"


def build_script_tools(scripts: list) -> list:
    """把 active 工作流包装成 function tools（经 run_script 权限路径）。"""
    by_id = {s.id: s for s in scripts if s.is_active()}

    @function_tool
    async def run_script(script_id: str, params_json: str = "{}") -> str:
        """执行一个已注册的工作流（多步骤流程或单步固化命令）。

        script_id: 工作流 id
        params_json: 参数 JSON 字符串
        """
        from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard
        s = by_id.get(script_id)
        if not s:
            return f"工作流 {script_id} 不存在或未转正"
        try:
            given = json.loads(params_json or "{}")
        except ValueError:
            return "params_json 不是合法 JSON，工作流未执行。"
        if not isinstance(given, dict):
            return "params_json 须为 JSON 对象，工作流未执行。"
        miss = s.missing_required(given)
        if miss:
            return f"缺少必填参数: {miss}（请向用户询问后补充）"
        try:
            row_id = await guard({"tool": "run_script", "kind": "script", "script_id": script_id,
                                  "command": f"run_script {script_id}"},
                                 f"执行工作流 {script_id}({s.description})")
        except PermissionDenied as e:
            return (f"[权限系统拒绝，工作流未执行] {e}。请把原因如实告诉用户；"
                    "不要改参数或换流程绕过。")
        ctx = CURRENT_CTX.get()

        import time as _time
        from my_jarvis.workflow.runner import make_runner
        runner = make_runner(
            store=ctx.store if ctx else None, send=ctx.send if ctx else None,
            entrance=ctx.entrance.value if ctx else "web", on_failure=s.on_failure,
            engine=ctx.engine if ctx else None,
            confirm_timeout_min=ctx.confirm_timeout_min if ctx else 10)
        t0 = _time.monotonic()
        record: dict = {"status": "failed"}
        try:
            # 流程内的每个脚本 / 快捷指令 / 连接器节点各自过权限引擎并留审计行
            record = await runner.run(s, given, mode="full")
        finally:
            if ctx is not None and row_id:
                # 执行结束后按真实结果回填（此前在运行前就写 exit=0，失败也记成功）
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
