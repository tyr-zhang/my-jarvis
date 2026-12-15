"""子 Agent 配置的结构化表单与 YAML 双向转换。

表单只覆盖常用字段；未知字段保存在用户覆盖文件中，不会被表单保存抹掉。
所有 YAML 解析/生成都在服务端进行，前端不需要引入 YAML 库。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from my_jarvis.subagents.definition import deep_merge
from my_jarvis.subagents.registry import (
    BUILTIN_DIR,
    _builtin_orchestrator_name,
    _user_def_path,
    builtin_names,
)

LIST_FIELDS = (
    "tools",
    "subagents",
)
INPUT_TYPES = ("string", "integer", "number", "boolean")
FORM_FIELD_MAP = {
    "name": ("name",),
    "kind": ("kind",),
    "title": ("title",),
    "tool_name": ("tool_name",),
    "instructions": ("instructions_kind", "instructions_lang", "instructions_text"),
    "tools": ("tools",),
    "subagents": ("subagents",),
    "skills": ("skills",),
    "platforms": ("platforms",),
    "inputs": ("inputs",),
    "max_turns": ("max_turns",),
    "model": ("model",),
    "gateway": ("gateway",),
    "status": ("status",),
    "model_settings": ("model_settings",),
}
DEFAULT_INPUT = {
    "name": "task",
    "type": "string",
    "required": True,
    "description": "任务描述（含约束与参数）",
}


class _LiteralDumper(yaml.SafeDumper):
    """多行字符串用 `|` 字面块输出，避免提示词变成一长串带续行符的引用。"""


def _str_presenter(dumper: yaml.SafeDumper, value: str):
    if "\n" in value:
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", value)


_LiteralDumper.add_representer(str, _str_presenter)


def dump_yaml(data: dict) -> str:
    return yaml.dump(
        data,
        Dumper=_LiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )


def _read(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ValueError(f"YAML 语法错误: {e}") from e
    return data if isinstance(data, dict) else {}


def effective_definition(name: str) -> dict:
    """当前生效的原始定义：内置定义 + 用户覆盖深合并，或纯用户定义。"""
    data = _read(BUILTIN_DIR / f"{name}.yaml") if name in builtin_names() else {}
    user = _user_def_path(name)
    if user.is_file():
        override = _read(user)
        data = deep_merge(data, override) if data else override
    if not data:
        raise KeyError(name)
    return data


def yaml_to_form(data: dict) -> dict:
    """YAML 原始定义 → 表单字段；多语言 instructions 保留所编辑语言。"""
    instructions = data.get("instructions")
    if isinstance(instructions, dict):
        lang = "en" if "en" in instructions else "zh-CN"
        if lang not in instructions:
            lang = next(iter(instructions), "en")
        instructions_kind = "map"
        text = str(instructions.get(lang) or "")
    else:
        lang = "en"
        instructions_kind = "text"
        text = str(instructions or "")
    return {
        "name": str(data.get("name") or ""),
        "kind": str(data.get("kind") or "executor"),
        "title": str(data.get("title") or data.get("name") or ""),
        "tool_name": str(data.get("tool_name") or ""),
        "instructions_kind": instructions_kind,
        "instructions_lang": lang,
        "instructions_text": text,
        "tools": list(data.get("tools") or []),
        "subagents": list(data.get("subagents") or []),
        # skills 三态：缺省（全部技能）→ None；显式列表（可为空 = 无技能）原样保留。
        "skills": (
            list(data["skills"]) if isinstance(data.get("skills"), list) else None
        ),
        "platforms": list(data.get("platforms") or []),
        "inputs": list(data.get("inputs") or []),
        "max_turns": int(data.get("max_turns") or 25),
        "model": str(data.get("model") or ""),
        "gateway": str(data.get("gateway") or ""),
        "status": str(data.get("status") or "active"),
        "model_settings": dict(data.get("model_settings") or {}),
    }


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        items = [str(x).strip() for x in value]
    else:
        items = [x.strip() for x in str(value or "").replace("\n", ",").split(",")]
    return [x for x in items if x]


def _as_inputs(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return [dict(DEFAULT_INPUT)]
    out = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        kind = str(item.get("type") or "string")
        out.append(
            {
                "name": name,
                "type": kind if kind in INPUT_TYPES else "string",
                "required": bool(item.get("required", True)),
                "description": str(item.get("description") or ""),
            }
        )
    return out or [dict(DEFAULT_INPUT)]


def form_to_yaml(name: str, form: dict) -> str:
    """表单字段 → 用户覆盖 YAML 文本；由 save_from_text 负责最终校验和落盘。"""
    if not isinstance(form, dict):
        raise TypeError("form 须为对象")
    path = _user_def_path(name)
    data = _read(path) if path.is_file() else {}
    data["name"] = name
    if name not in builtin_names():
        data["kind"] = str(form.get("kind") or "executor")
    data["title"] = str(form.get("title") or name).strip()
    if str(form.get("tool_name") or "").strip():
        data["tool_name"] = str(form["tool_name"]).strip()
    else:
        data.pop("tool_name", None)

    instructions = str(form.get("instructions_text") or "").strip()
    lang = str(form.get("instructions_lang") or "en")
    if form.get("instructions_kind") == "map" or isinstance(
        data.get("instructions"), dict
    ):
        mapping = (
            dict(data.get("instructions") or {})
            if isinstance(data.get("instructions"), dict)
            else {}
        )
        mapping[lang] = instructions
        data["instructions"] = mapping
    else:
        data["instructions"] = instructions

    for field in LIST_FIELDS:
        data[field] = _as_list(form.get(field))
    # skills 三态不进 LIST_FIELDS：None（未配置）→ 不写键 = 全部技能；
    # [] / 列表 → 原样写入（[] = 无技能）。表单未触碰时保持 None，防止"全部"塌缩成"无"。
    skills = form.get("skills")
    if isinstance(skills, list):
        data["skills"] = _as_list(skills)
    else:
        data.pop("skills", None)
    if name == _builtin_orchestrator_name():
        data.pop("inputs", None)
    else:
        data["inputs"] = _as_inputs(form.get("inputs"))
    try:
        data["max_turns"] = int(form.get("max_turns") or 25)
    except (TypeError, ValueError):
        data["max_turns"] = 25
    for field in ("model", "gateway", "status"):
        value = str(form.get(field) or "").strip()
        if value:
            data[field] = value
        else:
            data.pop(field, None)
    settings = form.get("model_settings")
    if isinstance(settings, dict) and settings:
        data["model_settings"] = dict(settings)
    else:
        data.pop("model_settings", None)
    data.pop("description", None)  # 统一由 title 提供工具描述
    data.pop("snippets", None)  # 共享片段机制已移除；旧配置不再保留无效字段
    data.pop("runtime", None)  # 子 Agent 运行时注入机制已移除
    return dump_yaml(data)


def save_from_form(name: str, form: dict) -> None:
    from my_jarvis.subagents.registry import save_from_text

    save_from_text(name, form_to_yaml(name, form))
