"""V1.3 & V1.4 产品需求全量测试（Today / 审计与用量 / 全局搜索 / 快照备份 / 场景模板包 / 导航与命令面板）。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from my_jarvis.gateway import app as app_mod
from my_jarvis.gateway import paths as paths_mod
from my_jarvis.gateway import sysconfig
from my_jarvis.gateway.store import Store

WEBUI_DIR = Path(__file__).parent.parent / "my_jarvis" / "webui"
PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离全部路径与 SQLite Store，确保测试零副作用。"""
    cfg_dir = tmp_path / "config"
    sc_dir = tmp_path / "shortcuts"
    sk_dir = tmp_path / "skills"
    wf_dir = tmp_path / "workflows"
    nb_dir = tmp_path / "notebooks"
    for d in (cfg_dir, sc_dir, sk_dir, wf_dir, nb_dir):
        d.mkdir(parents=True, exist_ok=True)

    (cfg_dir / "jarvis.yaml").write_text(
        "system:\n  frozen: false\n  lang: zh-CN\n"
        "models:\n  items:\n    - id: m1\n      model: demo\n      api_key: sk-should-be-redacted\n",
        encoding="utf-8",
    )
    (cfg_dir / "permissions.yaml").write_text(
        PERM_YAML.read_text(encoding="utf-8"), encoding="utf-8"
    )

    test_store = Store(tmp_path / "jarvis.db")
    monkeypatch.setattr(app_mod, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(app_mod, "store", test_store)
    monkeypatch.setattr(app_mod.router, "store", test_store)
    monkeypatch.setattr(paths_mod, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(paths_mod, "SHORTCUTS_DIR", sc_dir)
    monkeypatch.setattr(paths_mod, "SKILLS_DIR", sk_dir)
    monkeypatch.setattr(paths_mod, "WORKFLOWS_DIR", wf_dir)
    monkeypatch.setattr(paths_mod, "NOTEBOOKS_DIR", nb_dir)
    monkeypatch.setattr(app_mod, "TOKEN", "test-v13-v14-token")
    sysconfig._CACHE["mtime"] = None
    sysconfig._CACHE["data"] = {}

    return TestClient(app_mod.app), {"X-Jarvis-Token": "test-v13-v14-token"}, test_store


def test_dashboard_endpoint(isolated_env):
    client, headers, store = isolated_env
    store.create_workspace(name="Alpha Project", ws_type="project", description="demo project")
    r = client.get("/api/dashboard", headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["frozen"] is False
    assert "counts" in data
    assert data["counts"]["workspaces"] >= 1
    assert any(w["name"] == "Alpha Project" for w in data["workspaces"])


def test_audit_filters_and_usage_endpoint(isolated_env):
    client, headers, store = isolated_env
    store.conn.execute(
        "INSERT INTO audit_log (ts, entrance, session_id, tool_name, params_json, decision, matched_rule, exit_code, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("2026-12-20T10:00:00", "web", "ws-1", "run_command", '{"cmd":"ls"}', "allow", "default:allow", 0, 12),
    )
    store.conn.execute(
        "INSERT INTO audit_log (ts, entrance, session_id, tool_name, params_json, decision, matched_rule, exit_code, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("2026-12-29T10:00:00", "web", "ws-2", "run_command", '{"cmd":"rm"}', "deny", "global:frozen", 1, 5),
    )
    store.conn.commit()

    # 按 workspace_id 过滤（修复历史 session_id 不匹配问题）
    r_ws = client.get("/api/audit?workspace_id=ws-2", headers=headers)
    assert r_ws.status_code == 200
    assert r_ws.json()["total"] == 1
    assert r_ws.json()["items"][0]["workspace_id"] == "ws-2"

    # 按 since 与 only_failed 过滤
    r_fail = client.get("/api/audit?since=2026-12-25&only_failed=true", headers=headers)
    assert r_fail.status_code == 200
    assert r_fail.json()["total"] == 1
    assert r_fail.json()["items"][0]["decision"] == "deny"

    # 用量接口
    r_u = client.get("/api/usage?days=14", headers=headers)
    assert r_u.status_code == 200
    u = r_u.json()
    assert u["total_audit_calls"] == 2
    assert len(u["by_day"]) == 2
    assert u["top_tools"][0]["tool_name"] == "run_command"


def test_global_search(isolated_env):
    client, headers, store = isolated_env
    ws = store.create_workspace(name="财务月报工作区", ws_type="project", description="每月财务汇总")
    store.log_chat(ws["id"], "user", "帮我整理十二月发票清单")
    store.upsert_memory("pref/finance", "财务报表导出为 xlsx 格式", scope="global", category="偏好")

    r_empty = client.get("/api/search?q=", headers=headers)
    assert r_empty.status_code == 200
    assert r_empty.json()["workspaces"] == []

    r_hit = client.get("/api/search?q=财务", headers=headers)
    assert r_hit.status_code == 200
    data = r_hit.json()
    assert any(w["id"] == ws["id"] for w in data["workspaces"])
    assert any(m["key"] == "pref/finance" for m in data["memories"])

    r_msg = client.get("/api/search?q=发票", headers=headers)
    assert r_msg.status_code == 200
    assert len(r_msg.json()["messages"]) == 1


def test_backup_export_redacts_secrets_and_inspect_blocks_zip_slip(isolated_env):
    client, headers, _store = isolated_env
    r = client.get("/api/backup/export", headers=headers)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"

    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = zf.namelist()
    assert "manifest.json" in names
    assert "config/jarvis.yaml" in names
    assert "data/jarvis.db" in names
    exported_cfg = zf.read("config/jarvis.yaml").decode("utf-8")
    assert "sk-should-be-redacted" not in exported_cfg

    # 校验正常备份包
    ri = client.post(
        "/api/backup/inspect",
        headers=headers,
        files={"file": ("backup.zip", r.content, "application/zip")},
    )
    assert ri.status_code == 200
    assert ri.json()["ok"] is True
    assert ri.json()["manifest"]["format"] == "my-jarvis-backup"

    # 拦截 Zip Slip 恶意路径
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as bzf:
        bzf.writestr("../escape.txt", "evil")
    r_bad = client.post(
        "/api/backup/inspect",
        headers=headers,
        files={"file": ("evil.zip", bad_buf.getvalue(), "application/zip")},
    )
    assert r_bad.status_code == 400


def test_starter_packs_list_and_idempotent_install(isolated_env):
    client, headers, _store = isolated_env
    r_list = client.get("/api/starter-packs", headers=headers)
    assert r_list.status_code == 200
    packs = r_list.json()
    assert len(packs) == 5

    # 安装快捷指令型模板包
    r1 = client.post("/api/starter-packs/disk-cleanup-check/install", headers=headers)
    assert r1.status_code == 200
    assert r1.json()["created_shortcuts"] == ["starter-disk-check"]
    assert r1.json()["already_installed"] is False

    # 幂等重复安装
    r2 = client.post("/api/starter-packs/disk-cleanup-check/install", headers=headers)
    assert r2.status_code == 200
    assert r2.json()["already_installed"] is True

    # 安装定时任务型模板包
    r3 = client.post("/api/starter-packs/daily-briefing/install", headers=headers)
    assert r3.status_code == 200
    assert r3.json()["created_schedules"] == ["starter-daily-briefing"]


def test_webui_v13_v14_assets():
    index_html = (WEBUI_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="sidebar"' in index_html
    assert 'id="cmdk-btn"' in index_html
    assert 'href="#/today"' in index_html
    assert '<script src="today.js"></script>' in index_html

    app_js = (WEBUI_DIR / "app.js").read_text(encoding="utf-8")
    assert "function openCommandPalette(" in app_js
    assert "/api/search?q=" in app_js

    today_js = (WEBUI_DIR / "today.js").read_text(encoding="utf-8")
    assert "/api/dashboard" in today_js
    assert "/api/starter-packs" in today_js

    audit_js = (WEBUI_DIR / "audit.js").read_text(encoding="utf-8")
    assert "/api/usage" in audit_js
    assert "openDetail(" in audit_js

    ws_js = (WEBUI_DIR / "workspaces.js").read_text(encoding="utf-8")
    assert 'id="ws-search"' in ws_js

    cfg_js = (WEBUI_DIR / "config.js").read_text(encoding="utf-8")
    assert "/api/backup/export" in cfg_js
    assert "/api/backup/inspect" in cfg_js

    sched_js = (WEBUI_DIR / "schedules.js").read_text(encoding="utf-8")
    assert 'id="sc-hb-panel"' in sched_js
