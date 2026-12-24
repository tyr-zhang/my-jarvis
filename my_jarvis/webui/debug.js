
"use strict";

function _debugGuardError(e) {
  return '<div class=warn-box>' + t("调试模式未开启（配置 → 系统）") +
    '<div class=meta style="margin-top:4px">' + esc(e.message) + '</div></div>';
}

function _debugUsageOf(u) {
  if (!u) return "—";
  return (u.prompt_tokens != null ? u.prompt_tokens : "?") + " → " +
         (u.completion_tokens != null ? u.completion_tokens : "?") + " tk";
}

function _debugTextOf(content) {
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


/* ── 上下文窗口时间线（参照 Claude Code「探索上下文窗口」）──
   数据全部来自 /api/debug/context（真实 ai-debug.log）；纯函数
   debugTimelineScale / debugTimelineMarkup / debugTimelineDetailHtml 供 node vm 单测。 */

var CT_COLORS = {
  system:"#78766F", memory:"#D9924E", skills:"#C99B34", rules:"#3F9B8E",
  tools:"#8C73B8", you:"#5B9445", output:"#8E8C84", claude:"#D97757",
  thinking:"#6C7EA8", action:"#D97757", summary:"#A09E96", compact:"#D97757", gap:"#8E8C84"
};
var CT_LEGEND = [
  ["system","系统"],["memory","记忆"],["skills","技能"],["rules","规则"],
  ["tools","工具定义"],["you","您"],["output","工具输出"],["claude","Claude"],
  ["thinking","思考"],["summary","对话摘要"]
];
var CT_AUTO = ["system","memory","skills","rules","tools","summary"];
var CT_VIS = {hidden:"不在工作区显示",brief:"仅显示一行活动",full:"完整显示在工作区"};
var CT_DESC = {
  system:"系统提示词与运行约定在会话启动时注入，您在工作区看不到这段内容。",
  memory:"自动记忆/长期记忆把稳定偏好和历史决定带入上下文，您在工作区看不到这段内容。",
  skills:"技能清单/正文让模型知道可调用的能力；完整技能正文往往只在调用时加载。",
  rules:"项目约定、笔记与路径范围的规则随会话加载，您在工作区看不到具体内容。",
  tools:"工具名称与参数 schema 注入系统侧，模型据此决定调用哪个工具；您在工作区看不到 schema。",
  you:"您输入的消息，完整显示在工作区对话中。",
  thinking:"模型的思考/推理内容（若模型返回），通常不在工作区显示，但会占用上下文。",
  action:"模型发起的工具调用与参数；工作区只显示一行活动摘要。",
  output:"工具执行结果返回给模型，通常比工作区显示的一行摘要长得多。",
  claude:"模型的回复文本，会完整显示在工作区对话中，并留在后续轮次的上下文里。",
  summary:"压缩后的结构化摘要，替代了逐字对话历史；细节有损。",
  compact:"压缩用结构化摘要替换较早的对话，释放上下文空间；启动内容与近期技能会重新加载。",
  gap:"这段日志缺失或被截断，无法还原完整上下文；此处不视为压缩。"
};

function ctFmt(n){
  n = Number(n) || 0;
  return n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/,"") + "K" : String(n);
}
function ctT(key, values){
  return t(key).replace(/\{(\w+)\}/g, function(_, k){
    return values && values[k] != null ? values[k] : "";
  });
}
function ctColor(e){
  return (CT_COLORS[e && e.category] || "#8E8C84");
}
function ctBadge(e, lane){
  if(lane !== "main") return {cls:"sub", txt:t("子代理")};
  if(e.category === "you") return {cls:"you", txt:t("您")};
  if(e.category === "compact") return {cls:"compact", txt:t("压缩")};
  if(e.category === "gap") return {cls:"", txt:t("提示")};
  if(CT_AUTO.indexOf(e.category) >= 0) return {cls:"", txt:t("自动")};
  return {cls:"claude", txt:"Claude"};
}
function ctEventLabel(e){
  if(e.kind === "compact") return t("上下文压缩");
  if(e.kind === "gap") return t("日志不连续");
  if(e.kind === "system-update") return t("系统提示词更新");
  if(e.kind === "tools") return t("工具定义")+"（"+((e.label || "").match(/\d+/) || [""])[0]+"）";
  if(e.category === "you") return t("您的消息");
  if(e.category === "summary") return t("对话摘要");
  if(e.category === "thinking") return t("思考");
  if(e.category === "claude") return "💬 "+t("回复");
  if(e.category === "action") return "🔧 "+String(e.label || "").replace(/^🔧\s*/,"");
  if(e.category === "output") return "👁 "+String(e.label || "").replace(/^👁\s*/,"");
  return e.label || "";
}
function ctEye(vis){
  if(vis === "full") return '<span class="ct-eye full" title="'+esc(t("完整显示在工作区"))+'">👁</span>';
  if(vis === "brief") return '<span class="ct-eye" title="'+esc(t("仅显示一行活动"))+'">◐</span>';
  return '<span class="ct-eye" title="'+esc(t("不在工作区显示"))+'"></span>';
}

