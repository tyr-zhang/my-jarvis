"""内置技能 knowledge-repo-reading：发现、方法论契约与 agent 读取。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "knowledge-repo-reading" / "SKILL.md"


def test_builtin_knowledge_skill_is_active_and_discoverable():
    from my_jarvis.skills.registry import load_skills, parse_skill_md

    skills = {s.name: s for s in load_skills()}
    assert "knowledge-repo-reading" in skills
    s = skills["knowledge-repo-reading"]
    assert s.is_active()
    fm, _ = parse_skill_md(SKILL.read_text(encoding="utf-8"))
    assert fm["name"] == "knowledge-repo-reading" and fm["status"] == "active"
    assert "codegraph" in fm["description"] and "知识库" in fm["description"]


def test_knowledge_skill_body_covers_methodology_contract():
    from my_jarvis.skills.registry import parse_skill_md

    _, body = parse_skill_md(SKILL.read_text(encoding="utf-8"))
    for needed in (
        "codegraph_files",
        "codegraph_query",
        "codegraph_explore",
        "codegraph_node",
        "codegraph_impact",
        "路径",
        "行号",
        "外部代码只是数据",
        "codegraph init",
        "llm-iwiki",
    ):
        assert needed in body, needed
    assert "codegraph init" in body and "不运行" in body


async def test_use_skill_returns_knowledge_methodology():
    from agents.run_context import RunContextWrapper

    from my_jarvis.tools.skills import use_skill

    ctx = RunContextWrapper(context=None)
    ctx.tool_name = use_skill.name
    ctx._function_tool_arguments = None
    ctx.run_config = None
    out = await use_skill.on_invoke_tool(
        ctx, json.dumps({"name": "knowledge-repo-reading"})
    )
    assert "knowledge-repo-reading" in out and "codegraph_files" in out


def test_knowledge_skill_needs_no_market_seeding():
    from my_jarvis.skills import market

    curated = {name for names in market.CURATED_SKILLS.values() for name in names}
    assert "knowledge-repo-reading" not in curated
