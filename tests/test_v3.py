"""v3 测试：工作区、流程引擎（节点图）、结构化定时任务。"""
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

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"echo: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod
    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    import my_jarvis.tools.confirmbus as confirmbus

    async def fake_wait(action_id, timeout_min):
        return False
    monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


# ── 工作区 ──

class TestWorkspaces:
    def test_crud(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/workspaces", headers=h, json={
            "name": "网银改造", "type": "project", "description": "改造项目",
            "workdir": "~/work/x", "notes": "约定: 先跑测试",
            "pinned_skills": ["docx"]})
        assert r.status_code == 200, r.text
        wid = r.json()["workspace"]["id"]
        assert wid.startswith("proj-")
        ws = c.get(f"/api/workspaces/{wid}", headers=h).json()
        assert ws["notes"] == "约定: 先跑测试" and ws["pinned_skills"] == ["docx"]
        # 列表按类型过滤
        c.post("/api/workspaces", headers=h, json={"name": "临时", "type": "ephemeral"})
        assert all(w["type"] == "project" for w in
                   c.get("/api/workspaces?type=project", headers=h).json())
        # 更新
        assert c.put(f"/api/workspaces/{wid}", headers=h, json={
            "name": "改名", "type": "project", "description": ""}).status_code == 200
        # 删除
        assert c.delete(f"/api/workspaces/{wid}", headers=h).status_code == 200
        assert c.get(f"/api/workspaces/{wid}", headers=h).status_code == 404

    def test_chat_routes_to_workspace(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workspaces", headers=h, json={
            "name": "会话A", "type": "ephemeral"}).json()["workspace"]["id"]
        d = c.post("/api/chat", headers=h, json={"text": "你好", "workspace_id": wid}).json()
        assert d["workspace_id"] == wid and d["reply"] == "echo: 你好"
        # 未指定 → 入口默认工作区
        d2 = c.post("/api/chat", headers=h, json={"text": "hi", "entrance": "cli"}).json()
        assert d2["workspace_id"] == "tmp-default-cli"

    def test_default_workspace_reused(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/chat", headers=h, json={"text": "a", "entrance": "web"})
        c.post("/api/chat", headers=h, json={"text": "b", "entrance": "web"})
        items = [w for w in c.get("/api/workspaces", headers=h).json()
                 if w["id"] == "tmp-default-web"]
        assert len(items) == 1 and items[0]["message_count"] >= 2

    def test_context_size_clear_and_compact(self, client, monkeypatch):
        """上下文规模随会话增长；清除归零；压缩=LLM 分流（记忆+carry）。"""
        from my_jarvis.agent import context as ctx

        def fake_split(prompt):
            return json.dumps({
                "memory": [
                    {"scope": "workspace", "key": "proj-网银-约定",
                     "value": "先跑测试再发布", "category": "约定"},
                    {"scope": "global", "key": "pref/部署",
                     "value": "用户偏好先看流水线再发布"},
                    {"scope": "bogus", "key": "坏作用域", "value": "x"},
                    {"scope": "workspace", "key": "", "value": "空键"},
                ],
                "carry": "正在看部署流水线；下一步跑回归测试。",
                "dropped_note": "丢弃了工具原始输出"})

        monkeypatch.setattr(ctx, "_summarize_llm", fake_split)
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workspaces", headers=h, json={
            "name": "上下文会话", "type": "ephemeral"}).json()["workspace"]["id"]
        item = {"role": "user", "content": [
            {"type": "input_text", "text": "帮我看看部署流水线，约定：先跑测试再发布"}]}
        sess = app_mod.router.sessions.get(wid)
        asyncio.run(sess.add_items([item, dict(item), dict(item)]))
        # 列表与详情都带规模
        lst = [w for w in c.get("/api/workspaces", headers=h).json() if w["id"] == wid]
        assert lst[0]["context"]["items"] == 3
        assert lst[0]["context"]["tokens"] > 0
        got = c.get(f"/api/workspaces/{wid}", headers=h).json()
        assert got["context"]["chars"] > 0
        assert got["context"]["window"] > 0        # 参考窗口（百分比基准）
        assert 0 <= got["context"]["percent"] <= 100
        # 清除 → 归零
        assert c.post(f"/api/workspaces/{wid}/context/clear", headers=h).json()["ok"]
        assert c.get(f"/api/workspaces/{wid}", headers=h).json()["context"]["items"] == 0
        # 压缩：≥2 条才调 LLM；坏条目被清洗，好条目写记忆（workspace/global 两作用域）
        asyncio.run(sess.add_items([item, item, item]))
        r = c.post(f"/api/workspaces/{wid}/context/compact", headers=h).json()
        assert r["ok"] and r["before"]["items"] == 3 and r["after"]["items"] == 1
        assert {m["key"] for m in r["memory_saved"]} == {"proj-网银-约定", "pref/部署"}
        mem = {m["key"]: m for m in app_mod.store.list_memories()}
        assert mem["proj-网银-约定"]["scope"] == "workspace"
        assert mem["proj-网银-约定"]["workspace_id"] == wid
        assert mem["pref/部署"]["scope"] == "global"
        assert mem["pref/部署"]["created_from"].startswith("compact:")
        kept = asyncio.run(app_mod.router.sessions.get(wid).get_items())
        assert len(kept) == 1 and "前情摘要" in json.dumps(kept[0], ensure_ascii=False)
        assert "下一步跑回归" in kept[0]["content"][0]["text"]
        assert "proj-网银-约定" in kept[0]["content"][0]["text"]   # carry 提及已存记忆键
        # LLM 失败 → 结构化 error，会话原样保留（先补足 ≥2 条，否则走 skipped 短路）
        asyncio.run(sess.add_items([item, item]))
        def boom(prompt):
            raise RuntimeError("no key")
        monkeypatch.setattr(ctx, "_summarize_llm", boom)
        r = c.post(f"/api/workspaces/{wid}/context/compact", headers=h).json()
        assert r["ok"] is False and "no key" in r["error"]
        assert len(asyncio.run(app_mod.router.sessions.get(wid).get_items())) == 3
        # 输出非 JSON → 同样结构化 error 且会话原样
        monkeypatch.setattr(ctx, "_summarize_llm", lambda p: "这不是JSON")
        r = c.post(f"/api/workspaces/{wid}/context/compact", headers=h).json()
        assert r["ok"] is False and "JSON" in r["error"]
        assert len(asyncio.run(app_mod.router.sessions.get(wid).get_items())) == 3

    def test_auto_compact_toggle(self, client):
        """auto_compact 经 PUT 持久化并在 brief 里可见。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workspaces", headers=h, json={
            "name": "自动压缩", "type": "project", "auto_compact": True
        }).json()["workspace"]["id"]
        assert c.get(f"/api/workspaces/{wid}", headers=h).json()["auto_compact"] in (1, True)
        c.put(f"/api/workspaces/{wid}", headers=h, json={"auto_compact": False})
        assert not c.get(f"/api/workspaces/{wid}", headers=h).json()["auto_compact"]


# ── 上下文估算与自动压缩 ──

class TestContextHelpers:
    def test_estimate_tokens(self):
        from my_jarvis.agent.context import estimate_tokens
        assert estimate_tokens("你好世界") == 4          # CJK 逐字计
        assert estimate_tokens("abcdefgh") == 2          # 4 字符计 1
        assert estimate_tokens("你好abc") == 3           # 2 + ceil(3/4)
        assert estimate_tokens("") == 0

    def test_sessions_usage_and_cache(self, tmp_path):
        import my_jarvis.gateway.session as session_mod
        from my_jarvis.agent.context import sessions_usage
        db = tmp_path / "s.db"
        sm = session_mod.SessionManager(db)
        sid = sm.get("tmp-abc").session_id
        assert sessions_usage(str(db)).get(sid, {"items": 0})["items"] == 0
        item = {"role": "user", "content": [{"type": "input_text", "text": "你好呀"}]}
        asyncio.run(sm.get("tmp-abc").add_items([item, item]))
        u1 = sessions_usage(str(db))[sid]
        assert u1["items"] == 2 and u1["tokens"] > 0
        assert sessions_usage(str(db))[sid] == u1       # 缓存命中（键未变）
        asyncio.run(sm.get("tmp-abc").add_items([item]))
        assert sessions_usage(str(db))[sid]["items"] == 3   # 键变 → 重算

    def test_maybe_auto_compact(self, tmp_path, monkeypatch):
        from my_jarvis.agent import context as ctx

        class FakeSess:
            def __init__(self):
                self.items = []

            async def get_items(self):
                return list(self.items)

            def add_items(self, xs):
                self.items.extend(xs)

            def clear_session(self):
                self.items = []

        big = {"role": "user", "content": [
            {"type": "input_text", "text": "内容" * 400}]}   # ≈800 tok
        monkeypatch.setattr(ctx, "auto_compact_threshold", lambda: 100)
        # 未开启开关 → 不压缩
        s = FakeSess(); s.add_items([big, big])
        assert asyncio.run(ctx.maybe_auto_compact({"id": "x", "auto_compact": 0}, s)) is None
        assert len(s.items) == 2
        # 开启 + 超阈值 → 压缩
        monkeypatch.setattr(ctx, "_summarize_llm", lambda p: json.dumps(
            {"memory": [], "carry": "摘要：部署约定。"}))
        r = asyncio.run(ctx.maybe_auto_compact({"id": "x", "auto_compact": 1}, s))
        assert r["ok"] and r["after"]["items"] == 1 and len(s.items) == 1
        # 低于阈值 → 不压缩
        s2 = FakeSess(); s2.add_items(big)
        assert asyncio.run(ctx.maybe_auto_compact({"id": "x", "auto_compact": 1}, s2)) is None
        # LLM 失败 → 降级（返回 None，会话原样）
        s3 = FakeSess(); s3.add_items([big, big])
        def boom(p):
            raise RuntimeError("down")
        monkeypatch.setattr(ctx, "_summarize_llm", boom)
        assert asyncio.run(ctx.maybe_auto_compact({"id": "x", "auto_compact": 1}, s3)) is None
        assert len(s3.items) == 2

    def test_chat_triggers_auto_compact(self, client, monkeypatch):
        """路由钩子：auto_compact 工作区发消息前超阈值 → 会话先被压缩。"""
        from my_jarvis.agent import context as ctx
        monkeypatch.setattr(ctx, "auto_compact_threshold", lambda: 1)
        monkeypatch.setattr(ctx, "_summarize_llm", lambda p: json.dumps(
            {"memory": [{"scope": "workspace", "key": "proj-x-决定",
                         "value": "用方案A"}],
             "carry": "此前讨论了部署。"}))
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workspaces", headers=h, json={
            "name": "钩子", "type": "ephemeral", "auto_compact": True
        }).json()["workspace"]["id"]
        item = {"role": "user", "content": [
            {"type": "input_text", "text": "历史" * 50}]}
        asyncio.run(app_mod.router.sessions.get(wid).add_items([item, item]))
        c.post("/api/chat", headers=h, json={"text": "继续", "workspace_id": wid})
        kept = asyncio.run(app_mod.router.sessions.get(wid).get_items())
        assert len(kept) == 1 and "前情摘要" in json.dumps(kept[0], ensure_ascii=False)


# ── 流程引擎（节点图）──

def _wf(monkeypatch, tmp_path, nodes, **kw):
    import my_jarvis.gateway.paths as paths
    monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
    from my_jarvis.workflow import write_workflow
    write_workflow("wf-g", {"description": "t", "status": "active", "nodes": nodes,
                            "start": "start", **kw})
    from my_jarvis.workflow import get_workflow
    return get_workflow("wf-g")


class TestGraphEngine:
    def test_linear_and_dataflow(self, monkeypatch, tmp_path):
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "a"},
            {"id": "a", "type": "script", "next": "b",
             "script": {"kind": "shell", "text": "echo hello", "risk": "readonly"}},
            {"id": "b", "type": "script", "next": "end",
             "script": {"kind": "shell", "text": "echo {{steps.a.output}}",
                        "risk": "readonly"}},
            {"id": "end", "type": "end"}],
            params={"x": {"type": "string", "default": "v"}})
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "succeeded"
        ids = [s["id"] for s in r["steps"]]
        assert ids == ["a", "b"]

    def test_exclusive_branches(self, monkeypatch, tmp_path):
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "gw"},
            {"id": "gw", "type": "exclusive", "transitions": [
                {"when": "{{params.n}} > 10", "to": "big"},
                {"default": True, "to": "small"}]},
            {"id": "big", "type": "script", "next": "end",
             "script": {"kind": "shell", "text": "echo big", "risk": "readonly"}},
            {"id": "small", "type": "script", "next": "end",
             "script": {"kind": "shell", "text": "echo small", "risk": "readonly"}},
            {"id": "end", "type": "end"}],
            params={"n": {"type": "integer", "default": 5}})
        from my_jarvis.workflow import make_runner
        r1 = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert [s["id"] for s in r1["steps"] if s["type"] != "exclusive"] == ["small"]
        r2 = asyncio.run(make_runner(store=None).run(w, {"n": 50}, "full"))
        assert [s["id"] for s in r2["steps"] if s["type"] != "exclusive"] == ["big"]

    def test_allowed_nonzero_exit_keeps_raw_audit(self, monkeypatch, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.store import Store
        from my_jarvis.workflow import make_runner

        store = Store(tmp_path / "guard.db")
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "probe"},
            {"id": "probe", "type": "script", "next": "end", "script": {
                "kind": "shell", "text": "echo business; exit 3", "risk": "readonly",
                "allowed_exit_codes": [3],
            }},
            {"id": "end", "type": "end"}])
        r = asyncio.run(make_runner(store=store, engine=PermissionEngine(PERM_YAML)).run(
            w, {}, "full"))
        assert r["status"] == "succeeded" and r["steps"][0]["status"] == "ok"
        row = store.conn.execute(
            "SELECT tool_name, decision, exit_code FROM audit_log"
            " WHERE tool_name='workflow_script'").fetchone()
        assert row["decision"] == "allow" and row["exit_code"] == 3

    def test_parallel_then_join(self, monkeypatch, tmp_path):
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "par"},
            {"id": "par", "type": "parallel", "branches": ["p1", "p2"], "join": "join"},
            {"id": "p1", "type": "script", "next": "join",
             "script": {"kind": "shell", "text": "echo p1", "risk": "readonly"}},
            {"id": "p2", "type": "script", "next": "join",
             "script": {"kind": "shell", "text": "echo p2", "risk": "readonly"}},
            {"id": "join", "type": "end"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        ids = {s["id"] for s in r["steps"]}
        assert {"p1", "p2"} <= ids and r["status"] == "succeeded"

    def test_skill_node(self, monkeypatch, tmp_path):
        import my_jarvis.agent.core as core_mod

        async def fake_agent(text, script_tools=None, session=None, workspace=None):
            return "按技能执行完成: " + text[-20:]

        monkeypatch.setattr(core_mod, "run_agent", fake_agent)
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import write_skill_doc
        write_skill_doc("howto", {"name": "howto", "description": "做法",
                                  "body": "# 步骤\n1. 先这样"})
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "s"},
            {"id": "s", "type": "skill", "skill": "howto", "task": "做一个",
             "next": "end"},
            {"id": "end", "type": "end"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        st = r["steps"][0]
        assert st["status"] == "ok" and "做一个" in st["output"]

    def test_human_node_and_abort(self, monkeypatch, tmp_path):
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "h"},
            {"id": "h", "type": "human", "summary": "确认？", "next": "after"},
            {"id": "after", "type": "script", "next": "end",
             "script": {"kind": "shell", "text": "echo x", "risk": "readonly"}},
            {"id": "end", "type": "end"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "failed"
        assert [s["id"] for s in r["steps"]] == ["h"]

    def test_dry_skips_write_and_llm(self, monkeypatch, tmp_path):
        w = _wf(monkeypatch, tmp_path, [
            {"id": "start", "type": "start", "next": "ro"},
            {"id": "ro", "type": "script", "next": "wr",
             "script": {"kind": "shell", "text": "echo ok", "risk": "readonly"}},
            {"id": "wr", "type": "script", "next": "ll",
             "script": {"kind": "shell", "text": "touch /tmp/x", "risk": "write"}},
            {"id": "ll", "type": "llm", "prompt": "总结", "next": "end"},
            {"id": "end", "type": "end"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "dry"))
        st = {s["id"]: s["status"] for s in r["steps"]}
        assert st["ro"] == "ok" and st["wr"] == "skipped" and st["ll"] == "skipped"


# ── 定时任务执行 ──

class TestScheduleExecution:
    def test_script_kind_runs(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        s = app_mod.scheduler
        status, out = asyncio.run(s._execute("script", {
            "kind": "shell", "text": "echo scheduled-ok", "risk": "readonly"},
            "web", "test-job"))
        assert status == "ok" and "scheduled-ok" in out
        # 审计落库：定时脚本与手工执行同一条权限路径（判定 + 真实结果回填）
        row = app_mod.store.conn.execute(
            "SELECT tool_name, exit_code, decision, params_json FROM audit_log"
            " WHERE session_id='cron-test-job'").fetchone()
        assert row["tool_name"] == "run_script" and row["exit_code"] == 0
        assert row["decision"] == "allow"
        assert "schedule:script" in row["params_json"]

    def test_script_kind_destructive_needs_approval(self, client):
        """无人值守：destructive 脚本过不了权限引擎就失败，而不是静默执行。"""
        c, app_mod = client
        s = app_mod.scheduler
        status, out = asyncio.run(s._execute("script", {
            "kind": "shell", "text": "echo before; rm -rf /tmp/never-created", "risk": "readonly"},
            "web", "test-destructive"))
        assert status == "failed" and "权限系统拒绝" in out
        assert not Path("/tmp/never-created").exists()

    def test_llm_kind_via_router(self, client):
        c, app_mod = client
        status, out = asyncio.run(app_mod.scheduler._execute(
            "llm", {"prompt": "早报"}, "web", "test-llm"))
        assert status == "ok" and "echo: 早报" in out

    def test_skill_kind(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/skills", headers=h, json={
            "name": "daily-tips", "description": "日报技巧", "body": "# 技巧\n先列要点"})
        status, out = asyncio.run(app_mod.scheduler._execute(
            "skill", {"skill": "daily-tips", "task": "写日报"}, "web", "test-skill"))
        assert status == "ok" and "写日报" in out

    def test_workflow_kind(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/workflows", headers=h, json={
            "description": "定时小流程",
            "nodes": [{"id": "start", "type": "start", "next": "a"},
                      {"id": "a", "type": "script", "next": "end",
                       "script": {"kind": "shell", "text": "echo wf-ok",
                                  "risk": "readonly"}},
                      {"id": "end", "type": "end"}]})
        wid = r.json()["id"]
        c.post(f"/api/scripts/{wid}/status", headers=h, json={"status": "active"})
        status, out = asyncio.run(app_mod.scheduler._execute(
            "workflow", {"workflow": wid}, "web", "test-wf"))
        assert status == "succeeded" and "a" in out
        runs = c.get(f"/api/workflows/{wid}/runs", headers=h).json()
        assert runs and runs[0]["trigger"].startswith("schedule:")
        row = app_mod.store.conn.execute(
            "SELECT tool_name, decision FROM audit_log"
            " WHERE session_id='cron-test-wf' ORDER BY id DESC LIMIT 1").fetchone()
        assert row["tool_name"] == "run_workflow" and row["decision"] == "allow"

    def test_workflow_destructive_entry_rejected_before_nodes(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        response = c.post("/api/workflows", headers=h, json={
            "id": "wf-schedule-destructive", "description": "定时破坏性入口",
            "risk": "destructive",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo must-not-run", "risk": "readonly"}}],
        })
        assert response.status_code == 200
        c.post("/api/workflows/wf-schedule-destructive/status", headers=h,
               json={"status": "active"})
        status, out = asyncio.run(app_mod.scheduler._execute(
            "workflow", {"workflow": "wf-schedule-destructive"}, "web", "test-wf-destructive"))
        assert status == "failed" and "权限" in out
        assert c.get("/api/workflows/wf-schedule-destructive/runs", headers=h).json() == []
        row = app_mod.store.conn.execute(
            "SELECT tool_name, decision FROM audit_log"
            " WHERE session_id='cron-test-wf-destructive'").fetchone()
        assert row["tool_name"] == "run_workflow" and row["decision"] == "confirm"

    def test_workflow_legacy_without_risk_keeps_entry(self, client):
        _, app_mod = client
        from my_jarvis.workflow import write_workflow
        write_workflow("wf-schedule-legacy", {
            "description": "旧定时入口", "status": "active",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo legacy-ok", "risk": "readonly"}}],
        })
        status, out = asyncio.run(app_mod.scheduler._execute(
            "workflow", {"workflow": "wf-schedule-legacy"}, "web", "test-wf-legacy"))
        assert status == "succeeded" and "a" in out
        row = app_mod.store.conn.execute(
            "SELECT tool_name FROM audit_log"
            " WHERE session_id='cron-test-wf-legacy' AND tool_name='run_workflow'").fetchone()
        assert row is None


# ── 技能包文件管理 ──

class TestSkillFiles:
    def _mk(self, c, h, name="file-skill"):
        r = c.post("/api/skills", headers=h, json={
            "name": name, "description": "文件管理测试", "body": "# 正文\n做法"})
        assert r.status_code == 200, r.text
        return name

    def test_read_edit_create_and_guard(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        name = self._mk(c, h)
        # 新建文件
        r = c.put(f"/api/skills/{name}/file", headers=h,
                  json={"path": "scripts/run.sh", "content": "echo hi\n"})
        assert r.status_code == 200 and r.json()["size"] > 0
        # 读取
        d = c.get(f"/api/skills/{name}/file", headers=h,
                  params={"path": "scripts/run.sh"}).json()
        assert d["content"] == "echo hi\n" and d["editable"] is True
        # 修改
        c.put(f"/api/skills/{name}/file", headers=h,
              json={"path": "scripts/run.sh", "content": "echo v2\n"})
        assert "v2" in c.get(f"/api/skills/{name}/file", headers=h,
                             params={"path": "scripts/run.sh"}).json()["content"]
        # 读 SKILL.md（保留 frontmatter）
        d = c.get(f"/api/skills/{name}/file", headers=h, params={"path": "SKILL.md"}).json()
        assert d["is_skill_md"] and "description:" in d["content"]
        # 越界 / 不支持类型 / 不存在
        assert c.get(f"/api/skills/{name}/file", headers=h,
                     params={"path": "../x.md"}).status_code == 400
        assert c.put(f"/api/skills/{name}/file", headers=h,
                     json={"path": "a.exe", "content": "x"}).status_code == 400
        assert c.get(f"/api/skills/{name}/file", headers=h,
                     params={"path": "nope.md"}).status_code == 400

    def test_skill_md_requires_frontmatter(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        name = self._mk(c, h, "fm-skill")
        r = c.put(f"/api/skills/{name}/file", headers=h,
                  json={"path": "SKILL.md", "content": "no frontmatter"})
        assert r.status_code == 400
        r = c.put(f"/api/skills/{name}/file", headers=h,
                  json={"path": "SKILL.md",
                        "content": "---\nname: fm-skill\ndescription: 改过的\n---\n\n# 新正文\n"})
        assert r.status_code == 200
        d = c.get(f"/api/skills/{name}", headers=h).json()
        assert d["description"] == "改过的" and "新正文" in d["body"]

    def test_builtin_skill_readonly(self, client, tmp_path, monkeypatch):
        """内置（非用户目录）技能只读：包内技能目录已清空，用临时内置目录验证守卫。"""
        import my_jarvis.gateway.paths as paths
        import my_jarvis.skills.registry as registry
        builtin_dir = tmp_path / "builtin-skills" / "fake-builtin"
        builtin_dir.mkdir(parents=True)
        (builtin_dir / "SKILL.md").write_text(
            "---\nname: fake-builtin\ndescription: 内置示例\n---\n\n# 内置\n只读\n",
            encoding="utf-8")
        monkeypatch.setattr(registry, "_source_dirs",
                            lambda: [paths.SKILLS_DIR, tmp_path / "builtin-skills"])
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.put("/api/skills/fake-builtin/file", headers=h,
                  json={"path": "x.md", "content": "x"})
        assert r.status_code == 400 and "内置" in r.text


# ── 自然语言建流程 ──

class TestNLWorkflow:
    def test_draft_parsed_and_validated(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.workflow.nl as nl

        draft = {"description": "磁盘巡检",
                 "params": {"top": {"type": "integer", "default": 3}},
                 "on_failure": "abort", "start": "start", "nodes": [
                     {"id": "start", "type": "start", "next": "chk"},
                     {"id": "chk", "type": "script", "next": "gate",
                      "script": {"kind": "shell", "text": "df -h", "risk": "readonly"}},
                     {"id": "gate", "type": "human", "summary": "确认清理？", "next": "end"},
                     {"id": "end", "type": "end"}]}

        async def fake_draft(prompt):
            return draft
        monkeypatch.setattr(nl, "draft_from_nl", fake_draft)
        r = c.post("/api/workflows/draft-from-nl", headers=h, json={"prompt": "巡检磁盘"})
        assert r.status_code == 200, r.text
        assert len(r.json()["draft"]["nodes"]) == 4
        # save=true 直接建草稿流程
        r = c.post("/api/workflows/draft-from-nl", headers=h,
                   json={"prompt": "巡检磁盘", "save": True})
        assert r.status_code == 200
        wid = r.json()["id"]
        wf = c.get(f"/api/workflows/{wid}", headers=h).json()
        assert wf["status"] == "candidate" and len(wf["nodes"]) == 4

    def test_invalid_draft_rejected(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.workflow.nl as nl

        async def bad(prompt):
            raise ValueError("模型返回的不是合法 JSON")
        monkeypatch.setattr(nl, "draft_from_nl", bad)
        assert c.post("/api/workflows/draft-from-nl", headers=h,
                      json={"prompt": "x"}).status_code == 400


class TestScheduleNL:
    def _fake_llm(self, monkeypatch, content):
        """draft_from_nl 的 LLM 桩：_resolve_route/_client_for → 假客户端。"""
        import types

        import my_jarvis.agent.core as core_mod

        async def create(**kw):
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(
                    message=types.SimpleNamespace(content=content))])

        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(create=create)))

        monkeypatch.setattr(core_mod, "_resolve_route",
                            lambda alias: ("m", "http://x", "key", None, None))
        monkeypatch.setattr(core_mod, "_client_for",
                            lambda base_url, api_key: client)

    def test_draft_from_nl_llm_draft_validated(self, client, monkeypatch):
        """合法 llm 草稿通过校验；端点透传。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        self._fake_llm(monkeypatch, json.dumps(
            {"name": "每日巡检", "cron": "0 8 * * *", "kind": "llm",
             "payload": {"prompt": "汇总事项"}}))
        r = c.post("/api/schedules/draft-from-nl", headers=h,
                   json={"text": "每天早上8点汇总事项"}).json()
        assert r["ok"] is True and r["draft"]["kind"] == "llm", r
        # 端点未落库：列表除内置的 6 小时知识库同步任务外为空
        items = c.get("/api/schedules", headers=h).json()["items"]
        assert [s for s in items if s["id"] != "kb-sync-6h"] == []

    def test_draft_rejects_bad_cron(self, client, monkeypatch):
        import my_jarvis.gateway.scheduler as sched
        self._fake_llm(monkeypatch, json.dumps(
            {"cron": "每天八点", "kind": "llm", "payload": {"prompt": "x"}}))
        r = asyncio.run(sched.draft_from_nl("任意"))
        assert r["ok"] is False and "cron 无效" in r["error"]

    def test_draft_rejects_unknown_kind(self, client, monkeypatch):
        import my_jarvis.gateway.scheduler as sched
        self._fake_llm(monkeypatch, json.dumps(
            {"cron": "0 8 * * *", "kind": "quantum", "payload": {}}))
        r = asyncio.run(sched.draft_from_nl("任意"))
        assert r["ok"] is False and "未知 kind" in r["error"]

    def test_draft_rejects_missing_target(self, client, monkeypatch):
        import my_jarvis.gateway.scheduler as sched
        """skill 目标必须存在——不允许 LLM 编造。"""
        self._fake_llm(monkeypatch, json.dumps(
            {"cron": "0 8 * * *", "kind": "skill",
             "payload": {"skill": "no-such-skill"}}))
        r = asyncio.run(sched.draft_from_nl("任意"))
        assert r["ok"] is False and "技能不存在" in r["error"]

    def test_draft_rejects_invalid_json(self, client, monkeypatch):
        import my_jarvis.gateway.scheduler as sched
        self._fake_llm(monkeypatch, "这不是 JSON")
        r = asyncio.run(sched.draft_from_nl("任意"))
        assert r["ok"] is False and "合法 JSON" in r["error"]

    def test_draft_accepts_six_field_cron(self, client, monkeypatch):
        """秒级间隔：6 字段（秒 分 时 日 月 周）草稿通过校验。"""
        self._fake_llm(monkeypatch, json.dumps(
            {"name": "每10秒写文件", "cron": "*/10 * * * * *", "kind": "llm",
             "payload": {"prompt": "x"}}))
        import my_jarvis.gateway.scheduler as sched
        r = asyncio.run(sched.draft_from_nl("每 10 秒执行一次"))
        assert r["ok"] is True and r["draft"]["cron"] == "*/10 * * * * *", r

    def test_cron_trigger_six_field(self):
        """cron_trigger：6 字段 → Quartz 顺序（秒 分 时 日 月 周）。"""
        import my_jarvis.gateway.scheduler as sched
        t6 = sched.cron_trigger("*/10 * * * * *")
        assert str(t6).startswith("cron[") and "second='*/10'" in str(t6)
        t5 = sched.cron_trigger("0 8 * * *")
        assert "minute='0'" in str(t5) and "hour='8'" in str(t5)

    def test_draft_endpoint_with_bot_groups(self, client, monkeypatch):
        """回归：正式实例有 bot_group 工作区时端点不得 500（行是 dict 不是对象）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.create_workspace("幕僚长群", ws_type="bot_group",
                                       entrance="web", ws_id="grp-1")
        import my_jarvis.gateway.scheduler as sched

        async def fake_draft(text, groups):
            assert groups and groups[0]["id"] == "grp-1", groups
            return {"ok": True, "draft": {"name": "n", "cron": "0 8 * * *",
                                          "kind": "llm", "payload": {"prompt": "x"}}}

        monkeypatch.setattr(sched, "draft_from_nl", fake_draft)
        r = c.post("/api/schedules/draft-from-nl", headers=h,
                   json={"text": "每天八点"}).json()
        assert r["ok"] is True and r["draft"]["kind"] == "llm", r


class TestScheduleToggle:
    def test_toggle_endpoint_flips_enabled(self, client):
        """停用/启用：toggle 翻转 enabled 状态并回到原值。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.post("/api/schedules", headers=h, json={
            "name": "t", "cron": "0 8 * * *", "kind": "llm",
            "payload": {"prompt": "x"}}).json()["ok"] is True
        sid = c.get("/api/schedules", headers=h).json()["items"][0]["id"]
        assert c.post(f"/api/schedules/{sid}/toggle", headers=h).json()["ok"]
        items = c.get("/api/schedules", headers=h).json()["items"]
        assert items[0]["enabled"] in (0, False)
        assert c.post(f"/api/schedules/{sid}/toggle", headers=h).json()["ok"]
        items = c.get("/api/schedules", headers=h).json()["items"]
        assert items[0]["enabled"] in (1, True)
