"""SOP/流程训练工具：agent 在多步任务成功后沉淀结构化候选（转正时分流技能/工作流）。"""

from __future__ import annotations

import hashlib
import json
import logging

from agents import function_tool

from my_jarvis.gateway.protocol import OutboundMessage, OutboundType
from my_jarvis.skills.registry import EXEC_TYPES, RISK_LEVELS
from my_jarvis.tools.context import CURRENT_CTX

log = logging.getLogger("jarvis.tools.sop")


def _validate_candidate_steps(steps, params) -> list[str]:
    errs = []
    if not steps:
        errs.append("steps 不能为空")
    for i, st in enumerate(steps):
        if st.get("kind") not in EXEC_TYPES:
            errs.append(f"steps[{i}].kind 须为 {'/'.join(EXEC_TYPES)}")
        if not st.get("script_text"):
            errs.append(f"steps[{i}].script_text 必填")
        if st.get("risk") and st.get("risk") not in RISK_LEVELS:
            errs.append(f"steps[{i}].risk 须为 {'/'.join(RISK_LEVELS)}")
    return errs


async def _propose_sop_impl(
    description: str,
    steps_json: str,
    params_json: str = "{}",
    trigger_examples_json: str = "[]",
) -> str:
    """将一次成功的多步操作沉淀为候选流程（无执行权限，用户在管理台审核后转正为工作流）。

    description: SOP 用途描述（给用户审核与后续意图匹配用）
    steps_json: 步骤数组 JSON，每步 {"name":..., "kind":"shell|applescript|jxa|playwright", "script_text":..., "risk":"readonly|write|destructive"}
    params_json: 全局参数定义 JSON，如 {"keep_days": {"type":"integer","default":7,"description":"..."}}
    trigger_examples_json: 触发说法示例 JSON 数组，如 ["整理下载目录"]
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    from my_jarvis.assets.service import candidate_workspace

    workspace_id = candidate_workspace(ctx)
    if not workspace_id:
        return "当前执行上下文不属于有效工作区，未创建候选；请在工作区会话中提炼"
    try:
        steps = json.loads(steps_json)
        params = json.loads(params_json or "{}")
        triggers = json.loads(trigger_examples_json or "[]")
    except json.JSONDecodeError as e:
        return f"JSON 解析失败: {e}"

    if isinstance(steps, str):
        steps = [
            {"name": "step-1", "kind": "shell", "script_text": steps, "risk": "write"}
        ]
    errs = _validate_candidate_steps(steps, params)
    if errs:
        return "候选结构不合法: " + "; ".join(errs)
    for st in steps:
        if st.get("kind") not in EXEC_TYPES:
            st["kind"] = "shell"
        if st.get("risk") not in RISK_LEVELS:
            st["risk"] = "write"

    ctx.store.add_candidate(
        "sop",
        "\n".join(s.get("script_text", "") for s in steps),
        description,
        created_from_session=workspace_id,
        steps=steps,
        params=params,
        kind="workflow",
    )
    if triggers:
        ctx.store.conn.execute(
            "UPDATE candidate_templates SET description=? WHERE id=("
            "SELECT id FROM candidate_templates WHERE created_from_session=? "
            "ORDER BY created_at DESC LIMIT 1)",
            (description + "｜触发词: " + "、".join(triggers[:5]), workspace_id),
        )
        ctx.store.conn.commit()
    return (
        f"已沉淀候选流程《{description}》共 {len(steps)} 步，"
        "等待用户在 Web 管理台审核试跑后转正。"
    )


propose_sop = function_tool(_propose_sop_impl, name_override="propose_sop")


async def _propose_asset_impl(kind: str, description: str, payload_json: str) -> str:
    """从成功任务创建技能/快捷指令/工作流候选（不执行、不发布）。

    kind: skill（方法论）| shortcut（单脚本或 prompt）| workflow（多节点流程）
    description: 资产用途的一句话说明
    payload_json: 对应资产的 JSON 草稿：
      skill: {"name":"lower-id","description":"...","body":"Markdown 方法论"}
      shortcut: {"id":"lower-id","name":"显示名","description":"...",
                 "script":{"kind":"shell|python|prompt","risk":"readonly|write|destructive|network"},
                 "params":{},"script_text":"..."}
      workflow: {"id":"lower-id","description":"...","params":{},"nodes":[...],"start":"start"}
    也可直接传 knowledge_distill 的完整结果 {"kind":...,"payload":{...},"steps":[...]}；
    此时保留其中的步骤证据、置信度和 open_questions。
    工作流节点必须包含唯一 start 和至少一个 end；不要设置 on.schedule。
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError as e:
        return f"JSON 解析失败: {e}"
    if not isinstance(payload, dict):
        return "payload_json 必须是 JSON 对象"
    draft = payload if isinstance(payload.get("payload"), dict) else {}
    if draft:
        if draft.get("kind") and draft["kind"] != kind:
            return f"草稿 kind 与参数不一致: {draft['kind']} != {kind}"
        payload = draft["payload"]
    from my_jarvis.assets.models import build_evidence, redact_text
    from my_jarvis.assets.service import candidate_workspace, create_candidate

    workspace_id = candidate_workspace(ctx)
    if not workspace_id:
        return "当前执行上下文不属于有效工作区，未创建候选；请在工作区会话中提炼"
    try:
        evidence = build_evidence(ctx.store, workspace_id, message_limit=20)
        source = dict(evidence["source"])
        source.update(
            {
                "generator": "knowledge-distill-agent-v1"
                if draft
                else "agent-self-report-v1",
                "reported_msg_id": ctx.msg_id,
                "step_evidence": draft.get("steps") or [],
                "open_questions": draft.get("open_questions") or [],
                "confidence": draft.get("confidence"),
                "rationale": redact_text(draft.get("rationale"), 500),
            }
        )
        payload_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        content_hash = hashlib.sha256(
            (source["content_hash"] + payload_hash).encode("utf-8")
        ).hexdigest()
        candidate, created = create_candidate(
            ctx.store,
            kind,
            description,
            payload,
            workspace_id,
            source=source,
            origin_tool="propose_asset",
            content_hash=content_hash,
            entrance=ctx.entrance.value,
            msg_id=ctx.msg_id,
        )
    except (ValueError, TypeError) as e:
        return str(e)
    try:
        await ctx.send(
            OutboundMessage(
                session_id=workspace_id,
                type=OutboundType.asset_candidate,
                candidate=candidate,
                entrance=ctx.entrance,
            )
        )
    except Exception:  # 候选已持久化，推送失败不破坏创建结果
        log.warning("asset candidate push failed", exc_info=True)
    return json.dumps(
        {
            "ok": True,
            "candidate_id": candidate["id"],
            "kind": candidate["kind"],
            "created": created,
            "status": candidate["status"],
            "message": "已创建不可执行候选，等待用户在工作区“沉淀”卡片审核发布；不要宣称已启用。",
        },
        ensure_ascii=False,
    )


propose_asset = function_tool(_propose_asset_impl, name_override="propose_asset")
