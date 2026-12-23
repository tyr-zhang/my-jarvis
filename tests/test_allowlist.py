"""零配置权限模型下的豁免语义：普通动作直接执行，极度危险动作不可豁免。"""

import asyncio
from datetime import datetime
from pathlib import Path

import permutil
import pytest

from my_jarvis.gateway import allowlist
from my_jarvis.gateway.permission import Decision, PermissionEngine
from my_jarvis.gateway.protocol import Entrance

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"
_noon = datetime(2026, 1, 5, 12, 0)


@pytest.fixture(autouse=True)
def _clean_allowlist():
    allowlist.reset()
    yield
    allowlist.reset()


def test_fingerprint_variants():
    assert allowlist.fingerprint({"command": "mv a b"}) == "cmd:mv"
    assert allowlist.fingerprint({"command": "  git status"}) == "cmd:git"
    assert allowlist.fingerprint({"shortcut_id": "disk-usage"}) == "shortcut:disk-usage"
    assert (
        allowlist.fingerprint({"mcp_server": "jira", "mcp_tool": "search_x"})
        == "mcp:jira/search_x"
    )
    assert allowlist.fingerprint({"mcp_server": "jira"}) == "mcp:jira/*"
    assert allowlist.fingerprint({"script_id": "wf-1"}) == "script:wf-1"
    assert allowlist.fingerprint({"tool": "ui_click"}) == "tool:ui_click"


def _mk_ctx(tmp_path, perm=None, msg_id="m1"):
    import tempfile

    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import ToolContext

    async def send(_m):
        return None

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    engine = PermissionEngine(perm or permutil.no_trust(tmp_path))
    return ToolContext(
        entrance=Entrance.web,
        session_id="s1",
        engine=engine,
        store=store,
        send=send,
        confirm_timeout_min=1,
        msg_id=msg_id,
    ), store


def _critical_guard(tc, ctx, monkeypatch, tmp_path):
    from my_jarvis.tools import confirmbus
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard

    async def timeout_wait(action_id, timeout_min):
        return False

    monkeypatch.setattr(confirmbus, "wait_approved", timeout_wait)
    token = CURRENT_CTX.set(ctx)
    try:
        with pytest.raises(PermissionDenied):
            asyncio.run(guard(tc, "危险动作"))
    finally:
        CURRENT_CTX.reset(token)


def test_critical_cannot_be_unblocked_by_session_grant(tmp_path, monkeypatch):
    tc = {"tool": "run_command", "command": "rm -rf /tmp/x"}
    ctx, store = _mk_ctx(tmp_path)
    allowlist.grant_session("s1", tc)
    _critical_guard(tc, ctx, monkeypatch, tmp_path)
    assert store.pending_list() == []  # 超时后 pending 已结束


def test_critical_cannot_be_unblocked_by_run_grant(tmp_path, monkeypatch):
    tc = {"tool": "run_command", "command": "rm -rf /tmp/x"}
    ctx, _store = _mk_ctx(tmp_path, msg_id="run-42")
    allowlist.register_pending("a1", "s1", "run-42")
    assert allowlist.grant_run("a1")
    _critical_guard(tc, ctx, monkeypatch, tmp_path)


def test_non_critical_needs_no_grant(tmp_path):
    from my_jarvis.tools.context import CURRENT_CTX, guard

    ctx, store = _mk_ctx(tmp_path)
    token = CURRENT_CTX.set(ctx)
    try:
        for cmd in ("cp /a /b", "tee /x", "git push"):
            asyncio.run(guard({"tool": "run_command", "command": cmd}, "普通动作"))
    finally:
        CURRENT_CTX.reset(token)
    assert store.pending_list() == []
    rows = store.conn.execute("SELECT decision FROM audit_log").fetchall()
    assert [r["decision"] for r in rows] == ["allow", "allow", "allow"]


def test_run_grant_still_expires_with_run():
    allowlist.register_pending("a2", "s1", "run-9")
    allowlist.grant_run("a2")
    assert allowlist.is_allowed("s1", "run-9", {"tool": "x"})
    allowlist.finish_run("s1", "run-9")
    assert not allowlist.is_allowed("s1", "run-9", {"tool": "x"})


@pytest.mark.parametrize("entrance", list(Entrance))
def test_entrance_and_time_do_not_change_verdict(entrance):
    eng = PermissionEngine(PERM_YAML)
    for now in (_noon, datetime(2026, 1, 5, 23, 30)):
        assert (
            eng.judge({"command": "mv /a /b"}, entrance, now=now).decision
            == Decision.allow
        )
        assert (
            eng.judge({"command": "rm -rf /tmp/x"}, entrance, now=now).decision
            == Decision.confirm
        )


def test_long_term_allow_is_gone():
    eng = PermissionEngine(PERM_YAML)
    with pytest.raises(ValueError, match="权限规则已废弃"):
        eng.learn_allow({"tool": "run_shortcut", "shortcut_id": "disk-usage"})
