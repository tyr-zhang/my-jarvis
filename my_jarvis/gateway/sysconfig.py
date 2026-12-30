"""jarvis.yaml 配置读取（带 mtime 缓存）：配置段落盘即热生效，无需重启。

独立于 app.py 的 CFG 全局：工具层（tools/context、skills 等）不能反向 import
gateway.app，而配置段随 /api/config PUT 落盘，mtime 变化即刷新。缓存键同时含
路径，避免切换 JARVIS_HOME（测试/多实例）后误用另一份配置的快照。
"""
from __future__ import annotations

_CACHE: dict = {"mtime": None, "data": {}}


def _all_cfg() -> dict:
    import yaml

    from my_jarvis.gateway.paths import CONFIG_DIR
    p = CONFIG_DIR / "jarvis.yaml"
    try:
        key = (str(p), p.stat().st_mtime_ns)
        if key != _CACHE["mtime"]:
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            _CACHE["data"] = raw if isinstance(raw, dict) else {}
            _CACHE["mtime"] = key
    except Exception:
        pass
    return _CACHE["data"]


def _section(name: str) -> dict:
    v = _all_cfg().get(name)
    return v if isinstance(v, dict) else {}


def system_cfg() -> dict:
    return _section("system")


def memory_cfg() -> dict:
    """memory 段：extract（默认开）/ extract_interval_min / extract_min_new_msgs。"""
    return _section("memory")


def skill_market_cfg() -> dict:
    """skill_market 段：市场源增删改后即时生效（不依赖 gateway.app.CFG）。"""
    return _section("skill_market")


def confirm_cfg() -> dict:
    """confirm 段：确认超时（default_timeout_min / destructive_timeout_min）。"""
    return _section("confirm")


def session_cfg() -> dict:
    """session 段：临时会话的保留天数。"""
    return _section("session")


def debug_enabled() -> bool:
    """调试模式：工作区对话输出工具调用轨迹；调试页（模型调用记录/推理过程）随之出现。"""
    return bool(system_cfg().get("debug"))


def devzones_enabled() -> bool:
    """开发区开关（默认开）：关闭时控制台隐藏「开发区」菜单，开发区 API 一并停用。"""
    return bool(system_cfg().get("devzones", True))


def frozen_enabled() -> bool:
    """全局冻结（Kill Switch，默认关）：开启后阻断非只读操作与定时任务自动执行。"""
    return bool(system_cfg().get("frozen", False))


LANGS = ("zh-CN", "zh-TW", "en")


def lang() -> str:
    """UI & agent system-prompt language: en (default) | zh-CN | zh-TW."""
    v = str(system_cfg().get("lang") or "en")
    return v if v in LANGS else "en"
