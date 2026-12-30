
"use strict";

var NB_STATE = {current: null, session: null, list: [], expanded: {}, details: {}};


async function nbApiForm(path, formData) {
  var r = await fetch(API_PREFIX + path, {
    method: "POST", headers: {"X-Jarvis-Token": TOKEN}, body: formData
  });
  var data = await r.json().catch(function () { return {}; });
  if (!r.ok) {
    var d = data.detail;
    throw new Error(typeof d === "string" ? d : "HTTP " + r.status);
  }
  return data;
}

async function nbDownload(path, filename) {
  var r = await fetch(API_PREFIX + path, {headers: {"X-Jarvis-Token": TOKEN}});
  if (!r.ok) { toast("HTTP " + r.status, true); return; }
  var blob = await r.blob();
  var a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename || "download";
  a.click();
  setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
}

function renderMindmapTree(container, tree) {
  function build(node) {
    var li = document.createElement("li");
    var div = document.createElement("div");
    var has = node.children && node.children.length > 0;
    div.className = "node " + (has ? "branch" : "leaf");
    div.innerHTML = (has ? '<span class="tog">▾</span> ' : '<span class="tog"></span> ') + esc(node.title);
    li.appendChild(div);
    if (has) {
      var ul = document.createElement("ul");
      node.children.forEach(function (c) { ul.appendChild(build(c)); });
      li.appendChild(ul);
      div.onclick = function () {
        li.classList.toggle("collapsed");
        div.querySelector(".tog").textContent = li.classList.contains("collapsed") ? "▸" : "▾";
      };
    }
    return li;
  }
  container.innerHTML = "<h2>" + esc(tree.title) + "</h2><ul class='nbtree'></ul>";
  container.querySelector(".nbtree").appendChild(build(tree));
}

var NB_VIA_ICON = {link: "🔗", upload: "📄", text: "📋"};

