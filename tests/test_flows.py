"""技能 / 工作流体系测试：注册器 / 执行器 / 运行历史 / API / 候选分流。"""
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
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod
    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)  # 工作流 agent 步骤走 core 引用
    # 工作流确认闸门：测试内立即超时（不等 10 分钟）
    import my_jarvis.tools.confirmbus as confirmbus

    async def fake_wait(action_id, timeout_min):
        return False
    monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


# ── 技能注册器 ──

class TestSkillRegistry:
    def test_validate(self):
        from my_jarvis.skills import validate_skill
        assert validate_skill({"description": "x", "exec": {
            "type": "shell", "script_text": "ls", "risk": "readonly"}}) == []
        errs = validate_skill({"exec": {"type": "bad", "script_text": ""}})
        assert any("type" in e for e in errs) and any("script_text" in e for e in errs)

    def test_write_and_load_roundtrip(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import get_skill, load_skills, write_skill
        write_skill("daily-report", {
            "description": "日报",
            "exec": {"type": "shell", "script_text": "df -h", "risk": "readonly"},
            "params": {"top": {"type": "integer", "default": 5}},
            "status": "candidate"})
        s = get_skill("daily-report")
        assert s is not None and s.kind == "skill" and not s.is_active()
        assert s.exec["risk"] == "readonly" and s.params["top"]["default"] == 5
        assert s.fill_defaults({})["top"] == 5

    def test_render_template(self):
        from my_jarvis.skills import render
        assert render("echo {{params.x}}", {"params.x": "hi"}) == "echo hi"

    def test_execute_skill_dry_skips_write(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import execute_skill, write_skill
        write_skill("t-w", {"description": "x", "exec": {
            "type": "shell", "script_text": "touch /tmp/jarvis-skill-x", "risk": "write"}})
        r = asyncio.run(execute_skill(
            __import__("my_jarvis.skills", fromlist=["get_skill"]).get_skill("t-w"),
            {}, "dry"))
        assert r["executed"] is False and "跳过" in r["output"]

    def test_update_bumps_version_delete(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import delete_skill, get_skill, update_skill, write_skill
        write_skill("t-ver", {"description": "v1", "exec": {
            "type": "shell", "script_text": "ls", "risk": "readonly"}})
        update_skill("t-ver", {"description": "v2"})
        assert get_skill("t-ver").manifest["version"] == 2
        assert delete_skill("t-ver") is True
        assert get_skill("t-ver") is None


# ── 工作流注册器 ──

class TestWorkflowRegistry:
    def test_validate_step_kinds(self):
        from my_jarvis.workflow import validate_workflow
        ok = {"description": "x", "steps": [
            {"id": "a", "use": "skill:foo"},
            {"id": "b", "agent": "总结"},
            {"id": "c", "confirm": "批准？"},
            {"id": "d", "if": "{{steps.a.output}} == 1",
             "then": [{"id": "d1", "inline": {"type": "shell", "script_text": "ls",
                                              "risk": "readonly"}}]},
            {"id": "e", "parallel": [{"id": "e1", "use": "skill:bar"}]}]}
        assert validate_workflow(ok) == []
        bad = {"description": "x", "steps": [
            {"id": "a", "use": "not-a-skill-ref"},
            {"id": "a", "agent": "x", "confirm": "y"},
            {}]}
        errs = validate_workflow(bad)
        assert any("use" in e for e in errs) and any("重复" in e for e in errs)
        assert any("须为对象" in e or "id 必填" in e for e in errs)

    def test_validate_on_schedule_cron(self):
        from my_jarvis.workflow import validate_workflow
        assert validate_workflow({"description": "x", "steps": [
            {"id": "a", "agent": "x"}], "on": {"schedule": "bad-cron"}})
        assert validate_workflow({"description": "x", "steps": [
            {"id": "a", "agent": "x"}], "on": {"schedule": "0 8 * * *"},
            "on_failure": "bogus"})

    def test_write_load_update_delete(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.workflow import (delete_workflow, get_workflow, load_workflows,
                                        update_workflow, write_workflow)
        write_workflow("wf-a", {"description": "A", "steps": [
            {"id": "s1", "agent": "hi"}], "on": {"schedule": "0 8 * * *"}})
        w = get_workflow("wf-a")
        assert w.kind == "workflow" and w.on["schedule"] == "0 8 * * *"
        assert w.on_failure == "abort"
        update_workflow("wf-a", {"on_failure": "continue"})
        assert get_workflow("wf-a").on_failure == "continue"
        assert delete_workflow("wf-a") is True
        assert load_workflows() == []


# ── 执行器 ──

class _FakeStore:
    """Runner 测试用的轻量 store 桩（runs 记录 + pending 队列）。"""
    def __init__(self, tmp_path):
        from my_jarvis.gateway.store import Store
        self.store = Store(Path(tmp_path) / "t.db")

    def __getattr__(self, name):
        return getattr(self.store, name)


class TestRunner:
    def _wf(self, monkeypatch, tmp_path, steps, **kw):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.workflow import write_workflow
        write_workflow("wf-test", {"description": "t", "steps": steps,
                                   "status": "active", **kw})
        from my_jarvis.workflow import get_workflow
        return get_workflow("wf-test")

    def test_linear_inline_and_template(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "a", "inline": {"type": "shell", "script_text": "echo {{params.x}}",
                                   "risk": "readonly"}},
            {"id": "b", "inline": {"type": "shell", "script_text": "echo {{steps.a.output}}",
                                   "risk": "readonly"}}],
            params={"x": {"type": "string", "default": "hello"}})
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "succeeded"
        outs = {s["id"]: s for s in r["steps"]}
        assert outs["a"]["status"] == "ok"
        # 步骤 a 输出注入到 b（stdout 逐行可见）

    def test_dry_skips_write_and_agent(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "ro", "inline": {"type": "shell", "script_text": "echo ok",
                                    "risk": "readonly"}},
            {"id": "wr", "inline": {"type": "shell", "script_text": "touch /tmp/x",
                                    "risk": "write"}},
            {"id": "ag", "agent": "总结"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "dry"))
        st = {s["id"]: s["status"] for s in r["steps"]}
        assert st["ro"] == "ok" and st["wr"] == "skipped" and st["ag"] == "skipped"

    def test_failure_abort(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "bad", "inline": {"type": "shell", "script_text": "false",
                                     "risk": "readonly"}},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo never",
                                       "risk": "readonly"}}],
            on_failure="abort")
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "failed"
        ids = [s["id"] for s in r["steps"]]
        assert "after" not in ids  # 中止：后续步骤不执行

    def test_failure_continue(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "bad", "inline": {"type": "shell", "script_text": "false",
                                     "risk": "readonly"}},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo yes",
                                       "risk": "readonly"}}],
            on_failure="continue")
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "completed_with_errors"
        assert any(s["id"] == "after" and s["status"] == "ok" for s in r["steps"])

    def test_if_branch(self, monkeypatch, tmp_path):
        w = self._wf(monkeypath := monkeypatch, tmp_path, [
            {"id": "gate", "if": "{{params.n}} < 10",
             "then": [{"id": "small", "inline": {"type": "shell", "script_text": "echo small",
                                                 "risk": "readonly"}}],
             "else": [{"id": "big", "inline": {"type": "shell", "script_text": "echo big",
                                               "risk": "readonly"}}]}],
            params={"n": {"type": "integer", "default": 5}})
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        ids = {s["id"] for s in r["steps"]}
        assert "small" in ids and "big" not in ids
        # else 分支
        r2 = asyncio.run(make_runner(store=None).run(w, {"n": 50}, "full"))
        ids2 = {s["id"] for s in r2["steps"]}
        assert "big" in ids2 and "small" not in ids2

    def test_parallel(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "grp", "parallel": [
                {"id": "p1", "inline": {"type": "shell", "script_text": "echo p1",
                                        "risk": "readonly"}},
                {"id": "p2", "inline": {"type": "shell", "script_text": "echo p2",
                                        "risk": "readonly"}}]}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        ids = {s["id"] for s in r["steps"]}
        assert {"grp", "p1", "p2"} <= ids and r["status"] == "succeeded"

    def test_agent_step_full(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "think", "agent": "说你好", "output": "msg"}])
        import my_jarvis.workflow.runner as runner_mod
        async def fake_run_agent(text, script_tools=None, session=None):
            return "你好，agent"
        monkeypatch.setattr("my_jarvis.agent.core.run_agent", fake_run_agent)
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        st = {s["id"]: s for s in r["steps"]}
        assert st["think"]["status"] == "ok" and "你好" in st["think"]["output"]

    def test_confirm_gate_timeout(self, monkeypatch, tmp_path):
        w = self._wf(monkeypath := monkeypatch, tmp_path, [
            {"id": "gate", "confirm": "批准？"},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo after",
                                       "risk": "readonly"}}])
        from my_jarvis.workflow import make_runner
        # send=None → 无通道 → 闸门立即失败 → abort
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "failed"
        gate = {s["id"]: s for s in r["steps"]}["gate"]
        assert gate["status"] == "failed"

    def test_runs_recorded(self, monkeypatch, tmp_path):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "wfs")
        from my_jarvis.gateway.store import Store
        from my_jarvis.workflow import write_workflow, get_workflow, make_runner
        write_workflow("wf-rec", {"description": "x", "status": "active", "steps": [
            {"id": "a", "inline": {"type": "shell", "script_text": "echo hi",
                                   "risk": "readonly"}}]})
        store = Store(tmp_path / "s.db")
        r = asyncio.run(make_runner(store=store).run(
            get_workflow("wf-rec"), {}, "full"))
        assert r["run_id"]
        rows = store.list_runs("wf-rec")
        assert len(rows) == 1 and rows[0]["status"] == "succeeded"
        got = store.get_run(r["run_id"])
        assert got["steps_json"][0]["id"] == "a"


