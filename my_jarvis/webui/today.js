"use strict";

register("today", {title: t("总览"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("总览") + '</h1>' +
   '<button class="btn primary" id="td-new-ws">' + t("新建对话") + '</button>' +
   '<button class="btn" id="td-cmdk">⌘K ' + t("全局搜索") + '</button>' +
   '<button class="btn" id="td-refresh">' + t("刷新") + '</button>' +
   '<div class="sub">' + t("个人 AI 中枢：待确认事项、定时任务结果、连接器健康度、最近工作区与开箱即用场景模板。") + '</div></div>' +
   '<div class="page-body"><div id="td-root">' + t("加载中…") + '</div></div>';

  el.querySelector("#td-new-ws").onclick = function () { location.hash = "#/workspaces"; };
  el.querySelector("#td-cmdk").onclick = function () {
    if (typeof openCommandPalette === "function") openCommandPalette();
  };
  el.querySelector("#td-refresh").onclick = load;

  async function load() {
    var root = el.querySelector("#td-root");
    try {
      var results = await Promise.all([
        api("GET", "/api/dashboard"),
        api("GET", "/api/starter-packs").catch(function () { return []; }),
        api("GET", "/api/config").catch(function () { return null; })
      ]);
      var d = results[0] || {};
      var packs = results[1] || [];
      var cfg = results[2] || {};
      var c = d.counts || {};
      var pendings = d.pending_items || [];
      var runs = d.recent_schedule_runs || [];
      var ws = d.workspaces || [];
      var scs = d.shortcuts || [];
      var keyOk = !!(cfg && cfg.key_status && cfg.key_status.has_key);

      var onboardingHtml = !keyOk
        ? '<div class="panel" style="border-color:var(--accent-dim)">' +
          '<h3>🚀 ' + t("快速上手（3 步就绪）") + '</h3>' +
          '<div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:8px;align-items:center">' +
          '<span class="badge warn">1. ' + t("未检测到模型 API Key") + '</span>' +
          '<button class="btn sm primary" id="td-goto-cfg">' + t("去配置模型 Key →") + '</button>' +
          '<span class="meta">2. ' + t("在下方安装一个场景模板包") + ' · 3. ' + t("在快速对话栏发第一条消息") + '</span>' +
          '</div></div>'
        : "";

      var quickAskHtml =
        '<div class="panel" style="padding:12px 14px">' +
        '<form id="td-quick-form" style="display:flex;gap:8px;align-items:center">' +
        '<input id="td-quick-inp" style="flex:1" placeholder="' + t("快速提问或下达指令（回车直接进入对话）…") + '" autocomplete="off">' +
        '<button class="btn primary" type="submit">' + t("立即发送") + '</button>' +
        '</form></div>';

      var kpiHtml =
        '<div class="kpi-grid">' +
        kpiCard(t("待确认"), c.pending || 0, (c.pending || 0) > 0 ? "warn" : "", "#/workspaces") +
        kpiCard(t("工作区"), c.workspaces || 0, "", "#/workspaces") +
        kpiCard(t("启用技能"), c.skills_active || 0, "", "#/skills") +
        kpiCard(t("快捷指令"), c.shortcuts_active || 0, "", "#/shortcuts") +
        kpiCard(t("工作流"), c.workflows_active || 0, "", "#/workflows") +
        kpiCard(t("定时任务"), c.schedules || 0, "", "#/schedules") +
        kpiCard(t("在线连接器"), c.connectors_online || 0, "", "#/connectors") +
        '</div>';

      var pendingHtml = pendings.length
        ? '<div class="panel"><h3>⏸ ' + t("待确认操作") + ' (' + pendings.length + ')</h3>' +
          pendings.map(function (a) {
            return '<div class="warn-box" style="margin-bottom:8px">' +
              '<div><b>' + esc(a.summary || a.tool_name) + '</b></div>' +
              '<div class="meta">' + t("工具 ") + '<code>' + esc(a.tool_name) + '</code> · ' +
              t("会话 ") + '<span class="mono">' + esc(a.session_id || "—") + '</span></div>' +
              '<div class="actions" style="margin-top:6px">' +
              '<button class="btn sm primary" data-td-ok="' + esc(a.action_id) + '">' + t("批准（仅本次）") + '</button> ' +
              '<button class="btn sm danger" data-td-no="' + esc(a.action_id) + '">' + t("拒绝") + '</button>' +
              '</div></div>';
          }).join("") + '</div>'
        : "";

      var wsHtml =
        '<div class="panel"><h3>' + t("最近工作区") + '</h3>' +
        (ws.length
          ? ws.map(function (w) {
              return '<div class="item" style="padding:8px 12px;cursor:pointer" data-open-ws="' + esc(w.id) + '">' +
                '<b>' + esc(w.name) + '</b> ' +
                '<span class="badge ' + (w.type === "project" ? "info" : "disabled") + '">' +
                (w.type === "project" ? t("项目") : t("临时")) + '</span>' +
                '<div class="meta">' + (w.message_count || 0) + t(" 条消息 · ") +
                fmtTime(w.last_active_at).slice(5, 16) + '</div></div>';
            }).join("")
          : '<div class="empty">' + t("(暂无工作区)") + '</div>') +
        '</div>';

      var runHtml =
        '<div class="panel"><h3>' + t("最近定时任务执行") + '</h3>' +
        (runs.length
          ? runs.map(function (r) {
              var cls = r.status === "ok" ? "active"
                : (String(r.status || "").indexOf("skipped") === 0 ? "candidate" : "destructive");
              return '<div class="item" style="padding:8px 12px">' +
                '<b>' + esc(r.schedule_name || r.schedule_id) + '</b> ' +
                '<span class="badge ' + cls + '">' + esc(r.status) + '</span> ' +
                '<span class="meta">' + esc(fmtTime(r.started_at).slice(5, 16)) + '</span>' +
                (r.summary ? '<div class="meta">' + esc(String(r.summary).slice(0, 120)) + '</div>' : "") +
                '</div>';
            }).join("")
          : '<div class="empty">' + t("(暂无定时任务执行记录)") + '</div>') +
        '</div>';

      var scHtml =
        '<div class="panel"><h3>' + t("常用快捷指令") + '</h3>' +
        (scs.length
          ? '<div class="policy-grid">' + scs.map(function (s) {
              return '<div class="policy-card"><b>' + esc(s.name) + '</b>' +
                '<div class="meta">' + esc(s.description || s.id) + '</div>' +
                '<div style="margin-top:8px"><button class="btn sm" data-goto-sc="' + esc(s.id) + '">' +
                t("前往执行 →") + '</button></div></div>';
            }).join("") + '</div>'
          : '<div class="empty">' + t("(暂无启用的快捷指令——可在下方一键安装场景模板包)") + '</div>') +
        '</div>';

      var packHtml =
        '<div class="panel"><h3>✨ ' + t("场景模板包（Starter Packs）") + '</h3>' +
        '<p class="meta">' + t("开箱即用的跨平台自动化组合，一键导入对应的快捷指令或定时任务（不覆盖已有项）。") + '</p>' +
        '<div class="policy-grid" style="margin-top:10px">' +
        packs.map(function (p) {
          return '<div class="policy-card">' +
            '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">' +
            '<b style="margin:0">' + esc(p.name) + '</b>' +
            '<span class="badge info">' + esc(p.category) + '</span>' +
            (p.installed ? '<span class="badge active">' + t("已安装") + '</span>' : "") +
            '</div>' +
            '<div class="meta" style="margin-top:6px">' + esc(p.summary) + '</div>' +
            '<div style="margin-top:10px">' +
            '<button class="btn sm ' + (p.installed ? "" : "primary") + '" data-install-pack="' + esc(p.id) + '"' +
            (p.installed ? " disabled" : "") + '>' +
            (p.installed ? ("✔ " + t("已安装")) : ("＋ " + t("一键安装"))) +
            '</button></div></div>';
        }).join("") +
        '</div></div>';

      root.innerHTML = onboardingHtml + quickAskHtml + kpiHtml + pendingHtml + '<div class="grid2">' + wsHtml + runHtml + '</div>' + scHtml + packHtml;

      var gotoCfg = root.querySelector("#td-goto-cfg");
      if (gotoCfg) gotoCfg.onclick = function () { location.hash = "#/config"; };
      var qForm = root.querySelector("#td-quick-form");
      if (qForm) {
        qForm.onsubmit = function (e) {
          e.preventDefault();
          var qInp = root.querySelector("#td-quick-inp");
          var txt = (qInp && qInp.value || "").trim();
          if (!txt) return;
          localStorage.setItem("jarvis-quick-ask", txt);
          location.hash = "#/workspaces";
        };
      }

      root.querySelectorAll("[data-kpi-href]").forEach(function (card) {
        card.onclick = function () { location.hash = card.dataset.kpiHref; };
      });
      root.querySelectorAll("[data-open-ws]").forEach(function (item) {
        item.onclick = function () {
          localStorage.setItem("jarvis-ws", item.dataset.openWs);
          if (typeof WS_STATE !== "undefined") WS_STATE.current = item.dataset.openWs;
          location.hash = "#/workspaces";
        };
      });
      root.querySelectorAll("[data-goto-sc]").forEach(function (b) {
        b.onclick = function () { location.hash = "#/shortcuts"; };
      });
      root.querySelectorAll("[data-td-ok]").forEach(function (b) {
        b.onclick = async function () {
          try {
            await api("POST", "/api/confirm", {action_id: b.dataset.tdOk, decision: "approve"});
            toast(t("已批准")); pollStatus(); load();
          } catch (e) { toast(e.message, true); }
        };
      });
      root.querySelectorAll("[data-td-no]").forEach(function (b) {
        b.onclick = async function () {
          try {
            await api("POST", "/api/confirm", {action_id: b.dataset.tdNo, decision: "reject"});
            toast(t("已拒绝")); pollStatus(); load();
          } catch (e) { toast(e.message, true); }
        };
      });
      root.querySelectorAll("[data-install-pack]").forEach(function (b) {
        b.onclick = async function () {
          b.disabled = true;
          try {
            var r = await api("POST", "/api/starter-packs/" + encodeURIComponent(b.dataset.installPack) + "/install");
            toast(r.already_installed ? t("该模板包已安装") : t("模板包安装成功"));
            load();
          } catch (e) {
            toast(e.message, true);
            b.disabled = false;
          }
        };
      });
    } catch (e) {
      root.innerHTML = '<div class="empty">' + esc(e.message) + '</div>';
    }
  }

  function kpiCard(label, val, tone, href) {
    return '<div class="kpi-card' + (tone ? " " + tone : "") + '" data-kpi-href="' + esc(href) + '">' +
      '<div class="kpi-val">' + esc(val) + '</div>' +
      '<div class="kpi-lbl">' + esc(label) + '</div></div>';
  }

  load();
}});
