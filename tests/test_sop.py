"""SOP 体系 / 配置管理 / 会话提炼 测试。"""
from __future__ import annotations
import asyncio
import importlib
import json
from pathlib import Path

import pytest

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


@pytest.fixture()
def client(tmp_path, monkeypatch):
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

    async def fake_run_agent(text, script_tools=None, session=None):
        return f"echo: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


# ── registry 直测 ──

class TestSopRegistry:
    def test_validate(self):
        from my_jarvis.scripts.registry import validate_sop
        assert validate_sop({"description": "x", "steps": [
            {"kind": "shell", "script_text": "ls", "risk": "readonly"}]}) == []
        errs = validate_sop({"steps": [{"kind": "bad", "script_text": ""}]})
        assert any("description" in e for e in errs)
        assert any("kind" in e for e in errs)
        assert any("script_text" in e for e in errs)

    def test_write_and_load_roundtrip(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import get_script, write_sop
        s = write_sop("daily-report", {
            "description": "日报", "steps": [
                {"name": "看磁盘", "kind": "shell", "script_text": "df -h", "risk": "readonly"}],
            "params": {"top": {"type": "integer", "default": 5}},
            "status": "candidate"})
        assert s.kind == "sop" and s.is_active() is False
        got = get_script("daily-report")
        assert got is not None and len(got.steps) == 1
        assert got.params["top"]["default"] == 5

    def test_template_render_missing_param_aborts(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import get_script, run_sop_steps, write_sop
        write_sop("t-missing", {"description": "x", "steps": [
            {"kind": "shell", "script_text": "echo {{name}}", "risk": "readonly"}],
            "params": {}})
        s = get_script("t-missing")
        out = asyncio.run(run_sop_steps(s, {}))
        assert "缺少参数" in out and "中止" in out

    def test_update_bumps_version(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import get_script, update_sop, write_sop
        write_sop("t-ver", {"description": "v1", "steps": [
            {"kind": "shell", "script_text": "ls", "risk": "readonly"}]})
        update_sop("t-ver", {"description": "v2"})
        assert get_script("t-ver").manifest["version"] == 2

    def test_delete_only_user_dir(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import delete_sop, get_script, write_sop
        write_sop("t-del", {"description": "x", "steps": [
            {"kind": "shell", "script_text": "ls", "risk": "readonly"}]})
        assert delete_sop("t-del") is True
        assert get_script("t-del") is None
        assert delete_sop("cleanup_downloads") is False  # 内置不可删


class TestSopRun:
    def test_dry_only_executes_readonly(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import get_script, test_sop, write_sop
        write_sop("t-dry", {"description": "x", "steps": [
            {"name": "ro", "kind": "shell", "script_text": "echo ro-ok", "risk": "readonly"},
            {"name": "wr", "kind": "shell", "script_text": "touch /tmp/jarvis-sop-x", "risk": "write"}],
            "status": "candidate"})
        d = asyncio.run(test_sop(get_script("t-dry"), {}, "dry"))
        assert d["steps"][0]["executed"] and d["steps"][0]["ok"]
        assert d["steps"][1]["executed"] is False and "跳过" in d["steps"][1]["output"]

    def test_full_requires_active(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        from my_jarvis.scripts.registry import get_script, test_sop, write_sop
        write_sop("t-full", {"description": "x", "steps": [
            {"kind": "shell", "script_text": "echo hi", "risk": "readonly"}], "status": "candidate"})
        d = asyncio.run(test_sop(get_script("t-full"), {}, "full"))
        assert "error" in d


# ── SOP API ──

class TestSopAPI:
    def test_crud_and_promote(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"description": "端到端测试SOP", "trigger_examples": ["跑端到端"],
                "params": {"n": {"type": "integer", "default": 3}},
                "steps": [{"name": "回显", "kind": "shell", "script_text": "echo {{n}}", "risk": "readonly"}]}
        r = c.post("/api/sops", headers=h, json=body)
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        # 非法结构拒绝
        bad = {"description": "x", "steps": [{"kind": "nope", "script_text": "y"}]}
        assert c.post("/api/sops", headers=h, json=bad).status_code == 400
        # get / list
        got = c.get(f"/api/sops/{sid}", headers=h).json()
        assert got["kind"] == "sop" and len(got["steps"]) == 1
        assert any(s["id"] == sid for s in c.get("/api/sops", headers=h).json())
        # update
        body["description"] = "端到端测试SOP v2"
        r = c.put(f"/api/sops/{sid}", headers=h, json=body)
        assert r.status_code == 200 and r.json()["version"] >= 2
        # 试跑 dry（readonly 步骤实际执行，参数默认值注入）
        r = c.post(f"/api/sops/{sid}/test", headers=h, json={"params": {}, "mode": "dry"})
        assert r.status_code == 200
        assert r.json()["steps"][0]["ok"] and "3" in r.json()["steps"][0]["output"]
        # candidate 不允许 full
        r = c.post(f"/api/sops/{sid}/test", headers=h, json={"mode": "full"})
        assert r.status_code == 200 and "error" in r.json()
        # 转正 → full 可跑
        c.post(f"/api/scripts/{sid}/status", headers=h, json={"status": "active"})
        r = c.post(f"/api/sops/{sid}/test", headers=h, json={"mode": "full"})
        assert r.json()["steps"][0]["executed"]
        # 删除
        assert c.delete(f"/api/sops/{sid}", headers=h).status_code == 200
        assert c.get(f"/api/sops/{sid}", headers=h).status_code == 404

    def test_conflict_id(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/sops", headers=h, json={
            "id": "cleanup_downloads", "description": "撞内置 id",
            "steps": [{"kind": "shell", "script_text": "ls", "risk": "readonly"}]})
        assert r.status_code == 409


class TestFromSession:
    def test_capture_steps(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 造审计：两条成功 + 一条失败 + 一条无结果（旧数据）
        for cmd, code in (("echo a", 0), ("echo b", 0), ("false", 1), ("echo old", None)):
            app_mod.store.audit("web", "sess-cap", "run_command", {"command": cmd}, "allow",
                                "category:readonly", exit_code=code)
        r = c.post("/api/sops/from-session", headers=h, json={"session_id": "sess-cap"})
        assert r.status_code == 200, r.text
        cand = r.json()["candidate"]
        assert len(cand["steps_json"]) == 2  # 只取成功
        assert cand["steps_json"][0]["script_text"] == "echo a"
        # 无可提炼的会话
        r = c.post("/api/sops/from-session", headers=h, json={"session_id": "nope"})
        assert r.status_code == 404

    def test_capture_promote_flow(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.audit("web", "sess-cap2", "run_command", {"command": "echo x"}, "allow",
                            "category:readonly", exit_code=0)
        cand = c.post("/api/sops/from-session", headers=h,
                      json={"session_id": "sess-cap2"}).json()["candidate"]
        r = c.post(f"/api/candidates/{cand['id']}/promote", headers=h)
        assert r.status_code == 200
        sid = r.json()["script_id"]
        got = c.get(f"/api/sops/{sid}", headers=h).json()
        assert got["kind"] == "sop" and got["steps"][0]["script_text"] == "echo x"


class TestExecGuardedBackfill:
    async def test_result_backfilled(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.base import ExecSpec
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext, exec_guarded
        store = Store(tmp_path / "t.db")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.cli, session_id="s", engine=PermissionEngine(PERM_YAML),
                          store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            res = await exec_guarded({"tool": "run_command", "kind": "command", "command": "echo hi"},
                                     "echo hi", ExecSpec(kind="shell", script_text="echo hi"))
            assert res.ok
        finally:
            CURRENT_CTX.reset(token)
        row = store.conn.execute("SELECT exit_code, duration_ms FROM audit_log").fetchone()
        assert row["exit_code"] == 0 and row["duration_ms"] >= 0


# ── 配置 / 权限 / 审计过滤 ──

class TestConfigAPI:
    def test_get_put(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        cfg = c.get("/api/config", headers=h).json()
        assert "models" in cfg and "confirm" in cfg
        r = c.put("/api/config", headers=h, json={"confirm": {"default_timeout_min": 15}})
        assert r.status_code == 200
        assert c.get("/api/config", headers=h).json()["confirm"]["default_timeout_min"] == 15
        # 热重载把 router 超时也更新
        c.post("/api/reload", headers=h)
        assert app_mod.router.confirm_timeout_min == 15

    def test_key_status_and_keyring(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 环境变量无 key → 回落钥匙串（monkeypatch）
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr("keyring.get_password", lambda *a: "sk-keyring-test", raising=False)
        cfg = c.get("/api/config", headers=h).json()
        assert cfg["key_status"]["has_key"] is True
        assert cfg["key_status"]["key_source"] == "keyring"
        # 钥匙串也没有 → 缺失
        monkeypatch.setattr("keyring.get_password", lambda *a: None, raising=False)
        cfg = c.get("/api/config", headers=h).json()
        assert cfg["key_status"]["has_key"] is False

    def test_put_models_api_key_to_keyring(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        saved = {}
        monkeypatch.setattr("keyring.set_password",
                            lambda svc, k, v: saved.update({k: v}), raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        # 带 api_key 的 models：存钥匙串，不落 yaml；别名附加键保留
        r = c.put("/api/config", headers=h, json={"models": {
            "base_url": "https://relay.test/v1", "api_key": "sk-secret-1",
            "strong": {"model": "m-strong"}}})
        assert r.status_code == 200
        assert saved.get("openai_api_key") == "sk-secret-1"
        import yaml as _y
        disk = _y.safe_load((app_mod.CONFIG_DIR / "jarvis.yaml").read_text())
        assert "api_key" not in disk["models"], "key 绝不能落配置文件"
        assert disk["models"]["strong"]["model"] == "m-strong"
        # 清空 api_key → 删钥匙串
        monkeypatch.setattr("keyring.delete_password",
                            lambda svc, k: saved.pop(k, None), raising=False)
        c.put("/api/config", headers=h, json={"models": {"api_key": ""}})
        assert "openai_api_key" not in saved

    def test_alias_extras_preserved(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 预置带附加键的别名
        c.put("/api/config", headers=h, json={"models": {
            "strong": {"model": "m1", "provider": "openai", "base_url": "https://x.test/v1"}}})
        c.put("/api/config", headers=h, json={"models": {"strong": {"model": "m2"}}})
        cfg = c.get("/api/config", headers=h).json()
        s = cfg["models"]["strong"]
        assert s["model"] == "m2" and s["provider"] == "openai" and s["base_url"] == "https://x.test/v1"

    def test_model_route_endpoint(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.agent.core as core_mod

        async def fake_test(alias="strong"):
            return {"ok": True, "latency_ms": 42,
                    "route": {"alias": alias, "base_url": "https://x.test/v1",
                              "model": "m", "has_key": True, "key_source": "keyring"}}
        monkeypatch.setattr(core_mod, "test_model_route", fake_test)
        d = c.post("/api/config/test-model", headers=h).json()
        assert d["ok"] is True and d["latency_ms"] == 42
        assert c.post("/api/config/test-model?alias=bogus", headers=h).status_code == 400

    def test_permissions_roundtrip(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        bad = c.put("/api/permissions", headers=h, json={"yaml_text": "not: [valid"})
        assert bad.status_code == 400
        good = (Path(__file__).parent.parent / "config" / "permissions.yaml").read_text()
        r = c.put("/api/permissions", headers=h, json={"yaml_text": good})
        assert r.status_code == 200
        assert app_mod.router.engine is app_mod.engine  # 热重载后 router 持新引擎


class TestAuditFilters:
    def test_filters(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        s = app_mod.store
        s.audit("cli", "f1", "run_command", {"command": "ls"}, "allow", "category:readonly")
        s.audit("web", "f2", "run_script", {"script_id": "x"}, "confirm", "category:script")
        d = c.get("/api/audit?decision=allow", headers=h).json()
        assert all(a["decision"] == "allow" for a in d["items"]) and d["total"] >= 1
        d = c.get("/api/audit?tool_name=run_command", headers=h).json()
        assert all(a["tool_name"] == "run_command" for a in d["items"])
        d = c.get("/api/audit?entrance=web&session_id=f2", headers=h).json()
        assert d["total"] == 1 and d["items"][0]["tool_name"] == "run_script"


class TestProposeSop:
    async def _invoke(self, **kwargs):
        from my_jarvis.tools.sop import _propose_sop_impl
        return await _propose_sop_impl(**kwargs)

    async def test_agent_tool_creates_candidate(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        store = Store(tmp_path / "t.db")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.web, session_id="train-1",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            out = await self._invoke(
                description="清空临时目录",
                steps_json=json.dumps([{"name": "列出", "kind": "shell",
                                        "script_text": "ls /tmp", "risk": "readonly"}]),
                params_json=json.dumps({"days": {"type": "integer", "default": 7}}))
            assert "已沉淀候选" in out
        finally:
            CURRENT_CTX.reset(token)
        cand = store.candidates("candidate")[0]
        assert cand["kind"] == "sop" and cand["steps_json"][0]["script_text"] == "ls /tmp"
        assert cand["params_json"]["days"]["default"] == 7

    async def test_rejects_bad_structure(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        store = Store(tmp_path / "t.db")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.web, session_id="train-2",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            out = await self._invoke(description="描述",
                                     steps_json=json.dumps([{"kind": "bogus", "script_text": ""}]))
            assert "不合法" in out
        finally:
            CURRENT_CTX.reset(token)
        assert store.candidates("candidate") == []
