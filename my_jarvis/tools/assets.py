"""主 Agent 请求独立知识蒸馏 Agent 的受限工具。"""

from __future__ import annotations

import json

from agents import function_tool

from my_jarvis.tools.context import CURRENT_CTX


async def _request_distillation_impl(
    target_kind: str = "auto", summary: str = ""
) -> str:
    """请求 knowledge_distill Agent 从当前工作区提炼一个资产草稿（不保存、不发布）。

    target_kind: auto | skill | shortcut | workflow
    summary: 主 Agent 对用户目标、约束与成功结果的简要说明
    返回的 draft_json 可直接作为 propose_asset 的 payload_json；
    kind=none 时不要创建候选。证据由服务端按当前工作区构建，不接受任意会话内容。
    """
    from my_jarvis.assets.agent_runner import run_knowledge_distiller
    from my_jarvis.assets.models import ASSET_KINDS, build_evidence
    from my_jarvis.assets.service import candidate_workspace

    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    if target_kind != "auto" and target_kind not in ASSET_KINDS:
        return f"target_kind 须为 auto/{'/'.join(ASSET_KINDS)}"
    workspace_id = candidate_workspace(ctx)
    if not workspace_id:
        return "当前执行上下文不属于有效工作区，无法提炼；请在工作区会话中请求"
    evidence = build_evidence(ctx.store, workspace_id, message_limit=16)
    prompt_evidence = {
        "messages": evidence["messages"][-16:],
        "audits": evidence["audits"][-20:],
    }
    try:
        raw, model_name = await run_knowledge_distiller(
            prompt_evidence,
            target_kind=target_kind,
            agent_notes=summary[:2000],
        )
    except (ValueError, TypeError, RuntimeError) as e:
        return f"知识蒸馏失败: {e}"
    return json.dumps(
        {
            "ok": True,
            "workspace_id": workspace_id,
            "model": model_name,
            "draft_json": raw,
            "message": "把 draft_json 原样传给 propose_asset；kind=none 时不要创建候选。",
        },
        ensure_ascii=False,
    )


request_distillation = function_tool(
    _request_distillation_impl, name_override="request_distillation"
)
