"""系统开关（system.debug）与调试轨迹输出。"""
import asyncio
import tempfile
from pathlib import Path

import permutil


def _write_cfg(d: Path, debug: bool) -> None:
    val = "true" if debug else "false"
    (d / "jarvis.yaml").write_text(f"system:\n  debug: {val}\n", encoding="utf-8")


def _patch_dir(monkeypatch, tmp_path):
    import my_jarvis.gateway.paths as paths
    from my_jarvis.gateway import sysconfig
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    sysconfig._CACHE.update(mtime=None, data={})
    return sysconfig


def test_debug_enabled_reads_system_section(monkeypatch, tmp_path):
    sysconfig = _patch_dir(monkeypatch, tmp_path)
    assert not sysconfig.debug_enabled()          # 无配置 → 关
    _write_cfg(tmp_path, True)
    assert sysconfig.debug_enabled()              # mtime 变化即热生效
    _write_cfg(tmp_path, False)
    assert not sysconfig.debug_enabled()


def test_devzones_enabled_defaults_on_and_toggles(monkeypatch, tmp_path):
    sysconfig = _patch_dir(monkeypatch, tmp_path)
    assert sysconfig.devzones_enabled() is True   # 无配置 → 开（向后兼容）
    (tmp_path / "jarvis.yaml").write_text("system:\n  devzones: false\n", encoding="utf-8")
    assert sysconfig.devzones_enabled() is False  # 关：菜单隐藏、API 停用
    (tmp_path / "jarvis.yaml").write_text("system:\n  devzones: true\n", encoding="utf-8")
    assert sysconfig.devzones_enabled() is True


def test_devzone_section_empty_when_toggle_off(monkeypatch, tmp_path):
    """开发区关闭：运行时清单不再注入（与控制台隐藏菜单一致），注册器根本不被触到。"""
    _patch_dir(monkeypatch, tmp_path)
    from my_jarvis.agent import core
    from my_jarvis.devzones import registry as dzreg

    def _boom(*_a):
        raise AssertionError("devzones registry must not be loaded")

    monkeypatch.setattr(dzreg, "load_zones", _boom)
    monkeypatch.setattr(dzreg, "load_profiles", _boom)
    (tmp_path / "jarvis.yaml").write_text("system:\n  devzones: false\n", encoding="utf-8")
    assert core._devzone_section() == ""
    # 开关打开后走正常路径：注册器被读取（这里替身返回空 → 段为空串，原有语义不变）
    (tmp_path / "jarvis.yaml").write_text("system:\n  devzones: true\n", encoding="utf-8")
    monkeypatch.setattr(dzreg, "load_zones", lambda *_a: [])
    monkeypatch.setattr(dzreg, "load_profiles", lambda *_a: [])
    assert core._devzone_section() == ""


def _orchestrator_identity(lang: str) -> str:
    """按语言装配一次 Orchestrator（不触网：model 给字符串名），取其提示词。"""
    from my_jarvis.subagents import build

    return build(model="gpt-test", lang=lang).identity


def test_lang_and_prompts_switch(monkeypatch, tmp_path):
    sysconfig = _patch_dir(monkeypatch, tmp_path)
    assert sysconfig.lang() == "en"               # 无配置 → 默认英文
    assert "personal AI assistant" in _orchestrator_identity(sysconfig.lang())

    def set_lang(v):
        sysconfig._CACHE.update(mtime=None, data={})
        (tmp_path / "jarvis.yaml").write_text(f"system:\n  lang: {v}\n",
                                              encoding="utf-8")
    set_lang("zh-TW")
    sysconfig._CACHE.update(mtime=None, data={})
    assert sysconfig.lang() == "zh-TW"
    assert "personal AI assistant" in _orchestrator_identity(sysconfig.lang())
    set_lang("en")
    sysconfig._CACHE.update(mtime=None, data={})
    assert "personal AI assistant" in _orchestrator_identity(sysconfig.lang())
    set_lang("fr")                                 # 非法值回落英文
    sysconfig._CACHE.update(mtime=None, data={})
    assert sysconfig.lang() == "en"


def test_skill_market_cfg_hot_reloads(monkeypatch, tmp_path):
    sysconfig = _patch_dir(monkeypatch, tmp_path)
    assert sysconfig.skill_market_cfg() == {}
    (tmp_path / "jarvis.yaml").write_text(
        "skill_market:\n  sources:\n    - {name: x, type: local, path: /x}\n",
        encoding="utf-8")
    assert sysconfig.skill_market_cfg()["sources"][0]["name"] == "x"
    (tmp_path / "jarvis.yaml").write_text(
        "system:\n  debug: true\nskill_market:\n  sources: []\n", encoding="utf-8")
    assert sysconfig.skill_market_cfg()["sources"] == []
    assert sysconfig.debug_enabled() is True     # 同一份缓存同时服务两个配置段


def test_cache_key_includes_config_path(monkeypatch, tmp_path):
    """切换 JARVIS_HOME 后即使 mtime 相同，也不能误用另一份配置的快照。"""
    import os

    from my_jarvis.gateway import paths
    sysconfig = _patch_dir(monkeypatch, tmp_path)
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "jarvis.yaml").write_text("skill_market:\n  sources: [one]\n", encoding="utf-8")
    (b / "jarvis.yaml").write_text("skill_market:\n  sources: [two]\n", encoding="utf-8")
    stamp = 1_700_000_000_000_000_000
    for p in (a / "jarvis.yaml", b / "jarvis.yaml"):
        os.utime(p, ns=(stamp, stamp))
    assert (a / "jarvis.yaml").stat().st_mtime_ns == \
           (b / "jarvis.yaml").stat().st_mtime_ns
    monkeypatch.setattr(paths, "CONFIG_DIR", a)
    assert sysconfig.skill_market_cfg()["sources"] == ["one"]
    monkeypatch.setattr(paths, "CONFIG_DIR", b)
    assert sysconfig.skill_market_cfg()["sources"] == ["two"]


def test_guard_emits_debug_trace(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    _write_cfg(tmp_path, True)
    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext, guard

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    sent = []

    async def send(m):
        sent.append(m)

    ctx = ToolContext(entrance=Entrance.web, session_id="s1",
                      engine=PermissionEngine(permutil.no_trust(tmp_path)),
                      store=store, send=send, confirm_timeout_min=1)
    token = CURRENT_CTX.set(ctx)
    try:
        asyncio.run(guard({"tool": "run_command", "command": "ls /tmp"}, "列目录"))
    finally:
        CURRENT_CTX.reset(token)
    assert len(sent) == 1 and sent[0].type.value == "debug"
    assert "run_command" in sent[0].text and "allow" in sent[0].text


def test_guard_silent_when_debug_off(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    _write_cfg(tmp_path, False)
    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext, guard

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    sent = []

    async def send(m):
        sent.append(m)

    ctx = ToolContext(entrance=Entrance.web, session_id="s1",
                      engine=PermissionEngine(permutil.no_trust(tmp_path)),
                      store=store, send=send, confirm_timeout_min=1)
    token = CURRENT_CTX.set(ctx)
    try:
        asyncio.run(guard({"tool": "run_command", "command": "ls /tmp"}, "列目录"))
    finally:
        CURRENT_CTX.reset(token)
    assert sent == []
