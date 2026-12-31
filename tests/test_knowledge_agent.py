"""知识库专用子 agent：定义装配、工具归属与确认/审计闸门。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILTIN = ROOT / "my_jarvis" / "subagents" / "builtin"


def test_knowledge_base_agent_is_assembled_and_routed():
    from my_jarvis.subagents.catalog import TOOL_CATALOG, resolve_tools
    from my_jarvis.subagents.registry import build, load

    agents = load()
    assert agents.errors == {} and agents.cyclic == set()
    d = next(x for x in agents.executors() if x.name == "knowledge_base")
    assert d.tool_name == "execute_knowledge_base" and d.title == "知识库 agent"
    assert d.skills == ["knowledge-repo-reading"]
    expected = {
        "use_skill",
        "read_skill_file",
        "knowledge_list_repos",
        "knowledge_add_repo",
        "knowledge_sync_repo",
        "knowledge_sync_all",
        *(
            f"codegraph_{c}"
            for c in (
                "files",
                "status",
                "query",
                "explore",
                "context",
                "node",
                "callers",
                "callees",
                "impact",
                "affected",
            )
        ),
    }
    assert set(d.tools) == expected
    tools, missing = resolve_tools(d.tools)
    assert not missing and len(tools) == len(expected)
    for tool in tools:
        assert tool.name in TOOL_CATALOG

    orch = agents.orchestrator()
    assert "knowledge_base" in orch.subagents
    assert "execute_knowledge_base" in orch.instructions_for(None)
    built = build()
    assert built.executor_tools["knowledge_base"].name == "execute_knowledge_base"
    assert "knowledge_base" not in built.skipped
    for name in ("task_execute", "skill_execute"):
        other = next(x for x in agents.executors() if x.name == name)
        assert not any(t.startswith("codegraph_") for t in other.tools)


def test_registration_is_critical_but_queries_and_sync_are_not():
    from my_jarvis.gateway.permission import PermissionEngine

    assert PermissionEngine.is_critical({"tool": "knowledge_add_repo", "risk": "write"})
    assert not PermissionEngine.is_critical(
        {"tool": "codegraph_query", "risk": "readonly"}
    )
    assert not PermissionEngine.is_critical(
        {"tool": "knowledge_sync_repo", "risk": "write"}
    )
    # 工具的 guard dict 不放 args/url，避免查询词命中凭据/配置标记
    assert not PermissionEngine.is_critical(
        {"tool": "codegraph_query", "risk": "readonly", "repo_id": "keychain"}
    )
    src = (ROOT / "my_jarvis" / "tools" / "knowledge.py").read_text(encoding="utf-8")
    assert '"knowledge_add_repo", "write"' in src
    assert '{"tool": tool_name, "risk": risk' in src


def _tools_ctx(tmp_path: Path):
    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import ToolContext

    store = Store(tmp_path / "agent.db")
    cfg = tmp_path / "permissions.yaml"
    cfg.write_text("version: 1\nrules: []\n", encoding="utf-8")

    async def _send(_msg):
        return None

    return ToolContext(
        entrance=Entrance.web,
        session_id="sess-kb-agent",
        engine=PermissionEngine(cfg),
        store=store,
        send=_send,
    )


def test_knowledge_tools_are_audited_with_subagent_label(tmp_path, monkeypatch):
    from my_jarvis.tools import knowledge as mod
    from my_jarvis.tools.context import CURRENT_CTX, CURRENT_SUBAGENT

    ctx = _tools_ctx(tmp_path)
    monkeypatch.setattr(
        mod.kb,
        "load_repos",
        lambda: [
            {
                "id": "kb-1",
                "name": "demo",
                "url": "https://github.com/a/demo",
                "status": "ready",
                "index_state": "ready",
                "last_sync_at": "t",
                "last_commit": "abc",
                "last_error": "",
                "index_error": "",
            }
        ],
    )

    async def fake_sync(rid):
        return {
            "ok": True,
            "id": rid,
            "commit": "abc",
            "index": {"ok": True, "command": "sync"},
        }

    monkeypatch.setattr(mod.kb_sync, "sync_repo", fake_sync)
    token = CURRENT_CTX.set(ctx)
    sub = CURRENT_SUBAGENT.set("jarvis-core>knowledge_base")
    try:
        listing = asyncio.run(mod._list_repos_impl())
        assert "kb-1" in listing and "demo" in listing
        out = asyncio.run(mod._sync_repo_impl("kb-1"))
        assert "同步成功" in out
    finally:
        CURRENT_CTX.reset(token)
        CURRENT_SUBAGENT.reset(sub)
    rows = ctx.store.conn.execute(
        "SELECT * FROM audit_log WHERE tool_name LIKE 'knowledge_%'"
    ).fetchall()
    assert {r["tool_name"] for r in rows} == {
        "knowledge_list_repos",
        "knowledge_sync_repo",
    }
    for r in rows:
        assert r["decision"] == "allow" and r["exit_code"] == 0
        assert json.loads(r["params_json"])["subagent"] == "jarvis-core>knowledge_base"