function debugTimelineScale(data, roundIdx){
  var rounds = (data && data.rounds) || [];
  var round = rounds[roundIdx] || rounds[rounds.length - 1] || null;
  if(!round) return {round:null, blocks:[], total:0, estimated:true, scaled:false,
                     diverged:false, pctOfWindow:0, barColor:"#558A42"};
  var byId = {};
  ((data && data.events) || []).forEach(function(e){ byId[e.id] = e; });
  var blocks = (round.active_event_ids || []).map(function(id){ return byId[id]; }).filter(Boolean);
  var est = blocks.reduce(function(s, b){ return s + (b.est_tokens || 0); }, 0);
  var real = round.prompt_tokens;
  var total = est, scaled = false, estimated = true, diverged = false;
  if(typeof real === "number" && real > 0 && est > 0){
    var ratio = real / est, used = 0;
    total = real; scaled = true; estimated = false;
    diverged = ratio < 0.5 || ratio > 2;
    blocks = blocks.map(function(b, i){
      var v = i === blocks.length - 1 ? Math.max(0, total - used)
            : Math.round((b.est_tokens || 0) * ratio);
      used += v;
      return Object.assign({}, b, {tokens:v});
    });
  } else if(typeof real === "number" && est === 0 && real > 0){
    total = real; estimated = false;
    blocks.push({id:"__unattributed", category:"output", label:t("工具输出"),
                 visibility:"hidden", tokens:total, est_tokens:0, round:round.index});
  }
  if(!scaled && !(est === 0 && total > 0)){
    blocks = blocks.map(function(b){ return Object.assign({}, b, {tokens:b.est_tokens || 0}); });
  }
  var limit = (data && data.context_limit) || 200000;
  var pctOfWindow = Math.min(100, total / limit * 100);
  var barColor = pctOfWindow > 75 ? "#D97757" : pctOfWindow > 50 ? "#B8860B" : "#558A42";
  return {round:round, blocks:blocks, total:total, estimated:estimated, scaled:scaled,
          diverged:diverged, pctOfWindow:pctOfWindow, barColor:barColor};
}