register("notebooks", {title: t("笔记本"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("笔记本") + '</h1>' +
   '<button class="btn primary" id="nb-new">' + t("新建笔记本") + '</button>' +
   '<div class="sub">' + t("NotebookLM 式的资料工作台：收来源、对话问答、生成 PPT / HTML 幻灯片（走内置技能，产物即会话）。") + '</div></div>' +
   '<div class="page-body fill"><div class="dz-layout">' +
   '<div class="dz-side" id="nb-side"></div>' +
   '<div class="dz-main" id="nb-main">' + t("选择或新建一个笔记本") + '</div></div></div>';

  el.querySelector("#nb-new").onclick = function () { openEditor(null); };

  async function reload() {
    NB_STATE.list = await api("GET", "/api/notebooks").catch(function () { return []; });
    for (var nid in NB_STATE.expanded) {
      if (!NB_STATE.expanded[nid]) continue;
      var d = await api("GET", "/api/notebooks/" + nid).catch(function () { return null; });
      if (d) NB_STATE.details[nid] = d;
    }
    renderSide();
  }

  async function ensureDetail(nid) {
    if (NB_STATE.details[nid]) return NB_STATE.details[nid];
    var d = await api("GET", "/api/notebooks/" + nid).catch(function () { return null; });
    if (d) NB_STATE.details[nid] = d;
    return d;
  }

  function kindLabel(k) {
    return k === "ppt" ? "PPT" : k === "html_ppt" ? "HTML" : t("思维导图");
  }

  function renderSide() {
    var side = el.querySelector("#nb-side");
    side.innerHTML = NB_STATE.list.map(function (n) {
      var open = NB_STATE.expanded[n.id];
      var arts = ((NB_STATE.details[n.id] || {}).artifacts || []).filter(function (a) { return a.session; });
      var kids = open ? arts.map(function (a) {
        var glyph = (a.job || {}).status === "running" ? "⏳ "
          : (a.job || {}).status === "failed" ? "✘ " : "";
        return "<div class='dz-item nb-sub" + (a.id === NB_STATE.session ? " on" : "") +
          "' data-art='" + esc(a.id) + "' data-nid='" + esc(n.id) + "' style='padding-left:26px'>" +
          "<div class=nm>" + glyph + (a.kind === "ppt" ? "PPT · " : "HTML · ") + esc(a.title) + "</div>" +
          "<div class=mt>" + esc(fmtTime(a.created_at)) + "</div></div>";
      }).join("") : "";
      return "<div>" +
        "<div class=dz-item" + (n.id === NB_STATE.current && !NB_STATE.session ? " on" : "") +
        " data-id='" + esc(n.id) + "'>" +
        "<button class='btn sm' data-caret='" + esc(n.id) + "' style='padding:0 6px;margin-right:6px'>" +
        (open ? "▾" : "▸") + "</button>" +
        "<div style='display:inline-block'><div class=nm>" + esc(n.name) + "</div>" +
        "<div class=mt>" + n.sources + t(" 条来源 · ") + n.artifacts + t(" 个产物") + "</div></div></div>" +
        kids + "</div>";
    }).join("") || "<div class=empty style='padding:14px'>" + t("(无笔记本)") + "</div>";
    side.querySelectorAll("[data-caret]").forEach(function (b) {
      b.onclick = async function (e) {
        e.stopPropagation();
        var nid = b.dataset.caret;
        NB_STATE.expanded[nid] = !NB_STATE.expanded[nid];
        if (NB_STATE.expanded[nid]) await ensureDetail(nid);
        renderSide();
      };
    });
    side.querySelectorAll("[data-id]").forEach(function (n) {
      n.onclick = function () {
        NB_STATE.current = n.dataset.id; NB_STATE.session = null;
        renderSide(); renderMain();
      };
    });
    side.querySelectorAll("[data-art]").forEach(function (row) {
      row.onclick = function () {
        NB_STATE.current = row.dataset.nid; NB_STATE.session = row.dataset.art;
        renderSide(); renderMain();
      };
    });
  }

  function cur() {
    return NB_STATE.list.find(function (x) { return x.id === NB_STATE.current; });
  }

  async function deleteArtifact(n, art) {
    if (!confirm(t("删除产物会话「") + art.title +
                 t("」？产物文件、聊天记录和模型上下文将一并删除，且不可恢复。"))) return;
    try {
      await api("DELETE", "/api/notebooks/" + n.id + "/artifacts/" + art.id);
      if (NB_STATE.session === art.id) NB_STATE.session = null;
      NB_STATE.current = n.id;
      NB_STATE.expanded[n.id] = true;
      delete NB_STATE.details[n.id];
      await reload();
      renderMain();
      toast(t("已删除"));
    } catch (e) { toast(e.message, true); }
  }

  function renderMain() {
    var main = el.querySelector("#nb-main");
    var n = cur();
    if (!n) { main.innerHTML = "<div class=empty>" + t("选择或新建一个笔记本") + "</div>"; return; }
    if (NB_STATE.session) {
      var sid = NB_STATE.session;
      var d = NB_STATE.details[n.id];
      var art = d && (d.artifacts || []).find(function (x) { return x.id === sid; });
      if (art) { renderSession(n, art); return; }
      ensureDetail(n.id).then(function (dd) {
        if (NB_STATE.session !== sid) return;  // 期间用户已切换
        var a2 = dd && (dd.artifacts || []).find(function (x) { return x.id === sid; });
        if (a2) renderSession(n, a2);
        else { NB_STATE.session = null; renderSide(); renderMain(); }
      });
      return;
    }
    main.innerHTML =
     '<div class="dz-head"><h2>' + esc(n.name) + '</h2>' +
     (n.description ? "<span class=meta>" + esc(n.description) + "</span>" : "") +
     '<span class=spacer></span>' +
     '<button class="btn sm" id=nb-add-src>' + t("添加来源") + '</button>' +
     '<button class="btn sm" id=nb-edit>' + t("编辑") + '</button>' +
     '<button class="btn sm danger" id=nb-del>' + t("删除") + '</button></div>' +
     '<div class="nb-work"><div class="nb-chat" id="nb-chat"></div>' +
     '<div class="nb-side-panel" id="nb-panel"></div></div>';
    main.querySelector("#nb-add-src").onclick = function () { openAddSources(n.id, n.name); };
    main.querySelector("#nb-edit").onclick = function () { openEditor(n); };
    main.querySelector("#nb-del").onclick = async function () {
      if (!confirm(t("删除笔记本 ") + n.name + t("？（来源与生成物一并删除）"))) return;
      try {
        await api("DELETE", "/api/notebooks/" + n.id);
        NB_STATE.current = null; NB_STATE.session = null;
        delete NB_STATE.details[n.id]; delete NB_STATE.expanded[n.id];
        await reload(); renderMain();
      } catch (e) { toast(e.message, true); }
    };
    renderChat(main.querySelector("#nb-chat"), n);
    renderPanel(main.querySelector("#nb-panel"), n);
  }

  
  function renderChat(box, n) {
    box.innerHTML =
     '<div class="nb-msgs" id="nb-msgs">' + t("加载中…") + '</div>' +
     '<form class="nb-chat-form" id="nb-chat-form">' +
     '<input id="nb-chat-inp" placeholder="' + t("基于资料提问，如：总结核心结论") + '" autocomplete="off">' +
     '<button class="btn primary">' + t("发送") + '</button>' +
     '<button type="button" class="btn sm" id="nb-chat-clear" title="' + t("清空对话") + '">🗑</button></form>';
    var log = box.querySelector("#nb-msgs");
    function add(role, text) {
      var d = document.createElement("div");
      d.className = "nb-msg " + (role === "user" ? "user" : "assistant");
      if (role !== "user" && typeof renderMarkdown === "function") {
        var body = document.createElement("div");
        body.className = "md-body";
        body.innerHTML = renderMarkdown(text);
        d.appendChild(body);
        if (typeof bindCopyButtons === "function") bindCopyButtons(body);
        var bar = document.createElement("div");
        bar.className = "msg-actions";
        var cp = document.createElement("button");
        cp.type = "button";
        cp.className = "msg-copy-btn";
        cp.textContent = t("复制");
        cp.onclick = function () { if (typeof copyText === "function") copyText(text); };
        bar.appendChild(cp);
        d.appendChild(bar);
      } else {
        d.textContent = text;
      }
      log.appendChild(d);
      log.scrollTop = 1e9;
      return d;
    }
    async function load() {
      var h = await api("GET", "/api/notebooks/" + n.id + "/chat")
        .catch(function () { return {messages: []}; });
      log.innerHTML = "";
      var msgs = h.messages || [];
      if (!msgs.length) {
        log.innerHTML = '<div class="nb-chat-empty">' + t("向资料提问——回答只基于笔记本里的来源。") + '</div>';
        return;
      }
      msgs.forEach(function (m) { add(m.role === "user" ? "user" : "assistant", m.text); });
    }
    box.querySelector("#nb-chat-clear").onclick = async function () {
      if (!confirm(t("清空对话记录？"))) return;
      try { await api("DELETE", "/api/notebooks/" + n.id + "/chat"); load(); }
      catch (e) { toast(e.message, true); }
    };
    box.querySelector("#nb-chat-form").onsubmit = async function (e) {
      e.preventDefault();
      var inp = box.querySelector("#nb-chat-inp");
      var text = inp.value.trim();
      if (!text) return;
      inp.value = "";
      add("user", text);
      var pending = add("assistant", t("思考中…"));
      try {
        var r = await api("POST", "/api/notebooks/" + n.id + "/chat", {message: text});
        pending.remove();
        add("assistant", r.reply);
      } catch (err) {
        pending.remove();
        toast(err.message, true);
      }
    };
    load();
  }

  
  function renderSession(n, art) {
    var main = el.querySelector("#nb-main");
    main.innerHTML =
     '<div class="dz-head"><h2>' + esc(art.title) + '</h2>' +
     '<span class="badge info">' + esc(kindLabel(art.kind)) + '</span>' +
     jobBadge(art.job) +
     '<span class=meta>' + t("产物会话——对话修改，agent 按技能方法论执行") + '</span>' +
     '<span class=spacer></span>' +
     ((art.job && art.job.status === "failed")
       ? '<button class="btn sm primary" id=ns-retry>↻ ' + t("一键重试") + '</button>'
       : '') +
     '<button class="btn sm danger" id=ns-del>' + t("删除会话") + '</button>' +
     '<button class="btn sm" id=ns-back>' + t("返回笔记本") + '</button></div>' +
     '<div class="nb-work"><div class="nb-chat" id="ns-chat"></div>' +
     '<div class="nb-side-panel" id="ns-prev"></div></div>';
    var retryBtn = main.querySelector("#ns-retry");
    if (retryBtn) {
      retryBtn.onclick = async function () {
        retryBtn.disabled = true;
        try {
          var r = await api("POST", "/api/notebooks/" + n.id + "/artifacts/" + art.id + "/retry", {});
          toast(t("已启动重试生成"));
          if (r && r.artifact) {
            NB_STATE.session = r.artifact.id;
            await reload();
            renderMain();
          }
        } catch (e) {
          toast(e.message, true);
          retryBtn.disabled = false;
        }
      };
    }
    main.querySelector("#ns-del").onclick = function () { deleteArtifact(n, art); };
    main.querySelector("#ns-back").onclick = function () {
      NB_STATE.session = null; renderSide(); renderMain();
    };
    var prevBox = main.querySelector("#ns-prev");
    renderSessionPreview(prevBox, n, art);
    renderSessionChat(main.querySelector("#ns-chat"), n, art);
  }

  function jobBadge(job) {
    if (!job) return "";
    if (job.status === "running") return " <span class='badge info'>⏳ " + t("执行中") + "</span>";
    if (job.status === "failed") return " <span class='badge destructive'>✘ " + t("失败") + "</span>";
    return "";
  }

  function renderSessionPreview(box, n, art) {
    box.innerHTML =
      '<div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap">' +
      '<button class="btn sm hidden" id="ns-full">⛶ ' + t("全屏演示") + '</button>' +
      '<button class="btn sm hidden" id="ns-pop">↗ ' + t("新窗口打开") + '</button>' +
      '<button class="btn sm" id="ns-dl">⬇ ' + t("下载产物") + '</button>' +
      '</div>' +
      '<div id="ns-prev-body">' + t("加载中…") + '</div>';
    box.querySelector("#ns-dl").onclick = function () {
      nbDownload("/api/notebooks/" + n.id + "/artifacts/" + art.id + "/download", art.file);
    };
    var body = box.querySelector("#ns-prev-body");
    var fullBtn = box.querySelector("#ns-full");
    var popBtn = box.querySelector("#ns-pop");
    var latestHtml = "";
    var iframeEl = null;

    function openHtmlTab() {
      if (!latestHtml) return;
      var blob = new Blob([latestHtml], {type: "text/html;charset=utf-8"});
      var url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener");
      setTimeout(function () { URL.revokeObjectURL(url); }, 30000);
    }
    fullBtn.onclick = function () {
      if (iframeEl && iframeEl.requestFullscreen) {
        iframeEl.requestFullscreen().catch(openHtmlTab);
      } else {
        openHtmlTab();
      }
    };
    popBtn.onclick = openHtmlTab;

    async function load() {
      var d = await api("GET", "/api/notebooks/" + n.id + "/artifacts/" + art.id)
        .catch(function () { return null; });
      if (!d) {
        fullBtn.classList.add("hidden");
        popBtn.classList.add("hidden");
        body.innerHTML = (art.job && art.job.status === "running")
          ? "<div class=empty>" + t("产物文件生成中…完成后自动出现。") + "</div>"
          : "<div class=empty>" + t("(产物不存在)") + "</div>";
        return;
      }
      if (d.content) {
        latestHtml = d.content;
        fullBtn.classList.remove("hidden");
        popBtn.classList.remove("hidden");
        body.innerHTML = "";
        var f = document.createElement("iframe");
        f.setAttribute("allowfullscreen", "true");
        f.style.cssText = "width:100%;height:70vh;border:1px solid var(--line);background:#fff";
        f.srcdoc = d.content;
        iframeEl = f;
        body.appendChild(f);
      } else {
        fullBtn.classList.add("hidden");
        popBtn.classList.add("hidden");
        body.innerHTML = "<div class=empty>" +
          t("PPTX 无法在线预览——点上方「下载产物」获取最新版本。") + "</div>";
      }
    }
    load();
    return load;
  }

  function renderSessionChat(box, n, art) {
    box.innerHTML =
     '<div class="nb-msgs" id="ns-msgs">' + t("加载中…") + '</div>' +
     '<div id="ns-progress" class="hidden"></div>' +
     '<div id="ns-confirm"></div>' +
     '<form class="nb-chat-form" id="ns-form">' +
     '<input id="ns-inp" placeholder="' + t("要求修改产物，如：第 2 页换成对比表") + '" autocomplete="off">' +
     '<button class="btn primary">' + t("发送") + '</button></form>';
    var log = box.querySelector("#ns-msgs");
    var pollTimer = null, confirmHandle = null;

    function add(role, text) {
      var d = document.createElement("div");
      d.className = "nb-msg " + (role === "user" ? "user" : "assistant");
      if (role !== "user" && typeof renderMarkdown === "function") {
        var body = document.createElement("div");
        body.className = "md-body";
        body.innerHTML = renderMarkdown(text);
        d.appendChild(body);
        if (typeof bindCopyButtons === "function") bindCopyButtons(body);
        var bar = document.createElement("div");
        bar.className = "msg-actions";
        var cp = document.createElement("button");
        cp.type = "button";
        cp.className = "msg-copy-btn";
        cp.textContent = t("复制");
        cp.onclick = function () { if (typeof copyText === "function") copyText(text); };
        bar.appendChild(cp);
        d.appendChild(bar);
      } else {
        d.textContent = text;
      }
      log.appendChild(d);
      log.scrollTop = 1e9;
      return d;
    }
    async function load() {
      var h = await api("GET", "/api/notebooks/" + n.id + "/artifacts/" + art.id + "/chat")
        .catch(function () { return {messages: []}; });
      log.innerHTML = "";
      var msgs = h.messages || [];
      if (!msgs.length) {
        log.innerHTML = '<div class="nb-chat-empty">' + t("继续对话即可修改这份产物。") + '</div>';
        return;
      }
      msgs.forEach(function (m) { add(m.role === "user" ? "user" : "assistant", m.text); });
    }

    
    function stopJobWatch() {
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      if (confirmHandle) { confirmHandle.stop(); confirmHandle = null; }
      var pbox = box.querySelector("#ns-progress"), cbox = box.querySelector("#ns-confirm");
      if (pbox) { pbox.classList.add("hidden"); pbox.innerHTML = ""; }
      if (cbox) cbox.innerHTML = "";
      var inp = box.querySelector("#ns-inp"), btn = box.querySelector("#ns-form button");
      if (inp) { inp.disabled = false; inp.placeholder = t("要求修改产物，如：第 2 页换成对比表"); }
      if (btn) btn.disabled = false;
    }
    function renderProgress(s) {
      var pbox = box.querySelector("#ns-progress");
      if (!pbox) return;
      var lines = (s.progress || []).map(function (r) {
        var p = {};
        try { p = JSON.parse(r.params_json || "{}"); } catch (e) {}
        var detail = p.command || p.script_text || p.summary || p.path || "";
        if (detail.length > 90) detail = detail.slice(0, 90) + "…";
        return "<div class=meta>⏵ " + esc(r.tool_name) +
          (detail ? " · " + esc(detail) : "") +
          (r.decision ? " · " + esc(r.decision) : "") + "</div>";
      }).join("");
      pbox.innerHTML = "<div class=meta><b>" + t("任务执行中…") + "</b>" +
        t("（实时进度；需要确认时按钮会出现在下方）") + "</div>" +
        (lines || "<div class=meta>" + t("（等待 agent 开始工具调用…）") + "</div>");
    }
    function onJobDone(s) {
      stopJobWatch();
      var job = s.artifact.job || {};
      delete NB_STATE.details[n.id];   // 侧栏/列表刷新标题与状态
      reload().then(function () {
        if (NB_STATE.session !== art.id) return;  // 期间已离开
        if (job.status === "ok") toast(t("任务完成") + "： " + (s.artifact.title || art.title));
        else toast(job.error || t("任务失败"), true);
        var d = NB_STATE.details[n.id];
        var fresh = d && (d.artifacts || []).find(function (x) { return x.id === art.id; });
        if (fresh) renderSession(n, fresh);       // 整体重渲染：标题/徽标/预览/历史
        else { NB_STATE.session = null; renderMain(); }
        renderSide();
      });
    }
    function startJobWatch() {
      if (pollTimer) return;
      box.querySelector("#ns-progress").classList.remove("hidden");
      confirmHandle = confirmWatch(box.querySelector("#ns-confirm"), "notebook-" + n.id);
      var inp = box.querySelector("#ns-inp"), btn = box.querySelector("#ns-form button");
      if (inp) { inp.disabled = true; inp.placeholder = t("任务执行中…完成后再发下一条"); }
      if (btn) btn.disabled = true;
      var tick = async function () {
        if (NB_STATE.session !== art.id) { stopJobWatch(); return; }  // 已离开会话
        var s = await api("GET", "/api/notebooks/" + n.id + "/artifacts/" + art.id + "/status")
          .catch(function () { return null; });
        if (!s || NB_STATE.session !== art.id) return;
        renderProgress(s);
        var st = (s.artifact.job || {}).status;
        if (st && st !== "running") onJobDone(s);
      };
      tick();
      pollTimer = setInterval(tick, 2500);
    }

    box.querySelector("#ns-form").onsubmit = async function (e) {
      e.preventDefault();
      var inp = box.querySelector("#ns-inp");
      var text = inp.value.trim();
      if (!text) return;
      inp.value = "";
      add("user", text);
      add("assistant", t("已提交后台任务…（实时进度见下方）"));
      try {
        await api("POST", "/api/notebooks/" + n.id + "/artifacts/" + art.id + "/chat",
                  {message: text});
        startJobWatch();
      } catch (err) {
        load();   // 回放权威历史（去掉刚加的占位气泡）
        toast(err.message, true);
      }
    };

    load();
    if (art.job && art.job.status === "running") startJobWatch();
  }

  
  function renderPanel(panel, n) {
    panel.innerHTML =
     '<div class="nb-panel-tabs">' +
     '<button data-p="sources" class="on">' + t("资料来源") + '</button>' +
     '<button data-p="artifacts">' + t("生成物") + '</button></div>' +
     '<div class="nb-panel-body" id="nb-panel-body">' + t("加载中…") + '</div>';
    var current = "sources";
    panel.querySelectorAll(".nb-panel-tabs button").forEach(function (b) {
      b.onclick = function () {
        current = b.dataset.p;
        panel.querySelectorAll(".nb-panel-tabs button").forEach(function (x) {
          x.classList.toggle("on", x === b);
        });
        render();
      };
    });
    async function render() {
      var body = panel.querySelector("#nb-panel-body");
      var detail = await api("GET", "/api/notebooks/" + n.id)
        .catch(function () { return null; });
      if (!detail) { body.innerHTML = "<div class=empty>" + t("(笔记本不存在)") + "</div>"; return; }
      if (current === "sources") renderSources(body, detail);
      else renderArtifacts(body, detail);
    }

    function renderSources(body, detail) {
      var srcs = detail.sources || [];
      body.innerHTML =
       '<button class="btn primary nb-wide" id="np-add">' + t("＋ 添加来源") + '</button>' +
       '<div class="nb-src-list">' + (srcs.length ? srcs.map(function (s) {
         return "<div class='nb-src-item' data-view='" + esc(s.id) + "'>" +
          "<span class=nb-ico>" + (NB_VIA_ICON[s.via] || "📋") + "</span>" +
          "<div class=nb-src-txt><div class=nm>" + esc(s.title) + "</div>" +
          "<div class=mt>" + s.chars + t(" 字符") + "</div></div>" +
          "<button class='btn sm danger' data-del='" + esc(s.id) + "'>×</button></div>";
       }).join("") : "<div class=empty>" + t("(还没有来源)") + "</div>") + '</div>';
      body.querySelector("#np-add").onclick = function () { openAddSources(n.id, n.name); };
      body.querySelectorAll("[data-view]").forEach(function (row) {
        row.onclick = function (e) {
          if (e.target.closest("[data-del]")) return;
          openSourceViewer(n.id, row.dataset.view);
        };
      });
      body.querySelectorAll("[data-del]").forEach(function (b) {
        b.onclick = async function (e) {
          e.stopPropagation();
          try {
            await api("DELETE", "/api/notebooks/" + n.id + "/sources/" + b.dataset.del);
            toast(t("已删除")); render();
          } catch (err) { toast(err.message, true); }
        };
      });
    }

    function renderArtifacts(body, detail) {
      var arts = detail.artifacts || [];
      body.innerHTML =
       '<button class="btn primary nb-wide" id="np-gen">' + t("✨ 生成产物") + '</button>' +
       '<div class=meta style="margin:6px 2px">' + t("生成走预装技能（PPT→pptx-writer，HTML 幻灯片→html-pptx-writer），需数分钟；每个产物是一条可续聊的会话") + '</div>' +
       '<div class="nb-src-list">' + (arts.length ? arts.map(function (a) {
         return "<div class='nb-src-item' data-preview='" + esc(a.id) + "'>" +
          "<span class='badge info'>" + esc(kindLabel(a.kind)) + "</span>" + jobBadge(a.job) +
          "<div class=nb-src-txt><div class=nm>" + esc(a.title) + "</div>" +
          "<div class=mt>" + esc(fmtTime(a.created_at)) +
          (a.pages ? " · " + a.pages + t(" 页") : "") + "</div></div>" +
          (a.session ? "<button class='btn sm' data-sess='" + esc(a.id) + "' title='" + t("打开修改会话") + "'>💬</button>" : "") +
          "<button class='btn sm' data-dl='" + esc(a.id) + "' data-fn='" + esc(a.file) + "'>⬇</button>" +
          "<button class='btn sm danger' data-art-del='" + esc(a.id) + "' title='" + t("删除会话") + "'>🗑</button></div>";
       }).join("") : "<div class=empty>" + t("(还没有生成物)") + "</div>") + '</div>';
      body.querySelector("#np-gen").onclick = function () { openGenerate(n.id, n.name); };
      body.querySelectorAll("[data-preview]").forEach(function (row) {
        row.onclick = function (e) {
          if (e.target.closest("[data-dl]") || e.target.closest("[data-sess]") ||
              e.target.closest("[data-art-del]")) return;
          openPreview(n.id, arts.find(function (x) { return x.id === row.dataset.preview; }));
        };
      });
      body.querySelectorAll("[data-sess]").forEach(function (b) {
        b.onclick = function (e) {
          e.stopPropagation();
          NB_STATE.current = n.id; NB_STATE.session = b.dataset.sess;
          NB_STATE.expanded[n.id] = true;
          renderSide(); renderMain();
        };
      });
      body.querySelectorAll("[data-dl]").forEach(function (b) {
        b.onclick = function (e) {
          e.stopPropagation();
          nbDownload("/api/notebooks/" + n.id + "/artifacts/" + b.dataset.dl + "/download", b.dataset.fn);
        };
      });
      body.querySelectorAll("[data-art-del]").forEach(function (b) {
        b.onclick = function (e) {
          e.stopPropagation();
          deleteArtifact(n, arts.find(function (x) { return x.id === b.dataset.artDel; }));
        };
      });
    }

    render();
  }

  
  function openAddSources(nid, name) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:600px'>" +
     "<div class=drawer-head><h2>" + t("添加来源") + " · " + esc(name) + "</h2>" +
     "<button class='btn' id=as-close>" + t("关闭") + "</button></div>" +
     '<div class="tabs" id="as-tabs">' +
     '<button data-s="link" class="on">' + t("🔗 链接") + '</button>' +
     '<button data-s="file">' + t("📄 上传文件") + '</button>' +
     '<button data-s="text">' + t("📋 粘贴文本") + '</button></div>' +
     '<div id="as-body"></div></div>';
    document.body.appendChild(w);
    w.querySelector("#as-close").onclick = function () { w.remove(); };
    var kind = "link";
    w.querySelectorAll("#as-tabs button").forEach(function (b) {
      b.onclick = function () {
        kind = b.dataset.s;
        w.querySelectorAll("#as-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
        render();
      };
    });
    function done(msg) {
      toast(msg || t("已添加"));
      w.remove();
      renderMain();
    }
    function render() {
      var body = w.querySelector("#as-body");
      if (kind === "link") {
        body.innerHTML =
         '<label>URL</label><input type=text id=as-url placeholder="https://example.com/article">' +
         '<label>' + t("标题（留空取页面标题）") + '</label><input type=text id=as-title>' +
         '<div class=meta style="margin-top:6px">' + t("抓取网页正文入库（仅公网 http/https，单页 ≤ 2MB）") + '</div>' +
         '<button class="btn primary nb-wide" id=as-go style="margin-top:12px">' + t("抓取并添加") + '</button>';
        body.querySelector("#as-go").onclick = async function () {
          var url = body.querySelector("#as-url").value.trim();
          if (!url) { toast(t("URL 必填"), true); return; }
          var btn = body.querySelector("#as-go");
          btn.disabled = true; btn.textContent = t("抓取中…");
          try {
            await api("POST", "/api/notebooks/" + nid + "/sources/link",
                      {url: url, title: body.querySelector("#as-title").value.trim()});
            done();
          } catch (e) { btn.disabled = false; btn.textContent = t("抓取并添加"); toast(e.message, true); }
        };
      } else if (kind === "file") {
        body.innerHTML =
         '<button class="btn primary nb-wide" id=as-pick>' + t("选择文件（md / txt / PDF / Word / Excel / PPT / HTML，≤ 10MB）") + '</button>' +
         '<input type=file id=as-file accept=".md,.txt,.markdown,.csv,.log,.json,.html,.htm,.pdf,.docx,.pptx,.xlsx,.xlsm,text/plain" style="display:none">' +
         '<div class=meta style="margin-top:8px">' + t("文档格式服务端抽取文本入库（纯文本 ≤ 2MB，文档 ≤ 10MB）；旧版 .doc/.xls 请先另存为新格式；标题取文件名。") + '</div>';
        body.querySelector("#as-pick").onclick = function () { body.querySelector("#as-file").click(); };
        body.querySelector("#as-file").onchange = async function () {
          var f = body.querySelector("#as-file").files[0];
          if (!f) return;
          var fd = new FormData();
          fd.append("file", f);
          try { await nbApiForm("/api/notebooks/" + nid + "/sources/upload", fd); done(); }
          catch (e) { toast(e.message, true); }
        };
      } else {
        body.innerHTML =
         '<label>' + t("标题") + '</label><input type=text id=as-title placeholder="' + t("如：会议纪要") + '">' +
         '<label>' + t("内容（粘贴文本或 markdown）") + '</label>' +
         '<textarea id=as-text rows=8></textarea>' +
         '<button class="btn primary nb-wide" id=as-go style="margin-top:12px">' + t("添加") + '</button>';
        body.querySelector("#as-go").onclick = async function () {
          var text = body.querySelector("#as-text").value;
          if (!text.trim()) { toast(t("来源内容不能为空"), true); return; }
          try {
            await api("POST", "/api/notebooks/" + nid + "/sources",
                      {title: body.querySelector("#as-title").value.trim(), text: text});
            done();
          } catch (e) { toast(e.message, true); }
        };
      }
    }
    render();
  }

  
  function openGenerate(nid, name) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:560px'>" +
     "<div class=drawer-head><h2>" + t("生成产物") + " · " + esc(name) + "</h2>" +
     "<button class='btn' id=gn-close>" + t("关闭") + "</button></div>" +
     '<label>' + t("要求（可选：受众、页数、重点…）") + '</label>' +
     '<input type=text id=gn-instruction placeholder="' + t("如：面向管理层，10 页以内，突出结论") + '">' +
     '<div class=form-row style="margin-top:12px">' +
     '<button class="btn primary" data-gen="ppt">' + t("PPT") + '</button>' +
     '<button class="btn primary" data-gen="html_ppt">' + t("HTML 幻灯片") + '</button></div>' +
     '<div class=meta id=gn-hint style="margin-top:10px">' +
     t("走预装技能执行（PPT→pptx-writer、HTML 幻灯片→html-pptx-writer），需数分钟；提交后立刻打开产物会话，实时进度、确认按钮都在会话视图里。") +
     '</div></div>';
    document.body.appendChild(w);
    var busy = false;
    w.querySelector("#gn-close").onclick = function () { w.remove(); };
    w.querySelectorAll("[data-gen]").forEach(function (b) {
      b.onclick = async function () {
        if (busy) return;
        busy = true;
        w.querySelectorAll("[data-gen]").forEach(function (x) { x.disabled = true; });
        var hint = w.querySelector("#gn-hint");
        hint.textContent = t("提交中…");
        try {
          var r = await api("POST", "/api/notebooks/" + nid + "/generate", {
            kind: b.dataset.gen,
            instruction: w.querySelector("#gn-instruction").value.trim()
          });
          toast(t("已开始生成，产物会话已创建"));
          NB_STATE.current = nid; NB_STATE.session = r.artifact.id;
          NB_STATE.expanded[nid] = true; delete NB_STATE.details[nid];
          w.remove(); await reload(); renderMain();
        } catch (e) {
          hint.textContent = ""; toast(e.message, true);
        } finally {
          busy = false;
          if (w.parentNode) {
            w.querySelectorAll("[data-gen]").forEach(function (x) { x.disabled = false; });
          }
        }
      };
    });
  }

  
  async function openSourceViewer(nid, sid) {
    var d = await api("GET", "/api/notebooks/" + nid + "/sources/" + sid)
      .catch(function () { return null; });
    if (!d) { toast(t("来源不存在"), true); return; }
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:860px'>" +
     "<div class=drawer-head><h2>" + esc(d.source.title) + "</h2>" +
     "<button class='btn' id=sv-close>" + t("关闭") + "</button></div>" +
     "<pre class=out style='max-height:70vh;white-space:pre-wrap'>" + esc(d.text) + "</pre></div>";
    document.body.appendChild(w);
    w.querySelector("#sv-close").onclick = function () { w.remove(); };
  }

  
  async function openPreview(nid, art) {
    if (!art) return;
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:1000px'>" +
     "<div class=drawer-head><h2>" + esc(art.title) + "</h2>" +
     "<button class='btn' id=pv-close>" + t("关闭") + "</button>" +
     "<button class='btn' id=pv-dl>" + t("下载") + "</button></div>" +
     "<div id=pv-body>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    w.querySelector("#pv-close").onclick = function () { w.remove(); };
    w.querySelector("#pv-dl").onclick = function () {
      nbDownload("/api/notebooks/" + nid + "/artifacts/" + art.id + "/download", art.file);
    };
    var body = w.querySelector("#pv-body");
    if (art.kind === "mindmap" && art.nodes) {
      renderMindmapTree(body, art.nodes);
      return;
    }
    var d = await api("GET", "/api/notebooks/" + nid + "/artifacts/" + art.id)
      .catch(function () { return null; });
    if (!d) { body.innerHTML = "<div class=warn-box>" + t("生成物不存在") + "</div>"; return; }
    if (d.content) {
      var iframe = document.createElement("iframe");
      iframe.style.cssText = "width:100%;height:70vh;border:1px solid var(--line);background:#fff";
      iframe.srcdoc = d.content;
      body.innerHTML = "";
      body.appendChild(iframe);
    } else {
      body.innerHTML = "<div class=meta>" + t("PPTX 无法在线预览，点「下载」后用 PowerPoint / Keynote / WPS 打开。") + "</div>";
    }
  }

  
  function openEditor(n) {
    var isNew = !n;
    n = n || {name: "", description: ""};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:560px'>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建笔记本") : t("编辑笔记本")) + "</h2>" +
     "<button class='btn' id=ne-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ne-save>" + t("保存") + "</button></div>" +
     "<label>" + t("名称") + "</label><input type=text id=ne-name value='" + esc(n.name) + "' placeholder='" + t("如：季度汇报") + "'>" +
     "<label>" + t("说明（可选）") + "</label><input type=text id=ne-desc value='" + esc(n.description || "") + "'></div>";
    document.body.appendChild(w);
    w.querySelector("#ne-close").onclick = function () { w.remove(); };
    w.querySelector("#ne-save").onclick = async function () {
      var body = {name: w.querySelector("#ne-name").value.trim(),
                  description: w.querySelector("#ne-desc").value.trim()};
      try {
        if (isNew) {
          var r = await api("POST", "/api/notebooks", body);
          NB_STATE.current = r.id;
        } else {
          await api("PUT", "/api/notebooks/" + n.id, body);
        }
        toast(t("已保存")); w.remove();
        await reload(); renderMain();
      } catch (e) { toast(e.message, true); }
    };
  }

  if (!NB_STATE.current && NB_STATE.list.length) NB_STATE.current = NB_STATE.list[0].id;
  await reload();
  renderMain();
}});
