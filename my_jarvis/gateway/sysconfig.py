"""系统级开关（jarvis.yaml 的 system 段）：读取带 mtime 缓存。

独立于 app.py 的 CFG 全局：工具层（tools/context 等）不能反向 import gateway.app，
而 system 段随 /api/config PUT 落盘，mtime 变化即刷新，热生效无需重启。
"""
from __future__ import annotations

_CACHE: dict = {"mtime": None, "data": {}}


def system_cfg() -> dict:
    import yaml
    from my_jarvis.gateway.paths import CONFIG_DIR
    p = CONFIG_DIR / "jarvis.yaml"
    try:
        mt = p.stat().st_mtime
        if mt != _CACHE["mtime"]:
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            _CACHE["data"] = raw.get("system") or {}
            _CACHE["mtime"] = mt
    except Exception:  # noqa: BLE001  # 文件缺失/损坏 → 沿用上次（默认全关）
        pass
    return _CACHE["data"]


def debug_enabled() -> bool:
    """调试模式：工作区对话输出工具调用轨迹（判定/结果），便于排查。"""
    return bool(system_cfg().get("debug"))


LANGS = ("zh-CN", "zh-TW", "en")


def lang() -> str:
    """界面 / agent 系统提示词语言：zh-CN（默认）| zh-TW | en。"""
    v = str(system_cfg().get("lang") or "zh-CN")
    return v if v in LANGS else "zh-CN"
