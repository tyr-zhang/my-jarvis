"""工作区会话上下文：规模估算、清除与压缩（LLM 摘要替换历史）。

上下文 = Agents SDK 会话历史（agent_sessions.db），即模型跨轮记忆——
不含系统提示词与工具 schema。token 为启发式估算（CJK ≈ 1 tok/字，
其余 ≈ 4 字符/tok），仅供量级参考；压缩把全部历史换成一条摘要条目
（细节有损，与 Claude Code 的 /compact 同语义）。
"""
from __future__ import annotations

import collections
import inspect
import json
import logging
import re
import sqlite3

log = logging.getLogger(__name__)

AUTO_COMPACT_DEFAULT_TOKENS = 50_000
CONTEXT_WINDOW_DEFAULT_TOKENS = 200_000

_CJK_RE = re.compile(r"[一-鿿]")


def estimate_tokens(text: str) -> int:
    """启发式 token 估算：CJK 逐字计 1，其余字符 4 个计 1。"""
    cjk = len(_CJK_RE.findall(text))
    return cjk + (len(text) - cjk + 3) // 4


def _stats_of(items: list) -> dict:
    """会话条目 → 规模统计（按模型可见的序列化文本估算）。"""
    chars = 0
    tokens = 0
    for it in items:
        text = it if isinstance(it, str) else json.dumps(it, ensure_ascii=False)
        chars += len(text)
        tokens += estimate_tokens(text)
    return {"items": len(items), "chars": chars, "tokens": tokens}


# ── 全量规模（工作区列表展示）──

_USAGE_CACHE: dict[str, tuple] = {}   # sid -> ((db, count, max_id), stats)


def sessions_usage(db_path: str | None = None) -> dict[str, dict]:
    """agent_sessions.db 全部会话的规模：session_id → {items, chars, tokens}。

    以 (COUNT, MAX(id)) 为缓存键——会话只会追加或清空，键未变即复用上次
    的精确统计，稳态开销只有一条 SQL 聚合。
    """
    from my_jarvis.gateway.session import AGENT_SESSIONS_DB

    db = str(db_path or AGENT_SESSIONS_DB)
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        agg = conn.execute(
            "SELECT session_id, COUNT(*), COALESCE(MAX(id),0) FROM agent_messages"
            " GROUP BY session_id").fetchall()
        conn.close()
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict] = {}
    stale: list[str] = []
    for sid, n, maxid in agg:
        key = (db, n, maxid)
        hit = _USAGE_CACHE.get(sid)
        if hit and hit[0] == key:
            out[sid] = hit[1]
        else:
            stale.append(sid)
    if stale:
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            marks = ",".join("?" * len(stale))
            rows = conn.execute(
                f"SELECT session_id, id, message_data FROM agent_messages"
                f" WHERE session_id IN ({marks})", stale).fetchall()
            conn.close()
        except Exception:  # noqa: BLE001
            return out
        grouped: dict[str, list] = collections.defaultdict(list)
        for sid, maxid, raw in rows:
            grouped[sid].append((maxid, raw))
        for sid, pairs in grouped.items():
            items = []
            for _mid, raw in pairs:
                try:
                    items.append(json.loads(raw))
                except Exception:  # noqa: BLE001
                    items.append(raw)
            st = _stats_of(items)
            key = (db, len(items), max(m for m, _ in pairs))
            _USAGE_CACHE[sid] = (key, st)
            out[sid] = st
    return out


def workspace_context(ws_id: str, db_path: str | None = None) -> dict:
    """单个工作区的上下文规模（无会话 → 全零）。"""
    from my_jarvis.gateway.session import sanitize_session_id

    usage = sessions_usage(db_path)
    return usage.get(sanitize_session_id(ws_id)) or {
        "items": 0, "chars": 0, "tokens": 0}


# ── 会话条目 → 文本（压缩用）──

def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict):
                parts.append(str(p.get("text") or p.get("content") or ""))
        return "\n".join(x for x in parts if x)
    return str(content or "")


def _item_line(item) -> str:
    if not isinstance(item, dict):
        return str(item)[:500]
    role = item.get("role")
    if role and item.get("content") is not None:
        who = {"user": "用户", "assistant": "助手", "system": "系统",
               "developer": "系统"}.get(str(role), str(role))
        return f"{who}: {_content_text(item['content'])}"[:4000]
    if item.get("summary") is not None or item.get("type") == "reasoning":
        parts = item.get("summary") or []
        text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict))
        return f"[思考] {text[:200]}" if text.strip() else ""
    if item.get("arguments") is not None or item.get("type") == "function_call":
        name = item.get("name") or "?"
        return f"[工具调用 {name}] {str(item.get('arguments'))[:300]}"
    if item.get("call_id") is not None and "output" in item:
        return f"[工具输出] {str(item.get('output'))[:500]}"
    return ""


async def _maybe_await(result):
    """SDK 会话方法在不同版本有同步/异步两种形态——统一适配。"""
    if inspect.iscoroutine(result):
        return await result
    return result


