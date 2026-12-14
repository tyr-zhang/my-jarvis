"""命名浏览器会话：登录快捷指令与 agent-browser 之间的会话交接。

profile 持久化在 ~/.my-jarvis/browser-profiles/<session>，其中包含登录 Cookie，
只允许当前用户读取，不进入日志或数据库。
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path

SESSION_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9.-]+(?::\d{1,5})?$")


class BrowserSessionError(ValueError):
    pass


@dataclass
class BrowserSessionConfig:
    name: str
    allow_domains: list[str] = field(default_factory=list)
    idle_timeout_sec: int = 300

    @property
    def profile(self) -> Path:
        from my_jarvis.gateway import paths

        return paths.DATA_DIR / "browser-profiles" / self.name


def normalize_browser_config(data: dict) -> dict:
    """校验并规整快捷指令 manifest 的 browser 配置。"""
    if not isinstance(data, dict):
        raise BrowserSessionError("browser 须为对象")
    name = str(data.get("session") or "").strip()
    if not SESSION_NAME_RE.fullmatch(name):
        raise BrowserSessionError(
            "browser.session 须为 2-64 位小写字母/数字/下划线/连字符"
        )
    raw_domains = data.get("allow_domains") or []
    if not isinstance(raw_domains, list) or not raw_domains:
        raise BrowserSessionError("browser.allow_domains 必须是非空域名数组")
    domains = []
    for item in raw_domains:
        domain = str(item or "").strip().lower()
        if not _DOMAIN_RE.fullmatch(domain):
            raise BrowserSessionError(f"browser.allow_domains 含非法域名: {item}")
        domains.append(domain)
    try:
        timeout = int(data.get("idle_timeout_sec") or 300)
    except (TypeError, ValueError):
        raise BrowserSessionError(
            "browser.idle_timeout_sec 须为 30-3600 的整数"
        ) from None
    if not 30 <= timeout <= 3600:
        raise BrowserSessionError("browser.idle_timeout_sec 须为 30-3600 的整数")
    return {
        "session": name,
        "allow_domains": domains,
        "idle_timeout_sec": timeout,
    }


def load_session(name: str) -> BrowserSessionConfig:
    """从已声明的快捷指令中加载会话配置；没有声明则拒绝使用。"""
    from my_jarvis.shortcuts.registry import load_shortcuts

    if not SESSION_NAME_RE.fullmatch(str(name or "")):
        raise BrowserSessionError("浏览器会话名不合法")
    for shortcut in load_shortcuts():
        if not shortcut.is_active():
            continue
        raw = shortcut.manifest.get("browser")
        if not raw:
            continue
        config = normalize_browser_config(raw)
        if config["session"] == name:
            return BrowserSessionConfig(
                name=name,
                allow_domains=config["allow_domains"],
                idle_timeout_sec=config["idle_timeout_sec"],
            )
    raise BrowserSessionError(f"浏览器会话 {name} 未在任何快捷指令中声明")


def url_allowed(config: BrowserSessionConfig, url: str) -> bool:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname.lower()
    port = f":{parts.port}" if parts.port else ""
    return any(host == d or host + port == d for d in config.allow_domains)


_OWNERS: dict[str, str] = {}
_COMMAND_LOCKS: dict[str, asyncio.Lock] = {}


def acquire_session(config: BrowserSessionConfig, owner: str) -> None:
    current = _OWNERS.get(config.name)
    if current is not None:
        # agent-browser daemon 在多次命令之间保持会话；同一 owner 可继续。
        if owner == "agent-browser" and current == owner:
            return
        raise BrowserSessionError(
            f"浏览器会话 {config.name} 正被 {current} 使用；请先关闭或通过 browser_session 接续操作"
        )
    _OWNERS[config.name] = owner


def release_session(name: str, owner: str) -> None:
    if _OWNERS.get(name) == owner:
        _OWNERS.pop(name, None)


def command_lock(name: str) -> asyncio.Lock:
    return _COMMAND_LOCKS.setdefault(name, asyncio.Lock())