# ── API ──

class TestSkillAPI:
    def test_crud_and_test(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"description": "回显技能", "params": {"x": {"type": "string", "default": "hi"}},
                "exec": {"type": "shell", "script_text": "echo {{x}}", "risk": "write"}}
        r = c.post("/api/skills", headers=h, json=body)
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        assert c.post("/api/skills", headers=h, json={"description": "坏",
                      "exec": {"type": "nope"}}).status_code == 400
        got = c.get(f"/api/skills/{sid}", headers=h).json()
        assert got["kind"] == "skill" and got["exec"]["risk"] == "write"
        # dry 演练：write 跳过
        d = c.post(f"/api/skills/{sid}/test", headers=h,
                   json={"params": {}, "mode": "dry"}).json()
        assert d["executed"] is False
        # 转正后 full 执行
        c.post(f"/api/scripts/{sid}/status", headers=h, json={"status": "active"})
        d = c.post(f"/api/skills/{sid}/test", headers=h,
                   json={"params": {}, "mode": "full"}).json()
        assert d["ok"] and d["executed"] and "hi" in d["output"]
        # 更新 + 删除
        body["description"] = "回显 v2"
        assert c.put(f"/api/skills/{sid}", headers=h, json=body).status_code == 200
        assert c.delete(f"/api/skills/{sid}", headers=h).status_code == 200
        assert c.get(f"/api/skills/{sid}", headers=h).status_code == 404

    def test_conflict_and_builtin(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/skills", headers=h, json={
            "id": "cleanup_downloads", "description": "撞内置",
            "exec": {"type": "shell", "script_text": "ls", "risk": "readonly"}})
        assert r.status_code == 409
        # 内置技能可见（v1.1 脚本自动迁移为技能）
        scripts = c.get("/api/scripts", headers=h).json()
        assert any(s["id"] == "cleanup_downloads" and s["kind"] == "skill"
                   for s in scripts)


