"""上下文窗口时间线前端：纯渲染函数与 i18n 完整性（node vm harness）。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEBUI = ROOT / "my_jarvis" / "webui"


def _run_node(harness: str, *paths: Path) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    result = subprocess.run(
        [node, "-e", harness, *(str(p) for p in paths)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


DEMO_DATA = {
    "session": "ws-1",
    "context_limit": 200000,
    "auto_compact_threshold": 50000,
    "source": "real",
    "lanes": [{"name": "main", "label": "主上下文", "rounds": 2, "max_tokens": 1200}],
    "events": [
        {
            "id": "main:e1",
            "round": 1,
            "lane": "main",
            "subagent": None,
            "ts": "2026-12-24T10:00:00",
            "model": "m1",
            "request_id": "req1",
            "category": "system",
            "visibility": "hidden",
            "label": "系统提示词与上下文",
            "preview": "secret rules",
            "est_tokens": 100,
            "kind": "delta",
        },
        {
            "id": "main:e2",
            "round": 1,
            "lane": "main",
            "subagent": None,
            "ts": "2026-12-24T10:00:00",
            "model": "m1",
            "request_id": "req1",
            "category": "you",
            "visibility": "full",
            "label": "您的消息",
            "preview": "<script>alert(1)</script>",
            "est_tokens": 100,
            "kind": "delta",
        },
        {
            "id": "main:e3",
            "round": 2,
            "lane": "main",
            "subagent": None,
            "ts": "2026-12-24T10:00:01",
            "model": "m1",
            "request_id": "req2",
            "category": "output",
            "visibility": "brief",
            "label": "👁 run_command",
            "preview": "disk 100%",
            "est_tokens": 200,
            "kind": "delta",
        },
    ],
    "rounds": [
        {
            "index": 1,
            "lane": "main",
            "subagent": None,
            "ts": "2026-12-24T10:00:00",
            "model": "m1",
            "request_id": "req1",
            "status": 200,
            "elapsed_ms": 100,
            "prompt_tokens": 400,
            "completion_tokens": 25,
            "total_tokens": 425,
            "usage_source": "api",
            "messages": 2,
            "tools": 0,
            "new_events": ["main:e1", "main:e2"],
            "active_event_ids": ["main:e1", "main:e2"],
            "estimated_total": 200,
            "reset": None,
            "truncated": False,
        },
        {
            "index": 2,
            "lane": "main",
            "subagent": None,
            "ts": "2026-12-24T10:00:01",
            "model": "m1",
            "request_id": "req2",
            "status": 200,
            "elapsed_ms": 150,
            "prompt_tokens": 800,
            "completion_tokens": 30,
            "total_tokens": 830,
            "usage_source": "api",
            "messages": 3,
            "tools": 0,
            "new_events": ["main:e3"],
            "active_event_ids": ["main:e1", "main:e2", "main:e3"],
            "estimated_total": 400,
            "reset": None,
            "truncated": False,
        },
    ],
}

_HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {
  t: function(s){ return ctx.dict[s] || s; },
  dict: {},
  localStorage: {getItem: function(){ return "zh-CN"; }},
  esc: function(s){ return (s==null?"":String(s)).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;"); },
  fmtTime: function(s){ return s || "—"; },
  console: console
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
ctx.dict = JSON.parse(process.argv[3]);
const data = JSON.parse(process.argv[4]);
const state = {roundIdx: 1, activeIdx: null, hovIdx: null, hovCat: null, playing: false, fullscreen: false};
const scale = ctx.debugTimelineScale(data, 1);
const markup = ctx.debugTimelineMarkup(data, state);
const detail = ctx.debugTimelineDetailHtml(data, Object.assign({}, state, {hovIdx: 1}), scale);
console.log(JSON.stringify({
  scale: {
    total: scale.total, scaled: scale.scaled, estimated: scale.estimated,
    blocks: scale.blocks.map(function(b){ return {id:b.id, tokens:b.tokens}; }),
    pctOfWindow: scale.pctOfWindow, barColor: scale.barColor
  },
  markup: markup,
  detail: detail,
  empty: ctx.debugTimelineMarkup({rounds: []}, {})
}));
"""


