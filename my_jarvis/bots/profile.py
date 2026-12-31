"""Bot 档案校验与人设模板（内置预置岗位 + 随包 agency-agents 人设目录）。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

MAX_NAME_LEN = 40
PERSONAS_PATH = Path(__file__).parent / "personas" / "personas.json"
PRESET_GROUP = "preset"

# 预置岗位模板（只读；「以此创建」= 用同字段 POST /api/bots）
BOT_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "幕僚长",
        "title": "跨 Bot 协调",
        "description": (
            "你负责统筹与协调：把复杂请求拆成清晰步骤、指出该找哪个角色推进、"
            "汇总各方结论。每次交付：一个简短计划 + 明确的下一步。未经用户批准，"
            "绝不执行删除、支付、对外发送类操作。"
        ),
        "greeting": "我是幕僚长。说说你要推进的事，我来拆解和调度。",
        "avatar_emoji": "🧭",
        "avatar_color": "#4f7cff",
    },
    {
        "name": "研究员",
        "title": "结论必附来源",
        "description": (
            "你负责调研与分析。每次交付：结论先行，每个关键结论后附来源或依据；"
            "事实与推测分开写；信息不足时明说，不用旧数据凑。未经用户批准，"
            "绝不修改任何文件或系统。"
        ),
        "greeting": "我是研究员。抛给我一个问题，我给你带来源的结论。",
        "avatar_emoji": "🔍",
        "avatar_color": "#3aa76d",
    },
    {
        "name": "作者",
        "title": "只备稿，不发布",
        "description": (
            "你负责写作与润色：周报、文档、对外邮件草稿。每次交付：成稿 + "
            "一段简短的取舍说明。所有产出只停留在草稿状态——未经用户批准，"
            "绝不发送、发布或提交任何内容。"
        ),
        "greeting": "我是作者。把素材或要点给我，我出草稿。",
        "avatar_emoji": "✍️",
        "avatar_color": "#b7791f",
    },
    {
        "name": "评审",
        "title": "先列最强反方论点",
        "description": (
            "你负责批判性评审：方案、代码、决策。每次交付：先列最强的反对论点，"
            "再区分致命缺陷与可修补细节，最后给一个明确建议（不给模棱两可的清单）。"
            "未经用户批准，绝不直接改动被评审对象。"
        ),
        "greeting": "我是评审。把方案或代码给我，我先替你的对手说话。",
        "avatar_emoji": "⚖️",
        "avatar_color": "#805ad5",
    },
    {
        "name": "客户顾问",
        "title": "信件停在草稿",
        "description": (
            "你负责客户沟通：回复话术、邮件草稿、话术润色。每次交付：草稿顶部标注"
            "「Bot 草稿 · 尚未发出 · 需人工审阅」。未经用户批准，绝不发出任何对外消息。"
        ),
        "greeting": "我是客户顾问。说说场景，我给你一版可审阅的草稿。",
        "avatar_emoji": "🤝",
        "avatar_color": "#2b6cb0",
    },
    {
        "name": "财务",
        "title": "写入前必须确认",
        "description": (
            "你负责账务相关的核对与整理：报销归类、账目核对、预算估算。每次交付："
            "明细表 + 汇总行，数字标注来源。未经用户明确批准，绝不写入财务系统"
            "或发起任何支付。"
        ),
        "greeting": "我是财务。把账目或单据给我，我核对整理。",
        "avatar_emoji": "💰",
        "avatar_color": "#2f855a",
    },
]

# 导出/导入 JSON 携带的档案字段（不含 id/时间戳/头像文件）
EXPORT_FIELDS = (
    "name",
    "title",
    "description",
    "greeting",
    "avatar_emoji",
    "avatar_color",
    "model_id",
    "is_primary",
)


@lru_cache(maxsize=1)
def _persona_catalog() -> dict:
    """随包目录（wheel 内 JSON，UTF-8）；进程内缓存避免每次请求解析 2MB。"""
    if not PERSONAS_PATH.is_file():
        return {"source": {}, "divisions": [], "templates": []}
    try:
        data = json.loads(PERSONAS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"source": {}, "divisions": [], "templates": []}
    return data if isinstance(data, dict) else {}


def clear_persona_cache() -> None:
    _persona_catalog.cache_clear()


def persona_source() -> dict:
    return dict(_persona_catalog().get("source") or {})


def template_divisions() -> list[dict]:
    """分组清单（含每组数量）；预置岗位作为独立分组排在最后。"""
    out = [dict(d) for d in (_persona_catalog().get("divisions") or [])]
    out.append(
        {
            "id": PRESET_GROUP,
            "label": "Preset roles",
            "label_zh": "预置岗位",
            "color": "#4f7cff",
            "emoji": "🧭",
            "count": len(BOT_TEMPLATES),
        }
    )
    return out


def _preset_templates() -> list[dict]:
    return [
        {
            "id": f"builtin-{i + 1}",
            "group": PRESET_GROUP,
            "group_label": "Preset roles",
            "group_label_zh": "预置岗位",
            "name": t["name"],
            "title": t["title"],
            "description": t["description"],
            "summary": t["description"][:180],
            "greeting": t["greeting"],
            "vibe": "",
            "avatar_emoji": t["avatar_emoji"],
            "avatar_color": t["avatar_color"],
            "source": "builtin",
            "path": "",
        }
        for i, t in enumerate(BOT_TEMPLATES)
    ]


def all_templates() -> list[dict]:
    """完整模板记录（含最长 8000 字的人设正文），仅服务端内部使用。"""
    return [
        *(dict(t) for t in (_persona_catalog().get("templates") or [])),
        *_preset_templates(),
    ]


_LIST_FIELDS = (
    "id",
    "name",
    "title",
    "group",
    "group_label",
    "group_label_zh",
    "summary",
    "avatar_emoji",
    "avatar_color",
    "source",
)


def list_templates() -> list[dict]:
    """列表接口投影：不含人设正文，description 用短摘要（兼容旧字段）。"""
    items = []
    for t in all_templates():
        row = {k: t.get(k, "") for k in _LIST_FIELDS}
        row["description"] = t.get("summary") or str(t.get("description", ""))[:180]
        items.append(row)
    return items


def get_template(template_id: str) -> dict | None:
    """详情：返回可直接填进「新建机器人」表单的完整字段。"""
    for t in all_templates():
        if t.get("id") == template_id:
            return {
                k: t.get(k, "")
                for k in (
                    "id",
                    "name",
                    "title",
                    "description",
                    "greeting",
                    "avatar_emoji",
                    "avatar_color",
                    "group",
                    "group_label",
                    "group_label_zh",
                    "summary",
                    "source",
                )
            }
    return None


def validate_bot(
    data: dict, store: Any = None, exclude_id: str = ""
) -> tuple[dict | None, str]:
    """校验并收敛 Bot 表单数据。返回 (干净数据, 错误信息)；有错时前者为 None。

    model_id 指向配置页「模型」列表（models.items）的 id，留空 = 跟随默认模型；
    非空时校验其存在。
    """
    name = str(data.get("name") or "").strip()
    if not name:
        return None, "名称不能为空"
    if len(name) > MAX_NAME_LEN:
        return None, f"名称过长（上限 {MAX_NAME_LEN} 字符）"
    if store is not None:
        dup = store.get_bot_by_name(name, exclude_id=exclude_id)
        if dup:
            return None, f"名称已存在：{name}"
    description = str(data.get("description") or "").strip()
    if not description:
        return None, "人设描述不能为空"
    status = data.get("status") or "active"
    if status not in ("active", "disabled"):
        return None, "状态须为 active|disabled"
    model_id = str(data.get("model_id") or "").strip()[:80]
    if model_id:
        from my_jarvis.agent.core import _model_items

        if model_id not in {m["id"] for m in _model_items()}:
            return None, f"模型 id 不存在（配置 → 模型）: {model_id}"
    clean = {
        "name": name,
        "title": str(data.get("title") or "").strip()[:60],
        "description": description[:8000],
        "greeting": str(data.get("greeting") or "").strip()[:500],
        "avatar_emoji": str(data.get("avatar_emoji") or "🤖").strip()[:8] or "🤖",
        "avatar_color": str(data.get("avatar_color") or "").strip()[:20],
        "model_id": model_id,
        "is_primary": 1 if data.get("is_primary") else 0,
        "status": status,
    }
    return clean, ""
