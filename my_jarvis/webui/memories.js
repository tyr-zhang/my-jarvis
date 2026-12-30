
"use strict";

register("memories", {title: t("记忆"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("记忆") + '</h1>' +
   '<button class="btn primary" id="mem-new">' + t("新建记忆") + '</button>' +
   '<button class="btn" id="mem-export">⬇ ' + t("导出 (.json)") + '</button>' +
   '<div class="sub">' + t("agent 跨会话记住的偏好与约定（保存为同键即更新）。") +
   t("「全局」在所有工作区生效；「工作区」记忆随工作区注入、随工作区删除。") +
   t("置顶的记忆") + '<b>' + t("永远") + '</b>' + t("注入提示词，其余按更新时间在预算内注入。") + '</div></div>' +
   '<div class=page-body>' +
   '<div class="panel" id="mem-preview">' + t("加载中…") + '</div>' +
   '<div class="tabs" id="mem-tabs">' +
   '<button data-s="all" class="on">' + t("全部") + '</button>' +
   '<button data-s="global">' + t("全局") + '</button>' +
   '<button data-s="workspace">' + t("工作区") + '</button>' +
   '<button data-s="archived">' + t("已归档") + '</button></div>' +
   '<div class="form-row" style="margin-bottom:10px">' +
   '<div><input type="text" id="mem-q" placeholder="' + t("搜索键 / 内容 / 分类") + '"></div>' +
   '<div><select id="mem-ws"><option value="">' + t("工作区：不限") + '</option></select></div></div>' +
   '<div id="mem-list"></div>' + '</div>';

  var scope = "all", wsFilter = "";
  var workspaces = await api("GET", "/api/workspaces").catch(function () { return []; });
  var wsSel = el.querySelector("#mem-ws");
  workspaces.forEach(function (w) {
    var o = document.createElement("option");
    o.value = w.id; o.textContent = (w.type === "project" ? t("项目 · ") : t("临时 · ")) + w.name;
    wsSel.appendChild(o);
  });

  el.querySelector("#mem-new").onclick = function () { openEditor(null); };
  el.querySelector("#mem-export").onclick = async function () {
    try {
      var all = await api("GET", "/api/memories?status=" + (scope === "archived" ? "archived" : "active") +
                          (wsFilter ? "&workspace_id=" + encodeURIComponent(wsFilter) : ""));
      var blob = new Blob([JSON.stringify(all, null, 2)], {type: "application/json;charset=utf-8"});
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = "jarvis-memories-" + new Date().toISOString().slice(0, 10) + ".json";
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      toast(t("已导出 ") + (all || []).length + t(" 条记忆"));
    } catch (e) { toast(e.message, true); }
  };
  el.querySelector("#mem-q").oninput = function () { load(); };
  el.querySelector("#mem-ws").onchange = function () {
    wsFilter = this.value; load(); loadPreview(); };
  el.querySelectorAll("#mem-tabs button").forEach(function (b) {
    b.onclick = function () {
      scope = b.dataset.s;
      el.querySelectorAll("#mem-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      load();
    };
  });

  async function loadPreview() {
    var box = el.querySelector("#mem-preview");
    try {
      var p = await api("GET", "/api/memories/preview?workspace_id=" +
                        encodeURIComponent(wsFilter));
      var lines = (p.text || "").split("\n").filter(Boolean).slice(0, 12);
      box.innerHTML = "<h3>" + t("提示词注入预览") + "</h3>" +
        "<div class=meta>" + t("注入 ") + p.injected + " / active " + p.active_total +
        t(" 条 · ") + p.chars + t(" 字符") + (wsFilter ? t(" · 工作区 ") + esc(wsFilter) : t(" · 仅全局（未选工作区）")) +
        "</div>" +
        (lines.length ? "<div class=out style='max-height:200px'>" + esc(lines.join("\n")) + "</div>"
                      : "<div class=meta>" + t("(暂无记忆)") + "</div>") +
        "<div style='margin-top:10px;display:flex;gap:6px;align-items:center'>" +
        "<input type=text id=mem-recall-q placeholder='🧪 " + t("模拟召回测试：输入一句提问，看哪些记忆会被命中") + "' style='flex:1'>" +
        "<button class='btn sm' id=mem-recall-go>" + t("测试召回") + "</button></div>" +
        "<div id=mem-recall-out style='margin-top:6px'></div>";
      var rq = box.querySelector("#mem-recall-q");
      var ro = box.querySelector("#mem-recall-out");
      async function runRecall() {
        var q = (rq.value || "").trim();
        if (!q) { ro.innerHTML = ""; return; }
        ro.innerHTML = "<div class=meta>" + t("检索中…") + "</div>";
        try {
          var r = await api("GET", "/api/memories/preview?workspace_id=" +
                            encodeURIComponent(wsFilter) + "&query=" + encodeURIComponent(q));
          var hits = r.recalled || [];
          ro.innerHTML = hits.length
            ? "<div class=meta style='margin-bottom:4px'>" + t("命中 ") + hits.length + t(" 条相关记忆：") + "</div>" +
              hits.map(function (m) {
                return "<div class=meta style='padding:4px 8px;border-left:2px solid var(--acc);margin-bottom:4px'>" +
                  "<b>" + esc(m.key) + "</b>" + (m.category ? " [" + esc(m.category) + "]" : "") +
                  ": " + esc(String(m.value || "").slice(0, 140)) + "</div>";
              }).join("")
            : "<div class=meta>" + t("未命中任何记忆（仅注入置顶/默认记忆）") + "</div>";
        } catch (e) { ro.innerHTML = "<div class=meta style='color:var(--bad)'>" + esc(e.message) + "</div>"; }
      }
      box.querySelector("#mem-recall-go").onclick = runRecall;
      rq.onkeydown = function (e) { if (e.key === "Enter") { e.preventDefault(); runRecall(); } };
    } catch (e) { box.innerHTML = ""; }
  }

  async function load() {
    var q = [];
    var status = scope === "archived" ? "archived" : "active";
    if (scope === "global") q.push("scope=global");
    if (scope === "workspace") q.push("scope=workspace");
    if (wsFilter) q.push("workspace_id=" + encodeURIComponent(wsFilter));
    var text = el.querySelector("#mem-q").value.trim();
    if (text) q.push("q=" + encodeURIComponent(text));
    q.push("status=" + status);
    var items = await api("GET", "/api/memories?" + q.join("&")).catch(function () { return []; });
    el.querySelector("#mem-list").innerHTML = items.length ? items.map(card).join("") :
      "<div class=empty>" + t("(无记忆——agent 成功执行后觉得值得记住的偏好会自动存；也可手动新建)") + "</div>";
    bind(items);
    loadPreview();
  }

  function card(m) {
    var ws = workspaces.find(function (w) { return w.id === m.workspace_id; });
    return "<div class=item data-id='" + m.id + "'>" +
     "<b>" + esc(m.key) + "</b>" +
     (m.pinned ? " <span class='badge info'>" + t("★ 置顶") + "</span>" : "") +
     (m.scope === "global" ? " <span class='badge active'>" + t("全局") + "</span>"
       : " <span class='badge candidate'>" + t("工作区") + "</span>") +
     (m.category ? " <span class='badge disabled'>" + esc(m.category) + "</span>" : "") +
     " <span class=meta>" + (m.scope === "workspace" && ws ? esc(ws.name) + " · " : "") +
       t("更新 ") + fmtTime(m.updated_at).slice(0, 16) + t(" · 来源 ") + esc(sourceLabel(m.created_from)) +
       (m.expires_at ? t(" · 到期 ") + esc(m.expires_at.slice(0, 10)) : "") +
       (m.hits ? t(" · 检索 ") + m.hits + t(" 次") : "") + "</span><br>" +
     esc(String(m.value).slice(0, 200)) +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>" + t("编辑") + "</button>" +
     (m.status === "active"
       ? (m.pinned ? "<button class='btn sm' data-act=unpin>" + t("取消置顶") + "</button>"
                   : "<button class='btn sm' data-act=pin>" + t("置顶") + "</button>") +
         "<button class='btn sm danger' data-act=archive>" + t("归档") + "</button>"
       : "<button class='btn sm primary' data-act=restore>" + t("恢复") + "</button>") +
     "<button class='btn sm danger' data-act=del>" + t("删除") + "</button>" +
     "</div></div>";
  }

  function sourceLabel(s) {
    if (!s) return "—";
    if (s === "manual") return t("手动");
    if (s === "migrated") return t("迁移");
    if (s.indexOf("agent:") === 0) return "agent";
    return s;
  }

  function bind(items) {
    el.querySelectorAll("#mem-list [data-act]").forEach(function (b) {
      b.onclick = async function () {
        var id = parseInt(b.closest(".item").dataset.id, 10);
        var m = items.find(function (x) { return x.id === id; });
        var act = b.dataset.act;
        try {
          if (act === "edit") { openEditor(m); }
          else if (act === "pin" || act === "unpin") {
            await api("PUT", "/api/memories/" + id, {pinned: act === "pin"});
            load();
          } else if (act === "archive") {
            await api("PUT", "/api/memories/" + id, {status: "archived"});
            toast(t("已归档（不再注入）")); load();
          } else if (act === "restore") {
            await api("PUT", "/api/memories/" + id, {status: "active"});
            toast(t("已恢复")); load();
          } else if (act === "del") {
            if (!confirm(t("彻底删除记忆「") + m.key + t("」？"))) return;
            await api("DELETE", "/api/memories/" + id);
            toast(t("已删除")); load();
          }
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  
  function openEditor(m) {
    var isNew = !m;
    m = m || {key: "", value: "", scope: "global", workspace_id: "",
              category: "", pinned: false, expires_at: null};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建记忆") : t("编辑 · ") + esc(m.key)) + "</h2>" +
     "<button class='btn' id=me-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=me-save>" + t("保存") + "</button></div>" +
     "<div class=form-row>" +
     "<div><label>" + t("键（唯一标识，agent 靠它更新）") + "</label>" +
     "<input type=text id=me-key value='" + esc(m.key) + "'></div>" +
     "<div><label>" + t("分类（自由填写）") + "</label>" +
     "<input type=text id=me-cat value='" + esc(m.category || "") + "' placeholder='" + t("偏好 / 路径 / 约定") + "'></div></div>" +
     "<label>" + t("内容") + "</label><textarea id=me-val rows=6>" + esc(m.value) + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>" + t("作用域") + "</label><select id=me-scope>" +
       "<option value='global'" + (m.scope === "global" ? " selected" : "") + ">" + t("全局（所有工作区）") + "</option>" +
       "<option value='workspace'" + (m.scope === "workspace" ? " selected" : "") + ">" + t("工作区") + "</option></select></div>" +
     "<div><label>" + t("工作区（作用域=工作区时）") + "</label><select id=me-ws><option value=''>" + t("（选择）") + "</option>" +
       workspaces.map(function (x) {
         return "<option value='" + esc(x.id) + "'" + (m.workspace_id === x.id ? " selected" : "") + ">" +
           esc((x.type === "project" ? t("项目 · ") : t("临时 · ")) + x.name) + "</option>";
       }).join("") + "</select></div></div>" +
     "<div class=form-row>" +
     "<div><label>" + t("到期日期（可选，到期自动归档）") + "</label>" +
     "<input type=date id=me-exp value='" + esc((m.expires_at || "").slice(0, 10)) + "'></div>" +
     "<div><label>" + t("置顶") + "</label><select id=me-pin>" +
       "<option value='0'" + (!m.pinned ? " selected" : "") + ">" + t("否") + "</option>" +
       "<option value='1'" + (m.pinned ? " selected" : "") + ">" + t("是（永远注入）") + "</option></select></div></div>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#me-close").onclick = function () { w.remove(); };
    w.querySelector("#me-save").onclick = async function () {
      var scope = w.querySelector("#me-scope").value;
      var ws = scope === "workspace" ? w.querySelector("#me-ws").value : "";
      if (scope === "workspace" && !ws) { toast(t("请选择工作区"), true); return; }
      var exp = w.querySelector("#me-exp").value;
      var body = {
        key: w.querySelector("#me-key").value.trim(),
        value: w.querySelector("#me-val").value,
        category: w.querySelector("#me-cat").value.trim(),
        scope: scope, workspace_id: ws,
        pinned: w.querySelector("#me-pin").value === "1",
        expires_at: exp ? exp + "T23:59:59" : null
      };
      try {
        if (isNew) await api("POST", "/api/memories", body);
        else await api("PUT", "/api/memories/" + m.id, body);
        toast(t("已保存")); w.remove(); load();
      } catch (e) { toast(e.message, true); }
    };
  }

  await load();
}});
