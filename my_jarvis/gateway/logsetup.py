"""结构化文件日志：~/.my-jarvis/logs/gateway.log，按天滚动保留 14 天。"""
from __future__ import annotations

import logging
import re
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from my_jarvis.gateway.paths import LOG_DIR

_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"

# URL query 里的凭据参数。控制台 WebSocket 用 `?token=<48 位 hex>` 握手，uvicorn 的
# 访问日志会把「路径 + query」原样记录——等于把 bearer token 写进保留 14 天的
# gateway.log（日志目录外还可能被贴进 issue、进备份）。
_SECRET_QUERY = re.compile(
    r"""(?i)([?&](?:token|access_token|api[_-]?key|apikey|secret|password|sig|signature)=)[^&\s"'\\]+""")
_BEARER = re.compile(r"(?i)(authorization:\s*bearer\s+)\S+")


class SecretRedactor(logging.Filter):
    """日志脱敏：凭据类 query 参数与 Authorization 头，落盘前替换为占位符。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean = _BEARER.sub(r"\1<redacted>", _SECRET_QUERY.sub(r"\1<redacted>", msg))
            if clean != msg:
                record.msg, record.args = clean, None
        except Exception:  # noqa: BLE001  # 日志脱敏不能影响主流程
            return True
        return True


def _private_dir(path: Path) -> None:
    """日志目录收紧到仅属主可进（POSIX）：里面有对话片段与工具输出。"""
    if sys.platform == "win32":
        return
    try:
        if path.is_dir() and (path.stat().st_mode & 0o077):
            path.chmod(0o700)
    except OSError:
        pass


def setup_logging(level: int = logging.INFO) -> logging.Handler:
    """配置 root 与 uvicorn logger 输出到滚动文件 + 控制台。幂等（重复调用不叠加 handler）。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _private_dir(LOG_DIR)
    fmt = logging.Formatter(_FORMAT)

    root = logging.getLogger()
    root.setLevel(level)
    # 清掉旧的同名 handler，保证幂等
    for h in [h for h in root.handlers if getattr(h, "_jarvis_file", False)]:
        root.removeHandler(h)

    redactor = SecretRedactor()
    file_h = TimedRotatingFileHandler(LOG_DIR / "gateway.log", when="midnight",
                                      backupCount=14, encoding="utf-8")
    file_h.setFormatter(fmt)
    file_h.addFilter(redactor)
    file_h._jarvis_file = True  # type: ignore[attr-defined]
    root.addHandler(file_h)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(redactor)
    console._jarvis_file = True  # type: ignore[attr-defined]
    root.addHandler(console)

    # uvicorn 各 logger 走 root（uvicorn.run(log_config=None) 时不自行配置）
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "jarvis"):
        lg = logging.getLogger(name)
        lg.propagate = True
        for h in list(lg.handlers):
            lg.removeHandler(h)
    return file_h
