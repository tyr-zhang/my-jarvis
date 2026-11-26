"""结构化文件日志：~/.my-jarvis/logs/gateway.log，按天滚动保留 14 天。"""
from __future__ import annotations
import logging
from logging.handlers import TimedRotatingFileHandler

from my_jarvis.gateway.paths import LOG_DIR

_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"


def setup_logging(level: int = logging.INFO) -> logging.Handler:
    """配置 root 与 uvicorn logger 输出到滚动文件 + 控制台。幂等（重复调用不叠加 handler）。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(_FORMAT)

    root = logging.getLogger()
    root.setLevel(level)
    # 清掉旧的同名 handler，保证幂等
    for h in [h for h in root.handlers if getattr(h, "_jarvis_file", False)]:
        root.removeHandler(h)

    file_h = TimedRotatingFileHandler(LOG_DIR / "gateway.log", when="midnight",
                                      backupCount=14, encoding="utf-8")
    file_h.setFormatter(fmt)
    file_h._jarvis_file = True  # type: ignore[attr-defined]
    root.addHandler(file_h)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console._jarvis_file = True  # type: ignore[attr-defined]
    root.addHandler(console)

    # uvicorn 各 logger 走 root（uvicorn.run(log_config=None) 时不自行配置）
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "jarvis"):
        lg = logging.getLogger(name)
        lg.propagate = True
        for h in list(lg.handlers):
            lg.removeHandler(h)
    return file_h
