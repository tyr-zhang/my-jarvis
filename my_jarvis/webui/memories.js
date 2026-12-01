/* memories.js — 长期记忆：查看 / 检索 / 编辑 / 置顶 / 归档 / 删除 + 注入预览 */
"use strict";

register("memories", {title: "记忆", render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>记忆</h1>' +
   '<button class="btn primary" id="mem-new">新建记忆</button>' +
   '<div class="sub">agent 跨会话记住的偏好与约定（保存为同键即更新）。' +
   '「全局」在所有工作区生效；「工作区」记忆随工作区注入、随工作区删除。' +
   '置顶的记忆<b>永远</b>注入提示词，其余按更新时间在预算内注入。</div></div>' +
   '<div class=page-body>' +
   '<div class="panel" id="mem-preview">加载中…</div>' +
   '<div class="tabs" id="mem-tabs">' +
   '<button data-s="all" class="on">全部</button>' +
   '<button data-s="global">全局</button>' +
   '<button data-s="workspace">工作区</button>' +
   '<button data-s="archived">已归档</button></div>' +
   '<div class="form-row" style="margin-bottom:10px">' +
   '<div><input type="text" id="mem-q" placeholder="搜索键 / 内容 / 分类"></div>' +
   '<div><select id="mem-ws"><option value="">工作区：不限</option></select></div></div>' +
   '<div id="mem-list"></div>' + '</div>';

  var scope = "all", wsFilter = "";
  var workspaces = await api("GET", "/api/workspaces").catch(function () { return []; });
  var wsSel = el.querySelector("#mem-ws");
  workspaces.forEach(function (w) {
    var o = document.createElement("option");
    o.value = w.id; o.textContent = (w.type === "project" ? "项目 · " : "临时 · ") + w.name;
    wsSel.appendChild(o);
  });

  el.querySelector("#mem-new").onclick = function () { openEditor(null); };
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
      box.innerHTML = "<h3>提示词注入预览</h3>" +
        "<div class=meta>注入 " + p.injected + " / active " + p.active_total +
        " 条 · " + p.chars + " 字符" + (wsFilter ? " · 工作区 " + esc(wsFilter) : " · 仅全局（未选工作区）") +
        "</div>" +
        (lines.length ? "<div class=out style='max-height:200px'>" + esc(lines.join("\n")) + "</div>"
                      : "<div class=meta>(暂无记忆)</div>");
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
      "<div class=empty>(无记忆——agent 成功执行后觉得值得记住的偏好会自动存；也可手动新建)</div>";
    bind(items);
    loadPreview();
  }

  function card(m) {
    var ws = workspaces.find(function (w) { return w.id === m.workspace_id; });
    return "<div class=item data-id='" + m.id + "'>" +
     "<b>" + esc(m.key) + "</b>" +
     (m.pinned ? " <span class='badge info'>★ 置顶</span>" : "") +
     (m.scope === "global" ? " <span class='badge active'>全局</span>"
       : " <span class='badge candidate'>工作区</span>") +
     (m.category ? " <span class='badge disabled'>" + esc(m.category) + "</span>" : "") +
     " <span class=meta>" + (m.scope === "workspace" && ws ? esc(ws.name) + " · " : "") +
       "更新 " + fmtTime(m.updated_at).slice(0, 16) + " · 来源 " + esc(sourceLabel(m.created_from)) +
       (m.expires_at ? " · 到期 " + esc(m.expires_at.slice(0, 10)) : "") +
       (m.hits ? " · 检索 " + m.hits + " 次" : "") + "</span><br>" +
     esc(String(m.value).slice(0, 200)) +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>编辑</button>" +
     (m.status === "active"
       ? (m.pinned ? "<button class='btn sm' data-act=unpin>取消置顶</button>"
                   : "<button class='btn sm' data-act=pin>置顶</button>") +
         "<button class='btn sm danger' data-act=archive>归档</button>"
       : "<button class='btn sm primary' data-act=restore>恢复</button>") +
     "<button class='btn sm danger' data-act=del>删除</button>" +
     "</div></div>";
  }

  function sourceLabel(s) {
    if (!s) return "—";
    if (s === "manual") return "手动";
    if (s === "migrated") return "迁移";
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
            toast("已归档（不再注入）"); load();
          } else if (act === "restore") {
            await api("PUT", "/api/memories/" + id, {status: "active"});
            toast("已恢复"); load();
          } else if (act === "del") {
            if (!confirm("彻底删除记忆「" + m.key + "」？")) return;
            await api("DELETE", "/api/memories/" + id);
            toast("已删除"); load();
          }
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  /* ── 编辑器 ── */
  function openEditor(m) {
    var isNew = !m;
    m = m || {key: "", value: "", scope: "global", workspace_id: "",
              category: "", pinned: false, expires_at: null};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + (isNew ? "新建记忆" : "编辑 · " + esc(m.key)) + "</h2>" +
     "<button class='btn' id=me-close>关闭</button>" +
     "<button class='btn primary' id=me-save>保存</button></div>" +
     "<div class=form-row>" +
     "<div><label>键（唯一标识，agent 靠它更新）</label>" +
     "<input type=text id=me-key value='" + esc(m.key) + "'></div>" +
     "<div><label>分类（自由填写）</label>" +
     "<input type=text id=me-cat value='" + esc(m.category || "") + "' placeholder='偏好 / 路径 / 约定'></div></div>" +
     "<label>内容</label><textarea id=me-val rows=6>" + esc(m.value) + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>作用域</label><select id=me-scope>" +
       "<option value='global'" + (m.scope === "global" ? " selected" : "") + ">全局（所有工作区）</option>" +
       "<option value='workspace'" + (m.scope === "workspace" ? " selected" : "") + ">工作区</option></select></div>" +
     "<div><label>工作区（作用域=工作区时）</label><select id=me-ws><option value=''>（选择）</option>" +
       workspaces.map(function (x) {
         return "<option value='" + esc(x.id) + "'" + (m.workspace_id === x.id ? " selected" : "") + ">" +
           esc((x.type === "project" ? "项目 · " : "临时 · ") + x.name) + "</option>";
       }).join("") + "</select></div></div>" +
     "<div class=form-row>" +
     "<div><label>到期日期（可选，到期自动归档）</label>" +
     "<input type=date id=me-exp value='" + esc((m.expires_at || "").slice(0, 10)) + "'></div>" +
     "<div><label>置顶</label><select id=me-pin>" +
       "<option value='0'" + (!m.pinned ? " selected" : "") + ">否</option>" +
       "<option value='1'" + (m.pinned ? " selected" : "") + ">是（永远注入）</option></select></div></div>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#me-close").onclick = function () { w.remove(); };
    w.querySelector("#me-save").onclick = async function () {
      var scope = w.querySelector("#me-scope").value;
      var ws = scope === "workspace" ? w.querySelector("#me-ws").value : "";
      if (scope === "workspace" && !ws) { toast("请选择工作区", true); return; }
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
        toast("已保存"); w.remove(); load();
      } catch (e) { toast(e.message, true); }
    };
  }

  await load();
}});
