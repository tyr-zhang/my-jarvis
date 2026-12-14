"""自然语言 → 快捷指令草稿：只生成并校验结构，不保存、不执行。"""

from __future__ import annotations

import json
import logging
import platform
import re
import uuid

from my_jarvis.shortcuts.registry import (
    CATEGORIES,
    SCRIPT_KINDS,
    validate_shortcut,
)

log = logging.getLogger("jarvis.shortcuts.nl")

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")

_SYSTEM = """你是快捷指令设计器，把用户的自然语言需求转成一个可审查的 JSON 草稿。
只输出 JSON，不要解释或 markdown 代码块。生成文本不代表已经保存或执行。

JSON 结构：
{
  "id": "小写英文 slug，例如 check-disk-usage",
  "name": "简短中文名称",
  "description": "第一句概括用途；需要时随后列出简明操作步骤",
  "category": "办公|文件|系统|网页|开发|其他",
  "subcategory": "简短的二级分类",
  "script": {
    "kind": "shell|applescript|jxa|python|playwright|prompt",
    "risk": "readonly|write|destructive|network",
    "timeout": 120
  },
  "script_text": "完整脚本或 prompt 文本",
  "params": {
    "参数名": {
      "type": "string|integer|number|boolean",
      "description": "用途",
      "default": "可选默认值",
      "required": false,
      "secret": false
    }
  }
}

规则：
- 面向用户当前操作系统生成，不虚构未安装的软件或系统 API。
- 纯文本分析、改写、总结任务优先 prompt；确定性的本机／网页操作选择合适脚本类型。
- 参数化用户每次可能改变的值；脚本引用 {{params.name}}，python 使用 JARVIS_PARAMS。
- 只读查询标 readonly；修改、删除、联网或外部副作用选择匹配的更高风险级。
- 不写死密码、Token、Cookie 或其他秘密，不生成绕过确认与权限检查的代码。
- 草稿应尽量简短、可读，便于用户保存前逐行检查。
"""


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, re.DOTALL)
    if match:
        return match.group(1)
    start, end = stripped.find("{"), stripped.rfind("}")
    return stripped[start : end + 1] if start >= 0 and end > start else stripped


def _normalize_draft(data: object, prompt: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError("模型返回的快捷指令草稿须为 JSON 对象")  # noqa: TRY004

    script_in = data.get("script") or {}
    if not isinstance(script_in, dict):
        raise ValueError("script 须为对象 {kind, risk, timeout}")  # noqa: TRY004
    kind = script_in.get("kind") or "shell"
    risk = script_in.get("risk") or ("readonly" if kind == "prompt" else "write")
    raw_timeout = script_in.get("timeout")
    try:
        timeout = 120 if raw_timeout is None or raw_timeout == "" else int(raw_timeout)
    except (TypeError, ValueError) as e:
        raise ValueError("script.timeout 须为正整数") from e
    if timeout <= 0:
        raise ValueError("script.timeout 须为正整数")

    sc_id = str(data.get("id") or "").strip().lower()
    if not _ID_RE.fullmatch(sc_id):
        sc_id = f"sc-{uuid.uuid4().hex[:12]}"
    category = str(data.get("category") or "其他").strip()
    if category not in CATEGORIES:
        category = "其他"

    draft = {
        "id": sc_id,
        "name": str(data.get("name") or prompt[:30]).strip(),
        "description": str(data.get("description") or prompt).strip(),
        "category": category,
        "subcategory": str(data.get("subcategory") or "").strip(),
        "script": {"kind": kind, "risk": risk, "timeout": timeout},
        "script_text": data.get("script_text")
        if isinstance(data.get("script_text"), str)
        else "",
        "params": data.get("params") if data.get("params") is not None else {},
        "status": "active",
    }
    errors = validate_shortcut(draft)
    if errors:
        raise ValueError("生成的快捷指令不合法：" + "；".join(errors[:5]))
    return draft


async def draft_from_nl(prompt: str) -> dict:
    """生成经现有 registry 校验的草稿；无文件写入和执行副作用。"""
    from my_jarvis.agent.core import _client_for, _resolve_route

    text = str(prompt or "").strip()
    if not text:
        raise ValueError("请描述想要的快捷指令")

    model, base_url, api_key, _src, _env = _resolve_route("light")
    if not api_key:
        raise ValueError("未配置模型 API key，无法生成快捷指令")
    client = _client_for(base_url, api_key)
    user = (
        f"当前操作系统：{platform.system()}\n"
        f"可用脚本类型：{', '.join(SCRIPT_KINDS)}\n\n"
        f"用户需求：\n{text}"
    )
    try:
        response = await client.chat.completions.create(
            model=model,
            temperature=0.1,
            messages=[
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user},
            ],
        )
        raw = (response.choices[0].message.content or "").strip()
    except Exception as e:
        raise ValueError(f"模型调用失败: {str(e)[:200]}") from e

    try:
        data = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as e:
        log.warning("NL shortcut JSON parse failed: %s | %r", e, raw[:300])
        raise ValueError(f"模型返回的不是合法 JSON: {e}") from e
    return _normalize_draft(data, text)
