"""AI 交互调试日志：debug 模式（system.debug）下记录 OpenAI 报文与 ReAct 推理轨迹。

两份日志（均在 ~/.my-jarvis/logs/，RotatingFile 20MB×3）：
- ai-debug.log：原始报文 JSONL（req/res 含完整 payload、字节数、usage tokens）
- ai-react.log：人类可读的逐步推理轨迹——把每轮请求里的 messages 展开为
  [system] 上下文 / [user] 用户 / [assistant] 💭 Thought + 🔧 Action /
  [tool] 👁 Observation，响应展开为 💭 Thought / 🔧 Action / 💬 Final，
  每轮标注模型、消息数、上下文字符数与 token 用量。

挂载在 httpx event_hooks 上（_client_for 创建 client 时），是否落笔在
**每个请求上**实时判定——debug 开关热切换，已创建的 client 不用重建。
记录失败静默跳过，绝不影响主流程。
"""

from __future__ import annotations

import json
import logging
import time

from my_jarvis.gateway.sysconfig import debug_enabled

log = logging.getLogger("jarvis.ai")
react_log = logging.getLogger("jarvis.react")
_MAX_CHARS = 128_000
_STEP_MAX = 1500
_ROUND = {"n": 0}

_handler: logging.Handler | None = None
_react_handler: logging.Handler | None = None


def _ensure_handlers() -> None:
    global _handler, _react_handler
    if _handler is not None:
        return
    from logging.handlers import RotatingFileHandler

    from my_jarvis.gateway.paths import LOG_DIR

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    for logger, name, attr in (
        (log, "ai-debug.log", "h"),
        (react_log, "ai-react.log", "h2"),
    ):
        h = RotatingFileHandler(
            LOG_DIR / name, maxBytes=20 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        h.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(h)
        logger.propagate = False
        logger.setLevel(logging.INFO)
        if attr == "h":
            _handler = h
        else:
            _react_handler = h


def _clip_payload_strings(obj, limit: int = 1200):
    """递归截断 payload 中的长字符串，保持 JSON 结构合法（不破坏 JSONL）。"""
    if isinstance(obj, str):
        return obj if len(obj) <= limit else obj[:limit] + "…[截断]"
    if isinstance(obj, list):
        return [_clip_payload_strings(x, limit) for x in obj]
    if isinstance(obj, dict):
        return {k: _clip_payload_strings(v, limit) for k, v in obj.items()}
    return obj


def _dump(record: dict) -> None:
    """写一条 JSONL；超长时先在 JSON 内部截断，绝不让半截 JSON 污染日志。"""
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        if len(line) > _MAX_CHARS:
            shrunk = dict(record)
            shrunk["truncated"] = True
            if "payload" in shrunk:
                shrunk["payload"] = _clip_payload_strings(shrunk["payload"])
                line = json.dumps(shrunk, ensure_ascii=False, default=str)
            if len(line) > _MAX_CHARS:
                shrunk.pop("payload", None)
                line = json.dumps(shrunk, ensure_ascii=False, default=str)
        log.info(line)
    except Exception:
        pass


def _react(text: str) -> None:
    try:
        react_log.info(text)
    except Exception:
        pass


def _parse(body: bytes):
    try:
        return json.loads(body)
    except Exception:
        return body.decode(errors="replace")


def _clip(value, limit: int = _STEP_MAX) -> str:
    s = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, default=str)
    )
    return s if len(s) <= limit else s[:limit] + f"…[共{len(s)}字符]"


