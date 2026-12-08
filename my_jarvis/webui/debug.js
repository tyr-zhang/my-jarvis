/* debug.js — 调试视图：调试模式（配置 → 系统 system.debug）开启时可见。
   导航两个菜单（「配置」前）：模型调用记录（#/calls）、推理过程（#/react）；
   工作区页头的「调试」按钮经 debugRenderCalls/React 在抽屉里按会话过滤复用同一渲染。
   数据来自 ai-debug.log（~/.my-jarvis/logs/，Rotating 20MB×3）尾部：
   - 模型调用记录：每次模型调用的请求/响应行（不含完整 payload）
   - 推理过程：每轮 ReAct 轨迹——上下文/用户/Thought/Action/Observation/Final */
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

function _debugDetailDrawer(r) {
  var w = document.createElement("div"); w.className = "drawer";
  w.innerHTML = "<div class=drawer-body style='max-width:900px'>" +
   "<div class=drawer-head><h2>" + t("调用详情") + " · " + esc(r.kind) + "</h2>" +
   "<button class='btn' id=dt-close>" + t("关闭") + "</button></div>" +
   "<pre class=out style='max-height:65vh'>" + esc(JSON.stringify(r, null, 2)) + "</pre></div>";
  document.body.appendChild(w);
  w.querySelector("#dt-close").onclick = function () { w.remove(); };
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

/* ── 导航页：「配置」前的两个菜单 ── */
register("calls", {title: t("模型调用记录"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("模型调用记录") + '</h1>' +
   '<button class="btn" id="db-refresh">' + t("刷新") + '</button>' +
   '<div class="sub">' + t("调试模式下每次模型调用的请求/响应（全部会话；工作区页头的「调试」按钮可按会话查看）。记录在 ~/.my-jarvis/logs/，轮转保留最近 20MB×3。") + '</div></div>' +
   '<div id="db-body">' + t("加载中…") + '</div>';
  el.querySelector("#db-refresh").onclick = function () {
    debugRenderCalls(el.querySelector("#db-body"), "");
  };
  await debugRenderCalls(el.querySelector("#db-body"), "");
}});

register("react", {title: t("推理过程"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("推理过程") + '</h1>' +
   '<button class="btn" id="db-refresh">' + t("刷新") + '</button>' +
   '<div class="sub">' + t("调试模式下每轮 ReAct 轨迹（Thought / Action / Observation / Final，全部会话）；工作区页头的「调试」按钮可按会话查看。") + '</div></div>' +
   '<div id="db-body">' + t("加载中…") + '</div>';
  el.querySelector("#db-refresh").onclick = function () {
    debugRenderReact(el.querySelector("#db-body"), "");
  };
  await debugRenderReact(el.querySelector("#db-body"), "");
}});
