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
COMPACT_MAX_MEMORY_ITEMS = 8
COMPACT_MAX_MEMORY_VALUE = 1000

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

_SPLIT_PROMPT = (
    "你是会话压缩器。下面是同一个工作区里此前对话的完整记录。请按规则把它分成"
    "两部分——一部分存入长期记忆（跨会话仍有效），一部分带入下一轮对话（紧接当前"
    "话题），其余丢弃。用与用户相同的语言，只输出一个 JSON 对象（不要 markdown "
    "代码块、不要任何前后缀）：\n"
    '{"memory": [{"scope": "workspace" | "global", "key": "稳定短键", '
    '"value": "内容", "category": "可选分类"}], "carry": "带入下轮的连续状态", '
    '"dropped_note": "一句话说明丢弃了什么"}\n\n'
    "【存入 memory 的规则】——稳定、跨会话仍有价值的事实，符合任一即存：\n"
    "1. 用户明确要求记住的偏好与约定；\n"
    "2. 项目背景、约束、已确认的决定与结论；\n"
    "3. 关键资源：文件路径、URL、系统/服务名、有意义的 id、常用命令；\n"
    "4. 用户的身份信息与称谓偏好（scope 用 global）。\n"
    "key 用稳定短键（推荐 pref/<主题>、path/<用途>、<项目>-<约定>），同键覆盖旧值；"
    "全部 ≤ 8 条、每条 value ≤ 300 字；宁缺毋滥——拿不准是否长期有用的放进 carry。\n\n"
    "【带入 carry 的规则】——紧接当前话题所需的连续性（≤ 600 字，要点列表）：\n"
    "1. 未完成事项与下一步；\n"
    "2. 正在处理的任务状态（刚生成的文件、刚跑的结果、等待中的确认）；\n"
    "3. 对话焦点与用户最新意图；\n"
    "4. 上轮关键结论的必要引用（细节数值可写进 memory 后在 carry 里引用其 key）。\n\n"
    "【丢弃】——工具原始输出、思考过程、寒暄、重复内容、已被后续修正的旧信息。\n\n"
    "―――― 对话记录 ――――\n"
)


async def _summarize_llm(prompt: str) -> str:
    """压缩分流 LLM 调用（light 路由；与快捷指令 AI 修复同一接入）。"""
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


def _strip_fences(raw: str) -> str:
    return re.sub(r"^```[\w]*\n?|\n?```$", "", raw.strip())


def _parse_split(raw: str) -> dict:
    """解析 LLM 的分流输出；不合法即抛错（调用方保证会话原样保留）。"""
    try:
        d = json.loads(_strip_fences(str(raw or "")))
    except json.JSONDecodeError as e:
        raise RuntimeError(f"压缩输出不是合法 JSON：{e}") from None
    if not isinstance(d, dict):
        raise RuntimeError("压缩输出须为 JSON 对象")  # noqa: TRY004 — 运行期数据问题，端点按结构化 error 处理
    return d


def _clean_memory_entries(raw_items, workspace_id: str) -> list[dict]:
    """分流结果的记忆条目清洗：裁条数/长度、丢坏行、兜底作用域。"""
    from my_jarvis.tools.memory import MAX_KEY_LEN

    out: list[dict] = []
    for it in (raw_items or [])[:COMPACT_MAX_MEMORY_ITEMS]:
        if not isinstance(it, dict):
            continue
        scope = str(it.get("scope") or "workspace")
        if scope not in ("global", "workspace"):
            continue
        key = str(it.get("key") or "").strip()
        value = str(it.get("value") or "").strip()
        if not key or len(key) > MAX_KEY_LEN:
            continue
        value = value[:COMPACT_MAX_MEMORY_VALUE]
        if scope == "workspace" and not workspace_id:
            scope = "global"          # 无工作区上下文时兜底为全局
        category = str(it.get("category") or "")[:40]
        out.append({"scope": scope, "key": key, "value": value,
                    "category": category})
    return out


def _carry_item(carry: str, saved: list[dict]) -> dict:
    text = ("【前情摘要】以下是对此前对话的压缩记忆，细节可能有损，"
            "请在此基础上继续：\n" + carry)
    if saved:
        keys = "、".join(m["key"] for m in saved)
        text += (f"\n（另已把 {len(saved)} 条长期要点写入记忆：{keys}；"
                 "细节可能省略，需要时用 search_memory 检索）")
    return {"role": "user", "content": [{"type": "input_text", "text": text}]}


async def compact_session(
    session, *, store=None, workspace_id: str = "", keep_recent: int = 0
) -> dict:
    """压缩（双目的地分流 + 可选滑动窗口保留最近条目）：LLM 按规则把历史拆成——

    - memory：稳定事实 → store.upsert_memory（upsert 幂等，写库失败逐条跳过
      不阻断）；workspace 作用域随工作区注入，global 全局生效；
    - carry：连续状态 → clear 后以摘要消息替换被压缩的历史（有损）；
    - keep_recent > 0 且总条目 > keep_recent + 2 时，保留最近 keep_recent 条原始
      交互不压缩，避免自动压缩后立刻遗忘刚操作的文件和上下文。

    顺序保证：先拿 LLM 结果、先写记忆，最后才清空会话——任何一步失败抛
    RuntimeError，会话内容不受影响。空/极短会话直接短路（skipped）。
    """
    items = await _get_items(session)
    before = _stats_of(items)
    if len(items) <= 1:
        return {"ok": True, "before": before, "after": before,
                "summary": "", "memory_saved": [], "skipped": True}
    if keep_recent > 0 and len(items) > keep_recent + 2:
        to_summarize = items[:-keep_recent]
        tail_items = items[-keep_recent:]
    else:
        to_summarize = items
        tail_items = []
    transcript = "\n".join(x for x in (_item_line(i) for i in to_summarize) if x)
    result = _summarize_llm(_SPLIT_PROMPT + transcript[:120_000])
    if inspect.iscoroutine(result):
        result = await result
    parsed = _parse_split(result)
    carry = str(parsed.get("carry") or "").strip()
    if not carry:
        raise RuntimeError("压缩结果缺少 carry（下轮连续状态），会话未改动")
    memory_items = _clean_memory_entries(parsed.get("memory"), workspace_id)
    saved: list[dict] = []
    if store is not None:
        for m in memory_items:
            try:
                store.upsert_memory(
                    key=m["key"], value=m["value"], scope=m["scope"],
                    workspace_id=workspace_id if m["scope"] == "workspace" else "",
                    category=m["category"],
                    created_from=f"compact:{workspace_id or 'session'}")
                saved.append({"scope": m["scope"], "key": m["key"]})
            except Exception as e:  # noqa: BLE001
                log.warning("compact: memory upsert %s failed: %s", m["key"], e)
    await _maybe_await(session.clear_session())
    await _maybe_await(session.add_items([_carry_item(carry, saved), *tail_items]))
    after = await session_stats(session)
    return {"ok": True, "before": before, "after": after,
            "summary": carry, "memory_saved": saved, "kept_recent": len(tail_items)}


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


async def maybe_auto_compact(ws: dict | None, session,
                              store=None) -> dict | None:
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
        return await compact_session(
            session, store=store,
            workspace_id=str((ws or {}).get("id") or ""),
            keep_recent=6)
    except Exception:
        log.warning("auto-compact failed（未压缩继续）", exc_info=True)
        return None
