"""自然语言 → 工作流草稿：由 LLM 生成节点图 JSON，服务端校验后返回。

约束：
- 只返回结构化流程定义（不执行）
- 可用技能清单注入提示词，模型可引用真实技能名
- 解析失败/校验失败抛 ValueError（API 转 400）
"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("jarvis.workflow.nl")

_SYSTEM = """你是流程设计器，把用户描述转成 JSON 流程定义。只输出 JSON，不要任何解释、不要 markdown 代码块。

JSON 结构：
{
  "description": "一句话说明流程用途",
  "trigger_examples": ["用户可能说的一句话"],
  "params": {"参数名": {"type": "string|integer|number|boolean", "default": 值, "description": "说明"}},
  "on_failure": "abort|continue|notify",
  "nodes": [ ...节点... ]
}

节点类型与字段（每个节点必须有唯一 id，字母开头，可含数字、下划线、连字符）：
1. 开始：{"id":"start","type":"start","next":"第一个节点id"}，有且仅有一个
2. 结束：{"id":"end","type":"end"}，至少一个
3. 脚本：{"id":..,"type":"script","next":..,"script":{"kind":"shell|applescript|jxa","text":"命令","risk":"readonly|write|destructive"}}
   - 确定性操作优先用脚本；只读查询用 readonly（演练模式会实际执行它）
   - 可在 text 里用 {{params.x}}、{{steps.节点id.output}}
   - 内置脚本：{"script":{"kind":"builtin","text":"<内置脚本相对路径>","args":["参数"],"risk":"readonly|write|destructive"}}
     args 为 argv 数组（其中可用 {{params.x}}、{{steps.节点id.output}}）；text 只能取下方「可用内置脚本」列出的路径
4. LLM 推理：{"id":..,"type":"llm","next":..,"prompt":"提示词","output":"可选变量名"}
5. 技能：{"id":..,"type":"skill","next":..,"skill":"技能名","task":"交给技能执行的任务"}
   - 只能使用下方「可用技能」列表里的技能名
6. 人工任务：{"id":..,"type":"human","next":..,"summary":"发给用户确认的说明","timeout_min":10}
7. 排他网关：{"id":..,"type":"exclusive","transitions":[{"when":"{{params.n}} > 10","to":"节点id"},{"default":true,"to":"节点id"}]}
8. 并行网关：{"id":..,"type":"parallel","branches":["分支起点id1","分支起点id2"],"join":"汇合节点id"}
   - 每个分支链的最后一个节点 next 指向 join

规则：
- 所有 next/to/join/branches 必须指向真实存在的节点 id
- 任务节点必须写 next
- 涉及删除、发送、安装等有副作用且用户可能想复核的操作，前加一个 human 确认节点
- 保持简洁：节点数量控制在 3~8 个
"""


def _strip_fence(text: str) -> str:
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        return m.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        return t[start:end + 1]
    return t


async def draft_from_nl(prompt: str) -> dict:
    from my_jarvis.agent.core import _client_for, _resolve_route
    from my_jarvis.skills.registry import load_skills
    from my_jarvis.workflow.graph import normalize_manifest
    from my_jarvis.workflow.registry import validate_workflow

    if not prompt or not prompt.strip():
        raise ValueError("请描述想要的流程")

    skills = [s.name for s in load_skills() if s.is_active()]
    from my_jarvis.workflow.registry import builtin_scripts_catalog
    builtin_lines = "\n".join(f"- {b['path']}  {b['description']}"
                              for b in builtin_scripts_catalog()) or "（无）"
    name, base_url, key, _src, _env = _resolve_route("strong")
    if not key:
        raise ValueError("未配置模型 API key，无法生成流程")
    client = _client_for(base_url, key)

    user = (f"用户描述：\n{prompt.strip()}\n\n"
            f"可用技能：{', '.join(skills) if skills else '（无）'}\n\n"
            f"可用内置脚本（script 节点 kind=builtin 的 text 取值）：\n{builtin_lines}")
    try:
        resp = await client.chat.completions.create(
            model=name, temperature=0.2,
            messages=[{"role": "system", "content": _SYSTEM},
                      {"role": "user", "content": user}])
        raw = (resp.choices[0].message.content or "").strip()
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"模型调用失败: {str(e)[:200]}")

    try:
        data = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as e:
        log.warning("NL workflow JSON parse failed: %s | %r", e, raw[:300])
        raise ValueError(f"模型返回的不是合法 JSON: {e}")

    if not isinstance(data, dict) or not data.get("nodes"):
        raise ValueError("模型未生成流程节点，请把需求描述得更具体")

    if not data.get("nodes") and data.get("steps"):
        data = normalize_manifest(data)
    data.setdefault("start", "start")
    data.setdefault("on_failure", "abort")
    data.setdefault("params", {})
    data.setdefault("trigger_examples", [])
    data.setdefault("description", prompt.strip()[:80])

    errs = validate_workflow(data)
    if errs:
        raise ValueError("生成的流程不合法：" + "; ".join(errs[:5]))
    return data