def _text_of(content) -> str:
    """OpenAI content 可能是字符串，也可能是多模态/思考块列表。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for blk in content:
            if isinstance(blk, dict):
                kind = blk.get("type") or ""
                if kind == "text":
                    parts.append(str(blk.get("text") or ""))
                elif kind in ("thinking", "reasoning"):
                    parts.append(
                        "[thinking] "
                        + str(blk.get("thinking") or blk.get("reasoning") or "")
                    )
                else:
                    parts.append(f"[{kind}] " + _clip(blk, 300))
        return "\n".join(parts)
    return str(content)


def _steps_from_messages(messages: list) -> tuple[list[str], int]:
    """请求 messages → 有序 ReAct 步骤 + 上下文字符总数。"""
    steps: list[str] = []
    total = 0
    for i, m in enumerate(messages):
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "?")
        text = _text_of(m.get("content"))
        total += len(text)
        if role in ("system", "developer"):
            steps.append(f"[{role}/{i}] 上下文 {len(text)} 字符（提示词/清单/记忆）")
        elif role == "user":
            steps.append(f"[user/{i}] 用户: {_clip(text)}")
        elif role == "assistant":
            reasoning = m.get("reasoning_content") or m.get("reasoning")
            if reasoning:
                steps.append(
                    f"[assistant/{i}] 💭 Thought: {_clip(_text_of(reasoning))}"
                )
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") if isinstance(tc, dict) else None
                steps.append(
                    f"[assistant/{i}] 🔧 Action: "
                    f"{fn.get('name') if isinstance(fn, dict) else '?'} "
                    f"({_clip(fn.get('arguments') if isinstance(fn, dict) else '', 800)}) "
                    f"[id={tc.get('id') if isinstance(tc, dict) else ''}]"
                )
            if text:
                steps.append(f"[assistant/{i}] 💬 上轮回复: {_clip(text)}")
        elif role == "tool":
            steps.append(
                f"[tool/{i}] 👁 Observation "
                f"(call_id={m.get('tool_call_id') or ''}): {_clip(text)}"
            )
        else:
            steps.append(f"[{role}/{i}] {_clip(text)}")
    return steps, total


def _steps_from_response(payload: dict) -> list[str]:
    """响应 choice.message → Thought / Action / Final 步骤。"""
    steps: list[str] = []
    try:
        msg = (payload.get("choices") or [{}])[0].get("message") or {}
    except Exception:
        return steps
    reasoning = msg.get("reasoning_content") or msg.get("reasoning")
    if reasoning:
        steps.append("💭 Thought: " + _clip(_text_of(reasoning)))
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        steps.append(
            f"🔧 Action: {fn.get('name')} ({_clip(fn.get('arguments'), 800)}) "
            f"[id={tc.get('id')}]"
        )
    text = _text_of(msg.get("content"))
    if text:
        steps.append(
            ("💬 Final: " if not msg.get("tool_calls") else "💬 回复: ") + _clip(text)
        )
    return steps


async def _on_request(request) -> None:
    if not debug_enabled():
        return
    try:
        _ensure_handlers()
        import uuid

        rid = uuid.uuid4().hex[:12]
        if isinstance(getattr(request, "extensions", None), dict):
            request.extensions["jarvis_debug_rid"] = rid
        body = request.content or b""
        payload = _parse(body)
        meta: dict = {}
        if isinstance(payload, dict):
            msgs = payload.get("messages") or []
            from my_jarvis.tools.context import CURRENT_CTX, CURRENT_SUBAGENT

            meta = {
                "model": payload.get("model"),
                "messages": len(msgs) if isinstance(msgs, list) else None,
                "tools": len(payload.get("tools") or []),
                "stream": bool(payload.get("stream")),
                "rid": rid,
            }
            agent = CURRENT_SUBAGENT.get()
            if agent:
                meta["subagent"] = agent
            ctx = CURRENT_CTX.get()
            session_id = getattr(ctx, "session_id", None) if ctx is not None else None
            if session_id:
                meta["session"] = session_id
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        _dump(
            {
                "ts": ts,
                "kind": "openai-req",
                "rid": rid,
                "endpoint": str(request.url)[:200],
                "req_bytes": len(body),
                **meta,
                "payload": payload,
            }
        )
        if isinstance(payload, dict) and isinstance(payload.get("messages"), list):
            steps, chars = _steps_from_messages(payload["messages"])
            _dump(
                {
                    "ts": ts,
                    "kind": "react-req",
                    **meta,
                    "context_chars": chars,
                    "steps": steps,
                }
            )
            _ROUND["n"] += 1
            _react(
                f"\n{'─' * 72}\nROUND {_ROUND['n']} · {ts} · model={meta.get('model')} "
                f"· 请求 {len(body)}B · messages={meta.get('messages')} "
                f"· 上下文 {chars} 字符 · tools={meta.get('tools')}"
                + (f" · agent={meta['subagent']}" if meta.get("subagent") else "")
            )
            for s in steps:
                _react("  " + s)
    except Exception:
        pass


async def _on_response(response) -> None:
    if not debug_enabled():
        return
    try:
        _ensure_handlers()
        body = await response.aread()
        payload = _parse(body)
        usage = payload.get("usage") if isinstance(payload, dict) else None
        elapsed = (
            int(response.elapsed.total_seconds() * 1000) if response.elapsed else None
        )
        from my_jarvis.tools.context import CURRENT_CTX, CURRENT_SUBAGENT

        agent = CURRENT_SUBAGENT.get()
        attribution = {"subagent": agent} if agent else {}
        req = getattr(response, "request", None)
        rid = (getattr(req, "extensions", None) or {}).get("jarvis_debug_rid")
        if rid:
            attribution["rid"] = rid
        ctx = CURRENT_CTX.get()
        session_id = getattr(ctx, "session_id", None) if ctx is not None else None
        if session_id:
            attribution["session"] = session_id
        _dump(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "kind": "openai-res",
                "endpoint": str(getattr(req, "url", "") if req else "")[:200],
                "status": response.status_code,
                "elapsed_ms": elapsed,
                "res_bytes": len(body),
                "usage": usage,
                "payload": payload,
                **attribution,
            }
        )
        if isinstance(payload, dict):
            steps = _steps_from_response(payload)
            _dump(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "kind": "react-res",
                    "status": response.status_code,
                    "elapsed_ms": elapsed,
                    "usage": usage,
                    "steps": steps,
                    **attribution,
                }
            )
            _react(
                f"  ↳ RESPONSE status={response.status_code} · {elapsed}ms · "
                f"usage={json.dumps(usage, ensure_ascii=False) if usage else '-'}"
            )
            for s in steps:
                _react("    " + s)
    except Exception:
        pass


def event_hooks() -> dict:
    """httpx AsyncClient 的 event_hooks 挂载点（始终挂；落笔按请求实时判定）。"""
    return {"request": [_on_request], "response": [_on_response]}


_CALL_KINDS = ("openai-req", "openai-res")
_REACT_KINDS = ("react-req", "react-res")
_TAIL_BYTES = 2 * 1024 * 1024


def tail_records(path, kinds: set[str], with_payload: bool = False) -> list[dict]:
    """读 JSONL 尾部窗口（2MB）内全部指定 kind 记录（时间正序；坏行跳过）。

    每条记录带 `id`（原始行的 SHA1 前 12 位——同一行重读必然同值，详情接口
    据此定位单条完整报文，不依赖 ts 唯一性）。with_payload=False 时剥掉
    payload（单条上限 128KB，进列表前必须剥）。
    """
    import hashlib

    from my_jarvis.gateway.paths import LOG_DIR

    p = LOG_DIR / path
    if not p.is_file():
        return []
    size = p.stat().st_size
    out: list[dict] = []
    with p.open("rb") as f:
        if size > _TAIL_BYTES:
            f.seek(size - _TAIL_BYTES)
            f.readline()
        for raw in f:
            try:
                rec = json.loads(raw)
            except Exception:
                continue
            if not (isinstance(rec, dict) and rec.get("kind") in kinds):
                continue
            rec["id"] = hashlib.sha1(raw).hexdigest()[:12]
            if not with_payload:
                rec.pop("payload", None)
            out.append(rec)
    return out


_tail_records = tail_records  # 兼容旧内部调用


def recent_calls(limit: int = 150, session: str | None = None) -> list[dict]:
    """模型调用记录（请求/响应各一条；payload 剥掉，详情走 call_detail 按 id 取）。

    session 给定则只取该会话（web 工作区对话 = workspace id）的记录，
    过滤在 limit 截取之前做，避免截掉后滤空。
    """
    out = tail_records("ai-debug.log", set(_CALL_KINDS))
    if session:
        out = [rec for rec in out if rec.get("session") == session]
    return out[-limit:] if limit > 0 else out


def recent_react(limit: int = 60, session: str | None = None) -> list[dict]:
    """ReAct 轨迹记录：每轮请求的步骤展开 + 响应摘要（「推理过程」视图）。"""
    out = tail_records("ai-debug.log", set(_REACT_KINDS))
    if session:
        out = [rec for rec in out if rec.get("session") == session]
    return out[-limit:] if limit > 0 else out


def call_detail(record_id: str) -> dict | None:
    """按 id 取单条完整记录（含 payload——「详情」渲染真实的 messages/tools）。

    记录必须仍在尾部窗口内（日志轮转后旧记录取不到 → None）。
    """
    for rec in tail_records(
        "ai-debug.log", set(_CALL_KINDS) | set(_REACT_KINDS), with_payload=True
    ):
        if rec.get("id") == record_id:
            return rec
    return None
