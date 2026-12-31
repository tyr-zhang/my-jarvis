"""从 agency-agents 上游克隆生成随包的机器人人设目录 JSON。

用法（在仓库根目录）：
    uv run python scripts/build_bot_personas.py /path/to/agency-agents-clone

上游是 MIT 许可的公开仓库；生成结果写入
`my_jarvis/bots/personas/personas.json`，并记录 commit 与许可信息。
所有文件 I/O 显式 UTF-8，路径用 pathlib，git 调用用 argv 列表。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "my_jarvis" / "bots" / "personas" / "personas.json"
UPSTREAM = "https://github.com/msitarzewski/agency-agents"
MAX_DESCRIPTION = 8000  # validate_bot 的上限
MAX_NAME = 40
MAX_TITLE = 60
MAX_SUMMARY = 180
MAX_GREETING = 500

DIVISION_ZH = {
    "academic": "学术",
    "design": "设计",
    "engineering": "工程",
    "finance": "财务",
    "game-development": "游戏开发",
    "gis": "地理信息",
    "healthcare": "医疗健康",
    "marketing": "市场营销",
    "paid-media": "付费媒体",
    "product": "产品",
    "project-management": "项目管理",
    "research": "研究",
    "sales": "销售",
    "security": "安全",
    "spatial-computing": "空间计算",
    "specialized": "专项",
    "support": "客户支持",
    "testing": "测试",
}
DIVISION_EMOJI = {
    "academic": "🎓",
    "design": "🎨",
    "engineering": "💻",
    "finance": "💰",
    "game-development": "🎮",
    "gis": "🗺️",
    "healthcare": "🩺",
    "marketing": "📣",
    "paid-media": "🎯",
    "product": "📦",
    "project-management": "📋",
    "research": "🔍",
    "sales": "📈",
    "security": "🛡️",
    "spatial-computing": "🥽",
    "specialized": "✨",
    "support": "🛟",
    "testing": "🧪",
}
COLOR_NAMES = {
    "blue": "#3B82F6",
    "cyan": "#06B6D4",
    "green": "#22C55E",
    "red": "#EF4444",
    "orange": "#F97316",
    "yellow": "#EAB308",
    "purple": "#A855F7",
    "pink": "#EC4899",
    "indigo": "#6366F1",
    "teal": "#14B8A6",
    "gray": "#64748B",
    "grey": "#64748B",
    "lime": "#84CC16",
    "violet": "#8B5CF6",
    "amber": "#F59E0B",
    "emerald": "#10B981",
    "sky": "#0EA5E9",
    "fuchsia": "#D946EF",
    "white": "#E2E8F0",
    "black": "#1E293B",
    "slate": "#475569",
    "rose": "#F43F5E",
}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_SLUG = re.compile(r"[^a-z0-9]+")


def _clip(value: object, cap: int) -> str:
    return str(value or "").strip()[:cap]


def _emoji(value: object, group: str) -> str:
    text = str(value or "").strip()
    # 表单 maxlength=4 按 UTF-16 码元计数
    if text and len(text.encode("utf-16-le")) // 2 <= 4:
        return text
    return DIVISION_EMOJI.get(group, "🤖")


def _color(value: object, fallback: str) -> str:
    text = str(value or "").strip()
    if _HEX.match(text):
        return text
    return COLOR_NAMES.get(text.lower(), fallback)


def _frontmatter(text: str) -> tuple[dict, str]:
    parts = text.split("---", 2)
    if not text.startswith("---") or len(parts) < 3:
        return {}, text
    try:
        data = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}, text
    return (data if isinstance(data, dict) else {}), parts[2].strip()


def _commit(clone: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    return (r.stdout or "").strip()[:40] if r.returncode == 0 else ""


def build(clone: Path) -> dict:
    divisions_raw = json.loads((clone / "divisions.json").read_text(encoding="utf-8"))
    divisions = divisions_raw.get("divisions", {})
    templates: list[dict] = []
    for group, meta in sorted(divisions.items()):
        folder = clone / group
        if not folder.is_dir():
            continue
        label = str(meta.get("label") or group)
        color = _color(meta.get("color"), "#4f7cff")
        for path in sorted(folder.rglob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            fm, body = _frontmatter(text)
            if not fm.get("name") or not fm.get("description"):
                continue
            name = _clip(fm["name"], MAX_NAME)
            title = _clip(fm["description"], MAX_TITLE)
            summary = _clip(fm["description"], MAX_SUMMARY)
            rel = path.relative_to(clone).with_suffix("").as_posix()
            slug = _SLUG.sub("-", rel.lower()).strip("-")
            description = f"# {name}\n\n{body}"[:MAX_DESCRIPTION]
            templates.append(
                {
                    "id": f"aa-{slug}",
                    "group": group,
                    "group_label": label,
                    "group_label_zh": DIVISION_ZH.get(group, label),
                    "name": name,
                    "title": title,
                    "description": description,
                    "summary": summary,
                    "greeting": _clip(
                        f"Hi, I'm {name}. {fm.get('vibe') or ''}", MAX_GREETING
                    ),
                    "vibe": _clip(fm.get("vibe"), 200),
                    "avatar_emoji": _emoji(fm.get("emoji"), group),
                    "avatar_color": _color(fm.get("color"), color),
                    "source": "agency-agents",
                    "path": rel,
                }
            )
    counts: dict[str, int] = {}
    for t in templates:
        counts[t["group"]] = counts.get(t["group"], 0) + 1
    return {
        "source": {
            "repo": UPSTREAM,
            "commit": _commit(clone),
            "license": "MIT",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "note": "Persona text comes from the agency-agents project (MIT). "
            "Rebuild with scripts/build_bot_personas.py <upstream-clone>.",
        },
        "divisions": [
            {
                "id": g,
                "label": str(m.get("label") or g),
                "label_zh": DIVISION_ZH.get(g, str(m.get("label") or g)),
                "color": _color(m.get("color"), "#4f7cff"),
                "emoji": DIVISION_EMOJI.get(g, "🤖"),
                "count": counts.get(g, 0),
            }
            for g, m in sorted(divisions.items())
        ],
        "templates": templates,
    }


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "usage: uv run python scripts/build_bot_personas.py <upstream-clone>",
            file=sys.stderr,
        )
        return 2
    clone = Path(sys.argv[1]).expanduser().resolve()
    if not (clone / "divisions.json").is_file():
        print(f"not an agency-agents clone: {clone}", file=sys.stderr)
        return 2
    data = build(clone)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"wrote {OUT} · {len(data['templates'])} personas · "
        f"{len(data['divisions'])} divisions · {OUT.stat().st_size} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
