"""v1.0 新能力测试：会话记忆 / WS 鉴权 / 同步 chat / 调度 API / 确认闭环 / 脚本状态。"""
from __future__ import annotations

import asyncio
import importlib
import os
from pathlib import Path

import pytest

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


# ── 会话管理 ──

class TestSessionManager:
    def test_same_session_same_instance(self, tmp_path):
        from my_jarvis.gateway.session import SessionManager
        sm = SessionManager(tmp_path / "s.db")
        a, b = sm.get("cli-abc123"), sm.get("cli-abc123")
        assert a is b
        assert sm.get("web-xyz") is not a

    def test_sanitize_session_id(self):
        from my_jarvis.gateway.session import sanitize_session_id
        sid = sanitize_session_id("weird/../id with space!@#")
        assert all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-" for c in sid)
        assert len(sanitize_session_id("x" * 200)) <= 64


# ── App 级测试（TestClient + 独立 JARVIS_HOME）──

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """独立 JARVIS_HOME 启动 app（reload 以重新绑定路径常量）。"""
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    import my_jarvis.gateway.paths as paths
    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod
    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod
    importlib.reload(memory_mod)
    import my_jarvis.gateway.router as router_mod
    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod
    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"echo: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


class TestWSAuth:
    def test_ws_reject_no_token(self, client):
        c, app_mod = client
        with pytest.raises(Exception):
            with c.websocket_connect("/api/ws"):
                pass  # 无 token → 握手拒绝

    def test_ws_reject_bad_token(self, client):
        c, app_mod = client
        with pytest.raises(Exception):
            with c.websocket_connect("/api/ws?token=wrong-token"):
                pass

    def test_ws_accept_valid_token(self, client):
        c, app_mod = client
        with c.websocket_connect(f"/api/ws?token={app_mod.TOKEN}") as ws:
            ws.send_json({"entrance": "cli", "text": "你好"})
            out = ws.receive_json()
            assert out["text"] == "echo: 你好"
            assert out["session_id"]


class TestChatAPI:
    def test_chat_returns_reply(self, client):
        c, app_mod = client
        r = c.post("/api/chat", headers={"X-Jarvis-Token": app_mod.TOKEN},
                   json={"text": "看下磁盘", "entrance": "cli"})
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        assert data["reply"] == "echo: 看下磁盘"
        assert data["session_id"]

    def test_chat_unauthorized(self, client):
        c, app_mod = client
        r = c.post("/api/chat", json={"text": "hi"})
        assert r.status_code == 401


