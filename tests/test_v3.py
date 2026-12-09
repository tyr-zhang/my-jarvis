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

        draft = {"description": "磁盘巡检", "trigger_examples": ["巡检"],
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
