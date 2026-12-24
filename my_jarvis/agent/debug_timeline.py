"""工作区会话调试：把真实 AI 调用日志还原成上下文窗口时间线。

数据完全来自 `ai-debug.log`（debug 模式下 httpx event_hooks 记录的真实
OpenAI 请求/响应），不构造模拟会话：
- 请求里的 `messages` 逐轮对比公共前缀，增量部分拆成语义事件（系统提示词、
  记忆、技能、您的消息、思考、工具调用、工具结果、回复……）；
- 响应里的 `usage.prompt_tokens` 是该轮上下文总量的 API 实测值；
- 子代理（subagent）拥有独立上下文窗口，按 lane 分开统计，绝不混加；
- 压缩/清空/日志截断等基线重置单独标注，避免把动态系统提示词误判成压缩。

token 说明：单块成本用 `context.estimate_tokens` 估算（CJK 1 tok/字，
其余 4 字符/tok），轮次总量优先用 API 实测 `prompt_tokens`。
"""

from __future__ import annotations

import json
from collections import defaultdict

from my_jarvis.agent.aidebug import _text_of, tail_records
from my_jarvis.agent.context import (
    CONTEXT_WINDOW_DEFAULT_TOKENS,
    auto_compact_threshold,
    estimate_tokens,
)

_PREVIEW_MAX = 500
_LABEL_MAX = 72
_COMPACT_MARKER = "【前情摘要】"
_KINDS = {"openai-req", "openai-res"}


def _clip(text: str, limit: int = _PREVIEW_MAX) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "…"


def _canon(msg) -> str:
    return json.dumps(msg, sort_keys=True, ensure_ascii=False, default=str)


def _first_line(text: str, fallback: str) -> str:
    for line in str(text or "").splitlines():
        s = line.strip().lstrip("#-• ")
        if s:
            return _clip(s, _LABEL_MAX)
    return fallback


def _classify_system(text: str) -> tuple[str, str]:
    """按内容特征细分自动加载块；无法确认时归为 system。"""
    low = text.lower()
    if "memory.md" in low or "自动记忆" in text or "auto memory" in low:
        return "memory", "自动记忆"
    if (
        "skill.md" in low
        or "技能描述" in text
        or "skill 描述" in low
        or "available skills" in low
    ):
        return "skills", "技能清单"
    if "claude.md" in low or "项目笔记" in text or "规则" in text:
        return "rules", "项目约定与规则"
    return "system", "系统提示词与上下文"


def _split_weighted(est: int, parts: list[tuple[int, dict]]) -> list[dict]:
    """把一条消息的总估算 token 按各语义片段的字符权重分摊，避免重复计数。"""
    total_w = sum(w for w, _ in parts) or 1
    out: list[dict] = []
    assigned = 0
    for idx, (w, item) in enumerate(parts):
        share = est if idx == len(parts) - 1 else round(est * w / total_w)
        share = max(0, share - assigned) if idx == len(parts) - 1 else share
        assigned += share
        item["est_tokens"] = max(0, share)
        out.append(item)
    return out


class _LaneState:
    def __init__(self) -> None:
        self.prev_msgs: list[str] | None = None
        self.active: list[str] = []
        self.call_names: dict[str, str] = {}
        self.tools_sig: str | None = None
        self.seq: int = 0


def _pair_rounds(recs: list[dict]) -> list[tuple[dict | None, dict | None, int]]:
    """按 lane 的 rid 配对 req/res（老记录无 rid 时退化到 FIFO），保持文件顺序。"""
    pending: dict[tuple, list[tuple[int, dict]]] = defaultdict(list)
    paired: dict[int, tuple[dict | None, dict | None, int]] = {}
    for seq, rec in enumerate(recs):
        key = (rec.get("session"), rec.get("subagent"))
        if rec.get("kind") == "openai-req":
            pending[key].append((seq, rec))
        elif rec.get("kind") == "openai-res":
            rid = rec.get("rid")
            q = pending[key]
            idx = (
                next(
                    (i for i, (_, r) in enumerate(q) if rid and r.get("rid") == rid),
                    None,
                )
                if rid
                else None
            )
            if idx is None:
                idx = 0 if q else None
            req_seq, req = q.pop(idx) if idx is not None else (None, None)
            paired[req_seq if req_seq is not None else seq] = (req, rec, seq)
    for q in pending.values():
        for req_seq, req in q:
            paired[req_seq] = (req, None, req_seq)
    return [paired[k] for k in sorted(paired)]