class TestWorkflowAPI:
    def test_crud_run_and_history(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"description": "巡检工作流",
                "params": {"n": {"type": "integer", "default": 3}},
                "steps": [
                    {"id": "disk", "inline": {"type": "shell", "script_text": "echo {{params.n}}",
                                              "risk": "readonly"}},
                    {"id": "gate", "confirm": "推送？"},
                    {"id": "ag", "agent": "总结"}]}
        r = c.post("/api/workflows", headers=h, json=body)
        assert r.status_code == 200, r.text
        wid = r.json()["id"]
        # 非法步骤结构
        assert c.post("/api/workflows", headers=h, json={
            "description": "坏", "steps": [{"id": "x", "use": "bogus"}]}).status_code == 400
        got = c.get(f"/api/workflows/{wid}", headers=h).json()
        assert got["kind"] == "workflow" and len(got["steps"]) == 3
        # dry：readonly 实跑，confirm/agent 跳过，入 runs 历史
        r = c.post(f"/api/workflows/{wid}/run", headers=h,
                   json={"params": {}, "mode": "dry"})
        assert r.status_code == 200
        rec = r.json()
        st = {s["id"]: s["status"] for s in rec["steps"]}
        assert st["disk"] == "ok" and st["gate"] == "skipped" and st["ag"] == "skipped"
        runs = c.get(f"/api/workflows/{wid}/runs", headers=h).json()
        assert len(runs) == 1 and runs[0]["status"] == "succeeded"
        detail = c.get(f"/api/runs/{rec['run_id']}", headers=h).json()
        assert detail["steps_json"][0]["id"] == "disk"
        # candidate 不允许 full
        rec2 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        assert rec2.get("error")
        # 转正 → full 可跑（agent 步骤走 fake_run_agent；gate 无人批准 → abort）
        c.post(f"/api/scripts/{wid}/status", headers=h, json={"status": "active"})
        rec3 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        st3 = {s["id"]: s["status"] for s in rec3["steps"]}
        assert st3["disk"] == "ok" and st3["gate"] == "failed"
        assert rec3["status"] == "failed" and "ag" not in st3  # abort：后续不执行
        # 更新 on_failure=continue 后 gate 失败但整体完成（ag 会执行）
        body["on_failure"] = "continue"
        c.put(f"/api/workflows/{wid}", headers=h, json=body)
        rec4 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        st4 = {s["id"]: s["status"] for s in rec4["steps"]}
        assert st4["ag"] == "ok" and rec4["status"] == "completed_with_errors"
        assert c.delete(f"/api/workflows/{wid}", headers=h).status_code == 200

    def test_trigger_schedule(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/workflows", headers=h, json={
            "description": "定时巡检", "steps": [{"id": "a", "agent": "x"}],
            "on": {"schedule": "0 8 * * *"}})
        wid = r.json()["id"]
        c.post(f"/api/scripts/{wid}/status", headers=h, json={"status": "active"})
        app_mod.scheduler.sync_workflow_triggers()
        items = c.get("/api/schedules", headers=h).json()["items"]
        wf_job = next(s for s in items if s["id"] == f"wf:{wid}")
        assert wf_job["target"] == f"workflow:{wid}" and wf_job["next_run_at"]
        # wf: 任务受保护
        assert c.delete(f"/api/schedules/wf:{wid}", headers=h).status_code == 400
        # 禁用工作流 → 触发器移除
        c.post(f"/api/scripts/{wid}/status", headers=h, json={"status": "disabled"})
        app_mod.scheduler.sync_workflow_triggers()
        items = c.get("/api/schedules", headers=h).json()["items"]
        assert not any(s["id"] == f"wf:{wid}" for s in items)


