"""V1.2（P0 + REQ-06 原地沉淀）产品体验改进测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from my_jarvis.gateway import app as app_mod
from my_jarvis.gateway import sysconfig
from my_jarvis.gateway.permission import Decision, PermissionEngine
from my_jarvis.gateway.protocol import Entrance

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"
WEBUI_DIR = Path(__file__).parent.parent / "my_jarvis" / "webui"


@pytest.fixture
def isolated_gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离 CONFIG_DIR 下的 jarvis.yaml 与 permissions.yaml，避免污染用户目录。"""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "jarvis.yaml").write_text(
        "system:\n  frozen: false\n  lang: zh-CN\n", encoding="utf-8"
    )
    (cfg_dir / "permissions.yaml").write_text(
        PERM_YAML.read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(app_mod, "CONFIG_DIR", cfg_dir)
    import my_jarvis.gateway.paths as paths_mod

    monkeypatch.setattr(paths_mod, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(app_mod, "TOKEN", "test-v12-token")
    sysconfig._CACHE["mtime"] = None
    sysconfig._CACHE["data"] = {}
    return TestClient(app_mod.app), {"X-Jarvis-Token": "test-v12-token"}


def test_global_freeze_api_and_permission_engine(isolated_gateway):
    client, headers = isolated_gateway
    eng = PermissionEngine(PERM_YAML, platform="darwin")

    # 初始未冻结：写操作放行
    r0 = client.get("/api/freeze", headers=headers)
    assert r0.status_code == 200
    assert r0.json()["frozen"] is False
    assert eng.judge({"tool": "run_command", "command": "git push"}, Entrance.web).decision == Decision.allow

    # 开启全局冻结
    r1 = client.post("/api/freeze", headers=headers, json={"frozen": True})
    assert r1.status_code == 200
    assert r1.json()["frozen"] is True

    # /api/status 同步体现 frozen=True
    st = client.get("/api/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["frozen"] is True

    # 冻结态下：只读仍放行，写与破坏性操作被阻断
    v_ro = eng.judge({"tool": "run_command", "command": "ls -la"}, Entrance.web)
    assert v_ro.decision == Decision.allow
    v_wr = eng.judge({"tool": "run_command", "command": "git push"}, Entrance.web)
    assert v_wr.decision == Decision.deny
    assert v_wr.matched_rule == "global:frozen"
    v_dest = eng.judge({"tool": "run_command", "command": "rm -rf /tmp/x"}, Entrance.web)
    assert v_dest.decision == Decision.deny
    assert v_dest.matched_rule == "global:frozen"

    # 解除全局冻结
    r2 = client.post("/api/freeze", headers=headers, json={"frozen": False})
    assert r2.status_code == 200
    assert r2.json()["frozen"] is False
    assert eng.judge({"tool": "run_command", "command": "git push"}, Entrance.web).decision == Decision.allow


def test_permissions_api_returns_v2_summary(isolated_gateway):
    client, headers = isolated_gateway
    r = client.get("/api/permissions", headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "zero-config-v2"
    assert data["frozen"] is False
    assert len(data["policy_summary"]) == 4
    assert "yaml" in data


@pytest.mark.asyncio
async def test_scheduler_skips_when_frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from my_jarvis.gateway.scheduler import JarvisScheduler
    from my_jarvis.gateway.store import Store

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "jarvis.yaml").write_text("system:\n  frozen: true\n", encoding="utf-8")
    import my_jarvis.gateway.paths as paths_mod

    monkeypatch.setattr(paths_mod, "CONFIG_DIR", cfg_dir)
    sysconfig._CACHE["mtime"] = None
    sysconfig._CACHE["data"] = {}

    store = Store(tmp_path / "jarvis.db")

    class _DummyRouter:
        def __init__(self, s: Store):
            self.store = s

        async def send(self, _out):
            return None

    sched = JarvisScheduler(_DummyRouter(store))
    sid = "sched-freeze-test"
    store.conn.execute(
        "INSERT INTO schedules (id, name, cron, kind, payload_json, push_entrance, enabled, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 1, '2026-12-29T00:00:00')",
        (sid, "freeze test", "0 8 * * *", "llm", '{"prompt":"hi"}', "web"),
    )
    store.conn.commit()

    called = False

    async def _never_called(*_a, **_kw):
        nonlocal called
        called = True
        return "ok", "done"

    monkeypatch.setattr(sched, "_execute", _never_called)
    await sched._fire(sid)
    assert called is False
    row = store.conn.execute("SELECT last_status FROM schedules WHERE id=?", (sid,)).fetchone()
    assert row["last_status"] == "skipped:frozen"


@pytest.mark.asyncio
async def test_workspace_cancel_helper():
    blocker = asyncio.create_task(asyncio.sleep(30))
    app_mod._ACTIVE_CHAT_TASKS["ws-cancel-test"] = {blocker}
    try:
        n = app_mod._cancel_workspace_tasks("ws-cancel-test")
        assert n == 1
        with pytest.raises(asyncio.CancelledError):
            await blocker
    finally:
        app_mod._ACTIVE_CHAT_TASKS.pop("ws-cancel-test", None)


def test_cli_open_no_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    import sys

    from my_jarvis.entrances import cli

    tok_file = tmp_path / "token"
    tok_file.write_text("my-secret-token-123\n", encoding="utf-8")
    monkeypatch.setattr(cli, "TOKEN_PATH", tok_file)
    monkeypatch.setenv("JARVIS_PORT", "18080")
    monkeypatch.setattr(sys, "argv", ["jarvis", "open", "--no-browser"])

    cli.main()
    out = capsys.readouterr().out.strip()
    assert out == "http://127.0.0.1:18080/jarvis#/login?token=my-secret-token-123"


def test_webui_v12_controls_present():
    index_html = (WEBUI_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="pending-btn"' in index_html
    assert 'id="freeze-btn"' in index_html
    assert 'id="freeze-banner"' in index_html

    app_js = (WEBUI_DIR / "app.js").read_text(encoding="utf-8")
    assert "function renderMarkdown(" in app_js
    assert "function openConfirmCenter(" in app_js
    assert "function openOnboardingWizard(" in app_js
    assert 'location.hash.indexOf("#/login?")===0' in app_js

    ws_js = (WEBUI_DIR / "workspaces.js").read_text(encoding="utf-8")
    assert 'id="chat-stop-btn"' in ws_js
    assert 'id="chat-attach-btn"' in ws_js
    assert "renderMarkdown(text)" in ws_js
    assert 'id=ak-distill-now' in ws_js

    cfg_js = (WEBUI_DIR / "config.js").read_text(encoding="utf-8")
    assert "cf-perm" not in cfg_js
    assert "cf-freeze-toggle" in cfg_js
