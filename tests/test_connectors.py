"""连接器测试：注册器 / 凭据不外泄 / MCP server 构建 / 权限闸口 / 管理器 / API / 工作流节点。"""
from __future__ import annotations

import asyncio
import importlib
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
    import my_jarvis.gateway.router as router_mod
    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod
    importlib.reload(app_mod)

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
def cn_dir(tmp_path, monkeypatch):
    import my_jarvis.gateway.paths as paths
    monkeypatch.setattr(paths, "CONNECTORS_DIR", tmp_path / "connectors")
    return tmp_path / "connectors"


@pytest.fixture()
def fake_keyring(monkeypatch):
    """内存钥匙串：CI 无 keyring 后端，也避免污染真实钥匙串。"""
    store: dict[tuple[str, str], str] = {}

    class _KR:
        @staticmethod
        def get_password(service, key):
            return store.get((service, key))

        @staticmethod
        def set_password(service, key, value):
            store[(service, key)] = value

        @staticmethod
        def delete_password(service, key):
            store.pop((service, key), None)

    import sys
    monkeypatch.setitem(sys.modules, "keyring", _KR)
    return store


def _data(**kw) -> dict:
    # 默认命令用不存在的可执行文件：连接会立即失败，测试不去真的拉起 npx
    base = {"id": "local-fs", "name": "本地文件", "description": "读本地目录",
            "transport": "stdio",
            "stdio": {"command": "jarvis-mcp-stub-not-installed", "args": ["--x"]},
            "credentials": ["API_TOKEN"]}
    base.update(kw)
    return base


def _server_env(s) -> dict:
    """取 stdio server 的子进程环境（SDK 把它收进 StdioServerParameters）。"""
    return dict(getattr(getattr(s, "params", None), "env", None) or {})


def _server_headers(s) -> dict:
    p = getattr(s, "params", None)
    return dict((p or {}).get("headers") or {}) if isinstance(p, dict) else {}


# ── 注册器 ──

