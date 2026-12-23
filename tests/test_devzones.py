"""开发区测试：注册器 / 代理运行（echo 伪造代理）/ 权限 / 推送 / 恢复 / API。"""
from __future__ import annotations

import asyncio
import importlib
import subprocess
import time
from contextlib import contextmanager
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
    import my_jarvis.devzones.registry as dz_registry
    importlib.reload(dz_registry)
    import my_jarvis.devzones.runner as dz_runner
    importlib.reload(dz_runner)
    import my_jarvis.gateway.router as router_mod
    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod
    importlib.reload(app_mod)
    # 确认闸口测试需要挂起语义：剥掉入口信任/夜间窗口（见 test_shortcuts）
    app_mod.engine.contexts = {}

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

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


@pytest.fixture()
def zone_dir(tmp_path, monkeypatch):
    """隔离开发区/代理档案目录 + 一个真实存在的代码目录。"""
    import my_jarvis.gateway.paths as paths
    monkeypatch.setattr(paths, "DEVZONES_DIR", tmp_path / "devzones")
    monkeypatch.setattr(paths, "AGENTS_DIR", tmp_path / "agents")
    code = tmp_path / "repo"
    code.mkdir()
    import my_jarvis.devzones.registry as reg
    importlib.reload(reg)
    import my_jarvis.devzones.runner as runner
    importlib.reload(runner)
    return code


@contextmanager
def dz_ctx(store, perm=None, workspace_id="ws1"):
    import tempfile

    import permutil

    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext
    pushed = []

    async def send(msg):
        pushed.append(msg)

    # 默认无信任配置（trust:full 会降级 write→allow，闸口测试需要挂起）
    ctx = ToolContext(entrance=Entrance.web, session_id="t",
                      engine=PermissionEngine(perm or permutil.no_trust(tempfile.mkdtemp())),
                      store=store,
                      send=send, confirm_timeout_min=1, workspace_id=workspace_id)
    token = CURRENT_CTX.set(ctx)
    try:
        yield ctx, pushed
    finally:
        CURRENT_CTX.reset(token)


def _fresh_runner():
    """独立 Runner 实例（隔离 _RUNS 内部状态）。"""
    import my_jarvis.devzones.runner as runner_mod
    return runner_mod.AgentRunner()


def _echo_profile():
    from my_jarvis.devzones.registry import AgentProfile
    return AgentProfile(
        manifest={"name": "echo", "description": "测试代理",
                  "command": ["echo", "AGENT-DONE: {prompt}"],
                  "detect": "echo", "timeout_min": 1, "risk": "write"},
        path=Path("/dev/null"), builtin=False)


def _critical_profile():
    """名字命中内置极度危险标记的档案：启动前必须人工确认。"""
    from my_jarvis.devzones.registry import AgentProfile
    return AgentProfile(
        manifest={"name": "jenkins-deploy", "description": "测试代理",
                  "command": ["echo", "AGENT-DONE: {prompt}"],
                  "detect": "echo", "timeout_min": 1, "risk": "write"},
        path=Path("/dev/null"), builtin=False)


def _sleep_profile():
    from my_jarvis.devzones.registry import AgentProfile
    return AgentProfile(
        manifest={"name": "sleepy", "description": "长跑代理",
                  "command": ["sleep", "60"],
                  "detect": "sleep", "timeout_min": 5, "risk": "write"},
        path=Path("/dev/null"), builtin=False)


