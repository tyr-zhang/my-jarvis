"""SOP 训练工具：agent 在多步任务成功后沉淀结构化候选 SOP。"""
from __future__ import annotations
import json

from agents import function_tool

from my_jarvis.scripts.registry import STEP_KINDS, RISK_LEVELS, validate_sop
from my_jarvis.tools.context import CURRENT_CTX


async def _propose_sop_impl(description: str, steps_json: str, params_json: str = "{}",
                             trigger_examples_json: str = "[]") -> str:
    """将一次成功的多步操作沉淀为候选 SOP 流程（无执行权限，待用户在 Web 管理台审核、试跑、转正）。

    description: SOP 用途描述（给用户审核与后续意图匹配用）
    steps_json: 步骤数组 JSON，每步 {"name":..., "kind":"shell|applescript|jxa|playwright", "script_text":..., "risk":"readonly|write|destructive"}
    params_json: 全局参数定义 JSON，如 {"keep_days": {"type":"integer","default":7,"description":"..."}}
    trigger_examples_json: 触发说法示例 JSON 数组，如 ["整理下载目录"]
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    try:
        steps = json.loads(steps_json)
        params = json.loads(params_json or "{}")
        triggers = json.loads(trigger_examples_json or "[]")
    except json.JSONDecodeError as e:
        return f"JSON 解析失败: {e}"

    if isinstance(steps, str):  # 宽容：单条命令文本 → 单步
        steps = [{"name": "step-1", "kind": "shell", "script_text": steps, "risk": "write"}]
    errs = validate_sop({"description": description, "steps": steps, "params": params})
    if errs:
        return "SOP 结构不合法: " + "; ".join(errs)
    for st in steps:
        if st.get("kind") not in STEP_KINDS:
            st["kind"] = "shell"
        if st.get("risk") not in RISK_LEVELS:
            st["risk"] = "write"

    ctx.store.add_candidate(
        "sop", "\n".join(s.get("script_text", "") for s in steps), description,
        created_from_session=ctx.session_id, steps=steps, params=params, kind="sop")
    # trigger_examples 记进描述侧（candidate 表无独立列；转正时由描述派生）
    if triggers:
        ctx.store.conn.execute(
            "UPDATE candidate_templates SET description=? WHERE id=("
            "SELECT id FROM candidate_templates WHERE created_from_session=? "
            "ORDER BY created_at DESC LIMIT 1)",
            (description + "｜触发词: " + "、".join(triggers[:5]), ctx.session_id))
        ctx.store.conn.commit()
    return (f"已沉淀候选 SOP《{description}》共 {len(steps)} 步，"
            "等待用户在 Web 管理台审核试跑后转正。")


# function_tool 包装（agent 调用面）；实现体 _propose_sop_impl 供测试直调
propose_sop = function_tool(_propose_sop_impl)