function debugTimelineDetailHtml(data, state, scale){
  var round = scale.round;
  var idx = state.hovIdx != null ? state.hovIdx : state.activeIdx;
  var b = idx != null && scale.blocks[idx];
  var visText = b ? t(CT_VIS[b.visibility] || "") : "";
  var html = "";
  if(b){
    var badge = ctBadge(b, round.lane);
    html += '<div class="ct-detail-title"><span class="ct-detail-dot" style="background:'+esc(ctColor(b))+'"></span>'+
      esc(ctEventLabel(b))+'</div>'+
      '<div class="ct-detail-meta"><span class="ct-badge '+badge.cls+'">'+esc(badge.txt)+'</span>'+
      '<span class="ct-badge">'+esc(visText)+'</span>'+
      (b.tokens ? '<span class="ct-badge">+'+esc(ctFmt(b.tokens))+' tok</span>' : '')+
      '<span class="ct-badge">'+esc(ctT("首次出现于第 {N} 轮", {N:b.round || round.index}))+'</span></div>'+
      '<div class="ct-detail-desc">'+esc(t(CT_DESC[b.category] || ""))+'</div>'+
      (b.preview ? '<pre class="out ct-detail-preview">'+esc(b.preview)+'</pre>' : '')+
      '<div class="ct-detail-box"><b>'+esc(t("要点"))+'</b>'+
      esc(t(b.visibility === "hidden" ? "这段内容不会出现在工作区对话中，但每一轮请求都会带上它，持续消耗 token。" :
          b.visibility === "brief" ? "工作区只显示一行活动提示，完整内容只有模型能看到。" :
          "这段内容会完整显示在工作区，同时留在后续轮次的上下文里。"))+'</div>'+
      '<div class="ct-detail-box"><b>'+esc(t("工作区中看到的内容"))+'</b>'+esc(visText)+'</div>';
  } else {
    var hidden = scale.blocks.filter(function(x){ return x.visibility === "hidden"; }).length;
    var brief = scale.blocks.filter(function(x){ return x.visibility === "brief"; }).length;
    var full = scale.blocks.filter(function(x){ return x.visibility === "full"; }).length;
    html += '<div class="ct-detail-title">'+esc(t("本轮概览"))+'</div>'+
      '<div class="ct-detail-meta"><span class="ct-badge">'+esc(ctT("第 {N} / {M} 轮",
        {N:round.index, M:data.rounds.length}))+'</span>'+
      '<span class="ct-badge">'+esc(scale.estimated ? t("估算") : t("API 实测"))+'</span></div>'+
      '<div class="ct-detail-desc">'+esc(round.model || "—")+' · '+esc(fmtTime(round.ts))+
      (round.elapsed_ms != null ? ' · '+round.elapsed_ms+'ms' : '')+
      (round.completion_tokens != null ? ' · '+esc(ctFmt(round.prompt_tokens || scale.total))+' → '+
        esc(ctFmt(round.completion_tokens))+' tok' : '')+'</div>'+
      '<div class="ct-detail-box"><b>'+esc(t("要点"))+'</b>'+
      esc(ctT("第 {N} / {M} 轮", {N:round.index, M:data.rounds.length}))+' · '+
      esc(ctFmt(scale.total))+' tok · '+
      esc(ctT("配置窗口 {N}", {N:ctFmt(data.context_limit)}))+' · '+
      esc(ctT("自动压缩阈值 {N}", {N:ctFmt(data.auto_compact_threshold)}))+
      esc(t("。悬停或点击任意事件，查看它为什么进入上下文、占多少 token 以及工作区能否看到。"))+'</div>'+
      '<div class="ct-detail-box"><b>'+esc(t("工作区中看到的内容"))+'</b>'+
      esc(full)+' '+esc(t("完整显示在工作区"))+' · '+esc(brief)+' '+esc(t("仅显示一行活动"))+
      ' · '+esc(hidden)+' '+esc(t("不在工作区显示"))+'</div>';
  }
  return html;
}

