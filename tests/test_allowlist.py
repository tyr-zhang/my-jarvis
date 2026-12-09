"""确认豁免（会话/运行/规则学习）与入口信任的语义测试。"""
import asyncio
from datetime import datetime
from pathlib import Path

import permutil
import pytest
import yaml

from my_jarvis.gateway import allowlist
from my_jarvis.gateway.permission import Decision, PermissionEngine
from my_jarvis.gateway.protocol import Entrance, RiskLevel

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"
_noon = datetime(2026, 1, 5, 12, 0)   # 夜间窗口 23:00-07:00 之外


@pytest.fixture(autouse=True)
def _clean_allowlist():
    allowlist.reset()
    yield
    allowlist.reset()


# ── 指纹 ──

def test_fingerprint_variants():
    assert allowlist.fingerprint({"command": "mv a b"}) == "cmd:mv"
    assert allowlist.fingerprint({"command": "  git status"}) == "cmd:git"
    assert allowlist.fingerprint({"shortcut_id": "disk-usage"}) == "shortcut:disk-usage"
    assert allowlist.fingerprint({"mcp_server": "jira", "mcp_tool": "search_x"}) == "mcp:jira/search_x"
    assert allowlist.fingerprint({"mcp_server": "jira"}) == "mcp:jira/*"
    assert allowlist.fingerprint({"script_id": "wf-1"}) == "script:wf-1"
    assert allowlist.fingerprint({"tool": "ui_click"}) == "tool:ui_click"


# ── 会话/运行豁免（guard 全链路）──

def _mk_ctx(tmp_path, perm=None, msg_id="m1"):
    import tempfile

    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import ToolContext

    async def send(_m):
        return None

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    engine = PermissionEngine(perm or permutil.no_trust(tmp_path))
    return ToolContext(entrance=Entrance.web, session_id="s1", engine=engine,
                       store=store, send=send, confirm_timeout_min=1, msg_id=msg_id), store


def test_session_allow_skips_confirm(tmp_path):
    from my_jarvis.tools.context import CURRENT_CTX, guard
    tc = {"tool": "run_command", "command": "mv /a /b"}
    ctx, store = _mk_ctx(tmp_path)
    allowlist.grant_session("s1", tc)
    token = CURRENT_CTX.set(ctx)
    try:
        row_id = asyncio.run(guard(tc, "移动文件"))
    finally:
        CURRENT_CTX.reset(token)
    assert store.pending_list() == []                 # 没有挂起确认
    row = store.conn.execute("SELECT * FROM audit_log").fetchone()
    assert row["decision"] == "allow" and row["matched_rule"] == "session-allow"
    assert row_id is not None


def test_session_allow_scoped_to_session_and_fingerprint(tmp_path):
    import my_jarvis.tools.confirmbus as confirmbus
    from my_jarvis.tools.context import CURRENT_CTX, guard

    async def timeout_wait(action_id, timeout_min):
        return False
    tc = {"tool": "run_command", "command": "mv /a /b"}
    allowlist.grant_session("other-session", tc)      # 别的会话授予
    ctx, store = _mk_ctx(tmp_path)
    token = CURRENT_CTX.set(ctx)
    orig = confirmbus.wait_approved
    confirmbus.wait_approved = timeout_wait
    try:
        from my_jarvis.tools.context import PermissionDenied
        with pytest.raises(PermissionDenied):
            asyncio.run(guard(tc, "移动文件"))         # 本会话未授予 → 仍挂起确认
    finally:
        confirmbus.wait_approved = orig
        CURRENT_CTX.reset(token)


def test_run_allow_covers_whole_run(tmp_path):
    from my_jarvis.tools.context import CURRENT_CTX, guard
    ctx, store = _mk_ctx(tmp_path, msg_id="run-42")
    allowlist.register_pending("a1", "s1", "run-42")
    assert allowlist.grant_run("a1")
    token = CURRENT_CTX.set(ctx)
    try:
        # 运行豁免覆盖任意指纹（不只同类）
        asyncio.run(guard({"tool": "run_command", "command": "cp /a /b"}, "复制"))
        asyncio.run(guard({"tool": "run_command", "command": "tee /x"}, "写入"))
    finally:
        CURRENT_CTX.reset(token)
    assert store.pending_list() == []
    # 换一条 msg_id（另一次运行）→ 不豁免
    ctx2, _ = _mk_ctx(tmp_path, msg_id="run-43")
    assert not allowlist.is_allowed(ctx2.session_id, ctx2.msg_id,
                                    {"tool": "run_command", "command": "cp /a /b"})


