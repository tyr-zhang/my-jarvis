/* shortcuts.js — 快捷指令：一级/二级分类归档、编辑、试跑、录制（浏览器 / 桌面） */
"use strict";

var SC_META = {categories: [], script_kinds: [], tree: []};

register("shortcuts", {title: "快捷指令", render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>快捷指令</h1>' +
   '<button class="btn primary" id="sc-new">新建</button>' +
   '<button class="btn" id="sc-rec-browser">录制网页操作</button>' +
   '<button class="btn" id="sc-rec-ui">录制桌面操作</button>' +
   '<div class="sub">快捷指令 = 一个<b>脚本</b>（单步到位），按「一级/二级」分类归档。' +
   '可在对话里一句话唤起（run_shortcut）、作为工作流节点编排、也可定时执行。' +
   '多步带闸门的流程请用<b>工作流</b>。</div></div>' +
   '<div class=page-body>' +
   '<div class="sc-layout">' +
   '<div class="sc-side" id="sc-tree">加载中…</div>' +
   '<div><div class="tabs" id="sc-tabs">' +
   '<button data-f="all" class="on">全部</button><button data-f="active">启用</button>' +
   '<button data-f="disabled">禁用</button></div>' +
   '<div id="sc-list"></div></div></div>' + '</div>';

  var filter = "all", cat = null, sub = null;

  el.querySelector("#sc-new").onclick = function () { openEditor(null); };
  el.querySelector("#sc-rec-browser").onclick = function () { openRecord("browser"); };
  el.querySelector("#sc-rec-ui").onclick = function () { openRecord("ui"); };
  el.querySelectorAll("#sc-tabs button").forEach(function (b) {
    b.onclick = function () {
      filter = b.dataset.f;
      el.querySelectorAll("#sc-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      load();
    };
  });

  async function loadMeta() {
    SC_META = await api("GET", "/api/shortcut-categories").catch(function () {
      return {categories: [], script_kinds: [], tree: []};
    });
    var h = '<div class="sc-cat' + (cat === null ? " on" : "") + '" data-cat="">全部' +
      '<span class="sc-cnt">' + SC_META.tree.reduce(function (a, t) { return a + t.count; }, 0) + '</span></div>';
    SC_META.tree.forEach(function (t) {
      h += '<div class="sc-cat' + (cat === t.category && sub === null ? " on" : "") +
        '" data-cat="' + esc(t.category) + '">' + esc(t.category) +
        '<span class="sc-cnt">' + t.count + '</span></div>';
      if (cat === t.category) {
        t.subcategories.forEach(function (s) {
          h += '<div class="sc-sub' + (sub === s.name ? " on" : "") + '" data-cat="' +
            esc(t.category) + '" data-sub="' + esc(s.name) + '">' +
            esc(s.name || "(未分组)") + '<span class="sc-cnt">' + s.count + '</span></div>';
        });
      }
    });
    var side = el.querySelector("#sc-tree");
    side.innerHTML = h;
    side.querySelectorAll("[data-cat]").forEach(function (n) {
      n.onclick = function () {
        var c = n.dataset.cat || null;
        var s = n.dataset.sub;
        if (s === undefined) { cat = c; sub = null; } else { cat = c; sub = s; }
        loadMeta(); load();
      };
    });
  }

  async function load() {
    var q = [];
    if (cat) q.push("category=" + encodeURIComponent(cat));
    if (sub !== null) q.push("subcategory=" + encodeURIComponent(sub));
    var items = await api("GET", "/api/shortcuts" + (q.length ? "?" + q.join("&") : ""))
      .catch(function () { return []; });
    var rows = filter === "all" ? items : items.filter(function (s) { return s.status === filter; });
    el.querySelector("#sc-list").innerHTML = rows.length ? rows.map(card).join("") :
      '<div class=empty>(此分类下暂无快捷指令——点「新建」，或直接录制一次人工操作)</div>';
    bind();
  }

  function card(s) {
    var ps = Object.keys(s.params || {});
    return "<div class=item data-id='" + esc(s.id) + "'>" +
     "<b>" + esc(s.name) + "</b> <span class='badge " + esc(s.status) + "'>" + esc(s.status) + "</span>" +
     " <span class='badge " + esc(s.risk) + "'>" + esc(s.risk) + "</span>" +
     " <span class='badge info'>" + esc(s.script_kind) + "</span>" +
     (s.recorded_from !== "manual" ? " <span class='badge info'>" +
        (s.recorded_from === "browser" ? "网页录制" : "桌面录制") + "</span>" : "") +
     " <span class=meta>" + esc(s.id) + " · " + esc(s.category) +
     (s.subcategory ? " / " + esc(s.subcategory) : "") + " · " + esc(s.source) + "</span><br>" +
     esc(s.description) +
     (ps.length ? "<div class=meta>参数: " + esc(ps.join("、")) + "</div>" : "") +
     (s.triggers && s.triggers.length ? "<div class=meta>触发: " + esc(s.triggers.join("、")) + "</div>" : "") +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>编辑</button>" +
     "<button class='btn sm' data-act=run>试跑</button>" +
     (s.status !== "active" ? "<button class='btn sm primary' data-act=enable>启用</button>" :
       "<button class='btn sm danger' data-act=disable>禁用</button>") +
     (s.source === "user" ? "<button class='btn sm danger' data-act=del>删除</button>" : "") +
     "</div></div>";
  }

  function bind() {
    el.querySelectorAll("#sc-list [data-act]").forEach(function (b) {
      b.onclick = async function () {
        var id = b.closest(".item").dataset.id, act = b.dataset.act;
        try {
          if (act === "edit") { openEditor(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "run") { openRun(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "enable" || act === "disable") {
            await api("POST", "/api/shortcuts/" + id + "/status",
                      {status: act === "enable" ? "active" : "disabled"});
            toast("已" + (act === "enable" ? "启用" : "禁用")); loadMeta(); load();
          } else if (act === "del") {
            if (!confirm("删除快捷指令 " + id + "？脚本文件一并删除。")) return;
            await api("DELETE", "/api/shortcuts/" + id);
            toast("已删除"); loadMeta(); load();
          }
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  /* ── 编辑器 ── */
  function openEditor(s) {
    var isNew = !s;
    s = s || {category: "其他", subcategory: "", status: "active", params: {}, triggers: [],
              script_kind: "shell", risk: "write", timeout: 120, script_text: ""};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body>" +
     "<div class=drawer-head><h2>" + (isNew ? "新建快捷指令" : "编辑 " + esc(s.id)) + "</h2>" +
     "<button class='btn' id=sce-close>关闭</button>" +
     "<button class='btn primary' id=sce-save>保存</button></div>" +
     "<div class=form-row>" +
     "<div><label>id" + (isNew ? "（小写字母/数字/连字符）" : "（不可改）") + "</label>" +
     "<input type=text id=sce-id value='" + esc(s.id || "") + "'" + (isNew ? "" : " disabled") + "></div>" +
     "<div><label>名字</label><input type=text id=sce-name value='" + esc(s.name || "") + "'></div>" +
     "</div>" +
     "<label>用途描述（一句话，agent 靠它命中）</label>" +
     "<input type=text id=sce-desc value='" + esc(s.description || "") + "'>" +
     "<div class=form-row>" +
     "<div><label>一级分类</label><select id=sce-cat>" +
       SC_META.categories.map(function (c) {
         return "<option" + (s.category === c ? " selected" : "") + ">" + esc(c) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>二级分类（自由填写）</label>" +
     "<input type=text id=sce-sub value='" + esc(s.subcategory || "") + "' placeholder='如 巡检 / 报表'></div>" +
     "</div>" +
     "<div class=form-row>" +
     "<div><label>脚本类型</label><select id=sce-kind>" +
       SC_META.script_kinds.map(function (k) {
         return "<option" + (s.script_kind === k ? " selected" : "") + ">" + esc(k) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>风险级（决定是否需要确认）</label><select id=sce-risk>" +
       ["readonly", "write", "destructive", "network"].map(function (r) {
         return "<option" + (s.risk === r ? " selected" : "") + ">" + esc(r) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>超时（秒）</label><input type=number id=sce-to value='" + (s.timeout || 120) + "'></div>" +
     "</div>" +
     "<label>脚本内容（文本类可用 {{params.x}} 插值；python 类经 JARVIS_PARAMS 取参数）</label>" +
     "<textarea id=sce-text rows=14>" + esc(s.script_text || "") + "</textarea>" +
     "<label>参数定义 JSON，如 {\"path\": {\"type\":\"string\",\"default\":\"~\",\"required\":false}}</label>" +
     "<textarea id=sce-params rows=5>" + esc(JSON.stringify(s.params || {}, null, 2)) + "</textarea>" +
     "<label>触发说法（逗号分隔，帮助 agent 命中）</label>" +
     "<input type=text id=sce-trig value='" + esc((s.triggers || []).join("，")) + "'>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#sce-close").onclick = function () { w.remove(); };
    w.querySelector("#sce-save").onclick = async function () {
      var params;
      try { params = JSON.parse(w.querySelector("#sce-params").value.trim() || "{}"); }
      catch (e) { toast("参数 JSON 不合法", true); return; }
      var body = {
        id: w.querySelector("#sce-id").value.trim(),
        name: w.querySelector("#sce-name").value.trim(),
        description: w.querySelector("#sce-desc").value.trim(),
        category: w.querySelector("#sce-cat").value,
        subcategory: w.querySelector("#sce-sub").value.trim(),
        script: {kind: w.querySelector("#sce-kind").value,
                 risk: w.querySelector("#sce-risk").value,
                 timeout: parseInt(w.querySelector("#sce-to").value || 120)},
        script_text: w.querySelector("#sce-text").value,
        params: params,
        triggers: w.querySelector("#sce-trig").value.split(/[,，]/)
          .map(function (x) { return x.trim(); }).filter(Boolean),
        status: s.status || "active"
      };
      try {
        if (isNew) await api("POST", "/api/shortcuts", body);
        else await api("PUT", "/api/shortcuts/" + s.id, body);
        toast("已保存"); w.remove(); loadMeta(); load();
      } catch (e) { toast(e.message, true); }
    };
  }

  /* ── 试跑 ── */
  function openRun(s) {
    var names = Object.keys(s.params || {});
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:680px'>" +
     "<div class=drawer-head><h2>试跑 " + esc(s.name) + "</h2>" +
     "<button class='btn' id=scr-close>关闭</button>" +
     "<button class='btn' id=scr-dry>演练</button>" +
     "<button class='btn primary' id=scr-run>执行</button></div>" +
     "<div class=meta>风险级 " + esc(s.risk) + "——按权限引擎判定，可能弹确认。" +
     "演练只执行 readonly。</div>" +
     (names.length ? names.map(function (n) {
       var p = s.params[n] || {};
       return "<label>" + esc(n) + (p.required ? " *" : "") +
         (p.description ? "（" + esc(p.description) + "）" : "") + "</label>" +
         "<input type=text data-p='" + esc(n) + "' value='" +
         esc(p.default === undefined ? "" : String(p.default)) + "'>";
     }).join("") : "<div class=meta style='margin-top:10px'>（无参数）</div>") +
     "<div id=scr-out></div></div>";
    document.body.appendChild(w);
    w.querySelector("#scr-close").onclick = function () { w.remove(); };
    function collect() {
      var p = {};
      w.querySelectorAll("[data-p]").forEach(function (i) {
        if (i.value !== "") p[i.dataset.p] = i.value;
      });
      return p;
    }
    async function go(dry) {
      var out = w.querySelector("#scr-out");
      var watch = confirmWatch(out, "shortcut-" + s.id);
      try {
        var r = await api("POST", "/api/shortcuts/" + s.id + "/run", {params: collect(), dry: dry});
        watch.stop();
        out.innerHTML = "<div class='badge " + (r.ok ? "active" : "destructive") + "'>" +
          (r.ok ? "成功" : "失败") + "</div> <span class=meta>exit " +
          esc(String(r.exit_code)) + " · " + (r.duration_ms || 0) + "ms</span>" +
          "<div class=out>" + esc(r.output || "(无输出)") + "</div>";
      } catch (e) { watch.stop(); out.innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>"; }
    }
    w.querySelector("#scr-dry").onclick = function () { go(true); };
    w.querySelector("#scr-run").onclick = function () { go(false); };
  }

  /* ── 录制 ── */
  function openRecord(mode) {
    var w = document.createElement("div"); w.className = "drawer";
    var isBrowser = mode === "browser";
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>" + (isBrowser ? "录制网页操作" : "录制桌面操作") + "</h2>" +
     "<button class='btn' id=rc-close>关闭</button></div>" +
     (isBrowser ?
       "<div class=meta>会打开一个真实浏览器窗口：照常登录、点击、查询，<b>关掉窗口即结束录制</b>。" +
       "录制中手输的密码会被自动替换为参数占位符，不会明文落盘。</div>" +
       "<label>起始网址（可选）</label><input type=text id=rc-url placeholder='https://example.com/login'>" :
       "<div class=meta>开始后，你在桌面上的点击与键入会被记录（优先记成可定位的界面元素，" +
       "取不到才退回坐标）。完成后点「停止录制」。需要 <b>辅助功能</b> 与 <b>输入监控</b> 两项系统权限。</div>") +
     "<div id=rc-sessions></div>" +
     "<div class=actions style='margin-top:14px'>" +
     "<button class='btn primary' id=rc-start>开始录制</button>" +
     "<button class='btn danger hidden' id=rc-stop>停止录制</button></div>" +
     "<div id=rc-state></div></div>";
    document.body.appendChild(w);
    var rid = null, timer = null;
    function cleanup() { if (timer) clearInterval(timer); timer = null; }
    w.querySelector("#rc-close").onclick = async function () {
      cleanup();
      if (rid) { try { await api("DELETE", "/api/shortcuts/record/" + rid); } catch (e) {} }
      w.remove();
    };
    loadSessions();

    /* 已有会话：页面刷新 / 网关重启后凭这里接续，录制不丢 */
    async function loadSessions() {
      var box = w.querySelector("#rc-sessions");
      var list;
      try { list = await api("GET", "/api/shortcuts/record"); }
      catch (e) { box.innerHTML = ""; return; }
      if (!list.length) { box.innerHTML = ""; return; }
      box.innerHTML = "<label>已有录制会话（刷新或重启后可从这里接续）</label>" +
        list.map(function (r) {
          var cls = r.state === "running" ? "info" :
            (r.state === "finished" ? "active" : "destructive");
          var st = r.state === "running" ? "录制中" :
            (r.state === "finished" ? "已完成" : "失败");
          return "<div class=item style='padding:8px 12px'>" +
            "<b>" + (r.mode === "browser" ? "网页录制" : "桌面录制") + "</b>" +
            " <span class='badge " + cls + "'>" + st + "</span>" +
            " <span class=meta>已 " + r.elapsed_s + "s" +
            (r.url ? " · " + esc(r.url) : "") + "</span>" +
            "<div class=actions>" +
            (r.state === "running" ?
              "<button class='btn sm' data-attach='" + r.rid + "'>接续</button>" +
              "<button class='btn sm danger' data-stop2='" + r.rid + "'>停止</button>" : "") +
            (r.state === "finished" ?
              "<button class='btn sm' data-view='" + r.rid + "'>查看草稿</button>" : "") +
            "<button class='btn sm danger' data-drop2='" + r.rid + "'>丢弃</button>" +
            "</div></div>";
        }).join("");
      box.querySelectorAll("[data-attach]").forEach(function (b) {
        b.onclick = function () { attach(b.dataset.attach); };
      });
      box.querySelectorAll("[data-stop2]").forEach(function (b) {
        b.onclick = async function () {
          try {
            showDraft(await api("POST", "/api/shortcuts/record/" + b.dataset.stop2 + "/stop"));
            loadSessions();
          } catch (e) { toast(e.message, true); }
        };
      });
      box.querySelectorAll("[data-view]").forEach(function (b) {
        b.onclick = async function () {
          try { showDraft(await api("GET", "/api/shortcuts/record/" + b.dataset.view)); }
          catch (e) { toast(e.message, true); }
        };
      });
      box.querySelectorAll("[data-drop2]").forEach(function (b) {
        b.onclick = async function () {
          if (!confirm("丢弃该录制（进程与草稿一并清除）？")) return;
          try {
            await api("DELETE", "/api/shortcuts/record/" + b.dataset.drop2);
            toast("已丢弃"); loadSessions();
          } catch (e) { toast(e.message, true); }
        };
      });
    }

    w.querySelector("#rc-start").onclick = async function () {
      var body = {mode: mode, url: isBrowser ? (w.querySelector("#rc-url").value.trim()) : ""};
      try {
        var r = await api("POST", "/api/shortcuts/record", body);
        attach(r.rid);
        loadSessions();
      } catch (e) {
        w.querySelector("#rc-state").innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>";
      }
    };
    function attach(r) {
      rid = r;
      w.querySelector("#rc-start").classList.add("hidden");
      w.querySelector("#rc-stop").classList.remove("hidden");
      w.querySelector("#rc-state").innerHTML =
        "<div class=meta style='margin-top:12px'>录制中…" +
        (isBrowser ? "（关掉浏览器窗口即结束）" : "（完成后点「停止录制」）") + "</div>";
      cleanup();
      timer = setInterval(tick, 1500);
    }
    w.querySelector("#rc-stop").onclick = async function () {
      cleanup();
      try {
        showDraft(await api("POST", "/api/shortcuts/record/" + rid + "/stop"));
        loadSessions();
      } catch (e) { toast(e.message, true); }
    };
    async function tick() {
      try {
        var r = await api("GET", "/api/shortcuts/record/" + rid);
        if (r.state !== "running") { cleanup(); showDraft(r); loadSessions(); }
        else {
          w.querySelector("#rc-state").innerHTML =
            "<div class=meta style='margin-top:12px'>录制中… 已 " + r.elapsed_s + "s" +
            (isBrowser ? "（关掉浏览器窗口即结束）" : "（完成后点「停止录制」）") + "</div>";
        }
      } catch (e) { cleanup(); }
    }

    function showDraft(r) {
      w.querySelector("#rc-start").classList.add("hidden");
      w.querySelector("#rc-stop").classList.add("hidden");
      if (r.state === "failed") {
        w.querySelector("#rc-state").innerHTML =
          "<div class=warn-box>录制未产出脚本：<br>" +
          esc((r.warnings || []).join("\n") || "未知原因") + "</div>";
        return;
      }
      w.querySelector("#rc-state").innerHTML =
        ((r.warnings || []).length ? "<div class=warn-box>" + esc(r.warnings.join("\n")) + "</div>" : "") +
        "<div class=form-row style='margin-top:10px'>" +
        "<div><label>id</label><input type=text id=rc-id placeholder=my-query></div>" +
        "<div><label>名字</label><input type=text id=rc-name></div></div>" +
        "<label>用途描述</label><input type=text id=rc-desc>" +
        "<div class=form-row>" +
        "<div><label>一级分类</label><select id=rc-cat>" +
          SC_META.categories.map(function (c) {
            return "<option" + (c === (isBrowser ? "网页" : "办公") ? " selected" : "") + ">" + esc(c) + "</option>";
          }).join("") + "</select></div>" +
        "<div><label>二级分类</label><input type=text id=rc-sub></div>" +
        "<div><label>风险级</label><select id=rc-risk>" +
          ["readonly", "write", "destructive", "network"].map(function (x) {
            return "<option" + (x === "write" ? " selected" : "") + ">" + x + "</option>";
          }).join("") + "</select></div></div>" +
        "<label>脚本草稿（" + esc(r.script_kind) + "，可直接改）</label>" +
        "<textarea id=rc-text rows=16>" + esc(r.script_text) + "</textarea>" +
        (Object.keys(r.params || {}).length ?
          "<label>自动抽出的参数（清洗明文凭据产生）</label><textarea id=rc-params rows=5>" +
          esc(JSON.stringify(r.params, null, 2)) + "</textarea>" : "") +
        "<div class=actions style='margin-top:12px'>" +
        "<button class='btn primary' id=rc-save>保存为快捷指令</button>" +
        "<button class='btn danger' id=rc-drop>丢弃</button></div>";
      w.querySelector("#rc-drop").onclick = async function () {
        try { await api("DELETE", "/api/shortcuts/record/" + rid); } catch (e) {}
        rid = null; w.remove();
      };
      w.querySelector("#rc-save").onclick = async function () {
        var params = {};
        var pe = w.querySelector("#rc-params");
        if (pe) { try { params = JSON.parse(pe.value.trim() || "{}"); }
                  catch (e) { toast("参数 JSON 不合法", true); return; } }
        try {
          await api("POST", "/api/shortcuts/record/" + rid + "/save", {
            id: w.querySelector("#rc-id").value.trim(),
            name: w.querySelector("#rc-name").value.trim(),
            description: w.querySelector("#rc-desc").value.trim(),
            category: w.querySelector("#rc-cat").value,
            subcategory: w.querySelector("#rc-sub").value.trim(),
            script: {risk: w.querySelector("#rc-risk").value, timeout: 300},
            script_text: w.querySelector("#rc-text").value,
            params: params
          });
          toast("已保存为快捷指令"); rid = null; w.remove(); loadMeta(); load();
        } catch (e) { toast(e.message, true); }
      };
    }
  }

  await loadMeta();
  await load();
}});