def test_timeline_scale_and_markup():
    out = _run_node(
        _HARNESS,
        WEBUI / "i18n.js",
        WEBUI / "debug.js",
        json.dumps({"上下文窗口时间线": "Context window timeline"}, ensure_ascii=False),
        json.dumps(DEMO_DATA, ensure_ascii=False),
    )
    result = json.loads(out)
    scale = result["scale"]
    assert scale["total"] == 800  # 取 API 实测 prompt_tokens
    assert scale["scaled"] is True and scale["estimated"] is False
    assert sum(b["tokens"] for b in scale["blocks"]) == 800
    assert [b["tokens"] for b in scale["blocks"]] == [200, 200, 400]
    assert scale["barColor"] == "#558A42"

    html = result["markup"]
    assert "上下文窗口时间线" in html
    assert 'data-ct-event="0"' in html and 'data-ct-seg="2"' in html
    assert "data-ct-range" in html and "data-ct-play" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result["detail"]  # preview 已转义
    assert "<script>alert(1)</script>" not in result["detail"]
    assert 'data-ct-detail="req2"' in html
    assert "暂无本会话的上下文记录" in result["empty"]


def test_timeline_scale_when_usage_missing_or_divergent():
    harness = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {t: function(s){return s;}, esc: function(s){return String(s==null?"":s);},
  fmtTime: function(s){return s||"—";}, console: console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const demo = JSON.parse(process.argv[2]);
const noUsage = JSON.parse(JSON.stringify(demo));
noUsage.rounds[1].prompt_tokens = null;
const divergent = JSON.parse(JSON.stringify(demo));
divergent.rounds[1].prompt_tokens = 10000;
const a = ctx.debugTimelineScale(noUsage, 1);
const b = ctx.debugTimelineScale(divergent, 1);
console.log(JSON.stringify({a:{total:a.total,estimated:a.estimated,scaled:a.scaled},
  b:{total:b.total,estimated:b.estimated,scaled:b.scaled,diverged:b.diverged,
     blocks:b.blocks.map(function(x){return x.tokens;})}}));
"""
    out = _run_node(
        harness, WEBUI / "debug.js", json.dumps(DEMO_DATA, ensure_ascii=False)
    )
    r = json.loads(out)
    assert r["a"] == {"total": 400, "estimated": True, "scaled": False}
    assert r["b"]["scaled"] is True and r["b"]["estimated"] is False
    assert r["b"]["diverged"] is True
    assert r["b"]["total"] == 10000  # 总量始终取 API 实测，单块按比例缩放并标注偏差


def test_context_timeline_i18n_has_both_locales():
    harness = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {lang: "zh-CN", localStorage: {getItem: function(){return ctx.lang;}}, console: console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const block = fs.readFileSync(process.argv[1], "utf8")
  .split("var CONTEXT_TIMELINE_I18N = {", 2)[1].split("};", 1)[0];
const keys = [...block.matchAll(/"((?:[^"\\]|\\.)*)":\s*\[/g)].map(m => JSON.parse('"' + m[1] + '"'));
const missing = [];
for (const k of keys) {
  for (const lang of ["en", "zh-TW"]) {
    const v = ctx.I18N_DICT[lang][k];
    if (typeof v !== "string" || !v) missing.push(lang + ":" + k);
  }
}
const js = fs.readFileSync(process.argv[2], "utf8")
  .split("/* ── 上下文窗口时间线", 2)[1];
const used = new Set([...js.matchAll(/\bt\("([^"]+)"\)/g)].map(m => m[1]));
["这段内容不会出现在工作区对话中，但每一轮请求都会带上它，持续消耗 token。",
 "工作区只显示一行活动提示，完整内容只有模型能看到。",
 "这段内容会完整显示在工作区，同时留在后续轮次的上下文里。"].forEach(k => used.add(k));
const noDict = [...used].filter(k => !(k in ctx.I18N_DICT.en) || !(k in ctx.I18N_DICT["zh-TW"]));
console.log(JSON.stringify({count: keys.length, missing: missing, noDict: noDict}));
"""
    out = _run_node(harness, WEBUI / "i18n.js", WEBUI / "debug.js")
    r = json.loads(out)
    assert r["count"] > 40
    assert r["missing"] == []
    assert r["noDict"] == []


def test_markup_handles_subagent_compaction_and_all_events():
    harness = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {lang: "zh-CN", localStorage: {getItem: function(){return "zh-CN";}}, console: console,
  esc: function(s){ return (s==null?"":String(s)).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;"); },
  fmtTime: function(s){ return s || "—"; }};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const data = JSON.parse(process.argv[3]);
const out = [];
for (let i = 0; i < data.rounds.length; i++) {
  const state = {roundIdx: i, activeIdx: null, hovIdx: null, hovCat: null, playing: false, fullscreen: false};
  const scale = ctx.debugTimelineScale(data, i);
  const markup = ctx.debugTimelineMarkup(data, state);
  const detail = ctx.debugTimelineDetailHtml(data, state, scale);
  for (let j = 0; j < scale.blocks.length; j++) {
    ctx.debugTimelineDetailHtml(data, Object.assign({}, state, {hovIdx: j}), scale);
  }
  out.push({markup: markup, detail: detail, total: scale.total, blocks: scale.blocks.length});
}
console.log(JSON.stringify(out));
"""
    data = {
        "session": "ws-1",
        "context_limit": 200000,
        "auto_compact_threshold": 50000,
        "rounds": [
            {
                "index": 1,
                "lane": "main",
                "subagent": None,
                "ts": "t1",
                "model": "m1",
                "request_id": "r1",
                "prompt_tokens": 1000,
                "completion_tokens": 50,
                "elapsed_ms": 100,
                "usage_source": "api",
                "new_events": ["e1", "e2"],
                "active_event_ids": ["e1", "e2"],
                "reset": None,
            },
            {
                "index": 2,
                "lane": "research",
                "subagent": "research",
                "ts": "t2",
                "model": "m1",
                "request_id": "r2",
                "prompt_tokens": 800,
                "completion_tokens": 20,
                "elapsed_ms": 200,
                "usage_source": "api",
                "new_events": ["e3"],
                "active_event_ids": ["e3"],
                "reset": None,
            },
            {
                "index": 3,
                "lane": "main",
                "subagent": None,
                "ts": "t3",
                "model": "m1",
                "request_id": "r3",
                "prompt_tokens": 400,
                "completion_tokens": 30,
                "elapsed_ms": 90,
                "usage_source": "api",
                "new_events": ["e4", "e5"],
                "active_event_ids": ["e5"],
                "reset": "compact",
            },
        ],
        "events": [
            {
                "id": "e1",
                "round": 1,
                "category": "system",
                "visibility": "hidden",
                "label": "系统提示词",
                "preview": "secret",
                "est_tokens": 300,
                "request_id": "r1",
            },
            {
                "id": "e2",
                "round": 1,
                "category": "you",
                "visibility": "full",
                "label": "您的消息",
                "preview": "hi",
                "est_tokens": 100,
                "request_id": "r1",
            },
            {
                "id": "e3",
                "round": 2,
                "category": "tools",
                "visibility": "hidden",
                "label": "工具定义",
                "preview": "schema",
                "est_tokens": 200,
                "request_id": "r2",
            },
            {
                "id": "e4",
                "round": 3,
                "category": "compact",
                "visibility": "brief",
                "label": "上下文压缩",
                "preview": "summary",
                "est_tokens": 0,
                "request_id": "r3",
            },
            {
                "id": "e5",
                "round": 3,
                "category": "summary",
                "visibility": "hidden",
                "label": "对话摘要",
                "preview": "【前情摘要】",
                "est_tokens": 200,
                "request_id": "r3",
            },
        ],
    }
    out = json.loads(
        _run_node(
            harness,
            WEBUI / "i18n.js",
            WEBUI / "debug.js",
            json.dumps(data, ensure_ascii=False),
        )
    )
    assert len(out) == 3
    assert "子代理独立上下文" in out[1]["markup"]
    assert "上下文压缩" in out[2]["markup"]
    assert "1K → 400 tokens · 释放 600" in out[2]["markup"]
    assert all(x["total"] > 0 and x["blocks"] > 0 for x in out)