def test_destructive_always_bypasses_exemptions(tmp_path):
    """rm 类（destructive always:true）：会话/运行豁免都不生效，仍挂起确认。"""
    import my_jarvis.tools.confirmbus as confirmbus
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard

    async def timeout_wait(action_id, timeout_min):
        return False
    tc = {"tool": "run_command", "command": "rm -rf /tmp/x"}
    allowlist.grant_session("s1", tc)
    allowlist.register_pending("a9", "s1", "m1")
    allowlist.grant_run("a9")
    ctx, store = _mk_ctx(tmp_path)
    token = CURRENT_CTX.set(ctx)
    orig = confirmbus.wait_approved
    confirmbus.wait_approved = timeout_wait
    try:
        with pytest.raises(PermissionDenied):
            asyncio.run(guard(tc, "删除目录"))
    finally:
        confirmbus.wait_approved = orig
        CURRENT_CTX.reset(token)


# ── 入口信任 ──

def test_trust_full_downgrades_category_confirm_only():
    eng = PermissionEngine(PERM_YAML)
    # 类别级 write confirm：cli(trust:full) → allow；wecom(partial) → confirm
    tc = {"tool": "run_command", "command": "mv /a /b"}
    assert eng.judge(tc, Entrance.cli, now=_noon).decision == Decision.allow
    assert eng.judge(tc, Entrance.wecom, now=_noon).decision == Decision.confirm
    # network（MCP）不在信任放宽范围
    mcp = {"tool": "mcp:jira/search", "kind": "network", "risk": "network",
           "mcp_server": "jira", "mcp_tool": "search"}
    assert eng.judge(mcp, Entrance.cli, now=_noon).decision == Decision.confirm
    # 显式 rule 的 confirm 不被信任降级
    eng2 = PermissionEngine(PERM_YAML)
    eng2.rules.insert(0, {"match": {"type": "command", "pattern": "^mv\\b"},
                          "policy": "confirm"})
    assert eng2.judge(tc, Entrance.cli, now=_noon).decision == Decision.confirm


def test_trust_not_applied_in_night_window():
    eng = PermissionEngine(PERM_YAML)
    night = datetime(2026, 1, 5, 23, 30)
    tc = {"tool": "run_command", "command": "mv /a /b"}
    assert eng.judge(tc, Entrance.cli, now=night).decision == Decision.confirm


def test_destructive_always_survives_trust():
    eng = PermissionEngine(PERM_YAML)
    tc = {"tool": "run_command", "command": "rm -rf /tmp/x"}
    assert eng.judge(tc, Entrance.cli, now=_noon).decision == Decision.confirm


# ── 规则学习（permissions.auto.yaml）──

def test_learn_allow_writes_sidecar_and_takes_effect(tmp_path):
    perm = permutil.no_trust(tmp_path)
    eng = PermissionEngine(perm)
    rule = eng.learn_allow({"tool": "run_shortcut", "shortcut_id": "disk-usage",
                            "kind": "shortcut", "risk": "write"})
    assert rule == {"match": {"type": "shortcut", "id": "disk-usage"}, "policy": "allow"}
    # 主文件未被改写
    assert "disk-usage" not in perm.read_text(encoding="utf-8")
    auto = perm.with_name("permissions.auto.yaml")
    data = yaml.safe_load(auto.read_text(encoding="utf-8"))
    assert data["rules"] == [rule]
    # 就地生效 + 重启（新实例加载）也生效
    tc = {"tool": "run_shortcut", "shortcut_id": "disk-usage",
          "kind": "shortcut", "risk": "write"}
    assert eng.judge(tc, Entrance.wecom, now=_noon).decision == Decision.allow
    eng2 = PermissionEngine(perm)
    assert eng2.judge(tc, Entrance.wecom, now=_noon).decision == Decision.allow
    assert "shortcut:disk-usage" in eng2.judge(tc, Entrance.wecom, now=_noon).matched_rule


def test_learn_allow_command_rule_escapes_regex(tmp_path):
    perm = permutil.no_trust(tmp_path)
    eng = PermissionEngine(perm)
    rule = eng.learn_allow({"tool": "run_command", "command": "tar.gz -x"})
    assert rule["match"]["pattern"] == r"^tar\.gz\\b".replace("\\\\", "\\")
    with pytest.raises(ValueError):
        eng.learn_allow({"tool": "mystery"})          # 无可学习标识


def test_main_file_rules_win_over_auto(tmp_path):
    """主文件规则在前：主文件 deny，auto allow → deny（先命中先赢）。"""
    perm = permutil.no_trust(tmp_path)
    eng = PermissionEngine(perm)
    eng.learn_allow({"tool": "run_shortcut", "shortcut_id": "x", "kind": "shortcut"})
    cfg = yaml.safe_load(perm.read_text(encoding="utf-8"))
    cfg["rules"] = [{"match": {"type": "shortcut", "id": "x"}, "policy": "deny"}]
    perm.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    eng2 = PermissionEngine(perm)
    v = eng2.judge({"tool": "run_shortcut", "shortcut_id": "x", "kind": "shortcut"},
                   Entrance.wecom, now=_noon)
    assert v.decision == Decision.deny
