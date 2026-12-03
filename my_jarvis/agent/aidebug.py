"""AI 交互调试日志：debug 模式（system.debug）下记录 OpenAI 报文往返。

写入 ~/.my-jarvis/logs/ai-debug.log（JSONL，RotatingFile 20MB×3），每条记录：
- req：endpoint、model、请求字节数、消息/工具数、完整请求 JSON
- res：状态码、耗时、响应字节数、usage（prompt/completion/total tokens——
  上下文大小一目了然）、完整响应 JSON

挂在 httpx 的 event_hooks 上：客户端在 _client_for 创建时即挂载，
是否落笔在**每个请求上**实时判定——debug 开关热切换，已创建的 client 不用重建。
记录失败静默跳过，绝不影响主流程。
"""
from __future__ import annotations
import json
import logging
import time

from my_jarvis.gateway.sysconfig import debug_enabled

log = logging.getLogger("jarvis.ai")
_MAX_CHARS = 128_000   # 单条记录截断上限（payload 可含完整上下文，必须给足）

_handler: logging.Handler | None = None


def _ensure_handler() -> None:
    global _handler
    if _handler is not None:
        return
    from logging.handlers import RotatingFileHandler
    from my_jarvis.gateway.paths import LOG_DIR
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(LOG_DIR / "ai-debug.log", maxBytes=20 * 1024 * 1024,
                            backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(h)
    log.propagate = False
    log.setLevel(logging.INFO)
    _handler = h


def _dump(record: dict) -> None:
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        if len(line) > _MAX_CHARS:
            line = line[:_MAX_CHARS] + '…[截断]'
        log.info(line)
    except Exception:  # noqa: BLE001
        pass


def _parse(body: bytes):
    try:
        return json.loads(body)
    except Exception:  # noqa: BLE001
        return body.decode(errors="replace")


async def _on_request(request) -> None:
    if not debug_enabled():
        return
    try:
        _ensure_handler()
        body = request.content or b""
        payload = _parse(body)
        meta: dict = {}
        if isinstance(payload, dict):
            msgs = payload.get("messages") or []
            meta = {"model": payload.get("model"),
                    "messages": len(msgs) if isinstance(msgs, list) else None,
                    "tools": len(payload.get("tools") or []),
                    "stream": bool(payload.get("stream"))}
        _dump({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "kind": "openai-req", "endpoint": str(request.url)[:200],
               "req_bytes": len(body), **meta, "payload": payload})
    except Exception:  # noqa: BLE001
        pass


async def _on_response(response) -> None:
    if not debug_enabled():
        return
    try:
        _ensure_handler()
        body = await response.aread()
        payload = _parse(body)
        usage = payload.get("usage") if isinstance(payload, dict) else None
        _dump({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "kind": "openai-res",
               "endpoint": str(getattr(response, "request", None)
                                 and response.request.url or "")[:200],
               "status": response.status_code,
               "elapsed_ms": int(response.elapsed.total_seconds() * 1000)
               if response.elapsed else None,
               "res_bytes": len(body), "usage": usage,
               "payload": payload})
    except Exception:  # noqa: BLE001
        pass


def event_hooks() -> dict:
    """httpx AsyncClient 的 event_hooks 挂载点（始终挂；落笔按请求实时判定）。"""
    return {"request": [_on_request], "response": [_on_response]}
