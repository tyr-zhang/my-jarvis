"""网页终端测试：PTY 会话 / WS 双向流 / 权限 / API / 开发区交互会话。"""
from __future__ import annotations

import asyncio
import base64
import importlib
import sys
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
    import my_jarvis.terminal.manager as term_manager
    importlib.reload(term_manager)
    import my_jarvis.terminal as term_pkg
    importlib.reload(term_pkg)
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


def _allow_rules(tmp_path):
    import yaml
    cfg = yaml.safe_load(PERM_YAML.read_text(encoding="utf-8"))
    cfg["rules"] = [{"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}]
    cfg["contexts"]["schedules"] = []
    p = tmp_path / "perm.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return p


@contextmanager
def term_ctx(store, perm=None):
    import tempfile

    import permutil

    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    async def send(_msg):
        return None

    # 默认无信任配置（trust:full 会降级 write→allow，闸口测试需要挂起）
    ctx = ToolContext(entrance=Entrance.web, session_id="t",
                      engine=PermissionEngine(perm or permutil.no_trust(tempfile.mkdtemp())),
                      store=store,
                      send=send, confirm_timeout_min=1)
    token = CURRENT_CTX.set(ctx)
    try:
        yield ctx
    finally:
        CURRENT_CTX.reset(token)


class _FakeWS:
    """捕获广播输出的伪 WebSocket。"""

    def __init__(self):
        self.frames: list[dict] = []

    async def send_json(self, msg):
        self.frames.append(msg)


# ── PTY 会话（manager 直测）──

@pytest.mark.skipif(sys.platform == "win32", reason="PTY 集成测试依赖 bash / POSIX PTY")
class TestPty:
    def test_spawn_output_input_exit(self, tmp_path):
        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        m = tm.TerminalManager()

        async def scenario():
            with term_ctx(store, _allow_rules(tmp_path)) as ctx:
                s = await m.open(["bash", "-c", "echo PTY-OK; exec cat"], "/tmp", ctx)
                fake = _FakeWS()
                s.clients.add(fake)
                await asyncio.sleep(0.6)          # 等启动输出
                s.write_input(b"hello-input\n")   # cat 回显
                await asyncio.sleep(0.6)
                s.resize(100, 30)                 # 不炸即可
                await s.kill()
                for _ in range(30):               # 等收尾广播（退出事件异步送达）
                    if any(f["t"] == "e" for f in fake.frames):
                        break
                    await asyncio.sleep(0.1)
                return fake

        fake = asyncio.run(scenario())
        out = "".join(base64.b64decode(f["d"]).decode(errors="replace")
                      for f in fake.frames if f["t"] == "o")
        assert "PTY-OK" in out
        assert "hello-input" in out               # pty 回显了输入（真终端语义）
        exits = [f for f in fake.frames if f["t"] == "e"]
        assert exits, "没有收到退出事件"

    def test_session_cleanup_on_exit(self, tmp_path):
        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        m = tm.TerminalManager()

        async def scenario():
            with term_ctx(store, _allow_rules(tmp_path)) as ctx:
                s = await m.open(["bash", "-c", "echo bye"], "/tmp", ctx)
                for _ in range(60):
                    await asyncio.sleep(0.1)
                    if s.exited:
                        break
                assert s.exited and s.exit_code == 0
                assert m.get(s.sid) is None       # 退出即出注册表
                return s

        asyncio.run(scenario())

    def test_generic_session_has_no_log(self, tmp_path):
        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "t.db")
        m = tm.TerminalManager()

        async def scenario():
            with term_ctx(store, _allow_rules(tmp_path)) as ctx:
                s = await m.open(["bash", "-c", "echo secret-echo"], "/tmp", ctx)
                await asyncio.sleep(0.4)
                await s.kill()
                return s

        s = asyncio.run(scenario())
        assert s.log_path is None                 # 通用命令不落日志（回显含输入）

    def test_permission_denied_blocks_open(self, tmp_path, monkeypatch):
        import my_jarvis.tools.confirmbus as confirmbus

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import PermissionDenied
        store = Store(tmp_path / "t.db")
        m = tm.TerminalManager()

        async def scenario():
            with term_ctx(store) as ctx:
                with pytest.raises(PermissionDenied):
                    await m.open(["bash"], "/tmp", ctx, agent="jenkins-deploy")

        asyncio.run(scenario())
        assert m.list() == []


# ── WebSocket 协议（TestClient 真连）──

@pytest.mark.skipif(sys.platform == "win32", reason="WS 集成测试依赖 bash / POSIX PTY")
class TestWs:
    def test_input_output_and_exit_frames(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.gateway.app as live_app
        from my_jarvis.gateway.permission import PermissionEngine
        live_app.engine = PermissionEngine(_allow_rules(Path(
            app_mod.store.db_path).parent))
        r = c.post("/api/term/sessions", headers=h,
                   json={"command": ["bash", "-c", "echo WS-START; exec cat"],
                         "cwd": "/tmp"})
        assert r.status_code == 200 and r.json()["ok"]
        sid = r.json()["sid"]
        with c.websocket_connect(f"/api/term/{sid}/ws?token={app_mod.TOKEN}") as ws:
            # 收到启动输出（WS-START）
            got = ""
            deadline = time.time() + 5
            while "WS-START" not in got and time.time() < deadline:
                m = ws.receive_json()
                if m["t"] == "o":
                    got += base64.b64decode(m["d"]).decode(errors="replace")
            assert "WS-START" in got
            # 输入 → cat 回显
            ws.send_json({"t": "i", "d": base64.b64encode(b"ws-input\n").decode()})
            got = ""
            deadline = time.time() + 5
            while "ws-input" not in got and time.time() < deadline:
                m = ws.receive_json()
                if m["t"] == "o":
                    got += base64.b64decode(m["d"]).decode(errors="replace")
            assert "ws-input" in got
            # 尺寸同步不炸
            ws.send_json({"t": "r", "c": 120, "w": 40})
        # kill → 会话退出
        c.post(f"/api/term/sessions/{sid}/kill", headers=h)
        for _ in range(20):
            if not any(s["sid"] == sid for s in c.get("/api/term/sessions",
                                                      headers=h).json()):
                break
            time.sleep(0.2)
        assert c.post(f"/api/term/sessions/{sid}/kill", headers=h).status_code == 404

    def test_unknown_session_ws(self, client):
        c, app_mod = client
        with c.websocket_connect(
                f"/api/term/nope/ws?token={app_mod.TOKEN}") as ws:
            m = ws.receive_json()
            assert m["t"] == "e" and m.get("error")

    def test_ws_requires_token(self, client):
        c, _ = client
        with pytest.raises(Exception):
            with c.websocket_connect("/api/term/x/ws?token=bad"):
                pass


# ── API ──

@pytest.mark.skipif(sys.platform == "win32", reason="API 集成测试依赖 bash / POSIX PTY")
class TestApi:
    def test_open_list_kill_and_default_shell(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.gateway.app as live_app
        from my_jarvis.gateway.permission import PermissionEngine
        live_app.engine = PermissionEngine(_allow_rules(Path(
            app_mod.store.db_path).parent))
        # shell: true → 用户默认 shell
        r = c.post("/api/term/sessions", headers=h,
                   json={"shell": True, "cwd": "/tmp"})
        assert r.json()["ok"]
        sid = r.json()["sid"]
        argv = r.json()["command"]
        assert argv and argv[0].endswith(("zsh", "bash", "sh"))
        # 列表
        items = c.get("/api/term/sessions", headers=h).json()
        assert any(s["sid"] == sid for s in items)
        # kill + 轮询到 404（注册表移除随退出收尾异步发生）
        assert c.post(f"/api/term/sessions/{sid}/kill", headers=h).status_code == 200
        for _ in range(30):
            if c.post(f"/api/term/sessions/{sid}/kill", headers=h).status_code == 404:
                break
            time.sleep(0.2)
        else:
            pytest.fail("kill 后会话未从注册表移除")

    def test_open_gated_by_permission(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        monkeypatch.setattr(app_mod.engine, "is_critical", lambda tc, risk=None: True)
        r = c.post("/api/term/sessions", headers=h,
                   json={"shell": True, "cwd": "/tmp"})
        assert r.json()["ok"] is False and "拒绝" in r.json()["error"]
        assert c.get("/api/term/sessions", headers=h).json() == []

    def test_bad_cwd_rejected(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.gateway.app as live_app
        from my_jarvis.gateway.permission import PermissionEngine
        live_app.engine = PermissionEngine(_allow_rules(Path(
            app_mod.store.db_path).parent))
        r = c.post("/api/term/sessions", headers=h,
                   json={"command": ["bash"], "cwd": "/no/such/dir"})
        assert r.status_code == 400 and "目录不存在" in r.text


# ── 开发区交互会话（agent_runs 集成）──

@pytest.mark.skipif(sys.platform == "win32", reason="开发区会话测试依赖 bash / POSIX PTY")
class TestZoneInteractive:
    def test_zone_agent_session_recorded_and_finished(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.gateway.app as live_app
        from my_jarvis.gateway.permission import PermissionEngine
        live_app.engine = PermissionEngine(_allow_rules(Path(
            app_mod.store.db_path).parent))
        code = tmp_path / "repo"
        code.mkdir()
        c.post("/api/devzones", headers=h, json={
            "id": "term-z", "name": "终端区", "workdir": str(code)})
        # 代理档案：interactive 形态秒退并留痕
        c.put("/api/agents/echo", headers=h, json={
            "name": "echo", "description": "测试",
            "command": ["echo", "ONE-{prompt}"],
            "interactive": ["bash", "-c", "echo INTERACTIVE-RAN"],
            "detect": "bash", "timeout_min": 1, "risk": "write"})
        r = c.post("/api/term/sessions", headers=h,
                   json={"zone": "term-z", "agent": "echo"})
        assert r.json()["ok"], r.text
        d = r.json()
        assert d["agent"] == "echo" and d["zone_id"] == "term-z"
        assert d["command"] == ["bash", "-c", "echo INTERACTIVE-RAN"]
        sid = d["sid"]
        # 交互会话记入运行历史并收尾
        for _ in range(40):
            run = c.get(f"/api/agent-runs/{sid}", headers=h).json()
            if run["status"] != "running":
                break
            time.sleep(0.25)
        assert run["status"] == "done" and run["exit_code"] == 0
        assert run["prompt"] == "（交互会话）"
        assert "INTERACTIVE-RAN" in Path(run["log_path"]).read_text(encoding="utf-8")
        # 区的运行历史里能看到
        runs = c.get("/api/devzones/term-z/runs", headers=h).json()
        assert any(x["run_id"] == sid for x in runs)


# ── Windows 兼容（无 fcntl / pty / termios）──

class TestWindowsFallback:
    def test_module_imports_without_unix_modules(self, monkeypatch):
        """Win32 下 reload 不得触碰 fcntl/pty/termios。"""
        import builtins

        import my_jarvis.terminal.manager as tm

        real_import = builtins.__import__
        banned = {"fcntl", "pty", "termios"}

        def guarded(name, *args, **kwargs):
            if name.split(".")[0] in banned:
                raise ModuleNotFoundError(f"No module named '{name}'")
            return real_import(name, *args, **kwargs)

        try:
            with monkeypatch.context() as m:
                m.setattr(sys, "platform", "win32")
                m.setattr(builtins, "__import__", guarded)
                importlib.reload(tm)
                assert tm._IS_WINDOWS is True
        finally:
            importlib.reload(tm)          # 恢复当前平台的常量
        assert tm._IS_WINDOWS is (sys.platform == "win32")

    def test_pipe_session_io_and_noop_resize(self, tmp_path, monkeypatch):
        """管道模式：输入输出照常，resize 不依赖 TIOCSWINSZ。"""
        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store

        class _FakeStdin:
            def __init__(self):
                self.data = b""

            def write(self, data):
                self.data += data

            async def drain(self):
                return None

            def close(self):
                pass

        class _FakeStdout:
            def __init__(self):
                self.chunks = [b"WIN-OK\n", b""]

            async def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

        class _FakeProc:
            def __init__(self):
                self.stdin = _FakeStdin()
                self.stdout = _FakeStdout()
                self.pid = 1
                self.returncode = None
                self.gate = asyncio.Event()
                self.terminated = False

            async def wait(self):
                await self.gate.wait()
                self.returncode = 0
                return 0

            def terminate(self):
                self.terminated = True
                self.gate.set()

            def kill(self):
                self.terminated = True
                self.gate.set()

        captured = {}
        store = Store(tmp_path / "t.db")

        async def scenario():
            proc = _FakeProc()

            async def fake_exec(*_args, **kwargs):
                captured.update(kwargs)
                return proc

            monkeypatch.setattr(tm.asyncio, "create_subprocess_exec", fake_exec)
            with term_ctx(store, _allow_rules(tmp_path)) as ctx:
                s = await tm.TerminalManager().open(["fake"], str(tmp_path), ctx)
                fake = _FakeWS()
                s.clients.add(fake)
                await asyncio.sleep(0.1)
                s.write_input(b"ping\n")
                s.resize(120, 40)            # Windows 下应为 no-op，不抛异常
                await asyncio.sleep(0.1)
                assert s._use_pty is False
                assert captured["stdin"] == asyncio.subprocess.PIPE
                assert captured["stderr"] == asyncio.subprocess.STDOUT
                assert proc.stdin.data == b"ping\n"
                out = b"".join(base64.b64decode(f["d"])
                               for f in fake.frames if f["t"] == "o")
                assert b"WIN-OK" in out
                await s.kill()
                assert proc.terminated is True

        try:
            with monkeypatch.context() as m:
                m.setattr(sys, "platform", "win32")
                importlib.reload(tm)
                m.setattr(tm, "_winpty_process_cls", lambda: None)
                asyncio.run(scenario())
        finally:
            importlib.reload(tm)          # 恢复当前平台的常量

    def test_winpty_session_gives_cli_a_real_tty(self, tmp_path, monkeypatch):
        """pywinpty 可用时走真 PTY：CLI 看到 isatty 才不会落到 --print。"""
        import sys
        import threading
        import types

        import my_jarvis.terminal.manager as tm
        from my_jarvis.gateway.store import Store

        class _FakePty:
            def __init__(self):
                self.pid = 7
                self.writes: list[str] = []
                self.winsizes: list[tuple[int, int]] = []
                self.chunks = [b"TUI-OK\n", b""]
                self.done = threading.Event()
                self.terminated = False
                self.closed = False

            @classmethod
            def spawn(cls, _argv, cwd=None, env=None, dimensions=None):
                inst = cls()
                inst.winsizes.append(dimensions)  # (rows, cols)
                return inst

            def write(self, text):
                self.writes.append(text)
                return len(text)

            def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

            def setwinsize(self, rows, cols):
                self.winsizes.append((rows, cols))

            def isalive(self):
                return not self.closed

            def wait(self):
                self.done.wait(timeout=5)
                return 0

            def terminate(self, force=False):
                self.terminated = True
                self.done.set()

            def close(self):
                self.closed = True
                self.done.set()

        fake_mod = types.ModuleType("winpty")
        fake_mod.PtyProcess = _FakePty
        store = Store(tmp_path / "t.db")

        async def scenario():
            with term_ctx(store, _allow_rules(tmp_path)) as ctx:
                s = await tm.TerminalManager().open(["claude"], str(tmp_path), ctx)
                fake = _FakeWS()
                s.clients.add(fake)
                await asyncio.sleep(0.1)
                s.write_input(b"ping\n")
                s.resize(100, 40)
                await asyncio.sleep(0.1)
                assert s.mode == "winpty" and s._use_pty is True
                assert s.proc._pty.writes == ["ping\n"]
                assert s.proc._pty.winsizes[0] == (32, 120)   # spawn 初始尺寸
                assert s.proc._pty.winsizes[-1] == (40, 100)  # resize(col,row)
                out = b"".join(base64.b64decode(f["d"])
                               for f in fake.frames if f["t"] == "o")
                assert b"TUI-OK" in out
                await s.kill()
                assert s.proc._pty.terminated is True

        try:
            with monkeypatch.context() as m:
                m.setattr(sys, "platform", "win32")
                m.setitem(sys.modules, "winpty", fake_mod)
                importlib.reload(tm)

                def fail_exec(*_args, **_kwargs):
                    raise AssertionError("winpty 可用时不应走管道后端")

                m.setattr(tm.asyncio, "create_subprocess_exec", fail_exec)
                asyncio.run(scenario())
            sys.modules.pop("winpty", None)
        finally:
            importlib.reload(tm)          # 恢复当前平台的常量
