/* debug.js — 调试视图：调试模式（配置 → 系统 system.debug）开启时的排障视图。
   入口只有工作区页头的「调试」按钮：抽屉里按当前会话查看模型调用记录与
   推理过程（debugRenderCalls/React 按 session 过滤；详情经 /api/debug/detail
   取完整报文）。数据来自 ai-debug.log（~/.my-jarvis/logs/，Rotating 20MB×3）尾部。 */
"use strict";

function _debugGuardError(e) {
  // debug 关闭时后端 404：页面说明去哪里开
  return '<div class=warn-box>' + t("调试模式未开启（配置 → 系统）") +
    '<div class=meta style="margin-top:4px">' + esc(e.message) + '</div></div>';
}

function _debugUsageOf(u) {
  if (!u) return "—";
  return (u.prompt_tokens != null ? u.prompt_tokens : "?") + " → " +
         (u.completion_tokens != null ? u.completion_tokens : "?") + " tk";
}

function _debugTextOf(content) {
  // OpenAI content 可能是字符串，也可能是多模态/思考块列表（与 aidebug._text_of 同语义）
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content.map(function (b) {
      if (b && typeof b === "object") {
        if (b.type === "text") return b.text || "";
        if (b.type === "thinking" || b.type === "reasoning")
          return "[thinking] " + (b.thinking || b.reasoning || "");
        return "[" + (b.type || "?") + "] " + JSON.stringify(b).slice(0, 300);
      }
      return String(b);
    }).join("\n");
  }
  return String(content);
}

function _debugClip(s, n) {
  s = String(s == null ? "" : s);
  return s.length <= n ? s :
    s.slice(0, n) + t("…[截断，共 {N} 字符——完整内容见「完整报文」]").replace("{N}", s.length);
}

function _debugMsgBlock(role, text) {
  return "<div style='margin:6px 0'><span class='badge info'>" + esc(role) +
    "</span><pre class=out style='margin-top:4px;white-space:pre-wrap'>" +
    esc(_debugClip(text, 8000)) + "</pre></div>";
}

/* 详情抽屉：按记录 id 拉完整报文，渲染真实的 messages / tools / 响应内容；
   完整 JSON 收在「完整报文」折叠里（单条上限 128KB）。 */
async function _debugDetailDrawer(r) {
  var w = document.createElement("div"); w.className = "drawer";
  w.innerHTML = "<div class=drawer-body style='max-width:960px'>" +
   "<div class=drawer-head><h2>" + t("调用详情") + " · " + esc(r.kind) + "</h2>" +
   "<button class='btn' id=dt-close>" + t("关闭") + "</button>" +
   "<span id=dt-meta class=meta>" + esc(fmtTime(r.ts)) +
     (r.model ? " · " + esc(r.model) : "") +
     (r.session ? " · " + esc(r.session) : "") +
     (r.subagent ? " · " + esc(r.subagent) : "") +
     (r.status != null ? " · HTTP " + esc(r.status) : "") +
     (r.elapsed_ms != null ? " · " + r.elapsed_ms + "ms" : "") +
     " · " + _debugUsageOf(r.usage) + "</span></div>" +
   "<div id=dt-body>" + t("加载中…") + "</div></div>";
  document.body.appendChild(w);
  w.querySelector("#dt-close").onclick = function () { w.remove(); };

  var rec;
  try { rec = await api("GET", "/api/debug/detail?id=" + encodeURIComponent(r.id)); }
  catch (e) {
    w.querySelector("#dt-body").innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>";
    return;
  }
  var body = w.querySelector("#dt-body");
  var p = rec.payload;
  var html = "";

  if (p && typeof p === "object" && Array.isArray(p.messages)) {
    // 请求：真实的 messages 与 tools
    html += "<h3>" + t("消息") + " (" + p.messages.length + ")</h3>";
    p.messages.forEach(function (m, i) {
      if (!m || typeof m !== "object") return;
      var role = m.role || "?";
      (m.tool_calls || []).forEach(function (tc) {
        var fn = (tc && tc.function) || {};
        html += _debugMsgBlock(role + " 🔧 " + (fn.name || "?"),
          "arguments: " + _debugClip(fn.arguments, 2000));
      });
      var text = _debugTextOf(m.content);
      var reasoning = m.reasoning_content || m.reasoning;
      if (reasoning) text = "[thinking] " + _debugTextOf(reasoning) + "\n" + text;
      if (String(text).trim()) html += _debugMsgBlock(role + " #" + i, text);
      else if (!(m.tool_calls || []).length) html += _debugMsgBlock(role + " #" + i, "（空）");
    });
    var tools = Array.isArray(p.tools) ? p.tools : [];
    var names = tools.map(function (x) {
      return x && typeof x === "object" ?
        (x.function && x.function.name) || x.name || "?" : "?";
    });
    html += "<h3 style='margin-top:14px'>" + t("工具") + " (" + tools.length + ")</h3>" +
      (names.length ? "<div style='margin-top:6px'>" + names.map(function (n) {
        return "<span class='badge readonly'>" + esc(n) + "</span>";
      }).join(" ") + "</div>" : "<div class=meta style='margin-top:6px'>（0）</div>") +
      (tools.length ? "<details style='margin-top:6px'><summary class=meta>" +
        t("完整报文") + " · tools</summary><pre class=out style='max-height:40vh'>" +
        esc(JSON.stringify(tools, null, 2)) + "</pre></details>" : "");
  } else if (p && typeof p === "object" && Array.isArray(p.choices) && p.choices.length) {
    // 响应：真实的回复内容 / tool_calls
    var msg = (p.choices[0] || {}).message || {};
    var reasoning = msg.reasoning_content || msg.reasoning;
    if (reasoning) html += _debugMsgBlock("💭 thinking", _debugTextOf(reasoning));
    (msg.tool_calls || []).forEach(function (tc) {
      var fn = (tc && tc.function) || {};
      html += _debugMsgBlock("🔧 " + (fn.name || "?"),
        "arguments: " + _debugClip(fn.arguments, 2000));
    });
    var text = _debugTextOf(msg.content);
    if (String(text).trim()) html += _debugMsgBlock("💬 " + t("响应内容"), text);
    else if (!(msg.tool_calls || []).length) html += _debugMsgBlock("💬", "（空）");
  } else {
    html = "<div class=meta>" + t("（该记录没有 payload——旧格式或非模型调用）") + "</div>";
  }
  html += "<details style='margin-top:12px'><summary class=meta>" + t("完整报文") +
    " · JSON</summary><pre class=out style='max-height:50vh'>" +
    esc(JSON.stringify(rec, null, 2)) + "</pre></details>";
  body.innerHTML = html;
}

