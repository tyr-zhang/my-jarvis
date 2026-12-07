/* debug.js — 调试页：调试模式（配置 → 系统 system.debug）开启时出现在顶栏。
   两个视图，数据都来自 ai-debug.log（~/.my-jarvis/logs/，Rotating 20MB×3）：
   - 模型调用记录：每次模型调用的请求/响应行（不含完整 payload）
   - 推理过程：每轮 ReAct 轨迹——上下文/用户/Thought/Action/Observation/Final */
"use strict";

register("debug", {title: t("调试"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("调试") + '</h1>' +
   '<button class="btn" id="db-refresh">' + t("刷新") + '</button>' +
   '<div class="sub">' + t("调试模式的排障视图：模型调用记录与 ReAct 推理轨迹（记录在 ~/.my-jarvis/logs/，轮转保留最近 20MB×3）。") + '</div></div>' +
   '<div class="tabs" id="db-tabs">' +
   '<button data-t="calls" class="on">' + t("模型调用记录") + '</button>' +
   '<button data-t="react">' + t("推理过程") + '</button></div>' +
   '<div id="db-body">' + t("加载中…") + '</div>';

  var tab = "calls";
  el.querySelectorAll("#db-tabs button").forEach(function (b) {
    b.onclick = function () {
      tab = b.dataset.t;
      el.querySelectorAll("#db-tabs button").forEach(function (x) {
        x.classList.toggle("on", x === b);
      });
      render();
    };
  });
  el.querySelector("#db-refresh").onclick = render;

  function guardError(e) {
    // debug 关闭时后端 404：页面说明去哪里开
    return '<div class=warn-box>' + t("调试模式未开启（配置 → 系统）") +
      '<div class=meta style="margin-top:4px">' + esc(e.message) + '</div></div>';
  }

  function usageOf(u) {
    if (!u) return "—";
    return (u.prompt_tokens != null ? u.prompt_tokens : "?") + " → " +
           (u.completion_tokens != null ? u.completion_tokens : "?") + " tk";
  }

  async function render() {
    var body = el.querySelector("#db-body");
    if (tab === "calls") await renderCalls(body); else await renderReact(body);
  }

  /* ── 模型调用记录 ── */
  async function renderCalls(body) {
    body.innerHTML = t("加载中…");
    var recs;
    try { recs = await api("GET", "/api/debug/calls?limit=200"); }
    catch (e) { body.innerHTML = guardError(e); return; }
    if (!recs.length) {
      body.innerHTML = "<div class=empty>" + t("（暂无记录——开启调试后发起一次对话，或点「刷新」）") + "</div>";
      return;
    }
    body.innerHTML =
     "<table><tr><th>" + t("时间") + "</th><th></th><th>" + t("模型") + "</th><th>Agent</th>" +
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
        "<td class=mono>" + esc(stat || "—") + "</td>" +
        "<td class=mono>" + (r.elapsed_ms != null ? r.elapsed_ms + "ms" : "—") + "</td>" +
        "<td class=mono>" + (isReq ? "—" : usageOf(r.usage)) + "</td>" +
        "<td class=mono>" + bytes + "</td>" +
        "<td><button class='btn sm' data-dbg-detail='" + i + "'>" + t("详情") + "</button></td></tr>";
     }).join("") + "</table>";
    body.querySelectorAll("[data-dbg-detail]").forEach(function (b) {
      b.onclick = function () { openDetail(recs[parseInt(b.dataset.dbgDetail)]); };
    });
  }

  function openDetail(r) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:900px'>" +
     "<div class=drawer-head><h2>" + t("调用详情") + " · " + esc(r.kind) + "</h2>" +
     "<button class='btn' id=dt-close>" + t("关闭") + "</button></div>" +
     "<pre class=out style='max-height:65vh'>" + esc(JSON.stringify(r, null, 2)) + "</pre></div>";
    document.body.appendChild(w);
    w.querySelector("#dt-close").onclick = function () { w.remove(); };
  }

  /* ── 推理过程（ReAct 轨迹）── */
  async function renderReact(body) {
    body.innerHTML = t("加载中…");
    var recs;
    try { recs = await api("GET", "/api/debug/react?limit=80"); }
    catch (e) { body.innerHTML = guardError(e); return; }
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
         (r.context_chars != null ? " · " + t("上下文 ") + r.context_chars + t(" 字符") : "") +
         "</span></h3><pre class=out style='max-height:40vh'>" +
         esc((r.steps || []).join("\n")) + "</pre>";
      } else if (open) {
        html += "<div class=meta style='margin-top:8px'>↳ " + t("响应") + " HTTP " + esc(r.status) +
         (r.elapsed_ms != null ? " · " + r.elapsed_ms + "ms" : "") +
         " · " + usageOf(r.usage) +
         ((r.steps || []).length ? "<pre class=out style='margin-top:6px;max-height:24vh'>" +
           esc(r.steps.join("\n")) + "</pre>" : "") + "</div>";
      }
    });
    if (open) html += "</div>";
    body.innerHTML = html;
  }

  await render();
}});