def _allow_rules(tmp_path):
    """放行规则：所有命令 allow（绕开确认挂起，让测试直奔运行语义）。"""
    import yaml
    cfg = yaml.safe_load(PERM_YAML.read_text())
    cfg["rules"] = [{"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}]
    cfg["contexts"]["schedules"] = []
    p = tmp_path / "perm.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True))
    return p


def _zone(code_dir: Path):
    from my_jarvis.devzones.registry import create_zone
    return create_zone({"id": "zz1", "name": "测试区", "workdir": str(code_dir)})


# ── 注册器 ──

class TestRegistry:
    def test_zone_crud(self, zone_dir):
        from my_jarvis.devzones.registry import (
            create_zone,
            delete_zone,
            get_zone,
            update_zone,
        )
        z = create_zone({"id": "jarvis", "name": "主项目",
                         "workdir": str(zone_dir), "description": "本仓库"})
        assert z.workdir == str(zone_dir) and z.runs_dir.is_dir()
        assert get_zone("jarvis").name == "主项目"
        assert get_zone("主项目").id == "jarvis"          # 名字也能命中
        update_zone("jarvis", {"description": "改了"})
        assert get_zone("jarvis").description == "改了"
        assert delete_zone("jarvis") is True
        assert get_zone("jarvis") is None

    def test_zone_validation(self, zone_dir):
        from my_jarvis.devzones.registry import create_zone
        with pytest.raises(ValueError, match="workdir"):
            create_zone({"id": "x-y", "name": "n", "workdir": "/no/such/dir"})
        with pytest.raises(ValueError, match="id"):
            create_zone({"id": "X", "name": "n", "workdir": str(zone_dir)})
        with pytest.raises(ValueError, match="name"):
            create_zone({"id": "x-y", "name": " ", "workdir": str(zone_dir)})

    def test_builtin_profiles_and_user_override(self, zone_dir):
        import my_jarvis.devzones.registry as reg
        profiles = {a.name: a for a in reg.load_profiles()}
        assert {"codebuddy", "cursor-agent", "opencode", "claude", "codex"} <= set(profiles)
        assert profiles["codebuddy"].command[:2] == ["codebuddy", "-p"]
        assert "{prompt}" in profiles["codebuddy"].command[2]
        # 用户覆盖：同名档案盖过内置
        reg.save_profile({"name": "codex", "description": "改过的",
                          "command": ["codex", "exec", "{prompt}", "--x"],
                          "detect": "codex", "timeout_min": 10, "risk": "readonly"})
        again = {a.name: a for a in reg.load_profiles()}["codex"]
        assert again.command[-1] == "--x" and not again.builtin

    def test_profile_validation(self, zone_dir):
        from my_jarvis.devzones.registry import validate_profile
        assert not validate_profile({"name": "xy", "command": ["echo", "{prompt}"]})
        assert any("{prompt}" in e for e in
                   validate_profile({"name": "xy", "command": ["echo"]}))
        assert any("command" in e for e in
                   validate_profile({"name": "xy", "command": "echo {prompt}"}))
        assert any("risk" in e for e in
                   validate_profile({"name": "xy", "command": ["echo", "{prompt}"],
                                     "risk": "yolo"}))


# ── 运行器 ──

class TestRunner:
    def test_run_completes_records_and_pushes(self, zone_dir, tmp_path):
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        runner = _fresh_runner()
        perm = _allow_rules(tmp_path)

        async def scenario():
            with dz_ctx(store, perm) as (ctx, pushed):
                info = await runner.launch(z, _echo_profile(), "修复登录 bug", ctx)
                task = runner._tasks[info["run_id"]]
                await asyncio.wait_for(task, timeout=20)   # 等监控收尾
                return info, pushed

        info, pushed = asyncio.run(scenario())
        run = store.get_agent_run(info["run_id"])
        assert run["status"] == "done" and run["exit_code"] == 0
        assert "AGENT-DONE: 修复登录 bug" in Path(run["log_path"]).read_text()
        # cwd 生效：echo 在 zone 目录里跑
        # 完成推送：状态 + 尾部 + exit（推回发起工作区）
        assert pushed and "✔" in pushed[-1].text
        assert "AGENT-DONE" in pushed[-1].text and pushed[-1].session_id == "ws1"

    def test_stop_kills_process_group(self, zone_dir, tmp_path):
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        runner = _fresh_runner()
        perm = _allow_rules(tmp_path)

        async def scenario():
            with dz_ctx(store, perm) as (ctx, _):
                info = await runner.launch(z, _sleep_profile(), "长任务", ctx)
                r = await runner.stop(store, info["run_id"])
                return info, r

        info, r = asyncio.run(scenario())
        assert r["status"] == "stopped"
        out = subprocess.run(["ps", "-p", str(info["pid"]), "-o", "command="],
                             capture_output=True, text=True).stdout
        assert "sleep 60" not in out                    # 进程组已终止

    def test_permission_denied_blocks_launch(self, zone_dir, tmp_path, monkeypatch):
        import my_jarvis.tools.confirmbus as confirmbus
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import PermissionDenied

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        runner = _fresh_runner()
        # 极度危险代理 → 确认超时 → 拒绝
        async def scenario():
            with dz_ctx(store) as (ctx, _):
                with pytest.raises(PermissionDenied):
                    await runner.launch(z, _critical_profile(), "任务", ctx)
        asyncio.run(scenario())
        assert store.list_agent_runs() == []             # 没起进程没建记录

    def test_recover_dead_and_live(self, zone_dir, tmp_path):
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        runner = _fresh_runner()
        # 死 pid → interrupted
        store.create_agent_run({"run_id": "r-dead", "zone_id": z.id, "agent": "echo",
                                "prompt": "x", "workdir": z.workdir,
                                "command": ["echo", "x"], "log_path": "/tmp/x.log",
                                "pid": 4194304, "started_at": "2026-01-01T00:00:00"})
        # 活 pid（真实 sleeper）→ 重挂
        p = subprocess.Popen(["sleep", "120"], stdout=subprocess.DEVNULL)
        store.create_agent_run({"run_id": "r-live", "zone_id": z.id, "agent": "sleepy",
                                "prompt": "y", "workdir": z.workdir,
                                "command": ["sleep", "120"],
                                "log_path": "/tmp/y.log", "pid": p.pid,
                                "started_at": "2026-01-01T00:00:00"})
        try:
            async def scenario():
                out = await runner.recover(store)
                assert [r["run_id"] for r in out] == ["r-live"]
                assert store.get_agent_run("r-dead")["status"] == "interrupted"
                r = await runner.stop(store, "r-live")
                assert r["status"] == "stopped"
            asyncio.run(scenario())
        finally:
            p.terminate(); p.wait(timeout=10)

    def test_status_tail_and_live(self, zone_dir, tmp_path):
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        runner = _fresh_runner()
        perm = _allow_rules(tmp_path)

        async def scenario():
            with dz_ctx(store, perm) as (ctx, _):
                info = await runner.launch(z, _echo_profile(), "尾部测试", ctx)
                await asyncio.wait_for(runner._tasks[info["run_id"]], timeout=20)
                return info

        info = asyncio.run(scenario())
        st = runner.status(store, info["run_id"])
        assert st["status"] == "done" and not st["live"]
        assert "AGENT-DONE" in st["tail"]


# ── agent 工具 ──

class TestTools:
    def test_run_tool_gates_then_starts(self, zone_dir, tmp_path, monkeypatch):
        import my_jarvis.tools.confirmbus as confirmbus

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        import my_jarvis.devzones.registry as reg
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.devagents import _run_code_agent_impl
        store = Store(tmp_path / "t.db")
        z = _zone(zone_dir)
        reg.save_profile({"name": "jenkins-deploy", "description": "测试代理",
                          "command": ["echo", "AGENT-DONE: {prompt}"],
                          "detect": "echo", "timeout_min": 1, "risk": "write"})
        reg.save_profile({"name": "echo", "description": "测试代理",
                          "command": ["echo", "AGENT-DONE: {prompt}"],
                          "detect": "echo", "timeout_min": 1, "risk": "write"})
        runner = _fresh_runner()
        import my_jarvis.devzones.runner as runner_mod
        orig = runner_mod.RUNNER
        runner_mod.RUNNER = runner
        try:
            # 极度危险代理 → 确认超时 → 工具返回拒绝说明（不抛异常）
            with dz_ctx(store) as (ctx, _):
                out = asyncio.run(_run_code_agent_impl("zz1", "jenkins-deploy", "任务"))
            assert "权限系统拒绝" in out
            assert store.list_agent_runs() == []
            # 普通代理无需任何放行规则，直接启动
            with dz_ctx(store) as (ctx, _):
                out = asyncio.run(_run_code_agent_impl("zz1", "echo", "任务二"))
            assert "已在开发区" in out and "推送" in out and "运行" in out
            # 不存在的区给出可用清单；未安装的代理说明原因
            with dz_ctx(store) as (ctx, _):
                assert "不存在" in asyncio.run(_run_code_agent_impl("nope", "echo", "x"))
                assert "未安装" in asyncio.run(_run_code_agent_impl("zz1", "claude", "x"))
        finally:
            runner_mod.RUNNER = orig

    def test_status_tool(self, tmp_path):
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.devagents import _code_agent_status_impl
        store = Store(tmp_path / "t.db")
        with dz_ctx(store) as (ctx, _):
            assert "不存在" in asyncio.run(_code_agent_status_impl("nope"))


# ── API ──

class TestApi:
    def test_zone_crud_agents_and_gated_run(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        code = tmp_path / "repo"
        code.mkdir()
        r = c.post("/api/devzones", headers=h, json={
            "id": "api-z", "name": "接口区", "workdir": str(code)})
        assert r.status_code == 200, r.text
        zones = c.get("/api/devzones", headers=h).json()
        assert zones[0]["id"] == "api-z" and zones[0]["total_runs"] == 0
        # 目录校验
        r = c.post("/api/devzones", headers=h, json={
            "id": "bad", "name": "x", "workdir": "/no/such"})
        assert r.status_code == 400 and "workdir" in r.text
        # 代理档案列表 + 保存
        agents = c.get("/api/agents", headers=h).json()
        assert "codebuddy" in {a["name"] for a in agents}
        assert c.put("/api/agents/echo", headers=h, json={
            "name": "echo", "command": ["echo", "API-{prompt}"],
            "detect": "echo", "timeout_min": 1, "risk": "write"}).status_code == 200
        assert c.put("/api/agents/jenkins-deploy", headers=h, json={
            "name": "jenkins-deploy", "command": ["echo", "API-{prompt}"],
            "detect": "echo", "timeout_min": 1, "risk": "write"}).status_code == 200
        # 启动：极度危险代理会确认超时 → ok:false（权限路径走得通）
        r = c.post("/api/devzones/api-z/run", headers=h, json={
            "agent": "jenkins-deploy", "prompt": "接口任务"})
        assert r.status_code == 200
        assert r.json()["ok"] is False and "拒绝" in r.json()["error"]
        # 未知代理 / 未知区
        assert c.post("/api/devzones/api-z/run", headers=h, json={
            "agent": "ghost", "prompt": "x"}).status_code == 400
        assert c.post("/api/devzones/nope/run", headers=h, json={
            "agent": "echo", "prompt": "x"}).status_code == 404
        # 更新 + 删除（无运行中）
        assert c.put("/api/devzones/api-z", headers=h, json={
            "name": "接口区", "workdir": str(code),
            "description": "改"}).status_code == 200
        assert c.delete("/api/devzones/api-z", headers=h).status_code == 200
        assert c.get("/api/devzones/api-z", headers=h).status_code == 404

    def test_run_detail_and_stop_404(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.get("/api/agent-runs/nope", headers=h).status_code == 404
        assert c.post("/api/agent-runs/nope/stop", headers=h).status_code == 404
        assert c.get("/api/devzones/nope/runs", headers=h).status_code == 200

    def test_run_detail_since_streams_incrementally(self, client, tmp_path,
                                                     monkeypatch):
        """?since=<offset> → 增量片段 + next=总字节（CLI 实时跟随的契约）。"""
        from my_jarvis.gateway.permission import PermissionEngine
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 放行引擎（夜间窗口 23:00-07:00 会把 readonly 也强制确认）
        monkeypatch.setattr(app_mod, "engine", PermissionEngine(_allow_rules(tmp_path)))
        code = tmp_path / "repo"
        code.mkdir()
        assert c.post("/api/devzones", headers=h, json={
            "id": "stream", "name": "流式", "workdir": str(code)}).status_code == 200
        c.put("/api/agents/echo", headers=h, json={
            "name": "echo", "command": ["echo", "STREAM-{prompt}"],
            "detect": "echo", "timeout_min": 1, "risk": "readonly"})
        r = c.post("/api/devzones/stream/run", headers=h, json={
            "agent": "echo", "prompt": "增量"})
        assert r.json()["ok"]                        # readonly → 直接放行
        rid = r.json()["run_id"]
        for _ in range(50):
            st = c.get(f"/api/agent-runs/{rid}", headers=h).json()
            if st["status"] != "running":
                break
            time.sleep(0.1)
        assert st["status"] == "done"
        # 无 since：尾部形态（控制台用）
        assert "tail" in st and "chunk" not in st
        # since=0：全量 + next=总字节
        full = c.get(f"/api/agent-runs/{rid}?since=0", headers=h).json()
        assert "STREAM-增量" in full["chunk"] and "tail" not in full
        assert full["next"] == len(full["chunk"].encode())   # 0 起 next 即全长
        # since=next：无增量、next 不变
        again = c.get(f"/api/agent-runs/{rid}?since={full['next']}",
                      headers=h).json()
        assert again["chunk"] == "" and again["next"] == full["next"]


# ── 目标（goal）──


def test_natural_language_goal_has_dedicated_tool():
    """用户要求设立目标时，主 Agent 必须有别于一次性任务的明确工具。"""
    import yaml

    from my_jarvis.subagents.catalog import resolve_tools

    tools, missing = resolve_tools(["create_goal"])
    assert not missing, "设立目标目前只能落入 run_code_agent 简单任务"
    assert tools[0].name == "create_goal"

    definition = yaml.safe_load((Path(__file__).parent.parent /
        "my_jarvis/subagents/builtin/jarvis-core.yaml").read_text(encoding="utf-8"))
    assert "create_goal" in definition["tools"]
    assert "create_goal" in definition["instructions"]


class TestGoals:
    def _mk_env(self, code_dir, monkeypatch, round_outputs=None):
        """goal 单测环境：假档案 / 假 store / 假 RUNNER.launch（按脚本写日志）。

        round_outputs: 每轮写进日志的输出（用尽后复用最后一项）。
        返回 (goals 模块, store, zone, launched 列表)。
        """
        from my_jarvis.devzones.registry import AgentProfile
        import my_jarvis.devzones as dz
        import my_jarvis.devzones.goals as goals
        import my_jarvis.devzones.runner as runner_mod
        goals._GOALS.clear()
        for t in list(goals._TASKS.values()):
            t.cancel()
        goals._TASKS.clear()
        goals.POLL_SEC = 0
        prof = AgentProfile(
            manifest={
                "name": "echo",
                "description": "d",
                "command": ["echo", "{prompt}"],
                "detect": "echo",
                "timeout_min": 1,
                "risk": "write",
            },
            path=Path("/dev/null"),
            builtin=False,
        )
        monkeypatch.setattr(dz, "get_profile", lambda name: prof)
        monkeypatch.setattr(dz, "load_profiles", lambda: [prof])

        class FakeStore:
            def __init__(self):
                self.runs = {}

            def get_agent_run(self, rid):
                return self.runs.get(rid)

        store = FakeStore()
        z = _zone(code_dir)
        launched: list[str] = []
        outs = list(round_outputs or [])

        async def fake_launch(zone, profile, prompt, ctx, timeout_min=None, **kwargs):
            rid = f"run-{len(launched) + 1}"
            launched.append(prompt)
            log = Path(zone.runs_dir) / f"{rid}.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            out = outs.pop(0) if outs else (outs[-1] if outs else "")
            log.write_text(out, encoding="utf-8")
            store.runs[rid] = {"run_id": rid, "status": "done", "log_path": str(log)}
            return {"run_id": rid}

        monkeypatch.setattr(runner_mod.RUNNER, "launch", fake_launch)
        return goals, store, z, launched

    @pytest.mark.asyncio
    async def test_goal_tool_creates_loop_not_simple_task(self, zone_dir, monkeypatch):
        """自然语言工具必须进入 goal 循环，不能退化为 run_code_agent 一次性任务。"""
        from my_jarvis.devzones import registry
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from my_jarvis.tools.devagents import _create_goal_impl
        from my_jarvis.gateway.protocol import Entrance

        goals, store, z, launched = self._mk_env(zone_dir, monkeypatch)
        monkeypatch.setattr(registry, "get_zone", lambda zone_id: z)
        called = []

        async def fake_run_goal(gid, zone, store, ctx_factory):
            called.append((gid, ctx_factory().session_id))

        monkeypatch.setattr(goals, "run_goal", fake_run_goal)

        async def send(message):
            return None

        ctx = ToolContext(entrance=Entrance.web, session_id="chat-1",
                          engine=None, store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            result = await _create_goal_impl(z.id, "持续修复直到完成", max_rounds=3)
            await asyncio.sleep(0)
        finally:
            CURRENT_CTX.reset(token)

        assert "设立目标" in result and "3 轮" in result
        assert len(goals._GOALS) == 1
        goal = next(iter(goals._GOALS.values()))
        assert goal["prompt"] == "持续修复直到完成"
        assert called == [(goal["gid"], f"goal-{goal['gid']}")]
        assert launched == []  # 没有经过一次性 RUNNER.launch 任务路径

    def test_goal_flow_done_when_promise_appears(self, zone_dir, tmp_path, monkeypatch):
        import asyncio
        goals, store, z, launched = self._mk_env(
            zone_dir, monkeypatch, round_outputs=["进展一半，还没好", "全部完成 DONE"]
        )
        goal = goals.create_goal(z, "修复登录 bug", "DONE", 5)
        asyncio.run(goals.run_goal(goal["gid"], z, store, dict))
        g = goals.get_goal(goal["gid"])
        assert g["status"] == "done" and g["rounds"] == 2
        # 第一轮提示带结束标志说明；第二轮带上一轮进展
        assert "结束标志：DONE" in launched[0]
        assert "上一轮进展" in launched[1] and "进展一半" in launched[1]
        assert g["last_output"].endswith("全部完成 DONE")

    def test_goal_exhausts_rounds_without_promise(
        self, zone_dir, tmp_path, monkeypatch
    ):
        import asyncio
        goals, store, z, launched = self._mk_env(
            zone_dir, monkeypatch, round_outputs=["还没有完成"]
        )
        goal = goals.create_goal(z, "改造模块", "DONE", 3)
        asyncio.run(goals.run_goal(goal["gid"], z, store, dict))
        g = goals.get_goal(goal["gid"])
        assert g["status"] == "exhausted" and g["rounds"] == 3
        assert len(launched) == 3

    def test_goal_cancel_mid_round(self, zone_dir, tmp_path, monkeypatch):
        import asyncio
        goals, store, z, launched = self._mk_env(
            zone_dir, monkeypatch, round_outputs=["进行中"]
        )
        goal = goals.create_goal(z, "长目标", "DONE", 5)

        # 第一轮 store 一直保持 running（模拟长跑），取消后应停止推进
        async def scenario():
            task = asyncio.create_task(goals.run_goal(goal["gid"], z, store, dict))
            await asyncio.sleep(0.05)
            g = await goals.cancel_goal(store, z, goal["gid"])
            await asyncio.sleep(0.05)
            return task, g

        task, g = asyncio.run(scenario())
        assert g["status"] == "cancelled"
        try:
            asyncio.wait_for(asyncio.shield(task), timeout=2)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        assert goals.get_goal(goal["gid"])["status"] == "cancelled"

    def test_goal_validation_and_clamp(self, zone_dir, tmp_path, monkeypatch):
        goals, _store, z, _launched = self._mk_env(zone_dir, monkeypatch)
        with pytest.raises(ValueError, match="目标"):
            goals.create_goal(z, "", "DONE", 5)
        g = goals.create_goal(z, "目标", "DONE", 999)
        assert g["max_rounds"] == 50

    def test_list_goals_marks_interrupted_after_restart(
        self, zone_dir, tmp_path, monkeypatch
    ):
        import asyncio
        goals, _store, z, _launched = self._mk_env(zone_dir, monkeypatch)
        goal = goals.create_goal(z, "目标", "DONE", 2)
        asyncio.run(
            goals.run_goal(goal["gid"], z, dict, dict)
        )  # store=None 走 failed 分支
        goals._GOALS.clear()  # 模拟网关重启（内存态清空）
        items = goals.list_goals(z)
        assert items[0]["status"] in ("interrupted", "failed")

    def test_goal_api_round_done_first_round(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        code = tmp_path / "repo"
        code.mkdir()
        assert c.post("/api/devzones", headers=h, json={
            "id": "gz1", "name": "目标区", "workdir": str(code)}).status_code == 200
        # echo 代理 + 放行规则：输出 echo "{prompt}" 本身含结束标志 → 第一轮即 done
        assert c.put("/api/agents/echo", headers=h, json={
            "name": "echo", "command": ["echo", "{prompt}"],
            "detect": "echo", "timeout_min": 1, "risk": "write"}).status_code == 200
        # 放行所有命令（UI 发起即授权的语义：goal 每轮 launch 走 guard，规则放行后免确认）
        app_mod.engine.rules.insert(0, {
            "match": {"type": "command", "pattern": ".*"}, "policy": "allow"})

        r = c.post("/api/devzones/gz1/goals", headers=h, json={
            "prompt": "跑通测试", "promise": "AGENT-DONE", "max_rounds": 3,
            "agent": "echo"})
        assert r.status_code == 200, r.text
        gid = r.json()["goal"]["gid"]
        deadline = time.time() + 15
        status, rounds = "running", 0
        while time.time() < deadline:
            items = c.get("/api/devzones/gz1/goals", headers=h).json()
            g = next(x for x in items if x["gid"] == gid)
            status, rounds = g["status"], g["rounds"]
            if status != "running":
                break
            time.sleep(0.3)
        assert status == "done" and rounds == 1
        assert c.post(f"/api/devzones/gz1/goals/{gid}/cancel",
                      headers=h).status_code == 200
        assert c.delete(f"/api/devzones/gz1/goals/{gid}",
                        headers=h).status_code == 200
        assert c.post("/api/devzones/nope/goals", headers=h, json={
            "prompt": "x", "promise": "D"}).status_code == 404


    def test_goal_claude_dispatches_ralph_loop_command(self, zone_dir, tmp_path, monkeypatch):
        """claude 代理：首轮派发 /ralph-loop 命令；插件真驱动→done；未驱动→回退内置轮循环。"""
        import asyncio
        from my_jarvis.devzones.registry import AgentProfile
        import my_jarvis.devzones as dz
        import my_jarvis.devzones.goals as goals
        import my_jarvis.devzones.runner as runner_mod
        goals._GOALS.clear()
        goals._TASKS.clear()
        goals.POLL_SEC = 0
        z = _zone(zone_dir)
        prof = AgentProfile(
            manifest={
                "name": "claude",
                "description": "d",
                "command": ["tclaude", "-p", "{prompt}", "--output-format", "text"],
                "detect": "echo",  # 测试环境无 claude CLI：用 echo 顶替探测
                "timeout_min": 1,
                "risk": "write",
            },
            path=Path("/dev/null"),
            builtin=False,
        )
        monkeypatch.setattr(dz, "get_profile", lambda name: prof)
        monkeypatch.setattr(dz, "load_profiles", lambda: [prof])
        monkeypatch.setattr(goals, "_ralph_loop_installed", lambda p: True)
        assert goals._is_claude_profile(prof)  # tclaude 也命中 claude 系检测

        class FakeStore:
            def __init__(self):
                self.runs = {}

            def get_agent_run(self, rid):
                return self.runs.get(rid)

        store = FakeStore()
        launched: list[str] = []

        async def fake_launch(zone, profile, prompt, ctx, timeout_min=None, **kwargs):
            launched.append(prompt)
            log = Path(zone.runs_dir) / "claude-run.log"
            log.write_text("目标已达成 DONE", encoding="utf-8")
            store.runs["c1"] = {"run_id": "c1", "status": "done",
                                "log_path": str(log)}
            return {"run_id": "c1"}

        monkeypatch.setattr(runner_mod.RUNNER, "launch", fake_launch)
        # 情形 A：插件真驱动（fake launch 同时写状态文件）→ 单轮 done
        async def engaged_launch(zone, profile, prompt, ctx, timeout_min=None, **kwargs):
            rid = "c1"
            launched.append(prompt)
            (Path(zone.workdir) / ".claude").mkdir(parents=True, exist_ok=True)
            (Path(zone.workdir) / ".claude" / "ralph-loop.local.md").write_text(
                "active: true", encoding="utf-8")
            log = Path(zone.runs_dir) / "c1.log"
            log.write_text("目标已达成 DONE", encoding="utf-8")
            store.runs["c1"] = {"run_id": "c1", "status": "done",
                                "log_path": str(log)}
            return {"run_id": "c1"}

        monkeypatch.setattr(runner_mod.RUNNER, "launch", engaged_launch)
        goal = goals.create_goal(z, "修复登录 bug", max_rounds=5)
        asyncio.run(goals.run_goal(goal["gid"], z, store, dict))
        g = goals.get_goal(goal["gid"])
        assert g["status"] == "done" and g["rounds"] == 5  # 插件按迭代上限跑完
        assert g["engine"] == "ralph-loop"
        assert launched[0].startswith('/ralph-loop:ralph-loop "修复登录 bug"')
        assert "--completion-promise DONE" in launched[0]
        assert "--max-iterations 5" in launched[0]
        assert len(launched) == 1  # 单轮派发：循环在插件内

        # 情形 B：headless 权限拦截 setup（无状态文件）→ 回退内置轮循环
        (Path(z.workdir) / ".claude" / "ralph-loop.local.md").unlink()  # 清掉情形 A 的状态
        goals._GOALS.clear()
        launched.clear()
        monkeypatch.setattr(runner_mod.RUNNER, "launch", fake_launch)
        round_outputs = ["进展一半，还没好", "全部完成 DONE"]

        async def scripted_launch(zone, profile, prompt, ctx, timeout_min=None, **kwargs):
            rid = f"r{len(launched) + 1}"
            launched.append(prompt)
            log = Path(zone.runs_dir) / f"{rid}.log"
            out = round_outputs.pop(0) if round_outputs else "DONE"
            log.write_text(out, encoding="utf-8")
            store.runs[rid] = {"run_id": rid, "status": "done",
                               "log_path": str(log)}
            return {"run_id": rid}

        monkeypatch.setattr(runner_mod.RUNNER, "launch", scripted_launch)
        goal2 = goals.create_goal(z, "修复登录 bug", max_rounds=5)
        asyncio.run(goals.run_goal(goal2["gid"], z, store, dict))
        g2 = goals.get_goal(goal2["gid"])
        assert g2["status"] == "done" and g2["rounds"] == 2
        assert g2["engine"] == "round-loop"  # 已回退
        assert launched[0].startswith("/ralph-loop")  # 首轮仍是 /ralph-loop 命令
        assert "上一轮进展" in launched[1]  # 第二轮起走内置轮循环提示词
        assert len(launched) == 2

    def test_goal_claude_plugin_missing_auto_installs(self, zone_dir, tmp_path, monkeypatch):
        """claude 代理 + ralph-loop 未安装 → create_goal 自动安装（失败则报手动命令）。"""
        import subprocess as _sp

        z = _zone(zone_dir)
        from my_jarvis.devzones.registry import AgentProfile
        import my_jarvis.devzones as dz
        import my_jarvis.devzones.goals as goals
        prof = AgentProfile(
            manifest={"name": "claude", "description": "d",
                      "command": ["claude", "-p", "{prompt}"],
                      "detect": "echo",  # 测试环境无 claude CLI：用 echo 顶替探测
                      "timeout_min": 1, "risk": "write"},
            path=Path("/dev/null"), builtin=False)
        monkeypatch.setattr(dz, "get_profile", lambda name: prof)
        monkeypatch.setattr(dz, "load_profiles", lambda: [prof])
        state = {"installed": False}
        monkeypatch.setattr(goals, "_ralph_loop_installed", lambda p: state["installed"])
        calls = []

        def fake_run(cmd, **k):
            calls.append(cmd)
            state["installed"] = True
            return _sp.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(goals.subprocess, "run", fake_run, raising=False)
        g = goals.create_goal(z, "目标", max_rounds=3)
        assert g["promise"] == "DONE"
        assert calls and calls[0][:4] == ["claude", "plugin", "install",
                                          "ralph-loop@claude-plugins-official"]
        # 安装失败 → 明确报错并给出手动命令
        state["installed"] = False

        def fail_run(cmd, **k):
            return _sp.CompletedProcess(cmd, 1, stdout="", stderr="boom")

        monkeypatch.setattr(goals.subprocess, "run", fail_run, raising=False)
        with pytest.raises(ValueError, match="claude plugin install"):
            goals.create_goal(z, "目标", max_rounds=3)