function debugTimelineMarkup(data, state){
  var rounds = (data && data.rounds) || [];
  if(!rounds.length){
    return '<div class="ct-empty"><h3>'+esc(t("暂无本会话的上下文记录"))+'</h3><p>'+
      esc(t("开启「配置 → 系统 → 开启调试」后发起一次对话，再回来查看每一轮进入模型上下文的内容。"))+
      '</p><button class="btn" data-ct-refresh>'+esc(t("刷新"))+'</button></div>';
  }
  var scale = debugTimelineScale(data, state.roundIdx);
  var round = scale.round;
  var blocks = scale.blocks;
  var limit = data.context_limit || 200000;
  var idx = state.hovIdx != null ? state.hovIdx : state.activeIdx;
  var cat = state.hovCat;
  var html = '<div class="ct-root'+(state.fullscreen ? ' ct-full' : '')+'">';

  html += '<div class="ct-head"><div><div class="ct-title">'+esc(t("上下文窗口时间线"))+
    '</div><div class="ct-sub">'+esc(t("看到每一轮有哪些内容进入模型上下文，以及它们各占多少 token"))+
    '</div></div><div class="ct-total"><div class="ct-total-num" style="color:'+scale.barColor+'">~'+
    esc(ctFmt(scale.total))+' <span style="font-size:13px;font-weight:500">tokens</span></div>'+
    '<div class="ct-total-sub">/ '+esc(ctFmt(limit))+' · '+esc(scale.estimated ? t("估算") : t("API 实测"))+
    '</div></div></div>';

  html += '<div class="ct-progress"><div class="ct-progress-fill" style="width:'+
    scale.pctOfWindow.toFixed(2)+'%;background:'+scale.barColor+'"></div></div>';
  html += '<div class="ct-stack">'+blocks.map(function(b, i){
    var color = ctColor(b);
    var dim = cat ? (color !== cat) : (idx != null && idx !== i);
    var w = Math.max(scale.total > 0 ? b.tokens / scale.total * 100 : 0.2, 0.15);
    return '<div class="ct-seg" data-ct-seg="'+i+'" title="'+esc(ctEventLabel(b))+'" style="width:'+
      w.toFixed(3)+'%;background:'+esc(color)+';opacity:'+(dim ? .25 : .75)+'"></div>';
  }).join("")+'</div>';

  html += '<div class="ct-legend"><div class="ct-legend-list">'+CT_LEGEND.map(function(x){
    return '<span class="ct-legend-item'+(cat === CT_COLORS[x[0]] ? ' on' : '')+
      '" data-ct-cat="'+esc(CT_COLORS[x[0]])+'"><span class="ct-swatch" style="background:'+
      esc(CT_COLORS[x[0]])+'"></span>'+esc(t(x[1]))+'</span>';
  }).join("")+'</div><span class="ct-eye-key">👁 = '+esc(t("在工作区可见"))+'</span></div>';
  html += '<div class="ct-note">'+
    esc(scale.estimated ? t("单块与总量均为估算") :
        scale.diverged ? t("单块按内容估算后按 API 实测总量等比缩放（偏差较大，仅供量级参考）") :
        t("单块按内容估算，总量取 API 实测 usage"))+
    '</div>';

  html += '<div class="ct-body"><div class="ct-stream ct-scroll">';
  var isSub = round.lane !== "main";
  if(isSub){
    html += '<div class="ct-banner sub"><b>'+esc(t("子代理独立上下文"))+' · '+esc(round.lane)+'</b><br>'+
      esc(ctT("子代理的 {N} 个 token 不计入主上下文 · 只有摘要返回", {N:ctFmt(scale.total)}))+'</div>';
  }
  if(round.reset === "compact"){
    var before = 0;
    for(var ri = round.index - 2; ri >= 0; ri--){
      if(data.rounds[ri] && data.rounds[ri].lane === round.lane){
        before = data.rounds[ri].prompt_tokens || data.rounds[ri].estimated_total || 0; break;
      }
    }
    html += '<div class="ct-banner compact"><b>'+esc(t("上下文压缩"))+'</b><br>'+
      esc(ctT("上下文压缩：{before} → {after} tokens · 释放 {freed}",
        {before:ctFmt(before), after:ctFmt(scale.total),
         freed:ctFmt(Math.max(0, before - scale.total))}))+'</div>';
  } else if(round.reset === "clear"){
    html += '<div class="ct-banner"><b>'+esc(t("上下文清空"))+'</b></div>';
  } else if(round.reset === "gap"){
    html += '<div class="ct-banner"><b>'+esc(t("日志不连续"))+'</b></div>';
  }
  if(isSub) html += '<div class="ct-phase">'+esc(t("子代理独立上下文"))+'</div>';

  var phase = "", seenNonAuto = false, prevWasYou = false;
  blocks.forEach(function(b, i){
    var isAuto = CT_AUTO.indexOf(b.category) >= 0;
    var nextPhase = "";
    if(b.category === "compact" || b.category === "gap") nextPhase = t("压缩");
    else if(!isSub && isAuto && !seenNonAuto) nextPhase = t("在您输入之前");
    else if(b.category === "you") nextPhase = t("您");
    else if(!isAuto && prevWasYou) nextPhase = t("Claude 工作");
    if(nextPhase && nextPhase !== phase){
      phase = nextPhase;
      html += '<div class="ct-phase">'+esc(phase)+'</div>';
    }
    if(!isAuto) seenNonAuto = true;
    prevWasYou = b.category === "you";
    var badge = ctBadge(b, round.lane);
    var color = ctColor(b);
    var dim = cat ? (color !== cat) : (idx != null && idx !== i);
    html += '<div class="ct-row'+(b.category === "you" ? ' you' : '')+(isSub ? ' sub' : '')+
      (idx === i ? ' on' : '')+(dim ? ' dim' : '')+'" data-ct-event="'+i+'" title="'+
      esc(t(CT_VIS[b.visibility] || ""))+'">'+
      '<div class="ct-rail"><span class="ct-dot" style="background:'+esc(color)+'"></span>'+
      (i < blocks.length - 1 ? '<span class="ct-line"></span>' : '')+'</div>'+
      '<div class="ct-row-main"><span class="ct-badge '+badge.cls+'">'+esc(badge.txt)+'</span>'+
      '<span class="ct-label">'+esc(ctEventLabel(b))+'</span>'+
      (b.tokens ? '<span class="ct-tok">+'+esc(ctFmt(b.tokens))+'</span>' : '')+
      '<span class="ct-mini"><span class="ct-mini-fill" style="width:'+
        Math.min(100, (b.tokens || 0) / 5000 * 100).toFixed(1)+'%;background:'+esc(color)+'"></span></span>'+
      ctEye(b.visibility)+'</div></div>';
  });
  html += '</div><div class="ct-detail ct-scroll">'+debugTimelineDetailHtml(data, state, scale)+'</div></div>';

  var label = ctT("第 {N} / {M} 轮", {N:round.index, M:rounds.length}) +
    ' · '+(round.lane === "main" ? t("上下文时间线") : round.lane)+
    (round.model ? ' · '+round.model : '');
  html += '<div class="ct-footer">'+
    '<button class="ct-play" data-ct-play title="'+esc(state.playing ? t("暂停") : t("播放"))+'">'+
      (state.playing ? '⏸' : '▶')+'</button>'+
    '<button class="btn sm" data-ct-prev title="'+esc(t("上一轮"))+'"'+(state.roundIdx <= 0 ? ' disabled' : '')+'>‹</button>'+
    '<input class="ct-range" type=range min=0 max='+(rounds.length - 1)+' value='+state.roundIdx+
      ' data-ct-range aria-label="'+esc(t("上下文时间线"))+'">'+
    '<button class="btn sm" data-ct-next title="'+esc(t("下一轮"))+'"'+
      (state.roundIdx >= rounds.length - 1 ? ' disabled' : '')+'>›</button>'+
    '<span class="ct-round-label" title="'+esc(label)+'">'+esc(label)+'</span>'+
    (round.request_id ? '<button class="btn sm" data-ct-detail="'+esc(round.request_id)+'">'+
      esc(t("查看原始报文"))+'</button>' : '')+
    '<button class="btn sm" data-ct-full title="'+esc(state.fullscreen ? t("退出全屏") : t("全屏"))+'">'+
      (state.fullscreen ? '⤡' : '⛶')+'</button></div>';
  return html + '</div>';
}

