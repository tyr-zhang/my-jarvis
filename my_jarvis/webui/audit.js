"use strict";

var AUDIT_TIMER=null;
function stopAuditTimer(){if(AUDIT_TIMER){clearInterval(AUDIT_TIMER);AUDIT_TIMER=null}}
function resumeAuditTimer(box){
  stopAuditTimer();
  if(box && box.checked) AUDIT_TIMER=setInterval(load, 6000);
}

register("audit", {title: t("审计与用量"), render: function (el) {
  var page = 1, size = 25, activeTab = "log";
  onViewUnmount(stopAuditTimer);
  el.innerHTML =
   '<div class="page-head"><h1>' + t("审计与用量") + '</h1>' +
   '<div class="sub">' + t("全量工具调用审计（点击任意行查看完整参数详情），以及本地 Token 上下文与工具调用统计。") + '</div></div>' +
   '<div class="page-body">' +
   '<div class="tabs" id="au-main-tabs">' +
   '<button data-at="log" class="on">' + t("审计日志") + '</button>' +
   '<button data-at="usage">' + t("用量与成本") + '</button></div>' +
   '<div id="au-tab-log">' +
   '<div class="panel"><div class="form-row">' +
   '<div><label>' + t("判定") + '</label><select id="au-decision"><option value="">' + t("全部") + '</option>' +
   '<option>allow</option><option>confirm</option><option>deny</option></select></div>' +
   '<div><label>' + t("工具") + '</label><input type="text" id="au-tool" placeholder="run_command"></div>' +
   '<div><label>' + t("入口") + '</label><select id="au-entrance"><option value="">' + t("全部") + '</option>' +
   '<option>cli</option><option>web</option><option>wecom</option><option>whatsapp</option><option>system</option>' +
   '</select></div>' +
   '<div><label>' + t("工作区") + '</label><input type="text" id="au-ws" placeholder="proj-xxxx"></div>' +
   '<div><label>' + t("起始时间 (ISO)") + '</label><input type="text" id="au-since" placeholder="2026-12-01"></div>' +
   '</div>' +
   '<div style="margin-top:12px;display:flex;align-items:center;gap:12px;flex-wrap:wrap">' +
   '<button class="btn primary" id="au-query">' + t("查询") + '</button>' +
   '<button class="btn sm" id="au-today">' + t("今天") + '</button>' +
   '<button class="btn sm" id="au-7d">' + t("近 7 天") + '</button>' +
   '<button class="btn sm" id="au-reset">' + t("重置") + '</button>' +
   '<button class="btn sm" id="au-export">⬇ ' + t("导出 CSV") + '</button>' +
   '<label style="display:inline-flex;align-items:center;gap:6px;margin:0">' +
   '<input type="checkbox" id="au-failed" style="width:auto">' + t("仅看失败/拒绝") + '</label>' +
   '<label style="display:inline-flex;align-items:center;gap:6px;margin:0">' +
   '<input type="checkbox" id="au-auto" style="width:auto">' + t("自动刷新") + '</label>' +
   '<span class="meta" id="au-total"></span></div></div>' +
   '<div id="au-list"></div>' +
   '<div style="margin:14px 0"><button class="btn" id="au-prev">‹ ' + t("上一页") + '</button> ' +
   '<span class="mono" id="au-page"></span> <button class="btn" id="au-next">' + t("下一页") + ' ›</button></div>' +
   '</div>' +
   '<div id="au-tab-usage" class="hidden"></div>' +
   '</div>';

  el.querySelectorAll("#au-main-tabs button").forEach(function (b) {
    b.onclick = function () {
      activeTab = b.dataset.at;
      el.querySelectorAll("#au-main-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      el.querySelector("#au-tab-log").classList.toggle("hidden", activeTab !== "log");
      el.querySelector("#au-tab-usage").classList.toggle("hidden", activeTab !== "usage");
      if (activeTab === "usage") { stopAuditTimer(); loadUsage(); }
      else resumeAuditTimer(el.querySelector("#au-auto"));
    };
  });

  var dateStr = function (daysAgo) {
    var d = new Date();
    d.setDate(d.getDate() - daysAgo);
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" +
      String(d.getDate()).padStart(2, "0");
  };
  el.querySelector("#au-today").onclick = function () {
    el.querySelector("#au-since").value = dateStr(0); page = 1; load();
  };
  el.querySelector("#au-7d").onclick = function () {
    el.querySelector("#au-since").value = dateStr(6); page = 1; load();
  };
  el.querySelector("#au-reset").onclick = function () {
    ["decision", "tool", "entrance", "ws", "since"].forEach(function (id) {
      el.querySelector("#au-" + id).value = "";
    });
    el.querySelector("#au-failed").checked = false;
    el.querySelector("#au-auto").checked = false;
    stopAuditTimer();
    page = 1; load();
  };
  el.querySelector("#au-export").onclick = async function () {
    var btn = el.querySelector("#au-export");
    btn.disabled = true;
    try {
      var r = await fetch(API_PREFIX + "/api/audit/export" + buildQuery(false),
        { headers: { "X-Jarvis-Token": TOKEN } });
      if (!r.ok) throw new Error("HTTP " + r.status);
      var blob = await r.blob();
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url; a.download = "jarvis-audit-" + dateStr(0) + ".csv";
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      toast(t("已导出 CSV"));
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; }
  };
  el.querySelector("#au-auto").onchange = function () { resumeAuditTimer(this); };
  el.querySelector("#au-query").onclick = function () { page = 1; load(); };
  el.querySelector("#au-failed").onchange = function () { page = 1; load(); };
  el.querySelector("#au-prev").onclick = function () { if (page > 1) { page--; load(); } };
  el.querySelector("#au-next").onclick = function () { page++; load(); };

  var qs = (location.hash.split("?")[1] || "");
  if (qs) {
    var usp = new URLSearchParams(qs);
    if (usp.get("decision")) el.querySelector("#au-decision").value = usp.get("decision");
    if (usp.get("tool")) el.querySelector("#au-tool").value = usp.get("tool");
    if (usp.get("entrance")) el.querySelector("#au-entrance").value = usp.get("entrance");
    if (usp.get("workspace_id")) el.querySelector("#au-ws").value = usp.get("workspace_id");
    if (usp.get("tab") === "usage") {
      el.querySelector('#au-main-tabs button[data-at="usage"]').click();
    }
  }

  function openDetail(item) {
    var d = document.createElement("div");
    d.className = "drawer";
    var pretty = item.params_json || "{}";
    try { pretty = JSON.stringify(JSON.parse(pretty), null, 2); } catch (e) {}
    var wid = item.workspace_id || item.session_id || "";
    d.innerHTML = "<div class=drawer-body style='max-width:720px'>" +
      "<div class=drawer-head><h2>" + t("审计详情 #") + esc(item.id) + "</h2>" +
      (wid ? "<button class='btn sm' id=ad-open-ws>" + t("打开所属工作区") + "</button>" : "") +
      "<button class='btn' id=ad-close>" + t("关闭") + "</button></div>" +
      "<div class=policy-grid style='margin:10px 0'>" +
      "<div class=policy-card><b>" + t("工具与入口") + "</b><div class=meta>" + esc(item.tool_name) + " · " + esc(item.entrance) + "</div></div>" +
      "<div class=policy-card><b>" + t("判定与规则") + "</b><div class=meta>" + esc(item.decision) + " · " + esc(item.matched_rule || "—") + "</div></div>" +
      "<div class=policy-card><b>" + t("退出码与耗时") + "</b><div class=meta>exit=" + (item.exit_code == null ? "—" : esc(item.exit_code)) +
      " · " + (item.duration_ms == null ? "—" : esc(item.duration_ms) + "ms") + "</div></div>" +
      "<div class=policy-card><b>" + t("时间与会话") + "</b><div class=meta>" + esc(fmtTime(item.ts)) + " · " + esc(wid || "—") + "</div></div>" +
      "</div>" +
      "<label>" + t("完整调用参数 (JSON)") + "</label>" +
      "<pre class='out' style='max-height:360px'>" + esc(pretty) + "</pre></div>";
    document.body.appendChild(d);
    d.querySelector("#ad-close").onclick = function () { d.remove(); };
    var wsBtn = d.querySelector("#ad-open-ws");
    if (wsBtn) {
      wsBtn.onclick = function () {
        localStorage.setItem("jarvis-ws", wid);
        if (typeof WS_STATE !== "undefined") WS_STATE.current = wid;
        d.remove();
        location.hash = "#/workspaces";
      };
    }
  }

  function buildQuery(withPage) {
    var q = withPage === false ? "?" : ("?page=" + page + "&size=" + size);
    var d = el.querySelector("#au-decision").value; if (d) q += "&decision=" + encodeURIComponent(d);
    var tool = el.querySelector("#au-tool").value.trim(); if (tool) q += "&tool_name=" + encodeURIComponent(tool);
    var en = el.querySelector("#au-entrance").value; if (en) q += "&entrance=" + encodeURIComponent(en);
    var ws = el.querySelector("#au-ws").value.trim(); if (ws) q += "&workspace_id=" + encodeURIComponent(ws);
    var since = el.querySelector("#au-since").value.trim(); if (since) q += "&since=" + encodeURIComponent(since);
    if (el.querySelector("#au-failed").checked) q += "&only_failed=true";
    return q;
  }

  async function load() {
    try {
      var data = await api("GET", "/api/audit" + buildQuery());
      el.querySelector("#au-total").textContent = t("共 ") + data.total + t(" 条");
      el.querySelector("#au-page").textContent = page + " / " + Math.max(1, Math.ceil(data.total / size));
      var items = data.items || [];
      el.querySelector("#au-list").innerHTML = items.length
        ? "<table><tr><th>" + t("时间") + "</th><th>" + t("入口") + "</th><th>" + t("工作区") + "</th><th>" + t("工具") + "</th><th>" + t("判定") + "</th><th>" + t("规则") + "</th>" +
          "<th>exit</th><th>ms</th><th>" + t("参数（点击行查看详情）") + "</th></tr>" +
          items.map(function (a, idx) {
            var cls = a.decision === "allow" ? "active" : (a.decision === "confirm" ? "candidate" : "destructive");
            var params = "";
            try { params = JSON.stringify(JSON.parse(a.params_json || "{}")); } catch (e) { params = a.params_json || ""; }
            return "<tr class='audit-row' data-aidx='" + idx + "'>" +
              "<td class=mono>" + esc(fmtTime(a.ts)) + "</td><td class=mono>" + esc(a.entrance) + "</td>" +
              "<td class=mono>" + esc(a.workspace_id || a.session_id || "") + "</td><td class=mono><b>" + esc(a.tool_name) + "</b></td>" +
              "<td><span class='badge " + cls + "'>" + esc(a.decision) + "</span></td>" +
              "<td class=mono>" + esc(a.matched_rule || "") + "</td>" +
              "<td class=mono>" + (a.exit_code == null ? "—" : esc(a.exit_code)) + "</td>" +
              "<td class=mono>" + (a.duration_ms == null ? "—" : esc(a.duration_ms)) + "</td>" +
              "<td class=mono>" + esc(params.slice(0, 100)) + "</td></tr>";
          }).join("") + "</table>"
        : "<div class=empty>" + t("(无记录)") + "</div>";
      el.querySelectorAll(".audit-row").forEach(function (tr) {
        tr.onclick = function () { openDetail(items[Number(tr.dataset.aidx)]); };
      });
    } catch (e) {
      el.querySelector("#au-list").innerHTML = "<div class=empty>" + esc(e.message) + "</div>";
    }
  }

  async function loadUsage() {
    var box = el.querySelector("#au-tab-usage");
    box.innerHTML = t("加载中…");
    try {
      var u = await api("GET", "/api/usage?days=14");
      var unitPrice = parseFloat(localStorage.getItem("jarvis-price-per-1m") || "2.0");
      if (isNaN(unitPrice) || unitPrice < 0) unitPrice = 2.0;
      var llm = u.llm_usage || {};
      var realTok = llm.total_tokens || 0;
      var inTok = llm.input_tokens || 0;
      var cachedTok = llm.cached_tokens || 0;
      var cacheRate = inTok > 0 ? Math.round(cachedTok * 1000 / inTok) / 10 : 0;
      var billingTok = realTok > 0 ? realTok : (u.total_context_tokens || 0);
      var estCost = (billingTok / 1000000 * unitPrice).toFixed(4);
      var wsList = u.by_workspace || [];
      var maxTok = wsList.reduce(function (m, w) { return Math.max(m, w.tokens || 0); }, 1);
      var byModel = llm.by_model || [];

      box.innerHTML =
        '<div class="kpi-grid">' +
        '<div class="kpi-card"><div class="kpi-val">' + esc(realTok) + '</div><div class="kpi-lbl">' + t("累计真实 Token（LLM 实测）") + '</div></div>' +
        '<div class="kpi-card"><div class="kpi-val">' + esc(cacheRate) + '%</div><div class="kpi-lbl">' + t("Prompt Cache 命中率") + ' (' + esc(cachedTok) + ' tok)</div></div>' +
        '<div class="kpi-card"><div class="kpi-val">' + esc(u.total_context_tokens || 0) + '</div><div class="kpi-lbl">' + t("当前会话上下文总 Token") + '</div></div>' +
        '<div class="kpi-card"><div class="kpi-val">' + esc(u.total_audit_calls || 0) + '</div><div class="kpi-lbl">' + t("累计工具调用次数") + '</div></div>' +
        '<div class="kpi-card"><div class="kpi-val" id="us-est-cost">¥' + esc(estCost) + '</div><div class="kpi-lbl">' + t("估算参考成本") + '</div></div>' +
        '</div>' +
        (byModel.length
          ? '<div class="panel"><h3>' + t("按模型真实 Token 用量") + '</h3>' +
            '<table><tr><th>' + t("模型") + '</th><th>' + t("调用") + '</th><th>' + t("输入") + '</th><th>' + t("缓存命中") + '</th><th>' + t("输出") + '</th><th>' + t("总 Token") + '</th></tr>' +
            byModel.map(function (m) {
              return '<tr><td class=mono>' + esc(m.model || "-") + '</td><td class=mono>' + esc(m.calls || 0) +
                '</td><td class=mono>' + esc(m.input_tokens || 0) + '</td><td class=mono>' + esc(m.cached_tokens || 0) +
                '</td><td class=mono>' + esc(m.output_tokens || 0) + '</td><td class=mono>' + esc(m.total_tokens || 0) + '</td></tr>';
            }).join("") + '</table></div>'
          : '') +
        '<div class="panel"><h3>' + t("参考单价设置（本地估算，不上传）") + '</h3>' +
        '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
        '<label style="margin:0">' + t("每百万 Token 参考单价 (¥)：") + '</label>' +
        '<input type="number" step="0.1" min="0" id="us-price" value="' + esc(unitPrice) + '" style="width:120px">' +
        '<button class="btn sm" id="us-price-save">' + t("更新估算") + '</button></div></div>' +
        '<div class="grid2">' +
        '<div class="panel"><h3>' + t("工作区上下文 Token 排行") + '</h3>' +
        (wsList.length
          ? wsList.slice(0, 10).map(function (w) {
              var pct = Math.max(2, Math.round((w.tokens || 0) * 100 / maxTok));
              return '<div style="margin-bottom:8px"><div style="display:flex;justify-content:space-between;font-size:12.5px">' +
                '<span>' + esc(w.name) + '</span><span class="mono">' + esc(w.tokens) + ' tok</span></div>' +
                '<div class="usage-bar"><div class="usage-bar-fill" style="width:' + pct + '%"></div></div></div>';
            }).join("")
          : '<div class="empty">' + t("(暂无会话数据)") + '</div>') +
        '</div>' +
        '<div class="panel"><h3>' + t("高频工具 Top 10") + '</h3>' +
        ((u.top_tools || []).length
          ? '<table><tr><th>' + t("工具") + '</th><th>' + t("次数") + '</th><th>' + t("平均耗时(ms)") + '</th><th>' + t("失败") + '</th></tr>' +
            u.top_tools.map(function (x) {
              return '<tr><td class=mono>' + esc(x.tool_name) + '</td><td class=mono>' + esc(x.total) +
                '</td><td class=mono>' + esc(x.avg_duration_ms) + '</td><td class=mono>' + esc(x.failed || 0) + '</td></tr>';
            }).join("") + '</table>'
          : '<div class="empty">' + t("(暂无工具调用记录)") + '</div>') +
        '</div></div>' +
        '<div class="panel"><h3>' + t("近 14 天工具调用趋势") + '</h3>' +
        ((u.by_day || []).length
          ? '<table><tr><th>' + t("日期") + '</th><th>' + t("总调用") + '</th><th>' + t("需确认") + '</th><th>' + t("失败/拒绝") + '</th></tr>' +
            u.by_day.map(function (x) {
              return '<tr><td class=mono>' + esc(x.day) + '</td><td class=mono>' + esc(x.total) +
                '</td><td class=mono>' + esc(x.confirmed || 0) + '</td><td class=mono>' + esc(x.failed || 0) + '</td></tr>';
            }).join("") + '</table>'
          : '<div class="empty">' + t("(暂无每日统计)") + '</div>') +
        '</div>';

      box.querySelector("#us-price-save").onclick = function () {
        var v = parseFloat(box.querySelector("#us-price").value || "2.0");
        if (isNaN(v) || v < 0) v = 0;
        localStorage.setItem("jarvis-price-per-1m", String(v));
        box.querySelector("#us-est-cost").textContent = "¥" + (billingTok / 1000000 * v).toFixed(4);
        toast(t("已更新估算单价"));
      };
    } catch (e) {
      box.innerHTML = "<div class=empty>" + esc(e.message) + "</div>";
    }
  }

  load();
}});
