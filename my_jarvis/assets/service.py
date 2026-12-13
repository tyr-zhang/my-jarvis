"""资产候选的创建、更新、发布与只读演练用例。"""

from __future__ import annotations

import copy
import tempfile
from datetime import datetime
from pathlib import Path

from my_jarvis.assets.models import (
    asset_id,
    candidate_fields,
    normalize_asset,
    validate_asset,
)


def candidate_workspace(ctx) -> str:
    """解析候选真正归属的工作区，拒绝 shortcut/workflow 等执行上下文 ID。"""
    for workspace_id in (ctx.workspace_id, ctx.session_id):
        if workspace_id and ctx.store.workspace(workspace_id) is not None:
            return workspace_id
    return ""


def create_candidate(
    store,
    kind: str,
    description: str,
    payload: dict,
    session_id: str,
    source: dict | None = None,
    origin_tool: str = "propose_asset",
    content_hash: str = "",
    entrance: str = "web",
    msg_id: str = "",
) -> tuple[dict, bool]:
    """只写不可执行候选；相同证据与类型重复提交时返回原候选。"""
    if not session_id or store.workspace(session_id) is None:
        raise ValueError("候选必须归属于有效工作区；请在真实工作区会话中提炼")
    normalized = normalize_asset(kind, description, payload, repair_ids=True)
    description = normalized.get("description") or str(description).strip()
    validation = validate_asset(kind, normalized)
    if not validation["ok"]:
        raise ValueError("候选结构不合法: " + "; ".join(validation["errors"][:8]))
    if content_hash:
        existing = store.candidate_by_hash(session_id, kind, content_hash)
        if existing is not None:
            return existing, False
    script_text, params, steps = candidate_fields(kind, normalized)
    provenance = copy.deepcopy(source or {})
    provenance.setdefault("workspace_id", session_id)
    provenance.setdefault("session_id", session_id)
    provenance.setdefault("generator", origin_tool)
    cid = store.add_candidate(
        origin_tool,
        script_text,
        description,
        created_from_session=session_id,
        steps=steps,
        params=params,
        kind=kind,
        payload=normalized,
        source=provenance,
        validation=validation,
        content_hash=content_hash,
    )
    store.audit(
        entrance,
        session_id,
        "asset_candidate.create",
        {"candidate_id": cid, "kind": kind, "asset_id": asset_id(kind, normalized)},
        "allow",
        origin_tool,
        exit_code=0,
        msg_id=msg_id,
        workspace_id=session_id,
    )
    return store.candidate(cid), True


def update_candidate(store, cid: str, description: str, payload: dict) -> dict:
    row = store.candidate(cid)
    if row is None:
        raise KeyError(cid)
    if row.get("status") != "candidate":
        raise ValueError("已发布候选不可编辑")
    kind = row["kind"]
    if kind not in ("skill", "shortcut", "workflow"):
        raise ValueError("旧候选请通过原工作流路径转正")
    normalized = normalize_asset(kind, description, payload, repair_ids=False)
    validation = validate_asset(kind, normalized)
    if not validation["ok"]:
        raise ValueError("候选结构不合法: " + "; ".join(validation["errors"][:8]))
    script_text, params, steps = candidate_fields(kind, normalized)
    updated = store.update_candidate_draft(
        cid,
        normalized.get("description") or description,
        normalized,
        script_text,
        params,
        steps,
        validation,
        row.get("content_hash") or "",
    )
    store.audit(
        "web",
        row.get("created_from_session") or "",
        "asset_candidate.update",
        {"candidate_id": cid, "kind": kind, "asset_id": asset_id(kind, normalized)},
        "allow",
        "user_edit",
        exit_code=0,
        workspace_id=row.get("created_from_session") or "",
    )
    return updated


def revalidate_candidate(store, cid: str) -> dict:
    row = store.candidate(cid)
    if row is None:
        raise KeyError(cid)
    kind = row["kind"]
    validation = validate_asset(kind, row.get("payload_json") or {})
    store.set_candidate_validation(cid, validation)
    return validation


def publish_candidate(store, cid: str) -> dict:
    """用户确认后的唯一发布入口：先查重和校验，再写资产，最后翻候选状态。"""
    row = store.candidate(cid)
    if row is None:
        raise KeyError(cid)
    if row.get("status") != "candidate":
        raise ValueError("候选已发布")
    kind = row["kind"]
    payload = row.get("payload_json") or {}
    if kind not in ("skill", "shortcut", "workflow") or not payload:
        raise ValueError("legacy")
    normalized = normalize_asset(
        kind, row.get("description") or "", payload, repair_ids=False
    )
    validation = validate_asset(kind, normalized)
    store.set_candidate_validation(cid, validation)
    if not validation["ok"]:
        raise ValueError("发布前校验失败: " + "; ".join(validation["errors"][:8]))
    aid = asset_id(kind, normalized)

    if kind == "skill":
        from my_jarvis.skills.registry import get_skill, write_skill_doc

        if get_skill(aid) is not None:
            raise FileExistsError(f"技能 {aid} 已存在")
        data = {**normalized, "status": "active"}
        # write_skill_doc 自身不做完整校验，发布前已统一验证。
        asset = write_skill_doc(aid, data)
        status = asset.status
        description = asset.description
    elif kind == "shortcut":
        from my_jarvis.shortcuts.registry import create_shortcut

        data = {**normalized, "status": "active"}
        asset = create_shortcut(data)
        status = asset.status
        description = asset.description
    else:
        from my_jarvis.skills.registry import get_skill
        from my_jarvis.workflow.registry import get_workflow, write_workflow

        if get_workflow(aid) is not None or get_skill(aid) is not None:
            raise FileExistsError(f"工作流 {aid} 已存在")
        data = {
            **normalized,
            "status": "active",
            "created_from": f"candidate:{cid}",
            "on": {},
        }
        asset = write_workflow(aid, data)
        status = asset.manifest.get("status")
        description = asset.description

    store.promote_candidate(cid, f"{kind}:{aid}")
    session_id = row.get("created_from_session") or ""
    store.audit(
        "web",
        session_id,
        "asset_candidate.publish",
        {"candidate_id": cid, "kind": kind, "asset_id": aid},
        "allow",
        "user_confirmed",
        exit_code=0,
        workspace_id=session_id,
    )
    return {
        "ok": True,
        "kind": kind,
        "id": aid,
        "script_id": aid,
        "description": description,
        "status": status,
        "candidate": store.candidate(cid),
    }


