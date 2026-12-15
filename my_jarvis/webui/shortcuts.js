
"use strict";

var SC_META = {categories: [], script_kinds: [], tree: []};

function shortcutMatches(s, query) {
  var needle = String(query || "").trim().toLowerCase();
  if (!needle) return true;
  var hay = [s.name, s.id, s.description].map(function (value) {
    return String(value || "");
  }).join(" ").toLowerCase();
  return hay.indexOf(needle) >= 0;
}

register("shortcuts", {title: t("快捷指令"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("快捷指令") + '</h1>' +
   '<button class="btn primary" id="sc-new">' + t("新建") + '</button>' +
   '<button class="btn" id="sc-nl">' + t("自然语言创建") + '</button>' +
   '<button class="btn" id="sc-rec-browser">' + t("录制网页操作") + '</button>' +
   '<button class="btn" id="sc-rec-ui">' + t("录制桌面操作") + '</button>' +
   '<button class="btn" id="sc-export">' + t("导出") + '</button>' +
   '<button class="btn" id="sc-import">' + t("导入") + '</button>' +
   '<input type="file" id="sc-import-file" accept=".json,application/json" class="hidden">' +
   '<div class="sub">' + t("快捷指令 = 一个<b>脚本</b>（单步到位），按「一级/二级」分类归档。") +
   t("可在对话里一句话唤起（run_shortcut）、作为工作流节点编排、也可定时执行。") +
   t("也可通过自然语言生成可编辑草稿；生成后不自动保存或执行。") +
   t("多步带闸门的流程请用<b>工作流</b>。") + '</div></div>' +
   '<div class=page-body>' +
   '<div class="sc-layout">' +
   '<div class="sc-side" id="sc-tree">' + t("加载中…") + '</div>' +
   '<div><div class="tabs" id="sc-tabs">' +
   '<button data-f="all" class="on">' + t("全部") + '</button><button data-f="active">' + t("启用") + '</button>' +
   '<button data-f="disabled">' + t("禁用") + '</button></div>' +
   '<div style="display:flex;gap:10px;align-items:center;margin:10px 0;flex-wrap:wrap">' +
   '<input type="text" id="sc-search" autocomplete="off" placeholder="' + t("搜索（名称/ID/描述）") +
   '" aria-label="' + t("搜索（名称/ID/描述）") + '" style="flex:1;min-width:200px">' +
   '<span class="meta" id="sc-count"></span></div>' +
   '<div id="sc-list"></div></div></div>' + '</div>';

  var filter = "all", cat = null, sub = null, kw = "", items = [], composing = false;

  el.querySelector("#sc-new").onclick = function () { openEditor(null); };
  el.querySelector("#sc-nl").onclick = openNL;
  el.querySelector("#sc-rec-browser").onclick = function () { openRecord("browser"); };
  el.querySelector("#sc-rec-ui").onclick = function () { openRecord("ui"); };
  el.querySelector("#sc-export").onclick = openExport;
  el.querySelector("#sc-import").onclick = function () { el.querySelector("#sc-import-file").click(); };
  el.querySelector("#sc-import-file").onchange = onImportFile;
  el.querySelectorAll("#sc-tabs button").forEach(function (b) {
    b.onclick = function () {
      filter = b.dataset.f;
      el.querySelectorAll("#sc-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      renderList();
    };
  });
  var search = el.querySelector("#sc-search");
  search.addEventListener("compositionstart", function () { composing = true; });
  search.addEventListener("compositionend", function () {
    composing = false;
    kw = this.value;
    renderList();
  });
  el.querySelector("#sc-search").oninput = function (ev) {
    if (composing || ev.isComposing) return;
    kw = this.value;
    renderList();
  };

  async function loadMeta() {
    SC_META = await api("GET", "/api/shortcut-categories").catch(function () {
      return {categories: [], script_kinds: [], tree: []};
    });
    var tAll = t("全部"), tUngrouped = t("(未分组)");
    var h = '<div class="sc-cat' + (cat === null ? " on" : "") + '" data-cat="">' + tAll +
      '<span class="sc-cnt">' + SC_META.tree.reduce(function (a, t) { return a + t.count; }, 0) + '</span></div>';
    SC_META.tree.forEach(function (t) {
      h += '<div class="sc-cat' + (cat === t.category && sub === null ? " on" : "") +
        '" data-cat="' + esc(t.category) + '">' + esc(t.category) +
        '<span class="sc-cnt">' + t.count + '</span></div>';
      if (cat === t.category) {
        t.subcategories.forEach(function (s) {
          h += '<div class="sc-sub' + (sub === s.name ? " on" : "") + '" data-cat="' +
            esc(t.category) + '" data-sub="' + esc(s.name) + '">' +
            esc(s.name || tUngrouped) + '<span class="sc-cnt">' + s.count + '</span></div>';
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
    items = await api("GET", "/api/shortcuts" + (q.length ? "?" + q.join("&") : ""))
      .catch(function () { return []; });
    renderList();
  }

  function renderList() {
    var rows = items.filter(function (s) {
      if (filter !== "all" && s.status !== filter) return false;
      return shortcutMatches(s, kw);
    });
    el.querySelector("#sc-count").textContent = rows.length === items.length ?
      items.length + t(" 个") : rows.length + " / " + items.length + t(" 个");
    el.querySelector("#sc-list").innerHTML = rows.length ? rows.map(card).join("") :
      (items.length ? '<div class=empty>' + t("(无匹配快捷指令——调整搜索或过滤条件)") + '</div>' :
       '<div class=empty>' + t("(此分类下暂无快捷指令——点「新建」，或直接录制一次人工操作)") + '</div>');
    bind();
  }

  function card(s) {
    var ps = Object.keys(s.params || {});
    return "<div class=item data-id='" + esc(s.id) + "'>" +
     "<b>" + esc(s.name) + "</b> <span class='badge " + esc(s.status) + "'>" + esc(s.status) + "</span>" +
     " <span class='badge " + esc(s.risk) + "'>" + esc(s.risk) + "</span>" +
     " <span class='badge info'>" + esc(s.script_kind) + "</span>" +
     (s.recorded_from !== "manual" ? " <span class='badge info'>" +
        (s.recorded_from === "browser" ? t("网页录制") : t("桌面录制")) + "</span>" : "") +
     " <span class=meta>" + esc(s.id) + " · " + esc(s.category) +
     (s.subcategory ? " / " + esc(s.subcategory) : "") + " · " + esc(s.source) + "</span><br>" +
     esc(String(s.description || "").split("\n").slice(0, 2).join("\n")) +
     (ps.length ? "<div class=meta>" + t("参数: ") + esc(ps.join("、")) + "</div>" : "") +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>" + t("编辑") + "</button>" +
     "<button class='btn sm' data-act=run>" + t("运行") + "</button>" +
     "<button class='btn sm' data-act=history>" + t("执行记录") + "</button>" +
     (s.status !== "active" ? "<button class='btn sm primary' data-act=enable>" + t("启用") + "</button>" :
       "<button class='btn sm danger' data-act=disable>" + t("禁用") + "</button>") +
     (s.source === "user" ? "<button class='btn sm danger' data-act=del>" + t("删除") + "</button>" : "") +
     "</div></div>";
  }

  function bind() {
    el.querySelectorAll("#sc-list [data-act]").forEach(function (b) {
      b.onclick = async function () {
        var id = b.closest(".item").dataset.id, act = b.dataset.act;
        try {
          if (act === "edit") { openEditor(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "run") { openRun(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "history") { openRunHistory(await api("GET", "/api/shortcuts/" + id)); }
          else if (act === "enable" || act === "disable") {
            await api("POST", "/api/shortcuts/" + id + "/status",
                      {status: act === "enable" ? "active" : "disabled"});
            toast(t("已") + (act === "enable" ? t("启用") : t("禁用"))); loadMeta(); load();
          } else if (act === "del") {
            if (!confirm(t("删除快捷指令 ") + id + t("？脚本文件一并删除。"))) return;
            await api("DELETE", "/api/shortcuts/" + id);
            toast(t("已删除")); loadMeta(); load();
          }
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  
  function openNL() {
    var d = document.createElement("div");
    d.className = "drawer";
    d.innerHTML = "<div class=drawer-body style='max-width:660px'>" +
     "<div class=drawer-head><h2>" + esc(t("自然语言创建快捷指令")) + "</h2>" +
     "<button class=btn id=sc-nl-close>" + esc(t("关闭")) + "</button>" +
     "<button class='btn primary' id=sc-nl-go>" + esc(t("生成草稿")) + "</button></div>" +
     "<label>" + esc(t("描述你想要的快捷指令（要做什么、需要哪些参数、是否涉及修改或联网）")) + "</label>" +
     "<textarea id=sc-nl-prompt rows=7 placeholder='" + esc(t("例：输入一个目录，列出占用空间最大的 10 个文件；只读取，不删除")) + "'></textarea>" +
     "<div class=meta style='margin-top:8px'>" + esc(t("生成的是可编辑草稿，不会自动保存或执行；请检查脚本、参数和风险级后再保存。")) + "</div>" +
     "<div class=test-out id=sc-nl-out style='display:none'></div></div>";
    document.body.appendChild(d);
    d.querySelector("#sc-nl-close").onclick = function () { d.remove(); };
    var go = d.querySelector("#sc-nl-go");
    go.onclick = async function () {
      var out = d.querySelector("#sc-nl-out");
      var prompt = d.querySelector("#sc-nl-prompt").value.trim();
      out.style.display = "block";
      if (!prompt) {
        out.textContent = t("请描述想要的快捷指令");
        return;
      }
      go.disabled = true;
      out.textContent = t("生成中…（模型整理脚本与参数）");
      try {
        var r = await api("POST", "/api/shortcuts/draft-from-nl", {prompt: prompt});
        if (!d.isConnected) return;
        d.remove();
        openEditor(r.draft, true);
      } catch (e) {
        out.textContent = "✘ " + e.message;
        if (go.isConnected) go.disabled = false;
      }
    };
  }

  function openEditor(s, asNew) {
    if (s && s.script) {
      s = Object.assign({}, s, {
        script_kind: s.script_kind || s.script.kind || "shell",
        risk: s.risk || s.script.risk || "write",
        timeout: s.timeout || s.script.timeout || 120,
      });
    }
    var isNew = !s || !!asNew;
    s = s || {category: "其他", subcategory: "", status: "active", params: {},
              script_kind: "shell", risk: "write", timeout: 120, script_text: ""};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建快捷指令") : t("编辑 ") + esc(s.id)) + "</h2>" +
     "<button class='btn' id=sce-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=sce-save>" + t("保存") + "</button></div>" +
     "<div class=form-row>" +
     "<div><label>id" + (isNew ? t("（小写字母/数字/连字符）") : t("（不可改）")) + "</label>" +
     "<input type=text id=sce-id value='" + esc(s.id || "") + "'" + (isNew ? "" : " disabled") + "></div>" +
     "<div><label>" + t("名字") + "</label><input type=text id=sce-name value='" + esc(s.name || "") + "'></div>" +
     "</div>" +
     "<label>" + t("操作说明（第一句一句话总结，agent 靠它命中；下面可写操作步骤）") + "</label>" +
     "<textarea id=sce-desc rows=4>" + esc(s.description || "") + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>" + t("一级分类") + "</label><select id=sce-cat>" +
       SC_META.categories.map(function (c) {
         return "<option" + (s.category === c ? " selected" : "") + ">" + esc(c) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>" + t("二级分类（自由填写）") + "</label>" +
     "<input type=text id=sce-sub value='" + esc(s.subcategory || "") + "' placeholder='" + t("如 巡检 / 报表") + "'></div>" +
     "</div>" +
     "<div class=form-row>" +
     "<div><label>" + t("脚本类型") + "</label><select id=sce-kind>" +
       SC_META.script_kinds.map(function (k) {
         return "<option" + (s.script_kind === k ? " selected" : "") + ">" + esc(k) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>" + t("风险级（决定是否需要确认）") + "</label><select id=sce-risk>" +
       ["readonly", "write", "destructive", "network"].map(function (r) {
         return "<option" + (s.risk === r ? " selected" : "") + ">" + esc(r) + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>" + t("超时（秒）") + "</label><input type=number id=sce-to value='" + (s.timeout || 120) + "'></div>" +
     "</div>" +
     "<label>" + t("脚本内容（文本类可用 {{params.x}} 插值；python 类经 JARVIS_PARAMS 取参数）") + "</label>" +
     "<textarea id=sce-text rows=14>" + esc(s.script_text || "") + "</textarea>" +
     "<label>" + t("参数定义 JSON，如 ") + "{\"path\": {\"type\":\"string\",\"default\":\"~\",\"required\":false}}</label>" +
     "<textarea id=sce-params rows=5>" + esc(JSON.stringify(s.params || {}, null, 2)) + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>" + t("登录引用（失败时自动执行的快捷指令 id）") + "</label>" +
     "<input type=text id=sce-login value='" + esc(s.login || "") + "' placeholder='" + t("如 login-ceb-project-platform") + "'></div>" +
     "<div><label>" + t("触发特征（正则；业务输出命中才触发登录）") + "</label>" +
     "<input type=text id=sce-login-when value='" + esc(s.login_when || "") + "' placeholder='" + t("如 登录|401|未登录") + "'></div>" +
     "</div>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#sce-close").onclick = function () { w.remove(); };
    w.querySelector("#sce-save").onclick = async function () {
      var params;
      try { params = JSON.parse(w.querySelector("#sce-params").value.trim() || "{}"); }
      catch (e) { toast(t("参数 JSON 不合法"), true); return; }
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
        login: w.querySelector("#sce-login").value.trim(),
        login_when: w.querySelector("#sce-login-when").value.trim(),
        status: s.status || "active"
      };
      try {
        if (isNew) await api("POST", "/api/shortcuts", body);
        else await api("PUT", "/api/shortcuts/" + s.id, body);
        toast(t("已保存")); w.remove(); loadMeta(); load();
      } catch (e) { toast(e.message, true); }
    };
  }

  
  function openRun(s) {
    var names = Object.keys(s.params || {});
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:720px;display:flex;flex-direction:column;overflow:hidden'>" +
     "<div class=drawer-head style='flex-shrink:0'><h2>" + t("运行 ") + esc(s.name) + "</h2>" +
     "<span class='badge " + esc(s.risk) + "'>" + esc(s.risk) + "</span>" +
     "<button class='btn primary' id=scr-run>" + t("执行") + "</button>" +
     "<button class='btn' id=scr-close>" + t("关闭") + "</button></div>" +
     "<div class=meta style='flex-shrink:0;margin-bottom:10px'>" +
     t("对话式运行：执行、权限确认与追问都在本会话里，执行结果与最近输出作为上下文。") + "</div>" +
     (names.length ?
     '<div id=scr-params class=sc-params style="flex-shrink:0">' +
     names.map(function (n) {
       var p = s.params[n] || {};
       return "<label>" + esc(n) + (p.required ? " *" : "") +
         (p.description ? "（" + esc(p.description) + "）" : "") + "</label>" +
         "<input type=text data-p='" + esc(n) + "' value='" +
         esc(p.default === undefined ? "" : String(p.default)) + "'>";
     }).join("") + '<div style="margin-top:8px">' +
       "<button class='btn sm' id=scr-ptoggle>" + t("收起参数") + "</button></div>" +
     '</div>' : "") +
     '<div id=scr-confirms style="flex-shrink:0"></div>' +
     '<div id=scr-status style="flex-shrink:0"></div>' +
     '<div id=scr-msgs style="flex:1;overflow-y:auto;padding:8px 2px"></div>' +
     '<div class=chat-form style="flex-shrink:0;border-radius:8px;border:1px solid var(--line);margin-top:8px">' +
     '<button class="btn sm" id=scr-chat-clear title="' + t("清空对话与 agent 记忆") + '">' + t("清空") + '</button>' +
     '<input id=scr-inp placeholder="' + t("对话：执行后的追问、纠正，或让 AI 再跑一次…") + '" autocomplete="off">' +
     '<button class="btn primary" id=scr-send style="border-radius:0 8px 8px 0">' + t("发送") + '</button></div>' +
     '</div>';
    document.body.appendChild(w);
    var watch = confirmWatch(w.querySelector("#scr-confirms"), "shortcut-" + s.id,
                             {silentEmpty: true});
    // 执行期状态条：旋转指示 + 秒数计时——批准确认后页面不再是灰蒙蒙一片
    var stTimer = null, stT0 = 0;
    function setRunning(on) {
      var st = w.querySelector("#scr-status");
      if (!st) return;
      if (stTimer) { clearInterval(stTimer); stTimer = null; }
      if (!on) { st.innerHTML = ""; return; }
      stT0 = Date.now();
      var tick = function () {
        var sec = Math.floor((Date.now() - stT0) / 1000);
        st.innerHTML = "<div class='panel sc-status'>" +
          "<span class='spin'></span><b>" + t("执行中…") + "</b>" +
          "<span class=meta>" + t("已 ") + sec + "s · " +
          t("需要确认时按钮会出现在这里，结果将回到下方对话") + "</span></div>";
      };
      tick();
      stTimer = setInterval(tick, 1000);
    }
    w.querySelector("#scr-close").onclick = function () {
      watch.stop();
      if (stTimer) clearInterval(stTimer);
      w.remove();
    };
    function collect() {
      var p = {};
      w.querySelectorAll("[data-p]").forEach(function (i) {
        if (i.value !== "") p[i.dataset.p] = i.value;
      });
      return p;
    }
    function renderMsgs(msgs) {
      var box = w.querySelector("#scr-msgs");
      if (!box) return;
      box.innerHTML = msgs.length ? msgs.map(function (m) {
        return "<div class='msg " + (m.role === "user" ? "user" : "") + "'>" +
          esc(m.text) + "</div>";
      }).join("") : "<div class=nb-chat-empty style='padding-top:8vh'>" +
        t("还没有对话") + "<br>" + t("点右上「执行」开始，或直接发消息让 AI 来跑。") + "</div>";
      box.scrollTop = box.scrollHeight;
    }
    async function loadChat() {
      var d = await api("GET", "/api/shortcuts/" + s.id + "/chat").catch(function () { return null; });
      if (!d) return;
      renderMsgs(d.messages || []);
    }
    var chatClear = w.querySelector("#scr-chat-clear");
    if (chatClear) chatClear.onclick = async function () {
      if (!confirm(t("清空该快捷指令的对话与 agent 记忆？此操作不可撤销。"))) return;
      try {
        await api("DELETE", "/api/shortcuts/" + s.id + "/chat");
        renderMsgs([]);
        toast(t("已清空"));
      } catch (e) { toast(e.message, true); }
    };
    var ptoggle = w.querySelector("#scr-ptoggle");
    var paramCard = w.querySelector("#scr-params");
    var paramInputs = function () { return w.querySelectorAll("#scr-params label, #scr-params input[data-p]"); };
    var collapseParams = function (hide) {
      paramInputs().forEach(function (n) { n.style.display = hide ? "none" : ""; });
      // 折叠态把卡片收紧成一行小条——避免一个空盒子占着版面
      if (paramCard) paramCard.classList.toggle("collapsed", !!hide);
      if (ptoggle) ptoggle.textContent = hide ? t("展开参数") : t("收起参数");
    };
    if (ptoggle) {
      ptoggle.onclick = function () {
        collapseParams(paramInputs().length && paramInputs()[0].style.display !== "none");
      };
    }
    w.querySelector("#scr-run").onclick = async function () {
      var btn = w.querySelector("#scr-run");
      btn.disabled = true; btn.textContent = t("执行中…");
      setRunning(true);
      try {
        var r = await api("POST", "/api/shortcuts/" + s.id + "/run",
                          {params: collect(), dry: false});
        collapseParams(true);   // 收起参数——「重新执行」（标题栏）与「展开参数」仍在
        btn.textContent = t("重新执行");
        if (r && r.ok === false && r.output) toast((r.output || "").slice(0, 160), true);
      } catch (e) {
        btn.disabled = false; btn.textContent = t("执行");
        setRunning(false);
        toast(e.message, true);
        return;
      }
      btn.disabled = false;
      setRunning(false);
      await loadChat();   // 结果已由后端落对话——执行、确认与追问同一条流
    };
    loadChat();
    w.querySelector("#scr-send").onclick = async function () {
      var inp = w.querySelector("#scr-inp");
      var text = inp.value.trim();
      if (!text) return;
      inp.value = "";
      var sendBtn = w.querySelector("#scr-send");
      sendBtn.disabled = true; sendBtn.textContent = "…";
      // 乐观气泡 + AI 处理中指示条：/chat 分发是长阻塞（agent 推理数十秒），
      // 只有按钮变 … 会像假死——用户消息立即上屏，秒数计时直到回复落库
      var box = w.querySelector("#scr-msgs");
      var pend = document.createElement("div");
      pend.innerHTML = "<div class='msg user'>" + esc(text) + "</div>" +
        "<div class='panel sc-status'><span class='spin'></span><b>" +
        t("AI 处理中…") + "</b><span class=meta>" + t("已 ") +
        "<span id=scr-ai-elapsed>0</span>s</span></div>";
      box.appendChild(pend);
      box.scrollTop = box.scrollHeight;
      var aiT0 = Date.now();
      var aiTimer = setInterval(function () {
        var e2 = pend.querySelector("#scr-ai-elapsed");
        if (e2) e2.textContent = Math.floor((Date.now() - aiT0) / 1000);
      }, 1000);
      try {
        await api("POST", "/api/shortcuts/" + s.id + "/chat", {message: text});
        await loadChat();   // 权威历史覆盖乐观气泡（含 AI 回复）
      } catch (e) {
        pend.remove();      // 失败：撤回气泡，原文放回输入框可重试
        inp.value = text;
        toast(e.message, true);
      }
      if (aiTimer) clearInterval(aiTimer);
      sendBtn.disabled = false; sendBtn.textContent = t("发送");
    };
    w.querySelector("#scr-inp").addEventListener("keydown", function (e) {
      if (e.key === "Enter") w.querySelector("#scr-send").click();
    });
  }

  async function openRunHistory(s) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:720px'>" +
     "<div class=drawer-head><h2>" + t("执行记录：") + esc(s.name) + "</h2>" +
     "<button class='btn danger' id=rh-clear>" + t("清空") + "</button>" +
     "<button class='btn' id=rh-close>" + t("关闭") + "</button></div>" +
     "<div id=rh-list>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    w.querySelector("#rh-close").onclick = function () { w.remove(); };
    w.querySelector("#rh-clear").onclick = async function () {
      if (!confirm(t("清空该快捷指令的全部执行记录？此操作不可撤销。"))) return;
      try {
        await api("DELETE", "/api/shortcuts/" + s.id + "/runs");
        toast(t("已清空"));
        load();
      } catch (e) { toast(e.message, true); }
    };
    async function load() {
      var runs = await api("GET", "/api/shortcuts/" + s.id + "/runs?limit=50")
        .catch(function () { return []; });
      var box = w.querySelector("#rh-list");
      if (!box) return;
      box.innerHTML = runs.length ? runs.map(function (r, i) {
        var cls = r.status === "ok" ? "active" :
          (r.status === "running" ? "info" : "destructive");
        return "<div class=item style='padding:8px 12px;margin:6px 0'>" +
          "<div class=pick-head><span class='badge " + cls + "'>" + esc(r.status) + "</span> " +
          "<span class='badge readonly'>" + esc(r.kind) + "</span> " +
          "<span class=meta>" + esc(fmtTime(r.started_at).slice(5, 16)) +
          (r.duration_ms ? " · " + Math.round(r.duration_ms / 1000) + "s" : "") + "</span>" +
          "<span class=spacer></span>" +
          (i === 0 && r.kind !== "prompt" ?
           "<button class='btn sm primary' data-rhfix='" + esc(r.run_id) +
           "' data-rkind='" + esc(r.kind) + "'>🔧 " + t("AI 修复") + "</button>" : "") +
          "</div>" +
          "<div class=out style='margin-top:6px;font-size:11px;max-height:120px;overflow:auto;white-space:pre-wrap'>" +
          esc(String(r.output || r.error || "").slice(-400)) + "</div></div>";
      }).join("") : "<div class=empty>" + t("(暂无执行记录)") + "</div>";
      box.querySelectorAll("[data-rhfix]").forEach(function (b) {
        b.onclick = function () {
          var rid = b.dataset.rhfix;
          var sc = {id: s.id, name: s.name, script_kind: b.dataset.rkind || "python"};
          openFixChat(sc, rid, null);
        };
      });
    }
    load();
  }

  async function openFixChat(s, runId, onApply) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:720px;display:flex;flex-direction:column;overflow:hidden'>" +
     "<div class=drawer-head style='flex-shrink:0'><h2>" + t("🔧 AI 修复") + " · " + esc(s.name) + "</h2>" +
     "<button class='btn' id=fc-close>" + t("关闭") + "</button></div>" +
     '<div class=meta style="flex-shrink:0;margin-bottom:8px">' + t("失败现场（截图/URL/元素）已注入 AI；对话纠正，AI 自动重跑验证，通过即写回脚本。") + '</div>' +
     '<div id=fc-scene style="flex-shrink:0"></div>' +
     '<div id=fc-validation style="flex-shrink:0"></div>' +
     '<div id=fc-status style="flex-shrink:0"></div>' +
     '<div id=fc-msgs style="flex:1;overflow-y:auto;padding:8px 2px"></div>' +
     '<div class=chat-form style="flex-shrink:0;border-radius:8px;border:1px solid var(--line);margin-top:8px">' +
     '<input id=fc-inp placeholder="' + t("对话纠正：告诉 AI 哪里不对、该怎么改") + '" autocomplete="off">' +
     '<button class="btn primary" id=fc-send style="border-radius:0 8px 8px 0">' + t("发送") + '</button></div>' +
     '</div>';
    document.body.appendChild(w);
    var busy = false;
    w.querySelector("#fc-close").onclick = function () { w.remove(); };
    function renderValidation(v) {
      var box = w.querySelector("#fc-validation");
      if (!box) return;
      if (!v || !v.rounds || !v.rounds.length) { box.innerHTML = ""; return; }
      var rows = v.rounds.map(function (rd) {
        var cls = rd.ok ? "active" : "destructive";
        var label = rd.denied ? t("权限拒绝") : (rd.ok ? t("通过") : t("失败"));
        return "<span class='badge " + cls + "'>" + t("第") + rd.round + t("轮 ") +
          label + "</span> <span class=meta>exit=" + esc(rd.exit_code) +
          (rd.duration_ms ? " · " + Math.round(rd.duration_ms / 1000) + "s" : "") + "</span>";
      }).join(" ");
      var verdict = v.verified ?
        "<span class='badge active'>" + t("自动验证通过") + "</span>" :
        "<span class='badge destructive'>" + t("自动验证未通过") + "</span>";
      box.innerHTML = "<div style='margin:6px 0'>" + verdict + " " + rows + "</div>" +
        (v.error ? "<div class=meta>" + esc(v.error) + "</div>" : "") +
        (v.screenshot_b64 ? '<img src="data:image/png;base64,' + v.screenshot_b64 +
          '" style="max-width:100%;border:1px solid var(--line);border-radius:6px;margin-top:6px">' +
          '<div class=meta>' + t("最近一轮验证失败时的页面截图") + '</div>' : "") +
        (!v.verified && !v.error ?
          "<div class=meta>" + t("可继续对话纠正（人工提示），AI 会重新提案并再验证。") + "</div>" : "");
    }
    function renderMsgs(msgs) {
      var box = w.querySelector("#fc-msgs");
      if (!box) return;
      box.innerHTML = msgs.length ? msgs.map(function (m) {
        return "<div class='msg " + (m.role === "user" ? "user" : "") +
          "' style='max-height:220px;overflow:auto'>" + esc(m.text) + "</div>";
      }).join("") : "<div class=nb-chat-empty style='padding-top:8vh'>" +
        t("AI 正在分析脚本与失败现场…") + "</div>";
      box.scrollTop = box.scrollHeight;
    }
    function setBusyPanel() {
      var st = w.querySelector("#fc-status");
      if (!st) return null;
      var t0 = Date.now();
      var tick = function () {
        if (!st.isConnected) return;
        var sec = Math.floor((Date.now() - t0) / 1000);
        st.innerHTML = "<div class='panel sc-status'><span class='spin'></span><b>" +
          t("AI 处理中…") + "</b><span class=meta>" + t("已 ") + sec + "s · " +
          t("提案 → 自动重跑验证") + "</span></div>";
      };
      tick();
      return setInterval(tick, 1000);
    }
    async function load() {
      var d = await api("GET", "/api/shortcuts/" + s.id + "/fix-chat/" + runId)
        .catch(function () { return null; });
      if (!d) return;
      var scene = w.querySelector("#fc-scene");
      if (d.has_screenshot && d.screenshot_b64) {
        scene.innerHTML = '<img src="data:image/png;base64,' + d.screenshot_b64 +
          '" style="max-width:100%;border:1px solid var(--line);border-radius:6px">' +
          '<div class=meta style="margin-top:4px">' + t("失败时页面截图") +
          (d.scene_info && d.scene_info.url ? " · " + esc(d.scene_info.url) : "") + '</div>';
      } else {
        scene.innerHTML = "<div class=meta>" + t("(无页面截图——按文本现场修复)") +
          (d.scene_info && d.scene_info.error ? "<br>" + esc(d.scene_info.error) : "") + "</div>";
      }
      renderMsgs(d.messages || []);
      renderValidation(d.validation);
      return d;
    }
    async function call(message) {
      if (busy) return;
      busy = true;
      var st = w.querySelector("#fc-status");
      var box = w.querySelector("#fc-msgs");
      var pend = null;
      if (message) {
        // 乐观气泡：/fix-chat 是长阻塞（提案 → 自动重跑验证），立即上屏防假死
        pend = document.createElement("div");
        pend.innerHTML = "<div class='msg user'>" + esc(message) + "</div>";
        box.appendChild(pend);
        box.scrollTop = box.scrollHeight;
      }
      var timer = setBusyPanel();
      try {
        var r = await api("POST", "/api/shortcuts/" + s.id + "/fix-chat/" + runId,
                          {message: message || "", auto_validate: true});
        if (!r.ok) {
          st.innerHTML = "<span style='color:var(--bad)'>" + esc(r.error || "失败") + "</span>";
          if (pend) { pend.remove(); w.querySelector("#fc-inp").value = message; }
          return;
        }
        await load();   // 权威历史覆盖乐观气泡（含 AI 回复）
        if (r.proposal && r.validation && r.validation.verified &&
            (r.proposal.fixed_script || "").trim()) {
          // 验证通过即自动写回——会话里不再有「应用修复」按钮
          await api("POST", "/api/shortcuts/" + s.id + "/fix-chat/" + runId + "/apply",
                    {script: r.proposal.fixed_script});
          toast(t("已应用修复，自动重跑"));
          st.innerHTML = "<b>" + esc(r.proposal.explanation || "") + "</b>" +
            "<span class=meta> · " + t("已应用修复，自动重跑") + "</span>";
          if (onApply) onApply();
        } else if (r.proposal) {
          st.innerHTML = "<b>" + esc(r.proposal.explanation || "") + "</b>";
        } else {
          st.innerHTML = "";
        }
      } catch (e) {
        st.innerHTML = "<span style='color:var(--bad)'>" + esc(e.message) + "</span>";
        if (pend) { pend.remove(); w.querySelector("#fc-inp").value = message; }
        return;
      } finally {
        if (timer) clearInterval(timer);
        busy = false;
      }
    }
    w.querySelector("#fc-send").onclick = async function () {
      var inp = w.querySelector("#fc-inp");
      var text = inp.value.trim();
      if (!text) { toast(t("纠正内容不能为空"), true); return; }
      inp.value = "";
      await call(text);
    };
    w.querySelector("#fc-inp").addEventListener("keydown", function (e) {
      if (e.key === "Enter") w.querySelector("#fc-send").click();
    });
    var d0 = await load();   // 已有会话直接恢复（不触发新一轮提案/验证）
    if (!d0 || !(d0.messages || []).length) await call("");   // 新会话：失败现场注入 → AI 提案
  }

  async function openRecord(mode) {
    var w = document.createElement("div"); w.className = "drawer";
    var isBrowser = mode === "browser";
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>" + (isBrowser ? t("录制网页操作") : t("录制桌面操作")) + "</h2>" +
     "<button class='btn' id=rc-close>" + t("关闭") + "</button></div>" +
     (isBrowser ?
       "<div class=meta>" + t("会打开一个真实浏览器窗口：照常登录、点击、查询，<b>关掉窗口即结束录制</b>。") +
       t("录制中手输的密码会被自动替换为参数占位符，不会明文落盘。") + "</div>" +
       "<label>" + t("起始网址（可选）") + "</label><input type=text id=rc-url placeholder='https://example.com/login'>" :
       "<div class=meta>" + t("开始后，你在桌面上的点击与键入会被记录（优先记成可定位的界面元素，") +
       t("取不到才退回坐标）。完成后点「停止录制」。macOS 需 <b>辅助功能</b> 与 <b>输入监控</b> ") +
       t("两项系统授权；Windows 无需授权。") + "</div>") +
     "<div id=rc-sessions></div>" +
     "<div class=form-row style='margin-top:12px'>" +
     "<div><label>" + t("登录引用（失败且命中特征时自动执行的快捷指令）") + "</label>" +
     "<select id=rc-login-pre><option value=''>" + t("（不引用）") + "</option></select></div>" +
     "<div><label>" + t("触发特征（正则；业务输出命中才触发登录）") + "</label>" +
     "<input type=text id=rc-login-when-pre value='" + esc("登录|401|未登录") + "'></div>" +
     "<div><label>" + t("浏览器 profile（复用登录态；留空=临时会话）") + "</label>" +
     "<input type=text id=rc-profile value='' placeholder='" + t("如 ceb-portal") + "'></div></div>" +
     "<div class=actions style='margin-top:14px'>" +
     "<button class='btn primary' id=rc-start>" + t("开始录制") + "</button>" +
     "<button class='btn danger hidden' id=rc-stop>" + t("停止录制") + "</button></div>" +
     "<div id=rc-state></div></div>";
    document.body.appendChild(w);
    // 录制启动界面即可选择登录引用——保存时带入草稿表单（仍可改）
    var preLogin = "", preLoginWhen = "登录|401|未登录";
    var preSel = w.querySelector("#rc-login-pre");
    if (preSel) {
      api("GET", "/api/shortcuts").then(function (list) {
        if (!preSel.isConnected) return;
        (list || []).forEach(function (x) {
          var o = document.createElement("option");
          o.value = x.id;
          o.textContent = x.id + (x.name ? " · " + x.name : "");
          preSel.appendChild(o);
        });
      }).catch(function () {});
      preSel.onchange = function () { preLogin = preSel.value; };
      var preWhen = w.querySelector("#rc-login-when-pre");
      if (preWhen) preWhen.oninput = function () { preLoginWhen = preWhen.value.trim(); };
    }
    var rid = null, timer = null;
    function cleanup() { if (timer) clearInterval(timer); timer = null; }
    w.querySelector("#rc-close").onclick = async function () {
      cleanup();
      if (rid) { try { await api("DELETE", "/api/shortcuts/record/" + rid); } catch (e) {} }
      w.remove();
    };
    loadSessions();

    
    async function loadSessions() {
      var box = w.querySelector("#rc-sessions");
      var list;
      try { list = await api("GET", "/api/shortcuts/record"); }
      catch (e) { box.innerHTML = ""; return; }
      if (!list.length) { box.innerHTML = ""; return; }
      box.innerHTML = "<label>" + t("已有录制会话（刷新或重启后可从这里接续）") + "</label>" +
        list.map(function (r) {
          var cls = r.state === "running" ? "info" :
            (r.state === "finished" ? "active" : "destructive");
          var st = r.state === "running" ? t("录制中") :
            (r.state === "finished" ? t("已完成") : t("失败"));
          return "<div class=item style='padding:8px 12px'>" +
            "<b>" + (r.mode === "browser" ? t("网页录制") : t("桌面录制")) + "</b>" +
            " <span class='badge " + cls + "'>" + st + "</span>" +
            " <span class=meta>" + t("已 ") + r.elapsed_s + "s" +
            (r.url ? " · " + esc(r.url) : "") + "</span>" +
            "<div class=actions>" +
            (r.state === "running" ?
              "<button class='btn sm' data-attach='" + r.rid + "'>" + t("接续") + "</button>" +
              "<button class='btn sm danger' data-stop2='" + r.rid + "'>" + t("停止") + "</button>" : "") +
            (r.state === "finished" ?
              "<button class='btn sm' data-view='" + r.rid + "'>" + t("查看草稿") + "</button>" : "") +
            "<button class='btn sm danger' data-drop2='" + r.rid + "'>" + t("丢弃") + "</button>" +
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
          if (!confirm(t("丢弃该录制（进程与草稿一并清除）？"))) return;
          try {
            await api("DELETE", "/api/shortcuts/record/" + b.dataset.drop2);
            toast(t("已丢弃")); loadSessions();
          } catch (e) { toast(e.message, true); }
        };
      });
    }

    w.querySelector("#rc-start").onclick = async function () {
      var st0 = w.querySelector("#rc-state");
      if (preLogin && st0) {
        st0.innerHTML = "<div class=meta style='margin-top:12px'>" +
          t("正在执行登录指令（未登录才登录，约 10-20 秒）…") + "</div>";
      }
      var body = {mode: mode, url: isBrowser ? (w.querySelector("#rc-url").value.trim()) : "",
                  profile: (w.querySelector("#rc-profile") || {}).value || "",
                  login_ref: preLogin};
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
        "<div class=meta style='margin-top:12px'>" + t("录制中…") +
        (isBrowser ? t("（关掉浏览器窗口即结束）") : t("（完成后点「停止录制」）")) + "</div>";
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
            "<div class=meta style='margin-top:12px'>" + t("录制中… 已 ") + r.elapsed_s + "s" +
            (isBrowser ? t("（关掉浏览器窗口即结束）") : t("（完成后点「停止录制」）")) + "</div>";
        }
      } catch (e) { cleanup(); }
    }

    function showDraft(r) {
      w.querySelector("#rc-start").classList.add("hidden");
      w.querySelector("#rc-stop").classList.add("hidden");
      if (r.state === "failed") {
        w.querySelector("#rc-state").innerHTML =
          "<div class=warn-box>" + t("录制未产出脚本：") + "<br>" +
          esc((r.warnings || []).join("\n") || t("未知原因")) + "</div>";
        return;
      }
      w.querySelector("#rc-state").innerHTML =
        ((r.warnings || []).length ? "<div class=warn-box>" + esc(r.warnings.join("\n")) + "</div>" : "") +
        "<div class=actions style='margin-top:10px'>" +
        "<button class='btn' id=rc-refine>" + t("✨ 智能整理（AI）") + "</button>" +
        "<span class=meta id=rc-refine-out style='margin-left:10px'></span></div>" +
        "<div class=form-row style='margin-top:10px'>" +
        "<div><label>id</label>" +
        "<input type=text id=rc-id value=''></div>" +
        "<div><label>" + t("名字") + "</label><input type=text id=rc-name value=''></div></div>" +
        "<label>" + t("操作说明（第一句一句话总结，下面可写操作步骤）") + "</label>" +
        "<textarea id=rc-desc rows=4></textarea>" +
        "<div class=form-row>" +
        "<div><label>" + t("一级分类") + "</label><select id=rc-cat>" +
          SC_META.categories.map(function (c) {
            var def = isBrowser ? "网页" : "办公";
            return "<option" + (c === def ? " selected" : "") + ">" + esc(c) + "</option>";
          }).join("") + "</select></div>" +
        "<div><label>" + t("二级分类") + "</label><input type=text id=rc-sub value='" +
        "" + "'></div>" +
        "<div><label>" + t("风险级") + "</label><select id=rc-risk>" +
          ["readonly", "write", "destructive", "network"].map(function (x) {
            return "<option" + (x === "write" ? " selected" : "") + ">" + x + "</option>";
          }).join("") + "</select></div>" +
        "<div><label>" + t("登录引用（失败且命中特征时自动执行的快捷指令）") + "</label>" +
        "<select id=rc-login><option value=''>" + t("（不引用）") + "</option></select></div>" +
        "<div><label>" + t("触发特征（正则；业务输出命中才触发登录）") + "</label>" +
        "<input type=text id=rc-login-when value='" + esc(preLoginWhen) + "'></div></div>" +
        "<label>" + t("脚本草稿（") + esc(r.script_kind) + t("，可直接改）") + "</label>" +
        "<textarea id=rc-text rows=16>" + esc(r.script_text) + "</textarea>" +
        "<label>" + t("参数（可空。jxa 脚本里写 {{params.名}}；python 脚本自行解析 JARVIS_PARAMS）") + "</label>" +
        "<textarea id=rc-params rows=4 placeholder='{}'>" +
        esc(JSON.stringify(r.params || {}, null, 2)) + "</textarea>" +
        (Object.values(r.params || {}).some(function (p0) {
          return p0 && p0.secret;
        }) ? "<label class=inline><input type=checkbox id=rc-vault checked> " +
          t("同时创建 agent-pwd 凭据") + "</label>" +
        "<label>" + t("凭据标签（vault jarvis，缺省用站点域名）") + "</label>" +
        "<input type=text id=rc-vlabel value='" + esc((function(){
          try{return new URL(r.url).hostname || ""}catch(e){return ""}
        })()) + "'>" +
        "<label>" + t("登录账号（创建凭据使用）") + "</label>" +
        "<input type=text id=rc-vuser value=\"" + esc(r.vault_username || "") + "\">" : "") +
        "<div class=actions style='margin-top:12px'>" +
        "<button class='btn primary' id=rc-save>" + t("保存为快捷指令") + "</button>" +
        "<button class='btn danger' id=rc-drop>" + t("丢弃") + "</button></div>";
      w.querySelector("#rc-drop").onclick = async function () {
        try { await api("DELETE", "/api/shortcuts/record/" + rid); } catch (e) {}
        rid = null; w.remove();
      };
      // 登录引用下拉：填充现有快捷指令清单（录制完的业务流程常需要先登录某平台）
      var rcLoginSel = w.querySelector("#rc-login");
      if (rcLoginSel) {
        api("GET", "/api/shortcuts").then(function (list) {
          if (!rcLoginSel.isConnected) return;
          (list || []).forEach(function (x) {
            var o = document.createElement("option");
            o.value = x.id;
            o.textContent = x.id + (x.name ? " · " + x.name : "");
            rcLoginSel.appendChild(o);
          });
          if (preLogin) rcLoginSel.value = preLogin;  // 启动界面的选择带入
        }).catch(function () {});
      }
      var refineBtn = w.querySelector("#rc-refine");
      if (refineBtn) {
        refineBtn.onclick = async function () {
          var out2 = w.querySelector("#rc-refine-out");
          out2.textContent = t("AI 整理中…");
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
            toast(t("已智能整理，可编辑后保存"));
          } catch (e) { out2.textContent = ""; toast(e.message, true); }
        };
      }
      function openVaultPty(session, done) {
        var d = document.createElement("div"); d.className = "drawer";
        d.innerHTML = "<div class=drawer-body style='max-width:720px'>" +
          "<div class=drawer-head><h2>" + t("创建 agent-pwd 凭据") + "</h2>" +
          "<button class='btn' id=rv-close>" + t("关闭") + "</button></div>" +
          "<p class=meta>" + t("账号密码由录制内存直接写入隐藏输入，不会显示或落盘。") + "</p>" +
          "<div id=rv-term class=cr-term></div><div class=meta id=rv-status></div></div>";
        document.body.appendChild(d);
        var term = new Terminal({cursorBlink:true,fontSize:12,theme:{
          background:"#03060b",foreground:"#d7e5f0",cursor:"#36c5f0"}});
        term.open(d.querySelector("#rv-term"));
        var status = d.querySelector("#rv-status");
        var ws = new WebSocket("ws://" + location.host + API_PREFIX +
          "/api/credentials/agent-pwd/pty/" + encodeURIComponent(session.sid) +
          "/ws?token=" + encodeURIComponent(TOKEN));
        var finished = false;
        ws.onopen = function(){term.focus()};
        ws.onmessage = function(e){
          try{
            var m = JSON.parse(e.data);
            if(m.t === "o"){
              var bin = atob(m.d), bytes = new Uint8Array(bin.length);
              for(var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
              term.write(bytes);
            } else if(m.t === "e"){
              status.textContent = t("进程退出代码 ") + m.code;
              if(m.code === 0 && !finished){
                finished = true;
                setTimeout(done, 300); // 等待服务端记录创建成功
              }
            }
          }catch(err){console.error(err)}
        };
        ws.onerror = function(){status.textContent = t("安全输入连接失败")};
        term.onData(function(data){
          if(ws.readyState === 1){
            var bytes = new TextEncoder().encode(data), bin = "";
            bytes.forEach(function(b){bin += String.fromCharCode(b)});
            ws.send(JSON.stringify({t:"i",d:btoa(bin)}));
          }
        });
        d.querySelector("#rv-close").onclick = function(){
          try{ws.close()}catch(e){}
          d.remove();
        };
      }

      w.querySelector("#rc-save").onclick = async function () {
        var params = {};
        var pe = w.querySelector("#rc-params");
        if (pe) { try { params = JSON.parse(pe.value.trim() || "{}"); }
                  catch (e) { toast(t("参数 JSON 不合法"), true); return; } }
        var vaultOn = !!(w.querySelector("#rc-vault") && w.querySelector("#rc-vault").checked);
        var vlabel = (w.querySelector("#rc-vlabel") || {}).value || "";
        var vuser = (w.querySelector("#rc-vuser") || {}).value || "";
        var doSave = async function (vaultCreated) {
          try {
            var body = {
              id: w.querySelector("#rc-id").value.trim(),
              name: w.querySelector("#rc-name").value.trim() || "录制脚本",
              description: w.querySelector("#rc-desc").value.trim() ||
                w.querySelector("#rc-name").value.trim() || "录制脚本",
              category: w.querySelector("#rc-cat").value,
              subcategory: w.querySelector("#rc-sub").value.trim(),
              script: {risk: w.querySelector("#rc-risk").value, timeout: 300},
              script_text: w.querySelector("#rc-text").value,
              params: params,
              login: (rcLoginSel || {}).value || "",
              login_when: (w.querySelector("#rc-login-when") || {}).value || "",
              vault_label: vlabel,
              vault_created: !!vaultCreated
            };
            await api("POST", "/api/shortcuts/record/" + rid + "/save", body);
            toast(t("已保存为快捷指令"));
            rid = null; w.remove(); loadMeta(); load();
          } catch (e) { toast(e.message, true); }
        };
        if (vaultOn) {
          if (!vlabel || !vuser) { toast(t("请填写凭据标签和登录账号"), true); return; }
          try {
            var startVault = function (overwrite) {
              return api("POST", "/api/shortcuts/record/" + rid + "/vault", {
                label: vlabel, username: vuser, overwrite: overwrite});
            };
            var r;
            try { r = await startVault(false); }
            catch (e) {
              if (e.message.indexOf("已存在") >= 0 && confirm(t("凭据已存在，是否覆盖？")))
                r = await startVault(true);
              else throw e;
            }
            openVaultPty(r.session, function () { doSave(true); });
            return;
          } catch (e) { toast(e.message, true); }
        }
        await doSave(false);
      };
    }
  }

  function openExport() {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + t("导出快捷指令") + "</h2>" +
     "<button class='btn' id=sce2-close>" + t("关闭") + "</button></div>" +
     "<div class=meta>" + t("勾选要导出的条目（全选即全量导出），生成一个含清单与脚本正文的 JSON 文件。") + "</div>" +
     "<div class=actions style='margin:10px 0'>" +
     "<button class='btn sm' id=sce2-all>" + t("全选") + "</button>" +
     "<button class='btn sm' id=sce2-none>" + t("全不选") + "</button></div>" +
     "<div id=sce2-list>" + t("加载中…") + "</div>" +
     "<div class=actions style='margin-top:14px'>" +
     "<button class='btn primary' id=sce2-go>" + t("导出所选") + "</button>" +
     "<span class=meta id=sce2-out style='margin-left:10px'></span></div></div>";
    document.body.appendChild(w);
    w.querySelector("#sce2-close").onclick = function () { w.remove(); };
    var items = [];
    function rows() {
      return items.map(function (s) {
        return "<label class=item style='display:flex;gap:8px;align-items:center;padding:6px 10px;margin:4px 0'>" +
         "<input type=checkbox data-x='" + esc(s.id) + "' checked> <b>" + esc(s.name) + "</b>" +
         " <span class=meta>" + esc(s.id) + " · " + esc(s.category) +
         (s.subcategory ? " / " + esc(s.subcategory) : "") + "</span></label>";
      }).join("");
    }
    api("GET", "/api/shortcuts").then(function (list) {
      items = list || [];
      w.querySelector("#sce2-list").innerHTML = items.length ? rows() :
        "<div class=empty>" + t("(还没有快捷指令)") + "</div>";
    }).catch(function (e) {
      w.querySelector("#sce2-list").innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>";
    });
    function setAll(on) {
      w.querySelectorAll("#sce2-list [data-x]").forEach(function (c) { c.checked = on; });
    }
    w.querySelector("#sce2-all").onclick = function () { setAll(true); };
    w.querySelector("#sce2-none").onclick = function () { setAll(false); };
    w.querySelector("#sce2-go").onclick = async function () {
      var ids = [];
      w.querySelectorAll("#sce2-list [data-x]").forEach(function (c) { if (c.checked) ids.push(c.dataset.x); });
      if (!ids.length) { toast(t("请至少勾选一条"), true); return; }
      var out = w.querySelector("#sce2-out");
      out.textContent = t("导出中…");
      try {
        var d = await api("POST", "/api/shortcuts/export", {ids: ids});
        var blob = new Blob([JSON.stringify(d, null, 2)], {type: "application/json"});
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "my-jarvis-shortcuts-" + new Date().toISOString().slice(0, 10) + ".json";
        document.body.appendChild(a); a.click(); a.remove();
        URL.revokeObjectURL(a.href);
        out.textContent = "";
        toast(t("已导出 ") + d.shortcuts.length + t(" 条"));
      } catch (e) { out.textContent = ""; toast(e.message, true); }
    };
  }

  async function onImportFile() {
    var inp = el.querySelector("#sc-import-file");
    var f = inp.files[0];
    inp.value = "";
    if (!f) return;
    var d;
    try { d = JSON.parse(await f.text()); }
    catch (e) { toast(t("文件不是合法 JSON"), true); return; }
    if (!d || d.format !== "jarvis-shortcuts" || !Array.isArray(d.shortcuts)) {
      toast(t("文件不是快捷指令导出包（format 不符）"), true);
      return;
    }
    if (!d.shortcuts.length) { toast(t("导出包里没有快捷指令"), true); return; }
    var existing = {};
    try {
      (await api("GET", "/api/shortcuts") || []).forEach(function (s) { existing[s.id] = true; });
    } catch (e) {}
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:680px'>" +
     "<div class=drawer-head><h2>" + t("导入快捷指令") + "</h2>" +
     "<button class='btn' id=sci-close>" + t("关闭") + "</button></div>" +
     "<div class=meta>" + t("共 ") + d.shortcuts.length + t(" 条 · 导出于 ") +
     esc(String(d.exported_at || "").slice(0, 16).replace("T", " ")) + "</div>" +
     "<div id=sci-list style='margin:10px 0'>" + d.shortcuts.map(function (s) {
       var dup = existing[s.id];
       return "<div class=item style='padding:6px 10px;margin:4px 0'>" +
        "<b>" + esc(s.name || s.id) + "</b> <span class=meta>" + esc(s.id) +
        " · " + esc((s.script || {}).kind || "shell") + "</span>" +
        (dup ? " <span class='badge disabled'>" + t("已存在") + "</span>" :
               " <span class='badge active'>" + t("新建") + "</span>") + "</div>";
     }).join("") + "</div>" +
     "<label>" + t("同名处理") + "</label>" +
     "<div style='margin:6px 0'>" +
     "<label style='display:inline-flex;gap:6px;margin-right:18px'><input type=radio name=sci-mode value=skip checked> " +
     t("跳过已存在") + "</label>" +
     "<label style='display:inline-flex;gap:6px'><input type=radio name=sci-mode value=overwrite> " +
     t("覆盖已存在") + "</label></div>" +
     "<div class=actions style='margin-top:12px'>" +
     "<button class='btn primary' id=sci-go>" + t("开始导入") + "</button>" +
     "<span class=meta id=sci-out style='margin-left:10px'></span></div>" +
     "<div id=sci-result></div></div>";
    document.body.appendChild(w);
    w.querySelector("#sci-close").onclick = function () { w.remove(); };
    w.querySelector("#sci-go").onclick = async function () {
      var mode = (w.querySelector("input[name=sci-mode]:checked") || {}).value || "skip";
      var out = w.querySelector("#sci-out");
      out.textContent = t("导入中…");
      try {
        var r = await api("POST", "/api/shortcuts/import",
                          {shortcuts: d.shortcuts, mode: mode});
        out.textContent = "";
        var line = t("导入完成：") + t("新建 ") + r.created.length + " · " +
          t("覆盖 ") + r.updated.length + " · " + t("跳过 ") + r.skipped.length +
          " · " + t("失败 ") + r.failed.length;
        w.querySelector("#sci-result").innerHTML =
          "<div class=meta style='margin-top:8px'>" + esc(line) + "</div>" +
          (r.failed.length ? "<div class=warn-box style='margin-top:8px'>" +
            r.failed.map(function (x) {
              return "<div>" + esc(x.id || "?") + "：" + esc(x.error) + "</div>";
            }).join("") + "</div>" : "");
        toast(line);
        loadMeta(); load();
        if (!r.failed.length) {
          setTimeout(function () { w.remove(); }, 1200);
        }
      } catch (e) { out.textContent = ""; toast(e.message, true); }
    };
  }

  await loadMeta();
  await load();
}});
