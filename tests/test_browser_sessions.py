"""命名浏览器会话与快捷指令/agent-browser 交接测试。"""

from __future__ import annotations

import json
import sys

import pytest

from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import Entrance
from my_jarvis.gateway.store import Store
from my_jarvis.tools.base import ExecResult, ExecSpec, run_spec
from my_jarvis.tools.context import CURRENT_CTX, ToolContext

PERM_YAML = (
    __import__("pathlib").Path(__file__).parent.parent / "config" / "permissions.yaml"
)
BROWSER = {
    "session": "ceb-portal",
    "allow_domains": ["ceb.vb.woa.com"],
    "idle_timeout_sec": 300,
}


@pytest.fixture(autouse=True)
def _isolate_browser_sessions(monkeypatch):
    from my_jarvis import browser_sessions

    monkeypatch.setattr(browser_sessions, "_OWNERS", {})
    monkeypatch.setattr(browser_sessions, "_COMMAND_LOCKS", {})


def _shortcut(store, tmp_path, monkeypatch, browser=BROWSER):
    from my_jarvis.gateway import paths
    from my_jarvis.shortcuts.registry import create_shortcut

    monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
    return create_shortcut(
        {
            "id": "browser-login",
            "name": "Browser login",
            "description": "test browser session",
            "script": {"kind": "python", "risk": "write"},
            "script_text": "import os; print(os.environ.get('JARVIS_BROWSER_PROFILE', ''))",
            "params": {},
            "browser": browser,
        }
    )


class TestBrowserSessionConfig:
    def test_validation_rejects_bad_config(self):
        from my_jarvis.browser_sessions import (
            BrowserSessionError,
            normalize_browser_config,
        )

        with pytest.raises(BrowserSessionError, match="allow_domains"):
            normalize_browser_config({"session": "ceb-portal", "allow_domains": []})
        with pytest.raises(BrowserSessionError, match="session"):
            normalize_browser_config(
                {"session": "../bad", "allow_domains": ["example.com"]}
            )
        with pytest.raises(BrowserSessionError, match="idle_timeout"):
            normalize_browser_config(
                {
                    "session": "ceb-portal",
                    "allow_domains": ["example.com"],
                    "idle_timeout_sec": 1,
                }
            )

    def test_registry_preserves_browser_config(self, tmp_path, monkeypatch):
        store = Store(tmp_path / "t.db")
        sc = _shortcut(store, tmp_path, monkeypatch)
        assert sc.manifest["browser"]["session"] == "ceb-portal"
        from my_jarvis.browser_sessions import load_session

        config = load_session("ceb-portal")
        assert config.allow_domains == ["ceb.vb.woa.com"]
        assert config.profile.name == "ceb-portal"

    async def test_argv_exec_does_not_use_shell(self):
        result = await run_spec(
            ExecSpec(
                kind="argv",
                script_text="",
                argv=[sys.executable, "-c", "print('argv-ok')"],
            )
        )
        assert result.ok and "argv-ok" in result.stdout

    async def test_shortcut_receives_profile_and_returns_handoff(
        self, tmp_path, monkeypatch
    ):
        store = Store(tmp_path / "t.db")
        sc = _shortcut(store, tmp_path, monkeypatch)
        captured = {}

        async def send(_message):
            return None

        async def fake_exec(tool_call, summary, spec):
            captured["env"] = spec.env
            return ExecResult(True, "logged-in", "", 0, 1)

        from my_jarvis.shortcuts import runner

        monkeypatch.setattr("my_jarvis.tools.context.exec_guarded", fake_exec)
        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="s1",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=send,
        )
        token = CURRENT_CTX.set(ctx)
        try:
            result = await runner.run_shortcut_def(sc, {})
        finally:
            CURRENT_CTX.reset(token)
        assert result["browser_session"] == "ceb-portal"
        assert captured["env"]["JARVIS_BROWSER_SESSION"] == "ceb-portal"
        assert captured["env"]["JARVIS_BROWSER_PROFILE"].endswith("ceb-portal")
        from my_jarvis.browser_sessions import (
            acquire_session,
            load_session,
            release_session,
        )

        config = load_session("ceb-portal")
        acquire_session(config, "shortcut")  # 上一次执行已释放
        release_session("ceb-portal", "shortcut")


class TestBrowserSessionTool:
    async def test_open_uses_session_profile_and_rejects_other_domains(
        self, tmp_path, monkeypatch
    ):
        store = Store(tmp_path / "t.db")
        _shortcut(store, tmp_path, monkeypatch)
        captured = {}
        monkeypatch.setattr("shutil.which", lambda _name: "/fake/agent-browser")

        async def fake_exec(tool_call, summary, spec):
            captured["argv"] = spec.argv
            captured["risk"] = tool_call["risk"]
            return ExecResult(True, "page-content", "", 0, 1)

        from my_jarvis.tools import browser_session as tool

        monkeypatch.setattr(tool, "exec_guarded", fake_exec)
        raw = await tool._browser_session_impl(
            "ceb-portal",
            "open",
            json.dumps(["https://ceb.vb.woa.com/project/requirements"]),
        )
        result = json.loads(raw)
        assert result["ok"] is True
        assert captured["argv"][1:5] == [
            "--session",
            "ceb-portal",
            "--profile",
            captured["argv"][4],
        ]
        assert "--session" in captured["argv"] and "ceb-portal" in captured["argv"]
        assert captured["risk"] == "network"
        bad = await tool._browser_session_impl(
            "ceb-portal", "open", json.dumps(["https://evil.example.com/"])
        )
        assert "allow_domains" in bad

    async def test_dangerous_command_and_busy_session_are_rejected(
        self, tmp_path, monkeypatch
    ):
        store = Store(tmp_path / "t.db")
        _shortcut(store, tmp_path, monkeypatch)
        from my_jarvis.browser_sessions import (
            acquire_session,
            load_session,
            release_session,
        )
        from my_jarvis.tools.browser_session import _browser_session_impl

        assert "不允许" in await _browser_session_impl(
            "ceb-portal", "eval", json.dumps(["1"])
        )
        config = load_session("ceb-portal")
        acquire_session(config, "shortcut")
        busy = await _browser_session_impl(
            "ceb-portal", "open", json.dumps(["https://ceb.vb.woa.com/"])
        )
        assert "正被" in busy
        release_session("ceb-portal", "shortcut")
