"""codegraph 只读工具：argv 拼装、权限审计、不可信数据边界与参数限制。"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import Entrance
from my_jarvis.gateway.store import Store
from my_jarvis.tools.context import CURRENT_CTX, ToolContext


@pytest.fixture()
def kb_env(tmp_path, monkeypatch):
    from my_jarvis.gateway import paths
    from my_jarvis.knowledge import registry

    monkeypatch.setattr(paths, "KNOWLEDGE_DIR", tmp_path / "knowledge")
    monkeypatch.setattr(paths, "KNOWLEDGE_REPOS_DIR", tmp_path / "knowledge" / "repos")
    fake_bin = tmp_path / "codegraph"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CODEGRAPH_BIN", str(fake_bin))
    repo = registry.add_repo("https://github.com/example/repo")
    return tmp_path, registry, repo, fake_bin


def _make_ctx(tmp_path: Path):
    store = Store(tmp_path / "tools.db")
    cfg = tmp_path / "permissions.yaml"
    cfg.write_text("version: 1\nrules: []\n", encoding="utf-8")
    engine = PermissionEngine(cfg)

    async def _send(_msg):
        return None

    return ToolContext(
        entrance=Entrance.web,
        session_id="sess-codegraph",
        engine=engine,
        store=store,
        send=_send,
    )


def test_codegraph_tools_in_catalog_and_yaml():
    from my_jarvis.subagents.catalog import TOOL_CATALOG, resolve_tools

    names = {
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
    }
    assert names <= set(TOOL_CATALOG)
    tools, missing = resolve_tools(names)
    assert not missing and len(tools) == len(names)
    root = (
        Path(__file__).resolve().parent.parent / "my_jarvis" / "subagents" / "builtin"
    )
    for name in ("task_execute.yaml", "skill_execute.yaml"):
        text = (root / name).read_text(encoding="utf-8")
        for tool in names:
            assert f"- {tool}" in text, (name, tool)


def test_build_argv_binds_registered_clone_only(kb_env):
    from my_jarvis.knowledge import graph

    _, _, repo, fake_bin = kb_env
    argv = graph.build_argv(
        "query", repo["id"], {"limit": 9999, "json_output": True}, ["my_func"]
    )
    assert argv[0] == str(fake_bin) and argv[1] == "query"
    assert "-p" in argv and argv[argv.index("-p") + 1].endswith(repo["name"])
    assert "-l" in argv and "200" in argv  # clamped
    assert "-j" in argv and argv[-1] == "my_func"
    with pytest.raises(ValueError):
        graph.build_argv("query", "kb-notregistered", {}, ["x"])
    with pytest.raises(ValueError):
        graph.build_argv("init", repo["id"], {}, [])


def test_status_uses_positional_path_and_rejects_option_injection(kb_env):
    from my_jarvis.knowledge import graph

    _, _, repo, _ = kb_env
    argv = graph.build_argv("status", repo["id"], {"json_output": True})
    assert "-p" not in argv and argv[-1].endswith(repo["name"])
    with pytest.raises(ValueError):
        graph.build_argv("query", repo["id"], {}, ["--evil"])
    with pytest.raises(ValueError):
        graph.build_argv("query", repo["id"], {}, ["x" * 3000])


def test_node_file_mode_containment(kb_env):
    from my_jarvis.knowledge import graph

    _, _, repo, _ = kb_env
    argv = graph.build_argv("node", repo["id"], {"file": "src/main.py"}, [])
    assert "src/main.py" in argv
    with pytest.raises(ValueError):
        graph.build_argv("node", repo["id"], {"file": "../secret.py"}, [])
    with pytest.raises(ValueError):
        graph.build_argv("files", repo["id"], {"format": "evil"}, [])


def test_tool_guard_is_readonly_audited_and_wraps_untrusted(kb_env, monkeypatch):
    from my_jarvis.tools import codegraph as tool_mod

    tmp, _, repo, _ = kb_env
    ctx = _make_ctx(tmp)

    async def fake_run(command, repo_id, options=None, positionals=None):
        return {
            "ok": True,
            "output": "src/main.py:42 func()",
            "exit_code": 0,
            "duration_ms": 12,
            "truncated": False,
            "hint": "",
        }

    monkeypatch.setattr(tool_mod.graph, "run_query", fake_run)
    token = CURRENT_CTX.set(ctx)
    try:
        out = asyncio.run(
            tool_mod._query("codegraph_query", "query", repo["id"], {}, ["my_func"])
        )
    finally:
        CURRENT_CTX.reset(token)
    assert "<untrusted_data" in out and "src/main.py:42" in out
    assert ctx.tainted is True
    row = ctx.store.conn.execute(
        "SELECT * FROM audit_log WHERE tool_name='codegraph_query'"
    ).fetchone()
    assert row["decision"] == "allow" and row["exit_code"] == 0
    assert "args" not in (row["params_json"] or "")
    assert "path" not in (row["params_json"] or "")


def test_run_query_output_cap_timeout_and_missing_index_hint(kb_env, monkeypatch):
    from my_jarvis.knowledge import graph

    _, _, repo, _ = kb_env

    def long_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout="A" * 30000, stderr="")

    monkeypatch.setattr(graph.subprocess, "run", long_run)
    result = asyncio.run(graph.run_query("files", repo["id"]))
    assert result["truncated"] is True and "已截断" in result["output"]
    assert "codegraph init" in result["hint"]

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 90)

    monkeypatch.setattr(graph.subprocess, "run", timeout)
    result = asyncio.run(graph.run_query("files", repo["id"]))
    assert result["ok"] is False and "超时" in result["output"]


def test_find_codegraph_optional_and_platform_branch(kb_env, monkeypatch):
    from my_jarvis.knowledge import graph

    tmp, _, _, fake_bin = kb_env
    assert graph.find_codegraph() == fake_bin
    monkeypatch.setenv("JARVIS_CODEGRAPH_BIN", str(tmp / "missing"))
    monkeypatch.setattr(graph.shutil, "which", lambda _: None)
    monkeypatch.setattr(graph.sys, "platform", "win32")
    assert graph.find_codegraph() is None
    result = asyncio.run(graph.run_query("files", "kb-any"))
    assert result["ok"] is False and "未安装 codegraph" in result["output"]