def _new_events(
    messages: list,
    start: int,
    canonical: list[str],
    state: _LaneState,
    lane: str,
    subagent: str | None,
    round_idx: int,
    req: dict,
    counter: list[int],
) -> list[dict]:
    def make(
        category: str,
        visibility: str,
        label: str,
        preview: str,
        est: int,
        kind: str = "delta",
    ) -> dict:
        counter[0] += 1
        return {
            "id": f"{lane}:e{counter[0]}",
            "round": round_idx,
            "lane": lane,
            "subagent": subagent,
            "ts": req.get("ts"),
            "model": req.get("model"),
            "request_id": req.get("id"),
            "category": category,
            "visibility": visibility,
            "label": label,
            "preview": _clip(preview),
            "est_tokens": max(0, int(est)),
            "kind": kind,
        }

    out: list[dict] = []
    for i in range(start, len(messages)):
        m = messages[i]
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "?")
        text = _text_of(m.get("content"))
        est = estimate_tokens(canonical[i])
        preview = text.strip() or _clip(canonical[i], _PREVIEW_MAX)

        if role in ("system", "developer"):
            cat, label = _classify_system(text)
            out.append(make(cat, "hidden", _first_line(text, label), preview, est))
            continue

        if role == "user":
            cat = "summary" if _COMPACT_MARKER in text else "you"
            label = "对话摘要（压缩后）" if cat == "summary" else "您的消息"
            out.append(
                make(cat, "hidden" if cat == "summary" else "full", label, preview, est)
            )
            continue

        if role == "assistant":
            parts: list[tuple[int, dict]] = []
            reasoning = m.get("reasoning_content") or m.get("reasoning")
            if reasoning:
                rtext = _text_of(reasoning)
                parts.append(
                    (len(rtext), make("thinking", "hidden", "💭 思考", rtext, 0))
                )
            for tc in m.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                name = str(fn.get("name") or "?")
                args = str(fn.get("arguments") or "")
                if tc.get("id"):
                    state.call_names[str(tc["id"])] = name
                parts.append(
                    (
                        len(args) + len(name),
                        make("action", "brief", "🔧 " + name, args, 0),
                    )
                )
            if text.strip():
                parts.append((len(text), make("claude", "full", "💬 回复", text, 0)))
            out.extend(
                _split_weighted(est, parts)
                if parts
                else [make("claude", "full", "💬 回复", preview, est)]
            )
            continue

        if role == "tool":
            name = state.call_names.get(str(m.get("tool_call_id") or ""), "工具结果")
            out.append(make("output", "brief", "👁 " + name, text, est))
            continue

        out.append(make("output", "brief", f"[{role}]", preview, est))
    return out