async def _get_items(session) -> list:
    return list(await _maybe_await(session.get_items()) or [])


async def session_stats(session) -> dict:
    return _stats_of(await _get_items(session))


# ── 压缩 ──

_COMPACT_PROMPT = (
    "下面是同一个工作区里此前对话的完整记录。请把它压缩成一份高密度摘要"
    "（用与用户相同的语言，不超过 800 字），必须保留：\n"
    "1. 用户的目标、偏好与约束；\n"
    "2. 已做出的决定与结论；\n"
    "3. 关键事实、数字、文件路径、id、命令；\n"
    "4. 未完成的事项与下一步。\n"
    "直接输出摘要正文，不要任何前后缀。\n\n"
    "―――― 对话记录 ――――\n"
)


async def _summarize_llm(prompt: str) -> str:
    """摘要 LLM 调用（light 路由；与快捷指令 AI 修复同一接入）。"""
    from my_jarvis.agent.core import _client_for, _resolve_route

    try:
        name, base_url, api_key, _, _env = _resolve_route("light")
        if not api_key:
            raise RuntimeError("未找到 API key（环境变量与钥匙串均无）")
        client = _client_for(base_url, api_key)
        resp = await client.chat.completions.create(
            model=name, temperature=0.1,
            messages=[{"role": "user", "content": prompt}])
    except RuntimeError:
        raise
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"LLM 调用失败：{str(e)[:200]}")
    return (resp.choices[0].message.content or "").strip()


def _summary_item(summary: str) -> dict:
    return {"role": "user", "content": [
        {"type": "input_text",
         "text": "【前情摘要】以下是对此前对话的压缩记忆，细节可能有损，"
                 "请在此基础上继续：\n" + summary}]}


async def compact_session(session) -> dict:
    """压缩：全部历史 → LLM 摘要一条（clear + 单条摘要消息）。

    空/极短会话直接原样返回不做调用；摘要失败抛 RuntimeError（调用方决定
    降级或报错），会话内容不受影响。
    """
    items = await _get_items(session)
    before = _stats_of(items)
    if len(items) <= 1:
        return {"ok": True, "before": before, "after": before,
                "summary_len": 0, "summary": "", "skipped": True}
    transcript = "\n".join(x for x in (_item_line(i) for i in items) if x)
    result = _summarize_llm(_COMPACT_PROMPT + transcript[:120_000])
    if inspect.iscoroutine(result):
        result = await result
    summary = str(result or "").strip()
    if not summary:
        raise RuntimeError("压缩摘要为空")
    await _maybe_await(session.clear_session())
    await _maybe_await(session.add_items([_summary_item(summary)]))
    after = await session_stats(session)
    return {"ok": True, "before": before, "after": after,
            "summary_len": len(summary), "summary": summary}


# ── 自动压缩 ──

def context_window_tokens() -> int:
    """参考上下文窗口（config agent.context_window_tokens，缺省 20 万 tok）。

    仅作「已用百分比」的展示基准——实际窗口随所配模型不同，可按需覆盖。
    """
    try:
        import yaml

        from my_jarvis.gateway.paths import CONFIG_DIR
        p = CONFIG_DIR / "jarvis.yaml"
        cfg = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
        return int((cfg.get("agent") or {}).get("context_window_tokens")
                   or CONTEXT_WINDOW_DEFAULT_TOKENS)
    except Exception:  # noqa: BLE001
        return CONTEXT_WINDOW_DEFAULT_TOKENS


def auto_compact_threshold() -> int:
    """config/jarvis.yaml 的 agent.auto_compact_tokens（缺省 5 万 tok）。"""
    try:
        import yaml

        from my_jarvis.gateway.paths import CONFIG_DIR
        p = CONFIG_DIR / "jarvis.yaml"
        cfg = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
        return int((cfg.get("agent") or {}).get("auto_compact_tokens")
                   or AUTO_COMPACT_DEFAULT_TOKENS)
    except Exception:  # noqa: BLE001
        return AUTO_COMPACT_DEFAULT_TOKENS


async def maybe_auto_compact(ws: dict | None, session) -> dict | None:
    """发消息前的钩子：工作区开了 auto_compact 且估算 tokens 超阈值 → 先压缩。

    度量或压缩失败只记日志、未压缩继续（绝不阻断用户消息）。
    """
    if not ws or not ws.get("auto_compact"):
        return None
    try:
        stats = await session_stats(session)
    except Exception:
        log.warning("auto-compact measure failed", exc_info=True)
        return None
    threshold = auto_compact_threshold()
    if stats["tokens"] < threshold:
        return None
    log.info("auto-compact: workspace=%s tokens≈%s ≥ %s",
             ws.get("id"), stats["tokens"], threshold)
    try:
        return await compact_session(session)
    except Exception:
        log.warning("auto-compact failed（未压缩继续）", exc_info=True)
        return None
