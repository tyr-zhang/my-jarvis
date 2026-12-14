"""内部设计文档的归属、链接和已取代方案守卫。"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESIGN = ROOT / "docs" / "design"
SITE_DESIGN = ROOT / "site" / "design"


def _markdown_links(path: Path):
    text = path.read_text(encoding="utf-8")
    for target in re.findall(r"(?<!!)\[[^]]+\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        yield target.split("#", 1)[0]


class _DesignAudit(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.section_ids: list[str] = []
        self.h2_ids: list[str] = []
        self.code: list[str] = []
        self._in_code = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.append(values["id"])
        if tag == "section" and values.get("id"):
            self.section_ids.append(values["id"])
        if tag == "h2" and values.get("id"):
            self.h2_ids.append(values["id"])
        if tag == "code":
            self._in_code = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "code":
            self._in_code = False

    def handle_data(self, data: str) -> None:
        if self._in_code:
            self.code.append(data)


def _design_audit(path: Path) -> _DesignAudit:
    parser = _DesignAudit()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser


def test_internal_design_markdown_links_resolve():
    paths = (
        DESIGN / "README.md",
        DESIGN / "detailed-design.md",
        DESIGN / "bots.md",
        ROOT / "docs" / "architecture" / "gateway.md",
    )
    for path in paths:
        for target in _markdown_links(path):
            assert (path.parent / target).resolve().is_file(), (path, target)


def test_public_design_topics_have_one_canonical_index_entry():
    index = (DESIGN / "README.md").read_text(encoding="utf-8")
    public_topics = {path.stem for path in SITE_DESIGN.glob("*.html")}
    linked_topics = set(re.findall(r"\.\./\.\./site/design/([a-z-]+)\.html", index))

    assert public_topics == linked_topics
    assert "已交付" in index and "部分实现" in index
    assert "规划中" in index and "已取代" in index


def test_new_design_pages_have_bilingual_anchors_and_valid_evidence_paths():
    topics = (
        "runtime",
        "agents",
        "sessions-memory",
        "workflow-engine",
        "shortcuts",
        "schedules",
        "integrations",
        "notebooks",
        "processes",
        "security-operations",
    )
    for topic in topics:
        zh = _design_audit(SITE_DESIGN / f"{topic}.html")
        en = _design_audit(ROOT / "site" / "en" / "design" / f"{topic}.html")
        for parser in (zh, en):
            assert len(parser.ids) == len(set(parser.ids)), topic
            assert parser.section_ids or parser.h2_ids, topic
            for code in parser.code:
                value = unescape(code).strip()
                if not value.startswith(("my_jarvis/", "tests/")):
                    continue
                if any(char in value for char in " ,;{}()"):
                    continue
                candidate = re.sub(r":\d+(?:-\d+)?$", "", value.split("::", 1)[0])
                assert (ROOT / candidate).exists(), (topic, value)
        assert zh.section_ids == en.section_ids, topic
        assert zh.h2_ids == en.h2_ids, topic


def test_legacy_system_contracts_are_not_presented_as_current():
    detailed = (DESIGN / "detailed-design.md").read_text(encoding="utf-8")
    gateway = (ROOT / "docs" / "architecture" / "gateway.md").read_text(
        encoding="utf-8"
    )
    legacy_html = (DESIGN / "detailed-design.html").read_text(encoding="utf-8")

    assert "Agents-as-Tools" in detailed
    assert "主 Agent（triage）" not in detailed
    assert "/wecom/callback" not in detailed
    assert "本文不再是当前行为的权威契约" in gateway
    assert "详细设计文档已迁移" in legacy_html


def test_readmes_use_current_executor_names_and_link_design_chapters():
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    chinese = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")

    for text in (english, chinese):
        assert "execute_task" in text
        assert "execute_deck" in text
        assert "execute_plan" not in text
        assert "/design/index.html" in text
    assert "/en/design/index.html" in english
    assert "每个真实动作" in chinese


def test_bot_spec_has_current_m3_status_and_known_consistency_limits():
    text = (DESIGN / "bots.md").read_text(encoding="utf-8")

    assert "M1–M3 已实现" in text
    assert "send_to_bot" in text and "Primary" in text
    assert "重启会丢失" in text
    assert "数据库没有对应的 UNIQUE 约束" in text
    for stale in ("chat 档", "skilled 档", "Bot（tasker 档）", "详见 §9.2"):
        assert stale not in text