async function debugRenderTimeline(body, session){
  body.innerHTML = t("加载中…");
  var data;
  try {
    data = await api("GET", "/api/debug/context?session=" + encodeURIComponent(session || ""));
  } catch(e) { body.innerHTML = _debugGuardError(e); return; }
  if(!data || !(data.rounds || []).length){
    body.innerHTML = debugTimelineMarkup({rounds:[]}, {});
    var rb = body.querySelector("[data-ct-refresh]");
    if(rb) rb.onclick = function(){ debugRenderTimeline(body, session); };
    return;
  }
  var state = {roundIdx:data.rounds.length - 1, activeIdx:null, hovIdx:null,
               hovCat:null, playing:false, fullscreen:false};
  var timer = null;
  function stopPlay(){
    state.playing = false;
    if(timer){ clearInterval(timer); timer = null; }
  }
  function paint(){
    body.innerHTML = debugTimelineMarkup(data, state);
    var st = body.querySelector(".ct-stream");
    if(st) st.scrollTop = st.scrollHeight;
  }
  function highlight(){
    var root = body.querySelector(".ct-root");
    if(!root) return;
    var scale = debugTimelineScale(data, state.roundIdx);
    var idx = state.hovIdx != null ? state.hovIdx : state.activeIdx;
    var cat = state.hovCat;
    root.querySelectorAll("[data-ct-event],[data-ct-seg]").forEach(function(el){
      var isSeg = el.hasAttribute("data-ct-seg");
      var i = parseInt(isSeg ? el.dataset.ctSeg : el.dataset.ctEvent, 10);
      var b = scale.blocks[i];
      if(!b) return;
      var match = cat ? ctColor(b) === cat : (idx != null && idx === i);
      var dim = cat ? !match : (idx != null && !match);
      el.classList.toggle("on", !isSeg && idx === i);
      el.classList.toggle("dim", !!dim);
      if(isSeg) el.style.opacity = dim ? .25 : .75;
    });
    var det = root.querySelector(".ct-detail");
    if(det) det.innerHTML = debugTimelineDetailHtml(data, state, scale);
  }
  function setRound(i){
    stopPlay();
    state.roundIdx = Math.max(0, Math.min(data.rounds.length - 1, i));
    state.activeIdx = null; state.hovIdx = null; state.hovCat = null;
    paint();
  }
  body.onclick = function(ev){
    var el = ev.target.closest("[data-ct-event],[data-ct-seg],[data-ct-cat],[data-ct-detail],"+
      "[data-ct-play],[data-ct-prev],[data-ct-next],[data-ct-full],[data-ct-refresh]");
    if(!el) return;
    if(el.hasAttribute("data-ct-detail")){
      _debugDetailDrawer({id:el.dataset.ctDetail, kind:"openai-req",
        ts:(data.rounds[state.roundIdx] || {}).ts, model:(data.rounds[state.roundIdx] || {}).model,
        session:data.session, subagent:(data.rounds[state.roundIdx] || {}).subagent});
    } else if(el.hasAttribute("data-ct-event") || el.hasAttribute("data-ct-seg")){
      var i = parseInt(el.dataset.ctEvent != null ? el.dataset.ctEvent : el.dataset.ctSeg, 10);
      state.activeIdx = state.activeIdx === i ? null : i;
      highlight();
    } else if(el.hasAttribute("data-ct-play")){
      if(state.playing){ stopPlay(); paint(); return; }
      if(state.roundIdx >= data.rounds.length - 1) state.roundIdx = 0;
      state.playing = true;
      paint();
      timer = setInterval(function(){
        if(state.roundIdx >= data.rounds.length - 1){ stopPlay(); paint(); return; }
        state.roundIdx++;
        state.activeIdx = null; state.hovIdx = null;
        paint();
      }, 900);
    } else if(el.hasAttribute("data-ct-prev")) setRound(state.roundIdx - 1);
    else if(el.hasAttribute("data-ct-next")) setRound(state.roundIdx + 1);
    else if(el.hasAttribute("data-ct-full")){
      state.fullscreen = !state.fullscreen;
      paint();
    } else if(el.hasAttribute("data-ct-refresh")) debugRenderTimeline(body, session);
  };
  body.oninput = function(ev){
    if(ev.target.hasAttribute("data-ct-range")) setRound(parseInt(ev.target.value, 10));
  };
  body.onmouseover = function(ev){
    var el = ev.target.closest("[data-ct-event],[data-ct-seg],[data-ct-cat]");
    if(!el) return;
    if(el.hasAttribute("data-ct-cat")) state.hovCat = el.dataset.ctCat;
    else {
      state.hovCat = null;
      state.hovIdx = parseInt(el.dataset.ctEvent != null ? el.dataset.ctEvent : el.dataset.ctSeg, 10);
    }
    highlight();
  };
  body.onmouseout = function(ev){
    var el = ev.target.closest("[data-ct-event],[data-ct-seg],[data-ct-cat]");
    if(!el) return;
    if(el.hasAttribute("data-ct-cat")) state.hovCat = null;
    else state.hovIdx = null;
    highlight();
  };
  paint();
}