class TestSchedulesAPI:
    def test_crud(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 新增（LLM 推理）
        r = c.post("/api/schedules", headers=h,
                   json={"name": "早报", "cron": "0 8 * * *", "kind": "llm",
                         "payload": {"prompt": "早报"}})
        assert r.status_code == 200 and r.json()["ok"], r.text
        sid = r.json()["id"]
        items = c.get("/api/schedules", headers=h).json()["items"]
        row = next(s for s in items if s["id"] == sid)
        assert row["kind"] == "llm" and row["payload"]["prompt"] == "早报"
        # 启停
        assert c.post(f"/api/schedules/{sid}/toggle", headers=h).json()["state"] == "disabled"
        assert c.post(f"/api/schedules/{sid}/toggle", headers=h).json()["state"] == "enabled"
        # 非法 cron / kind / 空 payload
        assert c.post("/api/schedules", headers=h,
                      json={"cron": "not-a-cron", "kind": "llm",
                            "payload": {"prompt": "x"}}).status_code == 400
        assert c.post("/api/schedules", headers=h,
                      json={"cron": "0 8 * * *", "kind": "bogus",
                            "payload": {}}).status_code == 400
        assert c.post("/api/schedules", headers=h,
                      json={"cron": "0 8 * * *", "kind": "script",
                            "payload": {}}).status_code == 400
        # 立即执行（投递）
        assert c.post(f"/api/schedules/{sid}/run", headers=h).status_code == 200
        # 删除
        assert c.delete(f"/api/schedules/{sid}", headers=h).status_code == 200
        assert c.delete(f"/api/schedules/{sid}", headers=h).status_code == 404

class TestScriptsAPI:
    def test_status_toggle_and_list(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        scripts = c.get("/api/scripts", headers=h).json()
        assert any(s["id"] == "is_workday" for s in scripts)
        # 禁用（内置 → 拷贝用户副本）
        r = c.post("/api/scripts/is_workday/status", headers=h,
                   json={"status": "disabled"})
        assert r.status_code == 200
        scripts = c.get("/api/scripts", headers=h).json()
        row = next(s for s in scripts if s["id"] == "is_workday")
        assert row["status"] == "disabled" and row["source"] == "user"
        # 启用回来
        assert c.post("/api/scripts/is_workday/status", headers=h,
                      json={"status": "active"}).status_code == 200
        # 非法状态 / 未知脚本
        assert c.post("/api/scripts/is_workday/status", headers=h,
                      json={"status": "hacked"}).status_code == 400
        assert c.post("/api/scripts/nope/status", headers=h,
                      json={"status": "active"}).status_code == 404


# ── 确认闭环（guard 全链路：pending → approve → finish→done）──

def _make_ctx(tmp_path):
    import permutil

    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import ToolContext
    store = Store(tmp_path / "t.db")
    # 无信任配置：cli 的 trust:full 会把 write 降级放行，确认闭环测的是挂起语义
    engine = PermissionEngine(permutil.no_trust(tmp_path))
    sent = []

    async def send(out):
        sent.append(out)

    return ToolContext(entrance=Entrance.cli, session_id="sess1", engine=engine,
                       store=store, send=send, confirm_timeout_min=1), store, sent


class TestConfirmLoop:
    async def test_approve_flow(self, tmp_path):
        from my_jarvis.tools.confirmbus import notify
        from my_jarvis.tools.context import CURRENT_CTX, guard
        ctx, store, sent = _make_ctx(tmp_path)
        token = CURRENT_CTX.set(ctx)
        try:
            task = asyncio.create_task(
                guard({"tool": "run_command", "command": "mkdir /tmp/jarvis-t"}, "创建目录"))
            for _ in range(100):  # 等确认请求发出
                await asyncio.sleep(0.02)
                if sent:
                    break
            assert sent and sent[0].type.value == "confirm_request"
            action_id = store.pending_list()[0]["action_id"]
            store.decide(action_id, "approve")
            notify(action_id, True)
            await task  # 不抛异常 = 批准通过
        finally:
            CURRENT_CTX.reset(token)
        row = store.conn.execute("SELECT status FROM pending_actions").fetchone()
        assert row["status"] == "done"

    async def test_reject_flow(self, tmp_path):
        from my_jarvis.tools.confirmbus import notify
        from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard
        ctx, store, sent = _make_ctx(tmp_path)
        token = CURRENT_CTX.set(ctx)
        try:
            task = asyncio.create_task(
                guard({"tool": "run_command", "command": "mkdir /tmp/jarvis-t2"}, "创建目录"))
            for _ in range(100):
                await asyncio.sleep(0.02)
                if sent:
                    break
            action_id = store.pending_list()[0]["action_id"]
            store.decide(action_id, "reject")
            notify(action_id, False)
            with pytest.raises(PermissionDenied):
                await task
            row = store.conn.execute(
                "SELECT status FROM pending_actions WHERE action_id=?",
                (action_id,)).fetchone()
            assert row["status"] == "rejected"
        finally:
            CURRENT_CTX.reset(token)


# ── UI 工具权限分类 ──

class TestUIToolPermissions:
    def test_inspect_and_screenshot_readonly(self):
        from my_jarvis.gateway.permission import Decision, PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        eng = PermissionEngine(PERM_YAML)
        v = eng.judge({"tool": "ui_inspect", "kind": "command", "command": "ui_inspect",
                       "risk": "readonly"}, Entrance.cli)
        assert v.decision == Decision.allow
        v = eng.judge({"tool": "take_screenshot", "kind": "command",
                       "command": "screencapture", "risk": "readonly"}, Entrance.cli)
        assert v.decision == Decision.allow

    def test_ui_click_write_confirm(self):
        from my_jarvis.gateway.permission import Decision, PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        eng = PermissionEngine(PERM_YAML)
        tc = {"tool": "ui_click", "kind": "command", "command": "ui_click 登录",
              "risk": "write"}
        # 非受信入口仍需确认；受信入口（cli, trust:full）降级放行
        v = eng.judge(tc, Entrance.wecom)
        assert v.decision == Decision.confirm
        v = eng.judge(tc, Entrance.cli)
        assert v.decision == Decision.allow


# ── 脚本状态管理（registry）──

class TestSetScriptStatus:
    def test_disable_enable_builtin(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import load_scripts, set_script_status
        # 禁用内置脚本 → 拷贝到用户目录
        s = set_script_status("is_workday", "disabled")
        assert s is not None and not s.is_active()
        # 用户副本覆盖内置（同 id 只加载一份）
        got = [x for x in load_scripts() if x.id == "is_workday"]
        assert len(got) == 1 and not got[0].is_active()
        # 启用
        assert set_script_status("is_workday", "active").is_active()
        # 未知脚本
        assert set_script_status("nonexistent", "active") is None
