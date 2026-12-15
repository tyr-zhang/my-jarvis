"""agent-pwd 固定 jarvis 库的凭据管理测试。"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_PWD_BIN", "/usr/bin/agent-pwd")
    import my_jarvis.gateway.app as app_mod
    import my_jarvis.gateway.router as router_mod
    import my_jarvis.gateway.session as session_mod
    import my_jarvis.tools.memory as memory_mod
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    importlib.reload(session_mod)
    importlib.reload(memory_mod)
    importlib.reload(router_mod)
    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


def _headers(app_mod):
    return {"X-Jarvis-Token": app_mod.TOKEN}


def _state(unlocked=True):
    return {"unlocked": unlocked, "audit_ok": True, "version": "test"}


def _items(*labels):
    return [{"label": x, "type": "db", "tags": []} for x in labels]


class TestAgentPwdCLI:
    def test_vault_flag_precedes_subcommand_separator(self, monkeypatch):
        from my_jarvis.credentials import agentpwd

        monkeypatch.setenv("AGENT_PWD_BIN", "/agent-pwd")
        argv = agentpwd._argv(["sql", "query", "--cred", "db1", "--", "SELECT 1"])
        assert argv == [
            "/agent-pwd",
            "sql",
            "query",
            "--cred",
            "db1",
            "--vault",
            "jarvis",
            "--",
            "SELECT 1",
        ]
        assert agentpwd._argv(["cred", "list"])[-2:] == ["--vault", "jarvis"]

    def test_metadata_normalization_does_not_expose_raw_item(self):
        from my_jarvis.credentials.agentpwd import _credential_items

        items = _credential_items(
            {
                "credentials": [
                    {
                        "label": "db1",
                        "type": "db",
                        "tags": "prod,mysql",
                        "unexpected": "not-returned",
                    },
                ]
            }
        )
        assert items[0]["tags"] == ["prod", "mysql"]
        assert "unexpected" not in items[0]

    @pytest.mark.asyncio
    async def test_verify_uses_fixed_readonly_command(self, monkeypatch):
        from my_jarvis.credentials import agentpwd

        calls = []

        async def fake_run_cli(args, timeout=20):
            calls.append(args)
            if args == ["status"]:
                return _state()
            return {"status": "ok"}

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        result = await agentpwd.verify("db1", "db")
        assert result["status"] == "valid"
        assert calls[-1] == ["sql", "query", "--cred", "db1", "--", "SELECT 1"]
        result = await agentpwd.verify("r1", "redis")
        assert result["status"] == "valid"
        assert calls[-1] == ["redis", "cmd", "--cred", "r1", "--", "DBSIZE"]

    @pytest.mark.asyncio
    async def test_auto_unlock_is_invoked_when_locked(self, monkeypatch):
        from my_jarvis.credentials import agentpwd

        calls = []

        async def fake_run_cli(args, timeout=20):
            calls.append(args)
            return _state(unlocked=len(calls) > 1)

        unlocked = []

        async def fake_auto_unlock():
            unlocked.append(True)

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        monkeypatch.setattr(agentpwd, "auto_unlock", fake_auto_unlock)
        state = await agentpwd.ensure_unlocked()
        assert state["unlocked"] is True
        assert unlocked == [True]

    @pytest.mark.asyncio
    async def test_add_rejects_existing_label(self, monkeypatch):
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return _items("db1")

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        with pytest.raises(agentpwd.AgentPwdError, match="已存在"):
            await agentpwd.prepare_add("db", "db1", [])

    @pytest.mark.asyncio
    async def test_update_rejects_missing_or_changed_type(self, monkeypatch):
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return _items("db1")

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        with pytest.raises(agentpwd.AgentPwdError, match="不存在"):
            await agentpwd.prepare_update("db", "missing", [])
        with pytest.raises(agentpwd.AgentPwdError, match="不能更改类型"):
            await agentpwd.prepare_update("ssh", "db1", [])


class TestCredentialAPI:
    def test_status_and_metadata(self, client, monkeypatch):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return _items("db1")

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        h = _headers(app_mod)
        status = c.get("/api/credentials/agent-pwd/status", headers=h)
        assert status.json()["status"]["unlocked"] is True
        items = c.get("/api/credentials/agent-pwd/credentials", headers=h).json()
        assert items["credentials"][0]["label"] == "db1"
        assert "secret" not in str(items).lower()

    def test_locked_error_maps_to_423(self, client, monkeypatch):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            raise agentpwd.AgentPwdError(20, "vault locked")

        async def fake_auto_unlock():
            raise agentpwd.AgentPwdError(20, "auto unlock failed")

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        monkeypatch.setattr(agentpwd, "auto_unlock", fake_auto_unlock)
        r = c.get("/api/credentials/agent-pwd/credentials", headers=_headers(app_mod))
        assert r.status_code == 423

    def test_add_duplicate_maps_to_409(self, client, monkeypatch):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return _items("db1")

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        r = c.post(
            "/api/credentials/agent-pwd/pty",
            headers=_headers(app_mod),
            json={"action": "add", "type": "db", "label": "db1", "tags": []},
        )
        assert r.status_code == 409

    def test_verify_requires_confirmation_and_uses_type(self, client, monkeypatch):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        calls = []

        async def fake_run_cli(args, timeout=20):
            calls.append(args)
            if args == ["status"]:
                return _state()
            return {"status": "ok"}

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        h = _headers(app_mod)
        url = "/api/credentials/agent-pwd/db1/verify"
        assert c.post(url, headers=h, json={"type": "db"}).status_code == 400
        r = c.post(url, headers=h, json={"type": "db", "confirmed": True})
        assert r.status_code == 200 and r.json()["result"]["status"] == "valid"
        assert calls[-1] == ["sql", "query", "--cred", "db1", "--", "SELECT 1"]

    def test_web_and_env_verification_are_explicitly_unsupported(
        self, client, monkeypatch
    ):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return {}

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        h = _headers(app_mod)
        for kind in ("web", "envvar"):
            r = c.post(
                "/api/credentials/agent-pwd/db1/verify",
                headers=h,
                json={"type": kind, "confirmed": True},
            )
            assert r.json()["result"]["status"] == "unsupported"

    def test_pty_start_uses_add_action_without_secret(self, client, monkeypatch):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_run_cli(args, timeout=20):
            if args == ["status"]:
                return _state()
            return []

        captured = {}

        async def fake_start_pty(action, cred_type="", label="", tags=None):
            captured.update(action=action, cred_type=cred_type, label=label, tags=tags)
            return {"sid": "s1"}

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        monkeypatch.setattr(agentpwd, "start_pty", fake_start_pty)
        r = c.post(
            "/api/credentials/agent-pwd/pty",
            headers=_headers(app_mod),
            json={"action": "add", "type": "ssh", "label": "host1", "tags": ["prod"]},
        )
        assert r.status_code == 200 and r.json()["session"]["sid"] == "s1"
        assert captured == {
            "action": "add",
            "cred_type": "ssh",
            "label": "host1",
            "tags": ["prod"],
        }


class TestTypedCredentialForms:
    def test_verify_args_use_cred_verify_and_selected_fields(self):
        from my_jarvis.credentials import agentpwd

        # 任意子集 → 逗号列表；恰为登录身份对 → 省略 --field（兼容旧 CLI）。
        assert agentpwd.build_verify_args("db1", "db", ["password"]) == [
            "cred",
            "verify",
            "db1",
            "--field",
            "password",
        ]
        assert agentpwd.build_verify_args(
            "db1", "db", ["password", "host", "port"]
        ) == ["cred", "verify", "db1", "--field", "host,port,password"]
        assert agentpwd.build_verify_args(
            "s1", "ssh", ["passphrase", "host", "key_path"]
        ) == ["cred", "verify", "s1", "--field", "host,key_path,passphrase"]
        assert agentpwd.build_verify_args("k1", "envvar", ["SECRET", "API_TOKEN"]) == [
            "cred",
            "verify",
            "k1",
            "--field",
            "API_TOKEN,SECRET",
        ]
        assert agentpwd.build_verify_args("w1", "web", ["password", "username"]) == [
            "cred",
            "verify",
            "w1",
        ]
        assert agentpwd.build_verify_args("db1", "db", ["server_user", "password"]) == [
            "cred",
            "verify",
            "db1",
        ]

    def test_verify_fields_are_validated(self):
        from my_jarvis.credentials import agentpwd

        assert agentpwd.validate_verify_fields("web", ["password"]) == ["password"]
        # 单行字段全量可验证；未知字段拒绝；已知字段统一为 daemon 提示顺序。
        assert agentpwd.validate_verify_fields(
            "ssh", ["passphrase", "port", "host"]
        ) == ["host", "port", "passphrase"]
        with pytest.raises(agentpwd.AgentPwdError, match="仅支持验证"):
            agentpwd.validate_verify_fields("ssh", ["private_key"])
        assert agentpwd.validate_verify_fields("db", ["database", "protocol"]) == [
            "protocol",
            "database",
        ]
        assert agentpwd.validate_verify_fields("redis", ["port", "host"]) == [
            "host",
            "port",
        ]
        # envvar 任意多个变量可验证，按变量名排序（与 daemon 计划顺序一致）。
        assert agentpwd.validate_verify_fields(
            "envvar", ["SECRET", "API_TOKEN", "bad-key"]
        ) == ["API_TOKEN", "SECRET"]
        with pytest.raises(agentpwd.AgentPwdError, match="password"):
            agentpwd.validate_verify_fields("redis", ["database"])
        with pytest.raises(agentpwd.AgentPwdError, match="未选择"):
            agentpwd.validate_verify_fields("envvar", [])

    def test_verify_pty_endpoint_uses_new_command_when_supported(
        self, client, monkeypatch
    ):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        captured = {}

        async def fake_supported():
            return True

        async def fake_start(label, cred_type, fields):
            captured.update(label=label, cred_type=cred_type, fields=fields)
            return {"sid": "verify-1"}

        monkeypatch.setattr(agentpwd, "cred_verify_supported", fake_supported)
        monkeypatch.setattr(agentpwd, "start_verify_pty", fake_start)
        r = c.post(
            "/api/credentials/agent-pwd/db1/verify/pty",
            headers=_headers(app_mod),
            json={"type": "db", "fields": ["password"], "confirmed": True},
        )
        assert r.status_code == 200 and r.json()["session"]["sid"] == "verify-1"
        assert captured == {"label": "db1", "cred_type": "db", "fields": ["password"]}

    def test_verify_pty_endpoint_falls_back_when_cli_unsupported(
        self, client, monkeypatch
    ):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        async def fake_supported():
            return False

        async def fake_verify(label, cred_type):
            return {"status": "valid", "fallback": True}

        monkeypatch.setattr(agentpwd, "cred_verify_supported", fake_supported)
        monkeypatch.setattr(agentpwd, "verify", fake_verify)
        r = c.post(
            "/api/credentials/agent-pwd/db1/verify/pty",
            headers=_headers(app_mod),
            json={"type": "db", "fields": ["password"], "confirmed": True},
        )
        assert r.status_code == 200 and r.json()["fallback"] is True
        assert r.json()["result"]["status"] == "valid"

    def test_parse_verify_result_reads_match_and_errors(self):
        from my_jarvis.credentials import agentpwd

        valid = agentpwd._parse_verify_result(
            'password (ceb/portal): \r\n{"match": true}'
        )
        assert valid["status"] == "valid"
        assert valid["checked_at"]
        invalid = agentpwd._parse_verify_result(
            'username (x): u1\r\n{"match": false, "retry_after": 1}'
        )
        assert invalid["status"] == "invalid"
        assert "不一致" in invalid["message"]
        failed = agentpwd._parse_verify_result(
            '{"error":{"code":1,"message":"vault is locked"}}'
        )
        assert failed["status"] == "failed"
        assert failed["message"] == "vault is locked"
        unfinished = agentpwd._parse_verify_result("password (x): ")
        assert unfinished["status"] == "failed"
        assert unfinished["message"] == "验证未完成"

    @pytest.mark.asyncio
    async def test_verify_capture_stores_result_and_chains_exit(self):
        import base64

        from my_jarvis.credentials import agentpwd

        class StubSession:
            def __init__(self):
                self.clients = set()
                self.on_exit = None
                self.exited = False

        calls = []

        async def original_exit(s):
            calls.append("original")

        session = StubSession()
        session.on_exit = original_exit
        agentpwd._attach_verify_capture(session, "__cap__")
        capture = next(iter(session.clients))
        await capture.send_json(
            {"t": "o", "d": base64.b64encode(b'{"match": true}').decode()}
        )
        await session.on_exit(session)
        stored = agentpwd._VERIFY_RESULTS["__cap__"]
        assert stored["status"] == "valid"
        assert calls == ["original"]

    @pytest.mark.asyncio
    async def test_verify_capture_handles_already_exited_session(self):
        from my_jarvis.credentials import agentpwd

        class StubSession:
            def __init__(self):
                self.clients = set()
                self.on_exit = None
                self.exited = True

        session = StubSession()
        agentpwd._attach_verify_capture(session, "__cap_gone__")
        assert agentpwd._VERIFY_RESULTS["__cap_gone__"]["status"] == "failed"
        assert not session.clients

    def test_verify_pty_endpoint_supports_slashed_credential_label(
        self, client, monkeypatch
    ):
        """ceb/portal 这类分层标签经 URL 编码后仍应命中同一个验证路由。"""
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        seen = []

        async def fake_supported():
            return True

        async def fake_start(label, cred_type, fields):
            seen.append((label, cred_type, fields))
            return {"sid": "verify-1"}

        monkeypatch.setattr(agentpwd, "cred_verify_supported", fake_supported)
        monkeypatch.setattr(agentpwd, "start_verify_pty", fake_start)
        for label in ("ceb%2Fportal", "ceb/portal"):
            response = c.post(
                f"/api/credentials/agent-pwd/{label}/verify/pty",
                headers=_headers(app_mod),
                json={"type": "web", "fields": ["password"], "confirmed": True},
            )
            assert response.status_code == 200, response.text
        assert seen == [
            ("ceb/portal", "web", ["password"]),
            ("ceb/portal", "web", ["password"]),
        ]

    def test_legacy_verify_endpoint_supports_slashed_credential_label(
        self, client, monkeypatch
    ):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        seen = []

        async def fake_supported():
            return False

        async def fake_verify(label, cred_type):
            seen.append((label, cred_type))
            return {"status": "valid"}

        monkeypatch.setattr(agentpwd, "cred_verify_supported", fake_supported)
        monkeypatch.setattr(agentpwd, "verify", fake_verify)
        response = c.post(
            "/api/credentials/agent-pwd/ceb%2Fportal/verify",
            headers=_headers(app_mod),
            json={"type": "web", "confirmed": True},
        )
        assert response.status_code == 200, response.text
        assert seen == [("ceb/portal", "web")]


class TestCredentialRename:
    @staticmethod
    def _patch_cli(monkeypatch, labels):
        from my_jarvis.credentials import agentpwd

        calls = []

        async def fake_run_cli(args, timeout=20.0):
            calls.append(args)
            return {
                "credential": {"label": "bank/portal", "kind": "web"},
                "status": "renamed",
            }

        async def fake_list():
            return [{"label": x, "type": "web", "tags": []} for x in labels]

        async def fake_unlock():
            return None

        monkeypatch.setattr(agentpwd, "run_cli", fake_run_cli)
        monkeypatch.setattr(agentpwd, "list_credentials", fake_list)
        monkeypatch.setattr(agentpwd, "ensure_unlocked", fake_unlock)
        monkeypatch.setattr(agentpwd, "store_audit", lambda *a, **k: None)
        return agentpwd, calls

    @pytest.mark.asyncio
    async def test_rename_builds_cli_args_and_migrates_verify_cache(self, monkeypatch):
        agentpwd, calls = self._patch_cli(monkeypatch, ["ceb/portal", "other"])
        agentpwd._VERIFY_RESULTS["ceb/portal"] = {"status": "valid", "checked_at": "t"}
        result = await agentpwd.rename_credential("ceb/portal", "bank/portal")
        assert calls == [["cred", "rename", "ceb/portal", "bank/portal"]]
        assert result["status"] == "renamed"
        assert agentpwd._VERIFY_RESULTS["bank/portal"] == {
            "status": "valid",
            "checked_at": "t",
        }
        assert "ceb/portal" not in agentpwd._VERIFY_RESULTS
        agentpwd._VERIFY_RESULTS.pop("bank/portal", None)

    @pytest.mark.asyncio
    async def test_rename_rejects_duplicate_missing_and_unchanged(self, monkeypatch):
        agentpwd, calls = self._patch_cli(monkeypatch, ["ceb/portal", "other"])
        with pytest.raises(agentpwd.AgentPwdError, match="已存在"):
            await agentpwd.rename_credential("ceb/portal", "other")
        with pytest.raises(agentpwd.AgentPwdError, match="不存在"):
            await agentpwd.rename_credential("missing", "x")
        result = await agentpwd.rename_credential("ceb/portal", "ceb/portal")
        assert result["unchanged"] is True
        assert calls == []

    def test_rename_endpoint_supports_slashed_label_and_maps_conflict(
        self, client, monkeypatch
    ):
        c, app_mod = client
        from my_jarvis.credentials import agentpwd

        seen = []

        async def fake_rename(label, new_label):
            seen.append((label, new_label))
            if new_label == "other":
                raise agentpwd.AgentPwdError("exists", "凭据 other 已存在")
            return {"status": "renamed", "credential": {"label": new_label}}

        monkeypatch.setattr(agentpwd, "rename_credential", fake_rename)
        r = c.post(
            "/api/credentials/agent-pwd/ceb%2Fportal/rename",
            headers=_headers(app_mod),
            json={"new_label": "bank/portal"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["result"]["status"] == "renamed"
        assert seen == [("ceb/portal", "bank/portal")]
        conflict = c.post(
            "/api/credentials/agent-pwd/ceb%2Fportal/rename",
            headers=_headers(app_mod),
            json={"new_label": "other"},
        )
        assert conflict.status_code == 409


def test_credential_form_is_typed_and_reuses_verify_layout():
    root = Path(__file__).resolve().parent.parent
    source = (root / "my_jarvis/webui/credentials.js").read_text(encoding="utf-8")
    i18n = (root / "my_jarvis/webui/i18n.js").read_text(encoding="utf-8")
    for fragment in (
        "var CR_FIELDS",
        "web:",
        "ssh:",
        "db:",
        "redis:",
        "envvar:",
        "function openCredentialForm(",
        'mode==="verify"',
        "function renameCredential(",
        "data-act=rename",
        "/rename",
        "function credentialFields(",
        "function crSendFields(",
        "function crVerifySelection(",
        "function crAddLines(",
        "function crSilentVerify(",
        "function finishVerify(",
        "finishVerify(ok,null)",
        "验证完成后保留弹层",
        "id=ce-meta",
        "function bindEnvAdd(",
        "addEnvRow(d)",
        "id=ce-addenv",
        "验证中…",
        "data-cr-field",
        "/verify/pty",
        "function renderList()",
    ):
        assert fragment in source, fragment
    # 验证不打开终端抽屉：静默送值后直接提示结论。
    assert "startCredentialPty({session:vr.session" not in source
    # 验证与修改共用同一套类型表单：每种类型展示全部字段（与修改页一致），
    # 参与验证的字段可填、其余禁用并标注，而不是只渲染两个字段的精简表单。
    assert "if(verify)defs=" not in source
    assert "(CR_VERIFY_FIELDS[type]||[]).indexOf(f.key)" in source
    assert '"不参与验证"' in source
    segment = i18n.split("var CREDENTIAL_I18N = {", 1)[1].split(
        "Object.keys(CREDENTIAL_I18N)", 1
    )[0]
    assert '"不參與驗證"' in segment and "Not used for verification" in segment
    # daemon v1.2 契约：存储的单行字段全量可验证，私钥等多行材料除外。
    for verify_fields in (
        'web:["username","password"]',
        'ssh:["host","port","server_user","password","key_path","passphrase"]',
        'db:["protocol","host","port","server_user","password","database"]',
        'redis:["host","port","password"]',
    ):
        assert verify_fields in source, verify_fields
    # 私钥不可验证；envvar 多变量一次验证，按变量名排序送值。
    assert "private_key" not in source.split("CR_VERIFY_FIELDS")[1].split("}")[0]
    assert "sort(function(a,b){return a.key.trim()" in source
    assert "未验证" not in source
    # 新版 agent-pwd 的 web 凭据只提示用户名和密码，不再有 TOTP 种子与网址。
    assert "totp_seed" not in source
    assert 'key:"url"' not in source
    segment = i18n.split("var CREDENTIAL_I18N = {", 1)[1].split(
        "Object.keys(CREDENTIAL_I18N)", 1
    )[0]
    assert '"未验证"' not in segment
    assert "TOTP 种子" not in segment
    assert "网址（可选）" not in segment
    assert "环境变量凭据一次只能验证一个变量" not in segment
    assert '"验证中…"' in segment
    assert "验证完成" not in segment
    assert '"已重命名"' in segment


def test_config_credentials_tab_is_wired_to_renderer():
    root = Path(__file__).resolve().parent.parent
    config = (root / "my_jarvis/webui/config.js").read_text(encoding="utf-8")
    credentials = (root / "my_jarvis/webui/credentials.js").read_text(encoding="utf-8")
    index = (root / "my_jarvis/webui/index.html").read_text(encoding="utf-8")

    assert '<button data-t="credentials">' in config
    branch = config.split('else if(tab==="credentials")', 1)[1].split("else if(", 1)[0]
    assert 'renderCredentialsTab(el.querySelector("#cf-body"))' in branch
    assert "function renderCredentialsTab(el)" in credentials
    assert '<script src="credentials.js"></script>' in index