class TestCandidates:
    def test_capture_steps(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        for cmd, code in (("echo a", 0), ("echo b", 0), ("false", 1), ("echo old", None)):
            app_mod.store.audit("web", "sess-cap", "run_command", {"command": cmd}, "allow",
                                "category:readonly", exit_code=code)
        r = c.post("/api/candidates/from-session", headers=h, json={"session_id": "sess-cap"})
        assert r.status_code == 200
        cand = r.json()["candidate"]
        assert len(cand["steps_json"]) == 2

    def test_capture_promote_becomes_workflow(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.audit("web", "sess-cap2", "run_command", {"command": "echo x"}, "allow",
                            "category:readonly", exit_code=0)
        app_mod.store.audit("web", "sess-cap2", "run_command", {"command": "echo y"}, "allow",
                            "category:readonly", exit_code=0)
        cand = c.post("/api/candidates/from-session", headers=h,
                      json={"session_id": "sess-cap2"}).json()["candidate"]
        r = c.post(f"/api/candidates/{cand['id']}/promote", headers=h)
        assert r.status_code == 200
        d = r.json()
        assert d["kind"] == "workflow"
        got = c.get(f"/api/workflows/{d['script_id']}", headers=h).json()
        assert len(got["steps"]) == 2
        assert got["steps"][0]["inline"]["script_text"] == "echo x"


class TestExecGuardedBackfill:
    async def test_result_backfilled(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.base import ExecSpec
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext, exec_guarded
        store = Store(tmp_path / "t.db")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.cli, session_id="s",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            res = await exec_guarded({"tool": "run_command", "kind": "command",
                                      "command": "echo hi"}, "echo hi",
                                     ExecSpec(kind="shell", script_text="echo hi"))
            assert res.ok
        finally:
            CURRENT_CTX.reset(token)
        row = store.conn.execute("SELECT exit_code, duration_ms FROM audit_log").fetchone()
        assert row["exit_code"] == 0 and row["duration_ms"] >= 0


class TestProposeSop:
    async def _invoke(self, **kwargs):
        from my_jarvis.tools.sop import _propose_sop_impl
        return await _propose_sop_impl(**kwargs)

    async def test_creates_workflow_candidate(self, tmp_path):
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
        assert cand["kind"] == "workflow"
        assert cand["steps_json"][0]["script_text"] == "ls /tmp"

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


# ── 配置 / 权限 / 审计（沿用）──

class TestConfigAPI:
    def test_get_put(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        cfg = c.get("/api/config", headers=h).json()
        assert "models" in cfg and "confirm" in cfg
        r = c.put("/api/config", headers=h, json={"confirm": {"default_timeout_min": 15}})
        assert r.status_code == 200
        assert c.get("/api/config", headers=h).json()["confirm"]["default_timeout_min"] == 15
        c.post("/api/reload", headers=h)
        assert app_mod.router.confirm_timeout_min == 15

    def test_key_status_and_keyring(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr("keyring.get_password", lambda *a: "sk-keyring-test", raising=False)
        cfg = c.get("/api/config", headers=h).json()
        assert cfg["key_status"]["has_key"] is True
        assert cfg["key_status"]["key_source"] == "keyring"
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
        r = c.put("/api/config", headers=h, json={"models": {
            "base_url": "https://relay.test/v1", "api_key": "sk-secret-1",
            "strong": {"model": "m-strong"}}})
        assert r.status_code == 200
        assert saved.get("openai_api_key") == "sk-secret-1"
        import yaml as _y
        disk = _y.safe_load((app_mod.CONFIG_DIR / "jarvis.yaml").read_text())
        assert "api_key" not in disk["models"]
        monkeypatch.setattr("keyring.delete_password",
                            lambda svc, k: saved.pop(k, None), raising=False)
        c.put("/api/config", headers=h, json={"models": {"api_key": ""}})
        assert "openai_api_key" not in saved

    def test_alias_extras_preserved(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.put("/api/config", headers=h, json={"models": {
            "strong": {"model": "m1", "provider": "openai", "base_url": "https://x.test/v1"}}})
        c.put("/api/config", headers=h, json={"models": {"strong": {"model": "m2"}}})
        s = c.get("/api/config", headers=h).json()["models"]["strong"]
        assert s["model"] == "m2" and s["provider"] == "openai"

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
        assert app_mod.router.engine is app_mod.engine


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