/* ── 模型调用记录（session 为空 = 全部会话）── */
async function debugRenderCalls(body, session) {
  body.innerHTML = t("加载中…");
  var recs;
  try {
    recs = await api("GET", "/api/debug/calls?limit=200" +
      (session ? "&session=" + encodeURIComponent(session) : ""));
  } catch (e) { body.innerHTML = _debugGuardError(e); return; }
  if (!recs.length) {
    body.innerHTML = "<div class=empty>" + t("（暂无记录——开启调试后发起一次对话，或点「刷新」）") + "</div>";
    return;
  }
  body.innerHTML =
   "<table><tr><th>" + t("时间") + "</th><th></th><th>" + t("模型") + "</th><th>Agent</th>" +
   (session ? "" : "<th>" + t("会话") + "</th>") +
   "<th>" + t("状态") + "</th><th>" + t("耗时") + "</th><th>tokens</th><th>" + t("大小") + "</th><th></th></tr>" +
   recs.map(function (r, i) {
     var isReq = r.kind === "openai-req";
     var dir = isReq
       ? "<span class='badge info'>" + t("请求") + "</span>"
       : "<span class='badge " + (r.status === 200 ? "active" : "destructive") + "'>" + t("响应") + "</span>";
     var stat = isReq
       ? (r.messages != null ? r.messages + " msg" : "") + (r.tools != null ? " · " + r.tools + " tools" : "") + (r.stream ? " · stream" : "")
       : (r.status != null ? "HTTP " + r.status : "");
     var bytes = r.req_bytes != null ? r.req_bytes + "B" : (r.res_bytes != null ? r.res_bytes + "B" : "—");
     return "<tr><td class=mono>" + esc(fmtTime(r.ts)) + "</td>" +
      "<td>" + dir + "</td>" +
      "<td class=mono>" + esc(r.model || "—") + "</td>" +
      "<td class=mono>" + esc(r.subagent || "—") + "</td>" +
      (session ? "" : "<td class=mono>" + esc(r.session || "—") + "</td>") +
      "<td class=mono>" + esc(stat || "—") + "</td>" +
      "<td class=mono>" + (r.elapsed_ms != null ? r.elapsed_ms + "ms" : "—") + "</td>" +
      "<td class=mono>" + (isReq ? "—" : _debugUsageOf(r.usage)) + "</td>" +
      "<td class=mono>" + bytes + "</td>" +
      "<td><button class='btn sm' data-dbg-detail='" + i + "'>" + t("详情") + "</button></td></tr>";
    }).join("") + "</table>";
  body.querySelectorAll("[data-dbg-detail]").forEach(function (b) {
    b.onclick = function () { _debugDetailDrawer(recs[parseInt(b.dataset.dbgDetail)]); };
  });
}

/* ── 推理过程（ReAct 轨迹；session 为空 = 全部会话）── */
async function debugRenderReact(body, session) {
  body.innerHTML = t("加载中…");
  var recs;
  try {
    recs = await api("GET", "/api/debug/react?limit=80" +
      (session ? "&session=" + encodeURIComponent(session) : ""));
  } catch (e) { body.innerHTML = _debugGuardError(e); return; }
  if (!recs.length) {
    body.innerHTML = "<div class=empty>" + t("（暂无记录——开启调试后发起一次对话，或点「刷新」）") + "</div>";
    return;
  }
  var html = "", round = 0, open = false;
  recs.forEach(function (r) {
    if (r.kind === "react-req") {
      if (open) html += "</div>";
      round++;
      open = true;
      html += "<div class=panel style='margin-bottom:14px'><h3>" + t("轮 ") + round +
       " <span class=meta>" + esc(fmtTime(r.ts)) + " · " + esc(r.model || "") +
       (r.subagent ? " · " + esc(r.subagent) : "") +
       (session ? "" : (r.session ? " · " + esc(r.session) : "")) +
       (r.context_chars != null ? " · " + t("上下文 ") + r.context_chars + t(" 字符") : "") +
       "</span></h3><pre class=out style='max-height:40vh'>" +
       esc((r.steps || []).join("\n")) + "</pre>";
    } else if (open) {
      html += "<div class=meta style='margin-top:8px'>↳ " + t("响应") + " HTTP " + esc(r.status) +
       (r.elapsed_ms != null ? " · " + r.elapsed_ms + "ms" : "") +
       " · " + _debugUsageOf(r.usage) +
       ((r.steps || []).length ? "<pre class=out style='margin-top:6px;max-height:24vh'>" +
         esc(r.steps.join("\n")) + "</pre>" : "") + "</div>";
    }
  });
  if (open) html += "</div>";
  body.innerHTML = html;
}