def context_timeline(session: str | None = None) -> dict:
    """把当前会话的真实调试日志转成上下文窗口时间线。

    返回 `{session, context_limit, auto_compact_threshold, rounds, events, lanes, source}`。
    空日志返回空 rounds/events，由前端给出开启调试的引导。
    """
    recs = tail_records("ai-debug.log", _KINDS, with_payload=True)
    if session:
        recs = [r for r in recs if r.get("session") == session]
    raw = _pair_rounds(recs)

    lanes: dict[str, _LaneState] = {}
    events: list[dict] = []
    event_by_id: dict[str, dict] = {}
    rounds: list[dict] = []
    counters: dict[str, list[int]] = defaultdict(lambda: [0])

    for idx, (req, res, _res_seq) in enumerate(raw, 1):
        if req is None:
            continue
        subagent = req.get("subagent")
        lane = str(subagent) if subagent else "main"
        state = lanes.setdefault(lane, _LaneState())
        payload = req.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        messages = payload.get("messages")
        if not isinstance(messages, list):
            messages = []
        tools = payload.get("tools")
        if not isinstance(tools, list):
            tools = []
        canonical = [_canon(m) for m in messages]
        truncated = bool(req.get("truncated")) or "_truncated" in payload
        tools_sig = _canon(tools)

        usage = (res or {}).get("usage")
        usage = usage if isinstance(usage, dict) else {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")
        usage_source = "api" if isinstance(prompt_tokens, int) else "estimated"

        new_events: list[dict] = []
        reset = None
        if truncated:
            reset = "gap"
            new_events.append(
                {
                    "id": f"{lane}:e{counters[lane][0] + 1}",
                    "round": idx,
                    "lane": lane,
                    "subagent": subagent,
                    "ts": req.get("ts"),
                    "model": req.get("model"),
                    "request_id": req.get("id"),
                    "category": "gap",
                    "visibility": "hidden",
                    "label": "日志截断，本轮报文不完整",
                    "preview": "该请求超过单条日志上限，已保留结构但截断内容；此处不作为上下文压缩。",
                    "est_tokens": 0,
                    "kind": "gap",
                }
            )
            counters[lane][0] += 1
            state.active = [new_events[0]["id"]]
            state.prev_msgs = None
            state.tools_sig = tools_sig
        elif state.prev_msgs is None:
            new_events = _new_events(
                messages, 0, canonical, state, lane, subagent, idx, req, counters[lane]
            )
            if tools_sig != state.tools_sig:
                new_events.append(
                    _make_tools_event(
                        tools, tools_sig, lane, subagent, idx, req, counters[lane]
                    )
                )
            state.active = [e["id"] for e in new_events]
            state.prev_msgs = canonical
            state.tools_sig = tools_sig
        else:
            prev = state.prev_msgs
            common = 0
            while (
                common < min(len(prev), len(canonical))
                and prev[common] == canonical[common]
            ):
                common += 1
            has_summary = any(
                _COMPACT_MARKER in _text_of(m.get("content")) for m in messages
            )
            if common == len(prev):
                # 纯追加：增量消息是本轮新进入上下文的内容
                new_events = _new_events(
                    messages,
                    common,
                    canonical,
                    state,
                    lane,
                    subagent,
                    idx,
                    req,
                    counters[lane],
                )
                active = state.active + [e["id"] for e in new_events]
                state.prev_msgs = canonical
            elif (
                len(canonical) == len(prev)
                and canonical[0] != prev[0]
                and canonical[1:] == prev[1:]
            ):
                # 动态系统提示词更新（记忆/技能/时间变化），历史消息未变
                reset = "system-update"
                sys_ev = _new_events(
                    messages,
                    0,
                    canonical,
                    state,
                    lane,
                    subagent,
                    idx,
                    req,
                    counters[lane],
                )[0]
                sys_ev["label"] = "系统提示词更新"
                sys_ev["kind"] = "system-update"
                active = [sys_ev["id"]] + state.active[1:]
                new_events = [sys_ev]
                state.prev_msgs = canonical
                state.active = active
            else:
                if has_summary and len(canonical) < len(prev):
                    reset = "compact"
                    label = "上下文压缩"
                    preview = (
                        "历史对话被结构化摘要替换，启动内容与近期 skill 重新加载。"
                    )
                elif len(canonical) < len(prev) or (
                    len(canonical) <= 2 and len(prev) >= 2 and not has_summary
                ):
                    reset = "clear"
                    label = "上下文清空"
                    preview = "历史对话被清空，仅保留启动加载内容。"
                else:
                    reset = "gap"
                    label = "日志不连续"
                    preview = (
                        "中间部分请求缺失或已被轮转，以下为本轮重新观察到的上下文。"
                    )
                counters[lane][0] += 1
                new_events.append(
                    {
                        "id": f"{lane}:e{counters[lane][0]}",
                        "round": idx,
                        "lane": lane,
                        "subagent": subagent,
                        "ts": req.get("ts"),
                        "model": req.get("model"),
                        "request_id": req.get("id"),
                        "category": "compact" if reset == "compact" else "gap",
                        "visibility": "brief" if reset == "compact" else "hidden",
                        "label": label,
                        "preview": preview,
                        "est_tokens": 0,
                        "kind": reset,
                    }
                )
                new_events.extend(
                    _new_events(
                        messages,
                        0,
                        canonical,
                        state,
                        lane,
                        subagent,
                        idx,
                        req,
                        counters[lane],
                    )
                )
                active = [e["id"] for e in new_events]
                state.prev_msgs = canonical
                state.active = active

            if tools_sig != state.tools_sig:
                te = _make_tools_event(
                    tools, tools_sig, lane, subagent, idx, req, counters[lane]
                )
                new_events.append(te)
                active = active + [te["id"]]
            state.active = active
            state.tools_sig = tools_sig

        events.extend(new_events)
        event_by_id.update({e["id"]: e for e in new_events})
        active_ids = state.active
        est_total = sum(
            event_by_id[eid]["est_tokens"] for eid in active_ids if eid in event_by_id
        )
        rounds.append(
            {
                "index": idx,
                "lane": lane,
                "subagent": subagent,
                "ts": req.get("ts"),
                "model": req.get("model"),
                "request_id": req.get("id"),
                "status": (res or {}).get("status"),
                "elapsed_ms": (res or {}).get("elapsed_ms"),
                "prompt_tokens": prompt_tokens
                if isinstance(prompt_tokens, int)
                else None,
                "completion_tokens": completion_tokens
                if isinstance(completion_tokens, int)
                else None,
                "total_tokens": total_tokens if isinstance(total_tokens, int) else None,
                "usage_source": usage_source,
                "messages": len(messages),
                "tools": len(tools),
                "new_events": [e["id"] for e in new_events],
                "active_event_ids": active_ids,
                "estimated_total": est_total,
                "reset": reset,
                "truncated": truncated,
            }
        )

    lane_info = []
    for lane in lanes:
        lrounds = [r for r in rounds if r["lane"] == lane]
        lane_info.append(
            {
                "name": lane,
                "label": "主上下文" if lane == "main" else f"子代理 · {lane}",
                "rounds": len(lrounds),
                "max_tokens": max(
                    (r["prompt_tokens"] or r["estimated_total"] for r in lrounds),
                    default=0,
                ),
            }
        )
    return {
        "session": session or "",
        "context_limit": CONTEXT_WINDOW_DEFAULT_TOKENS,
        "auto_compact_threshold": auto_compact_threshold(),
        "rounds": rounds,
        "events": events,
        "lanes": lane_info,
        "source": "real",
    }


def _make_tools_event(
    tools: list,
    sig: str,
    lane: str,
    subagent: str | None,
    round_idx: int,
    req: dict,
    counter: list[int],
) -> dict:
    counter[0] += 1
    return {
        "id": f"{lane}:e{counter[0]}",
        "round": round_idx,
        "lane": lane,
        "subagent": subagent,
        "ts": req.get("ts"),
        "model": req.get("model"),
        "request_id": req.get("id"),
        "category": "tools",
        "visibility": "hidden",
        "label": f"工具定义（{len(tools)} 个）",
        "preview": "工具名称与参数 schema 一次性注入系统侧；您在工作区看不到这段内容。",
        "est_tokens": estimate_tokens(sig),
        "kind": "tools",
    }