class TestRegistry:
    def test_roundtrip(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector, get_connector
        create_connector(_data(stdio={"command": "npx",
                                       "args": ["-y", "server-filesystem", "/tmp"]}))
        c = get_connector("local-fs")
        assert c is not None and c.transport == "stdio"
        assert c.stdio["command"] == "npx" and c.stdio["args"][0] == "-y"
        assert c.credentials == ["API_TOKEN"] and c.credential_target == "env"
        assert c.is_active() and c.timeout == 10

    def test_validation(self, cn_dir):
        from my_jarvis.connectors import validate_connector
        assert not validate_connector(_data())
        assert any("id" in e for e in validate_connector(_data(id="x")))
        assert any("name" in e for e in validate_connector(_data(name="")))
        assert any("transport" in e for e in validate_connector(_data(transport="smoke")))
        assert any("stdio.command" in e for e in validate_connector(_data(stdio={})))
        assert any("url" in e for e in
                   validate_connector(_data(transport="sse", url="ftp://x")))
        assert any("凭据名" in e for e in validate_connector(_data(credentials=["1bad"])))
        assert any("tool_filter" in e for e in
                   validate_connector(_data(tool_filter={"allow": "nope"})))

    def test_remote_transport_fields(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector
        c = create_connector(_data(id="remote-mcp", transport="http",
                                    url="https://host/mcp", headers={"X-A": "1"},
                                    stdio=None))
        assert c.url == "https://host/mcp" and c.headers == {"X-A": "1"}
        assert "stdio" not in c.manifest          # 远程连接器不留 stdio 字段

    def test_credentials_never_leave_keyring(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector, write_credential
        c = create_connector(_data())
        write_credential("local-fs", "API_TOKEN", "s3cr3t")
        # 落盘的 YAML 不含值
        assert "s3cr3t" not in c.path.read_text()
        # 对外视图只报有无
        brief = c.brief()
        assert brief["credentials"] == [{"name": "API_TOKEN", "has_value": True}]
        assert "s3cr3t" not in str(brief)
        # 只有解引用时才取到本体
        assert c.resolved_credentials() == {"API_TOKEN": "s3cr3t"}

    def test_delete_clears_credentials(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import (
            create_connector,
            delete_connector,
            read_credential,
            write_credential,
        )
        create_connector(_data())
        write_credential("local-fs", "API_TOKEN", "s3cr3t")
        assert delete_connector("local-fs") is True
        assert read_credential("local-fs", "API_TOKEN") is None

    def test_status_toggle(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import (
            create_connector,
            get_connector,
            set_connector_status,
        )
        create_connector(_data())
        set_connector_status("local-fs", "disabled")
        assert not get_connector("local-fs").is_active()


# ── MCP server 构建 ──

class TestBuildServer:
    def test_stdio_env_is_not_inherited_wholesale(self, cn_dir, fake_keyring,
                                                   monkeypatch):
        """子进程不得拿到网关的模型 key。"""
        from my_jarvis.connectors import create_connector, write_credential
        from my_jarvis.connectors.manager import build_server
        monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-leak")
        c = create_connector(_data(stdio={"command": "npx", "args": [],
                                           "env": {"PLAIN": "1"}}))
        write_credential("local-fs", "API_TOKEN", "tok")
        env = _server_env(build_server(c))
        assert env.get("API_TOKEN") == "tok" and env.get("PLAIN") == "1"
        assert "OPENAI_API_KEY" not in env
        assert "PATH" in env                      # 仍给安全默认集，npx 才找得到

    def test_guardrail_attached(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector
        from my_jarvis.connectors.manager import build_server
        s = build_server(create_connector(_data()))
        names = [g.get_name() for g in (s.tool_input_guardrails or [])]
        assert names == ["jarvis-permission:local-fs"]

    def test_tool_filter_applied(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector
        from my_jarvis.connectors.manager import build_server
        s = build_server(create_connector(
            _data(tool_filter={"allow": ["read_file"], "block": ["write_file"]})))
        assert s.tool_filter is not None

    def test_header_credentials(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector, write_credential
        from my_jarvis.connectors.manager import build_server
        c = create_connector(_data(id="remote-mcp", transport="http",
                                    url="https://host/mcp", credential_target="header",
                                    credentials=["Authorization"], stdio=None))
        write_credential("remote-mcp", "Authorization", "Bearer t")
        s = build_server(c)
        assert _server_headers(s).get("Authorization") == "Bearer t"


# ── 权限闸口（MCP 工具调用）──

@contextmanager
def tool_ctx(perm: "Path | None" = None):
    import tempfile

    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    engine = PermissionEngine(perm or PERM_YAML)

    async def send(_msg):
        return None

    ctx = ToolContext(entrance=Entrance.web, session_id="t", engine=engine,
                      store=store, send=send, confirm_timeout_min=1)
    token = CURRENT_CTX.set(ctx)
    try:
        yield store
    finally:
        CURRENT_CTX.reset(token)


class _FakeToolCtx:
    def __init__(self, name="search_orders", args='{"q": "x"}'):
        self.tool_name = name
        self.tool_arguments = args


class _FakeData:
    def __init__(self, ctx):
        self.context = ctx
        self.agent = None


class TestGuardrail:
    def test_no_gateway_context_rejects(self):
        from my_jarvis.connectors.guardrail import make_tool_guardrail
        g = make_tool_guardrail("jira", "Jira")
        out = asyncio.run(g.run(_FakeData(_FakeToolCtx())))
        assert out.behavior["type"] == "reject_content"
        assert "Gateway 上下文" in out.behavior["message"]

    def test_default_network_policy_is_confirm(self, monkeypatch):
        """用户选定的默认：MCP 调用统一确认。确认超时 → 拒绝（不执行）。"""
        import my_jarvis.tools.confirmbus as confirmbus
        from my_jarvis.connectors.guardrail import make_tool_guardrail

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        g = make_tool_guardrail("jira", "Jira")
        with tool_ctx() as store:
            out = asyncio.run(g.run(_FakeData(_FakeToolCtx())))
            rows = store.conn.execute("SELECT * FROM audit_log").fetchall()
        assert out.behavior["type"] == "reject_content"
        assert "权限系统拒绝" in out.behavior["message"]
        # 审计留痕：工具名带连接器与工具
        assert len(rows) == 1 and rows[0]["tool_name"] == "mcp:jira/search_orders"
        assert rows[0]["decision"] == "confirm"

    def test_mcp_rule_can_allow(self, tmp_path):
        import yaml

        from my_jarvis.connectors.guardrail import make_tool_guardrail
        cfg = yaml.safe_load(PERM_YAML.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "jira", "tool": "search_*"},
                         "policy": "allow"}]
        cfg["contexts"]["schedules"] = []          # 关掉夜间强制确认，避免跑测时段影响
        p = tmp_path / "perm.yaml"
        p.write_text(yaml.safe_dump(cfg, allow_unicode=True))
        g = make_tool_guardrail("jira", "Jira")
        with tool_ctx(p) as store:
            out = asyncio.run(g.run(_FakeData(_FakeToolCtx())))
            rows = store.conn.execute("SELECT * FROM audit_log").fetchall()
        assert out.behavior["type"] == "allow"
        assert rows[0]["decision"] == "allow" and "mcp:jira/search_*" in rows[0]["matched_rule"]

    def test_mcp_rule_can_deny(self, tmp_path):
        import yaml

        from my_jarvis.connectors.guardrail import make_tool_guardrail
        cfg = yaml.safe_load(PERM_YAML.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "jira", "tool": "delete_*"},
                         "policy": "deny"}]
        cfg["contexts"]["schedules"] = []
        p = tmp_path / "perm.yaml"
        p.write_text(yaml.safe_dump(cfg, allow_unicode=True))
        g = make_tool_guardrail("jira", "Jira")
        with tool_ctx(p):
            out = asyncio.run(g.run(_FakeData(_FakeToolCtx("delete_issue"))))
        assert out.behavior["type"] == "reject_content"
        assert "不要尝试绕过" in out.behavior["message"]

    def test_other_server_not_matched(self, tmp_path, monkeypatch):
        """规则按 server 隔离：放行 jira 不等于放行别的连接器。"""
        import yaml

        import my_jarvis.tools.confirmbus as confirmbus
        from my_jarvis.connectors.guardrail import make_tool_guardrail

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        cfg = yaml.safe_load(PERM_YAML.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "jira"}, "policy": "allow"}]
        cfg["contexts"]["schedules"] = []
        p = tmp_path / "perm.yaml"
        p.write_text(yaml.safe_dump(cfg, allow_unicode=True))
        with tool_ctx(p):
            allowed = asyncio.run(make_tool_guardrail("jira", "J").run(
                _FakeData(_FakeToolCtx())))
            other = asyncio.run(make_tool_guardrail("crm", "C").run(
                _FakeData(_FakeToolCtx())))
        assert allowed.behavior["type"] == "allow"
        assert other.behavior["type"] == "reject_content"

    def test_long_arguments_truncated(self, monkeypatch):
        import my_jarvis.tools.confirmbus as confirmbus
        from my_jarvis.connectors.guardrail import make_tool_guardrail

        async def fake_wait(action_id, timeout_min):
            return False
        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        g = make_tool_guardrail("jira", "Jira")
        with tool_ctx() as store:
            asyncio.run(g.run(_FakeData(_FakeToolCtx(args="x" * 9000))))
            row = store.conn.execute("SELECT params_json FROM audit_log").fetchone()
        assert len(row["params_json"]) < 4000     # 审计不被巨型参数撑爆


# ── 管理器 ──

class _FakeTool:
    def __init__(self, name):
        self.name = name
        self.description = "d-" + name


class _FakeServer:
    def __init__(self, name, tools=("read_file",), fail=False):
        self.name = name
        self._tools = [_FakeTool(t) for t in tools]
        self.fail = fail
        self.calls = []

    async def connect(self):
        if self.fail:
            raise RuntimeError("boom")

    async def cleanup(self):
        return None

    async def list_tools(self, *a, **kw):
        return self._tools

    async def call_tool(self, tool, arguments, meta=None):
        self.calls.append((tool, arguments))

        class _R:
            isError = False
            content = [type("C", (), {"text": f"ok:{tool}", "type": "text"})()]
        return _R()


class TestManager:
    def test_start_collects_tools(self, cn_dir, fake_keyring, monkeypatch):
        import my_jarvis.connectors.manager as mgr
        from my_jarvis.connectors import create_connector
        create_connector(_data())
        monkeypatch.setattr(mgr, "build_server", lambda c: _FakeServer(c.id))
        m = mgr.ConnectorManager()
        asyncio.run(m.start())
        assert m.is_online("local-fs")
        assert [t["name"] for t in m.tools_of("local-fs")] == ["read_file"]
        assert len(m.active_servers()) == 1
        asyncio.run(m.stop())
        assert m.active_servers() == []

    def test_disabled_connector_not_started(self, cn_dir, fake_keyring, monkeypatch):
        import my_jarvis.connectors.manager as mgr
        from my_jarvis.connectors import create_connector
        create_connector(_data(status="disabled"))
        monkeypatch.setattr(mgr, "build_server", lambda c: _FakeServer(c.id))
        m = mgr.ConnectorManager()
        asyncio.run(m.start())
        assert not m.is_online("local-fs")

    def test_failed_connection_recorded(self, cn_dir, fake_keyring, monkeypatch):
        import my_jarvis.connectors.manager as mgr
        from my_jarvis.connectors import create_connector
        create_connector(_data())
        monkeypatch.setattr(mgr, "build_server",
                            lambda c: _FakeServer(c.id, fail=True))
        m = mgr.ConnectorManager()
        asyncio.run(m.start())
        assert not m.is_online("local-fs")
        assert m.error_of("local-fs")              # 错误留给控制台展示
        status = m.status()
        assert status[0]["online"] is False and status[0]["error"]

    def test_call_tool_offline_raises(self, cn_dir, fake_keyring):
        import my_jarvis.connectors.manager as mgr
        m = mgr.ConnectorManager()
        with pytest.raises(RuntimeError, match="未在线"):
            asyncio.run(m.call_tool("nope", "t", {}))

    def test_call_tool_renders_text(self, cn_dir, fake_keyring, monkeypatch):
        import my_jarvis.connectors.manager as mgr
        from my_jarvis.connectors import create_connector
        create_connector(_data())
        monkeypatch.setattr(mgr, "build_server", lambda c: _FakeServer(c.id))
        m = mgr.ConnectorManager()
        asyncio.run(m.start())
        out = asyncio.run(m.call_tool("local-fs", "read_file", {"p": 1}))
        assert out == "ok:read_file"

    def test_render_error_result(self):
        from my_jarvis.connectors.manager import render_tool_result

        class _R:
            isError = True
            content = [type("C", (), {"text": "nope", "type": "text"})()]
        assert render_tool_result(_R()).startswith("[工具报错]")


# ── API ──

class TestApi:
    def test_crud(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/connectors", headers=h, json=_data())
        assert r.status_code == 200, r.text
        items = c.get("/api/connectors", headers=h).json()
        assert len(items) == 1 and items[0]["id"] == "local-fs"
        assert items[0]["credentials"] == [{"name": "API_TOKEN", "has_value": False}]
        assert c.put("/api/connectors/local-fs", headers=h,
                     json=_data(description="改了")).json()["ok"]
        assert c.get("/api/connectors/local-fs", headers=h).json()["description"] == "改了"
        assert c.post("/api/connectors/local-fs/status", headers=h,
                      json={"status": "disabled"}).json()["status"] == "disabled"
        assert c.delete("/api/connectors/local-fs", headers=h).status_code == 200
        assert c.get("/api/connectors/local-fs", headers=h).status_code == 404

    def test_create_rejects_bad(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/connectors", headers=h, json=_data(stdio={}))
        assert r.status_code == 400 and "stdio.command" in r.text

    def test_duplicate_rejected(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/connectors", headers=h, json=_data())
        assert c.post("/api/connectors", headers=h, json=_data()).status_code == 400

    def test_credential_endpoints(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/connectors", headers=h, json=_data())
        # 未声明的凭据名被拒
        assert c.put("/api/connectors/local-fs/credentials", headers=h,
                     json={"name": "NOPE", "value": "x"}).status_code == 400
        # 空值被拒
        assert c.put("/api/connectors/local-fs/credentials", headers=h,
                     json={"name": "API_TOKEN", "value": ""}).status_code == 400
        assert c.put("/api/connectors/local-fs/credentials", headers=h,
                     json={"name": "API_TOKEN", "value": "s3cr3t"}).json()["ok"]
        d = c.get("/api/connectors/local-fs", headers=h).json()
        assert d["credentials"] == [{"name": "API_TOKEN", "has_value": True}]
        assert "s3cr3t" not in c.get("/api/connectors", headers=h).text
        assert c.request("DELETE", "/api/connectors/local-fs/credentials", headers=h,
                         json={"name": "API_TOKEN"}).json()["ok"]
        d2 = c.get("/api/connectors/local-fs", headers=h).json()
        assert d2["credentials"][0]["has_value"] is False

    def test_test_endpoint_reports_error(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/connectors", headers=h, json=_data(
            stdio={"command": "definitely-not-a-real-binary-xyz", "args": []}))
        r = c.post("/api/connectors/local-fs/test", headers=h).json()
        assert r["ok"] is False and r["error"]
        assert c.post("/api/connectors/nope/test", headers=h).json()["ok"] is False

    def test_reload_reports_connectors(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/reload", headers=h).json()
        assert "connectors" in r["reloaded"] and "connectors" in r


# ── 工作流 connector 节点 ──

class TestWorkflowNode:
    def _nodes(self):
        return [{"id": "start", "type": "start", "next": "c1"},
                {"id": "c1", "type": "connector", "connector": "local-fs",
                 "tool": "read_file", "arguments": {"path": "{{params.p}}"},
                 "output": "res", "next": "end"},
                {"id": "end", "type": "end"}]

    def _wf_body(self, **kw):
        # arguments 里引用 {{params.p}} 要求流程声明该参数（工作流变量域只含已声明参数）
        return {"id": "wf-cn", "description": "带连接器的流程",
                "params": {"p": {"type": "string", "default": "/tmp"}},
                "nodes": self._nodes(), **kw}

    def test_validation(self):
        from my_jarvis.workflow.graph import validate_process
        errs = validate_process({"description": "t", "nodes": [
            {"id": "start", "type": "start", "next": "c1"},
            {"id": "c1", "type": "connector", "next": "end"},
            {"id": "end", "type": "end"}]})
        assert any("connector 必填" in e for e in errs)
        assert any("tool 必填" in e for e in errs)
        assert not validate_process({"description": "t", "nodes": self._nodes()})

    def test_dry_run_skips(self, client, fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/workflows", headers=h, json=self._wf_body())
        rec = c.post("/api/workflows/wf-cn/run", headers=h,
                     json={"mode": "dry", "params": {}}).json()
        assert rec["steps"][0]["status"] == "skipped"
        assert "演练跳过 connector" in rec["steps"][0]["output"]

    def test_full_run_offline_fails_cleanly(self, client, fake_keyring):
        """权限放行之后才轮到"连不上"——报错要指向离线，而不是含糊的异常。"""
        import yaml
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        perm = app_mod.CONFIG_DIR / "permissions.yaml"
        cfg = yaml.safe_load(perm.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "local-fs"},
                         "policy": "allow"}]
        cfg["contexts"]["schedules"] = []
        perm.write_text(yaml.safe_dump(cfg, allow_unicode=True))
        c.post("/api/reload", headers=h)
        c.post("/api/workflows", headers=h, json=self._wf_body())
        c.post("/api/scripts/wf-cn/status", headers=h, json={"status": "active"})
        rec = c.post("/api/workflows/wf-cn/run", headers=h,
                     json={"mode": "full", "params": {"p": "/tmp"}}).json()
        assert rec["status"] == "failed"
        assert "未在线" in rec["steps"][0]["output"]

    def test_full_run_confirm_timeout_blocks(self, client, fake_keyring, monkeypatch):
        """默认 network=confirm：工作流里的连接器节点也要先问，超时即不调用。"""
        import my_jarvis.connectors.manager as mgr
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        fake = _FakeServer("local-fs")
        monkeypatch.setattr(mgr, "build_server", lambda c2: fake)
        c.post("/api/connectors", headers=h, json=_data())
        c.post("/api/workflows", headers=h, json=self._wf_body())
        c.post("/api/scripts/wf-cn/status", headers=h, json={"status": "active"})
        rec = c.post("/api/workflows/wf-cn/run", headers=h,
                     json={"mode": "full", "params": {"p": "/tmp"}}).json()
        assert rec["status"] == "failed"
        assert "被权限系统拒绝" in rec["steps"][0]["output"]
        assert fake.calls == []

    def test_full_run_calls_tool_with_interpolated_args(self, client, fake_keyring,
                                                        monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import yaml

        import my_jarvis.connectors.manager as mgr
        # 默认 network=confirm；给一条放行规则，本例验证调用本身而非确认流程
        perm = app_mod.CONFIG_DIR / "permissions.yaml"
        cfg = yaml.safe_load(perm.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "local-fs"},
                         "policy": "allow"}]
        cfg["contexts"]["schedules"] = []
        perm.write_text(yaml.safe_dump(cfg, allow_unicode=True))

        fake = _FakeServer("local-fs")
        monkeypatch.setattr(mgr, "build_server", lambda c2: fake)
        c.post("/api/connectors", headers=h, json=_data())   # 建完即重连（走 app 的事件循环）
        c.post("/api/reload", headers=h)                      # 让新权限规则生效
        assert mgr.MANAGER.is_online("local-fs")

        c.post("/api/workflows", headers=h, json=self._wf_body())
        c.post("/api/scripts/wf-cn/status", headers=h, json={"status": "active"})
        rec = c.post("/api/workflows/wf-cn/run", headers=h,
                     json={"mode": "full", "params": {"p": "/tmp/x"}}).json()
        assert rec["status"] == "succeeded", rec
        assert fake.calls == [("read_file", {"path": "/tmp/x"})]
        assert rec["steps"][0]["output"] == "ok:read_file"
        # 工作流路径绕过 SDK 工具包装，必须自己过权限引擎 → 审计要留痕
        rows = app_mod.store.conn.execute(
            "SELECT * FROM audit_log WHERE tool_name='mcp:local-fs/read_file'").fetchall()
        assert len(rows) == 1 and rows[0]["decision"] == "allow"
        # 清理交给 lifespan 关闭（必须和连接发生在同一事件循环上）

    def test_full_run_denied_by_permission_does_not_call_tool(self, client,
                                                              fake_keyring,
                                                              monkeypatch):
        """deny 规则必须真的挡住工作流里的连接器调用（而不是只挡 agent 那条路）。"""
        import yaml

        import my_jarvis.connectors.manager as mgr
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        perm = app_mod.CONFIG_DIR / "permissions.yaml"
        cfg = yaml.safe_load(perm.read_text())
        cfg["rules"] = [{"match": {"type": "mcp", "server": "local-fs"},
                         "policy": "deny"}]
        cfg["contexts"]["schedules"] = []
        perm.write_text(yaml.safe_dump(cfg, allow_unicode=True))

        fake = _FakeServer("local-fs")
        monkeypatch.setattr(mgr, "build_server", lambda c2: fake)
        c.post("/api/connectors", headers=h, json=_data())
        c.post("/api/reload", headers=h)
        c.post("/api/workflows", headers=h, json=self._wf_body())
        c.post("/api/scripts/wf-cn/status", headers=h, json={"status": "active"})
        rec = c.post("/api/workflows/wf-cn/run", headers=h,
                     json={"mode": "full", "params": {"p": "/tmp/x"}}).json()
        assert rec["status"] == "failed", rec
        assert "被权限系统拒绝" in rec["steps"][0]["output"]
        assert fake.calls == []            # 外部工具根本没被调用


# ── stdio 命令归一（整行拆分 / ~ 展开）──

class TestStdioNormalize:
    def test_full_command_line_is_split(self):
        """用户把整行命令填进 command（常见心智），构建期要拆开。"""
        from my_jarvis.connectors.registry import normalize_stdio
        n = normalize_stdio({"command": "npx -y pkg ~/Documents", "args": []})
        assert n["command"] == "npx"
        assert n["args"][:2] == ["-y", "pkg"]
        assert n["args"][2].endswith("/Documents") and "~" not in n["args"][2]

    def test_executable_path_with_spaces_stays_whole(self, tmp_path):
        """整串本身是存在的可执行文件（路径含空格）→ 不拆。"""
        import os

        from my_jarvis.connectors.registry import normalize_stdio
        exe = tmp_path / "my mcp tool"
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
        n = normalize_stdio({"command": str(exe), "args": ["-v"]})
        assert n["command"] == str(exe) and n["args"] == ["-v"]

    def test_tilde_expanded_in_args_and_cwd(self):
        from my_jarvis.connectors.registry import normalize_stdio
        n = normalize_stdio({"command": "uvx", "args": ["~/pkg"], "cwd": "~/work"})
        assert "~" not in n["args"][0] and n["cwd"].startswith("/")

    def test_write_connector_normalizes_on_save(self, cn_dir, fake_keyring):
        from my_jarvis.connectors import create_connector
        c = create_connector(_data(stdio={"command": "npx -y pkg ~/Documents",
                                          "args": []}))
        assert c.stdio["command"] == "npx"
        assert c.stdio["args"][0] == "-y" and c.stdio["args"][2].endswith("Documents")

    def test_build_server_heals_saved_whole_line(self, cn_dir, fake_keyring):
        """旧数据/手改 YAML 的整行形态在构建期自愈，不重存也能连。"""
        import yaml

        import my_jarvis.connectors.manager as mgr
        from my_jarvis.connectors import create_connector
        c = create_connector(_data(stdio={"command": "echo", "args": []}))
        m = yaml.safe_load(c.path.read_text())
        m["stdio"] = {"command": "echo hello ~/x", "args": [], "cwd": "", "env": {}}
        c.path.write_text(yaml.safe_dump(m, allow_unicode=True))
        from my_jarvis.connectors import get_connector
        c = get_connector(c.id)                  # 重读磁盘上的手改形态
        s = mgr.build_server(c)
        assert s.params.command == "echo"
        assert s.params.args == ["hello", str(Path("~/x").expanduser())]

    def test_explain_error_hint_for_whole_line_command(self):
        from my_jarvis.connectors.manager import explain_error
        e = FileNotFoundError("nope")
        e.filename = "npx -y pkg dir"
        assert "当成一个文件" in explain_error(e)
        e2 = FileNotFoundError("nope")
        e2.filename = "definitely-not-a-cmd"
        assert "检查启动命令" in explain_error(e2)