async def dry_run_candidate(store, cid: str, params: dict, engine, send) -> dict:
    """候选只能 dry：只读命令可能真实执行，其余节点/指令明确跳过。"""
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    row = store.candidate(cid)
    if row is None:
        raise KeyError(cid)
    if row.get("status") != "candidate":
        raise ValueError("已发布资产请使用对应管理页运行")
    kind = row["kind"]
    payload = copy.deepcopy(row.get("payload_json") or {})
    validation = validate_asset(kind, payload)
    if not validation["ok"]:
        raise ValueError("演练前校验失败: " + "; ".join(validation["errors"][:8]))
    session_id = row.get("created_from_session") or ""
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"candidate-{cid}",
        engine=engine,
        store=store,
        send=send,
        dry_run=True,
        workspace_id=session_id,
    )
    token = CURRENT_CTX.set(ctx)
    started = datetime.now().isoformat()
    try:
        if kind == "skill":
            result = {
                "ok": True,
                "skipped": True,
                "output": "技能是方法论文档，不执行；已完成结构与凭据检查。",
            }
        elif kind == "shortcut":
            from my_jarvis.shortcuts.registry import ShortcutDef, safe_script_file
            from my_jarvis.shortcuts.runner import run_shortcut_def

            script = payload.get("script") or {}
            script_kind = script.get("kind")
            # 候选尚未审核：非 shell 脚本即使声明 readonly 也不实际执行；
            # prompt 仅渲染预览，shell 仍需声明与内容都为 readonly 才进入既有 dry。
            if script_kind not in ("shell", "prompt"):
                result = {
                    "ok": True,
                    "skipped": True,
                    "output": f"[候选演练跳过 {script_kind}] 仅只读 shell 可实际执行，prompt 仅预览。",
                }
            elif script_kind == "shell" and script.get("risk") != "readonly":
                result = {
                    "ok": True,
                    "skipped": True,
                    "output": f"[候选演练跳过 risk={script.get('risk')}] 未执行。",
                }
            else:
                with tempfile.TemporaryDirectory(prefix="jarvis-candidate-") as tmp:
                    root = Path(tmp) / payload["id"]
                    root.mkdir()
                    filename = safe_script_file(script.get("file"), script_kind)
                    (root / filename).write_text(
                        payload.get("script_text") or "", encoding="utf-8"
                    )
                    manifest = {**payload, "script": {**script, "file": filename}}
                    result = await run_shortcut_def(
                        ShortcutDef(manifest=manifest, root=root), params, dry=True
                    )
        elif kind == "workflow":
            from my_jarvis.workflow.registry import WorkflowDef
            from my_jarvis.workflow.runner import make_runner

            dry_payload = copy.deepcopy(payload)
            for node in dry_payload.get("nodes") or []:
                if isinstance(node, dict) and node.get("type") == "script":
                    script = node.get("script") or {}
                    if script.get("kind") != "shell":
                        # 未审核的 AppleScript/JXA/browser 等不按自报 readonly 执行。
                        script["risk"] = "write"
            with tempfile.TemporaryDirectory(prefix="jarvis-candidate-") as tmp:
                wf = WorkflowDef(
                    manifest={**dry_payload, "status": "candidate"},
                    root=Path(tmp) / payload["id"],
                )
                runner = make_runner(
                    store=store,
                    send=send,
                    entrance="web",
                    engine=engine,
                    on_failure=wf.on_failure,
                )
                result = await runner.run(
                    wf,
                    params,
                    "dry",
                    workspace_id=session_id,
                    trigger=f"candidate:{cid}",
                )
        else:
            raise ValueError("旧候选不支持统一演练")
    finally:
        CURRENT_CTX.reset(token)

    ok = bool(
        result.get("ok", result.get("status") in ("succeeded", "completed_with_errors"))
    )
    summary = {
        "ok": ok,
        "at": started,
        "run_id": result.get("run_id", ""),
        "skipped": bool(result.get("skipped")),
        "exit_code": result.get("exit_code"),
    }
    validation["dry_run"] = summary
    store.set_candidate_validation(cid, validation)
    store.audit(
        "web",
        session_id,
        "asset_candidate.dry_run",
        {"candidate_id": cid, "kind": kind, "ok": ok},
        "allow",
        "user_dry_run",
        exit_code=0 if ok else 1,
        workspace_id=session_id,
    )
    return result
