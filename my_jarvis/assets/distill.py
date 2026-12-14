"""通过独立 knowledge_distill Agent 从工作区证据生成资产候选。"""

from __future__ import annotations

import json
import logging
import re

from my_jarvis.assets.agent_runner import run_knowledge_distiller
from my_jarvis.assets.models import ASSET_KINDS, build_evidence, redact_text
from my_jarvis.assets.service import create_candidate

log = logging.getLogger("jarvis.assets.distill")


def _parse_json(raw: str) -> dict:
    text = raw.strip()
    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if match:
        text = match.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"模型返回的不是合法 JSON: {e}") from e
    if not isinstance(data, dict):
        raise TypeError("模型返回的草稿必须是 JSON 对象")
    return data


def _references() -> str:
    from my_jarvis.shortcuts.registry import load_shortcuts
    from my_jarvis.skills.registry import load_skills
    from my_jarvis.workflow.registry import builtin_scripts_catalog

    skills = [f"{s.name}: {s.description}" for s in load_skills() if s.is_active()]
    shortcuts = [f"{s.id}: {s.description}" for s in load_shortcuts() if s.is_active()]
    builtins = [f"{b['path']}: {b['description']}" for b in builtin_scripts_catalog()]
    return (
        "可引用技能：\n"
        + ("\n".join(skills[:40]) or "（无）")
        + "\n\n可引用快捷指令：\n"
        + ("\n".join(shortcuts[:40]) or "（无）")
        + "\n\n可引用内置脚本：\n"
        + ("\n".join(builtins[:40]) or "（无）")
    )


async def distill_session(
    store, session_id: str, target_kind: str = "auto", message_limit: int = 40
) -> tuple[dict, bool]:
    """由独立 Agent 生成一个候选；返回 (candidate, created)，重复证据会去重。"""
    if target_kind != "auto" and target_kind not in ASSET_KINDS:
        raise ValueError(f"target_kind 须为 auto/{'/'.join(ASSET_KINDS)}")
    evidence = build_evidence(store, session_id, message_limit=message_limit)
    if not evidence["messages"] and not evidence["audits"]:
        raise LookupError("该工作区没有可提炼的聊天或执行记录")

    prompt_evidence = {
        "messages": evidence["messages"][-16:],
        "audits": evidence["audits"][-20:],
    }
    raw, model_name = await run_knowledge_distiller(
        prompt_evidence, target_kind=target_kind, references=_references()
    )
    data = _parse_json(raw)
    kind = str(data.get("kind") or "")
    if kind == "none":
        raise LookupError(str(data.get("reason") or "未发现值得沉淀的可复用资产"))
    if kind not in ASSET_KINDS:
        raise ValueError(f"模型返回了未知资产类型: {kind}")
    if target_kind != "auto" and kind != target_kind:
        raise ValueError(f"模型返回 {kind}，与指定的 {target_kind} 不一致，请重试")
    payload = data.get("payload")
    if not isinstance(payload, dict):
        raise TypeError("模型未返回 payload 对象")
    description = str(
        payload.get("description") or data.get("description") or ""
    ).strip()
    if not description:
        raise ValueError("模型未返回资产描述")

    source = dict(evidence["source"])
    source.update(
        {
            "generator": "knowledge-distill-agent-v1",
            "model": model_name,
            "confidence": data.get("confidence"),
            "rationale": redact_text(data.get("rationale"), 500),
            "step_evidence": data.get("steps") or [],
            "open_questions": data.get("open_questions") or [],
        }
    )
    try:
        confidence = float(data.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0
    candidate, created = create_candidate(
        store,
        kind,
        description,
        payload,
        session_id,
        source=source,
        origin_tool="knowledge_distill",
        content_hash=source["content_hash"],
    )
    if confidence and confidence < 0.5:
        validation = candidate.get("validation_json") or {}
        warning = "模型置信度较低，请逐步核对后再发布"
        warnings = validation.setdefault("warnings", [])
        if warning not in warnings:
            warnings.append(warning)
        store.set_candidate_validation(candidate["id"], validation)
        candidate = store.candidate(candidate["id"])
    return candidate, created
