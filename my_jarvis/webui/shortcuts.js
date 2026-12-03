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
     esc(String(s.description || "").split("\n").slice(0, 2).join("\n")) +
     (ps.length ? "<div class=meta>参数: " + esc(ps.join("、")) + "</div>" : "") +
     (s.triggers && s.triggers.length ? "<div class=meta>触发: " + esc(s.triggers.join("、")) + "</div>" : "") +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>编辑</button>" +
     "<button class='btn sm' data-act=run>试跑</button>" +
     "<button class='btn sm' data-act=debug>调试</button>" +
     (s.recorded_from !== "manual" ? "<button class='btn sm' data-act=rerecord>重录</button>" : "") +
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
          else if (act === "debug") { openDebug(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "rerecord") { openRecord(s.recorded_from, s.id); }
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
     "<label>操作说明（第一句一句话总结，agent 靠它命中；下面可写操作步骤）</label>" +
     "<textarea id=sce-desc rows=4>" + esc(s.description || "") + "</textarea>" +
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

  /* ── 调试（逐行执行回放）── */
  function openDebug(s) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>调试 · " + esc(s.name) + "</h2>" +
     "<button class='btn' id=dbg-close>关闭</button>" +
     "<button class='btn primary' id=dbg-run>逐行执行</button></div>" +
     '<div class=meta>逐行执行脚本（shell 逐行；jxa/python 整体），每行显示命令、输出、耗时——定位哪行有问题。</div>' +
     (s.script_kind === "shell" ? "" : '<div class=meta>' + esc(s.script_kind) + ' 类型不做逐行拆分，整体执行后分段展示。</div>') +
     '<div id=dbg-out></div></div>';
    document.body.appendChild(w);
    w.querySelector("#dbg-close").onclick = function () { w.remove(); };
    w.querySelector("#dbg-run").onclick = async function () {
      var out = w.querySelector("#dbg-out");
      var watch = confirmWatch(out, "debug-" + s.id);
      try {
        var r = await api("POST", "/api/shortcuts/" + s.id + "/debug-run");
        watch.stop();
        if (r.ok === false) { out.innerHTML = "<div class=warn-box>" + esc(r.error) + "</div>"; return; }
        var lines = (r.results || []).map(function (x) {
          var cls = x.exit_code === 0 ? "ok" : "fail";
          var icon = x.exit_code === 0 ? "✔" : "✘";
          return "<div style='margin:6px 0'>" +
            "<div style='font:12px var(--mono,monospace);color:var(--dim)'>" +
              "第" + x.line + "行 · " + x.duration_ms + "ms</div>" +
            "<div style='font:13px var(--mono,monospace);color:var(--bright)'>" + icon + " " + esc(x.cmd) + "</div>" +
            (x.output ? "<div class=out style='margin-top:4px;max-height:180px'>" + esc(x.output) + "</div>" : "") +
            "</div>";
        }).join("");
        var badge = r.ok ? "<span class='badge active'>✔ 全部通过</span>"
          : "<span class='badge destructive'>✘ 有失败行</span>";
        var fixBtn = r.ok ? "" :
          "<div style='margin-top:14px'>" +
          "<button class='btn' id=dbg-fix>🔧 AI 修复</button>" +
          "<span class=meta id=dbg-fix-out style='margin-left:10px'></span></div>";
        out.innerHTML = "<div style='margin-bottom:10px'>" + badge +
          " <span class=meta>" + (r.total_lines || 1) + " 行 · " + (r.kind || "") + "</span></div>" + lines + fixBtn;
        var fb = out.querySelector("#dbg-fix");
        if (fb) {
          fb.onclick = async function () {
            var fo = out.querySelector("#dbg-fix-out");
            fo.textContent = "AI 分析中…";
            try {
              var fr = await api("POST", "/api/shortcuts/" + s.id + "/fix");
              fo.textContent = "";
              if (fr.ok === false) { toast(fr.error, true); return; }
              if (fr.message) { toast(fr.message); return; }
              out.innerHTML += "<div class=panel style='margin-top:14px'>" +
                "<h3>🔧 AI 修复建议</h3>" +
                "<div class=meta style='margin:8px 0'>" + esc(fr.explanation) + "</div>" +
                "<div class=form-row>" +
                "<div><label>原始脚本</label>" +
                "<textarea rows=10 readonly style='opacity:.6'>" + esc(fr.original) + "</textarea></div>" +
                "<div><label>修复后</label>" +
                "<textarea id=dbg-fixed rows=10>" + esc(fr.fixed) + "</textarea></div></div>" +
                "<div class=actions style='margin-top:10px'>" +
                "<button class='btn primary' id=dbg-apply>应用修复</button></div></div>";
              out.querySelector("#dbg-apply").onclick = async function () {
                var fixed = out.querySelector("#dbg-fixed").value;
                try {
                  await api("PUT", "/api/shortcuts/" + s.id,
                            {name: s.name, description: s.description,
                             category: s.category, subcategory: s.subcategory,
                             script: {kind: s.script_kind, risk: s.risk, timeout: s.timeout},
                             script_text: fixed, params: s.params, triggers: s.triggers});
                  toast("已应用修复，可重新调试");
                  w.remove(); load();
                } catch (e) { toast(e.message, true); }
              };
            } catch (e) { fo.textContent = ""; toast(e.message, true); }
          };
        }
      } catch (e) { watch.stop(); out.innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>"; }
    };
  }

  /* ── 录制 ── */
  async function openRecord(mode, overwriteId) {
    var w = document.createElement("div"); w.className = "drawer";
    var isBrowser = mode === "browser";
    // 重录：先拉现有数据预填表单
    var existing = null;
    if (overwriteId) {
      existing = await api("GET", "/api/shortcuts/" + overwriteId).catch(function () { return null; });
    }
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>" + (isBrowser ? "录制网页操作" : "录制桌面操作") + "</h2>" +
     "<button class='btn' id=rc-close>关闭</button></div>" +
     (isBrowser ?
       (overwriteId ? "<div class=warn-box>重录模式：录制完成后将<b>覆盖</b>现有快捷指令。</div>" : "") +
       "<div class=meta>会打开一个真实浏览器窗口：照常登录、点击、查询，<b>关掉窗口即结束录制</b>。" +
       "录制中手输的密码会被自动替换为参数占位符，不会明文落盘。</div>" +
       "<label>起始网址（可选）</label><input type=text id=rc-url placeholder='https://example.com/login'>" :
       "<div class=meta>开始后，你在桌面上的点击与键入会被记录（优先记成可定位的界面元素，" +
       "取不到才退回坐标）。完成后点「停止录制」。macOS 需 <b>辅助功能</b> 与 <b>输入监控</b> " +
       "两项系统授权；Windows 无需授权。</div>") +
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
        "<div class=actions style='margin-top:10px'>" +
        "<button class='btn' id=rc-refine>✨ 智能整理（AI）</button>" +
        "<span class=meta id=rc-refine-out style='margin-left:10px'></span></div>" +
        "<div class=form-row style='margin-top:10px'>" +
        "<div><label>id" + (existing ? "（重录·不可改）" : "") + "</label>" +
        "<input type=text id=rc-id value='" + esc((existing && existing.id) || "") + "'" +
        (existing ? " readonly" : "") + "></div>" +
        "<div><label>名字</label><input type=text id=rc-name value='" +
        esc((existing && existing.name) || "") + "'></div></div>" +
        "<label>操作说明（第一句一句话总结，下面可写操作步骤）</label>" +
        "<textarea id=rc-desc rows=4>" + esc((existing && existing.description) || "") + "</textarea>" +
        "<div class=form-row>" +
        "<div><label>一级分类</label><select id=rc-cat>" +
          SC_META.categories.map(function (c) {
            var def = existing ? existing.category : (isBrowser ? "网页" : "办公");
            return "<option" + (c === def ? " selected" : "") + ">" + esc(c) + "</option>";
          }).join("") + "</select></div>" +
        "<div><label>二级分类</label><input type=text id=rc-sub value='" +
        esc((existing && existing.subcategory) || "") + "'></div>" +
        "<div><label>风险级</label><select id=rc-risk>" +
          ["readonly", "write", "destructive", "network"].map(function (x) {
            return "<option" + (x === "write" ? " selected" : "") + ">" + x + "</option>";
          }).join("") + "</select></div></div>" +
        "<label>脚本草稿（" + esc(r.script_kind) + "，可直接改）</label>" +
        "<textarea id=rc-text rows=16>" + esc(r.script_text) + "</textarea>" +
        // 参数区始终显示：桌面录制不会自动抽参，但可手工把脚本里的
        // 文本/路径抽成参数（jxa 用 {{params.x}} 插值；python 读 JARVIS_PARAMS）
        "<label>参数（可空。jxa 脚本里写 {{params.名}}；python 脚本自行解析 JARVIS_PARAMS）</label>" +
        "<textarea id=rc-params rows=4 placeholder='{}'>" +
        esc(JSON.stringify(r.params || {}, null, 2)) + "</textarea>" +
        "<div class=actions style='margin-top:12px'>" +
        "<button class='btn primary' id=rc-save>保存为快捷指令</button>" +
        "<button class='btn danger' id=rc-drop>丢弃</button></div>";
      w.querySelector("#rc-drop").onclick = async function () {
        try { await api("DELETE", "/api/shortcuts/record/" + rid); } catch (e) {}
        rid = null; w.remove();
      };
      var refineBtn = w.querySelector("#rc-refine");
      if (refineBtn) {
        refineBtn.onclick = async function () {
          var out2 = w.querySelector("#rc-refine-out");
          out2.textContent = "AI 整理中…";
          try {
            var r = await api("POST", "/api/shortcuts/record/" + rid + "/refine");
            if (r.ok === false) { out2.textContent = ""; toast(r.error, true); return; }
            var d = r.refined;
            if (d.id && w.querySelector("#rc-id") && !w.querySelector("#rc-id").readOnly) {
              w.querySelector("#rc-id").value = d.id;
            }
            if (d.name) w.querySelector("#rc-name").value = d.name;
            if (d.description) w.querySelector("#rc-desc").value = d.description;
            if (d.category) {
              var catSel = w.querySelector("#rc-cat");
              [...catSel.options].forEach(function(o) { if (o.value === d.category) o.selected = true; });
            }
            if (d.subcategory) w.querySelector("#rc-sub").value = d.subcategory;
            if (d.script_text) w.querySelector("#rc-text").value = d.script_text;
            if (d.params && Object.keys(d.params).length) {
              var pe = w.querySelector("#rc-params");
              if (pe) pe.value = JSON.stringify(d.params, null, 2);
            }
            out2.textContent = "";
            toast("已智能整理，可编辑后保存");
          } catch (e) { out2.textContent = ""; toast(e.message, true); }
        };
      }
      w.querySelector("#rc-save").onclick = async function () {
        var params = {};
        var pe = w.querySelector("#rc-params");
        if (pe) { try { params = JSON.parse(pe.value.trim() || "{}"); }
                  catch (e) { toast("参数 JSON 不合法", true); return; } }
        try {
          var body = {
            id: overwriteId || w.querySelector("#rc-id").value.trim(),
            name: w.querySelector("#rc-name").value.trim() || (existing && existing.name) || "录制脚本",
            description: w.querySelector("#rc-desc").value.trim() ||
              (existing && existing.description) || w.querySelector("#rc-name").value.trim() || "录制脚本",
            category: w.querySelector("#rc-cat").value,
            subcategory: w.querySelector("#rc-sub").value.trim(),
            script: {risk: w.querySelector("#rc-risk").value, timeout: 300},
            script_text: w.querySelector("#rc-text").value,
            params: params
          };
          await api("POST", "/api/shortcuts/record/" + rid + "/save", body);
          toast(overwriteId ? "已覆盖写入" : "已保存为快捷指令");
          rid = null; w.remove(); loadMeta(); load();
        } catch (e) { toast(e.message, true); }
      };
    }
  }

  await loadMeta();
  await load();
}});
