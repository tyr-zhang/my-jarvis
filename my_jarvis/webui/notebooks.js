/* notebooks.js — 笔记本（NotebookLM 式）：资料来源 + 基于来源生成
   PPT / HTML PPT / 思维导图。布局仿开发区：左列表右主区。
   生成直连模型（不走 Orchestrator），产物在 <data>/notebooks/<id>/artifacts/。 */
"use strict";

var NB_STATE = {current: null, list: []};

/* 表单上传（FormData；api() 只支持 JSON，这里单独走 fetch） */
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

register("notebooks", {title: t("笔记本"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("笔记本") + '</h1>' +
   '<button class="btn primary" id="nb-new">' + t("新建笔记本") + '</button>' +
   '<div class="sub">' + t("NotebookLM 式的资料工作台：把资料收进笔记本，基于来源生成 PPT、HTML 幻灯片与思维导图。") + '</div></div>' +
   '<div class="page-body fill"><div class="dz-layout">' +
   '<div class="dz-side" id="nb-side"></div>' +
   '<div class="dz-main" id="nb-main">' + t("选择或新建一个笔记本") + '</div></div></div>';

  el.querySelector("#nb-new").onclick = function () { openEditor(null); };

  async function reload() {
    NB_STATE.list = await api("GET", "/api/notebooks").catch(function () { return []; });
    renderSide();
  }

  function renderSide() {
    var side = el.querySelector("#nb-side");
    side.innerHTML = NB_STATE.list.map(function (n) {
      return "<div class=dz-item" + (n.id === NB_STATE.current ? " on" : "") + " data-id='" + esc(n.id) + "'>" +
        "<div class=nm>" + esc(n.name) + "</div>" +
        "<div class=mt>" + n.sources + t(" 条来源 · ") + n.artifacts + t(" 个产物") + "</div></div>";
    }).join("") || "<div class=empty style='padding:14px'>" + t("(无笔记本)") + "</div>";
    side.querySelectorAll("[data-id]").forEach(function (n) {
      n.onclick = function () {
        NB_STATE.current = n.dataset.id; renderSide(); renderMain();
      };
    });
  }

  function cur() {
    return NB_STATE.list.find(function (x) { return x.id === NB_STATE.current; });
  }

  var tab = "sources";   // 页面级：增删/生成后刷新当前 TAB，不跳回默认页

  function renderMain() {
    var main = el.querySelector("#nb-main");
    var n = cur();
    if (!n) { main.innerHTML = "<div class=empty>" + t("选择或新建一个笔记本") + "</div>"; return; }
    main.innerHTML =
     '<div class="dz-head"><h2>' + esc(n.name) + '</h2>' +
     (n.description ? "<span class=meta>" + esc(n.description) + "</span>" : "") +
     '<span class=spacer></span>' +
     '<button class="btn sm" id=nb-edit>' + t("编辑") + '</button>' +
     '<button class="btn sm danger" id=nb-del>' + t("删除") + '</button></div>' +
     '<div class="tabs" id="nb-tabs">' +
     '<button data-t="sources" class="on">' + t("资料来源") + '</button>' +
     '<button data-t="artifacts">' + t("生成物") + '</button></div>' +
     '<div id="nb-body"></div>';
    main.querySelector("#nb-edit").onclick = function () { openEditor(n); };
    main.querySelector("#nb-del").onclick = async function () {
      if (!confirm(t("删除笔记本 ") + n.name + t("？（来源与生成物一并删除）"))) return;
      try {
        await api("DELETE", "/api/notebooks/" + n.id);
        NB_STATE.current = null; tab = "sources"; await reload(); renderMain();
      } catch (e) { toast(e.message, true); }
    };
    main.querySelectorAll("#nb-tabs button").forEach(function (b) {
      b.classList.toggle("on", b.dataset.t === tab);
      b.onclick = function () {
        tab = b.dataset.t;
        main.querySelectorAll("#nb-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
        renderTab();
      };
    });

    async function renderTab() {
      var body = main.querySelector("#nb-body");
      var detail = await api("GET", "/api/notebooks/" + n.id)
        .catch(function () { return null; });
      if (!detail) { body.innerHTML = "<div class=empty>" + t("(笔记本不存在)") + "</div>"; return; }
      if (tab === "sources") renderSources(body, detail);
      else renderArtifacts(body, detail);
    }

    /* ── 资料来源 ── */
    function renderSources(body, detail) {
      var srcs = detail.sources || [];
      body.innerHTML =
       '<div class="panel"><h3>' + t("添加来源") + '</h3>' +
       '<label>' + t("标题") + '</label><input type=text id=nb-src-title placeholder="' + t("如：会议纪要") + '">' +
       '<label>' + t("内容（粘贴文本或 markdown）") + '</label>' +
       '<textarea id=nb-src-text rows=6></textarea>' +
       '<div class=actions style="margin-top:10px">' +
       '<button class="btn primary" id=nb-src-add>' + t("添加来源") + '</button>' +
       '<button class="btn" id=nb-src-upload-btn>' + t("上传文件") + '</button>' +
       '<input type=file id=nb-src-file accept=".md,.txt,.markdown,text/plain" style="display:none">' +
       '<span class=meta id=nb-src-hint>' + t("单个来源 ≤ 20 万字符；文本文件 ≤ 2MB") + '</span></div></div>' +
       '<h3 style="margin:14px 0 8px">' + t("来源列表（") + srcs.length + "）</h3>" +
       (srcs.length ? srcs.map(function (s) {
         return "<div class=item><b>" + esc(s.title) + "</b> " +
          "<span class=meta>" + s.chars + t(" 字符 · ") + esc(fmtTime(s.created_at)) + "</span>" +
          "<div class=actions>" +
          "<button class='btn sm' data-view='" + esc(s.id) + "'>" + t("查看") + "</button>" +
          "<button class='btn sm danger' data-del='" + esc(s.id) + "'>" + t("删除") + "</button></div></div>";
       }).join("") : "<div class=empty>" + t("(还没有来源——粘贴或上传资料后再生成)") + "</div>");
      body.querySelector("#nb-src-add").onclick = async function () {
        var title = body.querySelector("#nb-src-title").value.trim();
        var text = body.querySelector("#nb-src-text").value;
        if (!text.trim()) { toast(t("来源内容不能为空"), true); return; }
        try {
          await api("POST", "/api/notebooks/" + n.id + "/sources", {title: title, text: text});
          body.querySelector("#nb-src-text").value = "";
          body.querySelector("#nb-src-title").value = "";
          toast(t("已添加")); await reload(); renderMain(); renderTab();
        } catch (e) { toast(e.message, true); }
      };
      body.querySelector("#nb-src-upload-btn").onclick = function () {
        body.querySelector("#nb-src-file").click();
      };
      body.querySelector("#nb-src-file").onchange = async function () {
        var f = body.querySelector("#nb-src-file").files[0];
        if (!f) return;
        var fd = new FormData();
        fd.append("file", f);
        try {
          await nbApiForm("/api/notebooks/" + n.id + "/sources/upload", fd);
          toast(t("已添加")); body.querySelector("#nb-src-file").value = "";
          await reload(); renderMain(); renderTab();
        } catch (e) { toast(e.message, true); }
      };
      body.querySelectorAll("[data-view]").forEach(function (b) {
        b.onclick = async function () { openSourceViewer(n.id, b.dataset.view); };
      });
      body.querySelectorAll("[data-del]").forEach(function (b) {
        b.onclick = async function () {
          try {
            await api("DELETE", "/api/notebooks/" + n.id + "/sources/" + b.dataset.del);
            toast(t("已删除")); await reload(); renderMain(); renderTab();
          } catch (e) { toast(e.message, true); }
        };
      });
    }

    /* ── 生成物 ── */
    function renderArtifacts(body, detail) {
      var arts = detail.artifacts || [];
      body.innerHTML =
       '<div class="panel"><h3>' + t("基于来源生成") + '</h3>' +
       '<label>' + t("要求（可选：受众、页数、重点…）") + '</label>' +
       '<input type=text id=nb-gen-instruction placeholder="' + t("如：面向管理层，10 页以内，突出结论") + '">' +
       '<div class=actions style="margin-top:10px">' +
       '<button class="btn primary" data-gen="ppt">' + t("生成 PPT") + '</button>' +
       '<button class="btn primary" data-gen="html_ppt">' + t("生成 HTML 幻灯片") + '</button>' +
       '<button class="btn primary" data-gen="mindmap">' + t("生成思维导图") + '</button>' +
       '<span class=meta id=nb-gen-hint>' + t("生成需要几十秒（直连模型，不走对话）") + '</span></div></div>' +
       '<h3 style="margin:14px 0 8px">' + t("生成物（") + arts.length + "）</h3>" +
       '<div id="nb-arts">' + (arts.length ? arts.map(function (a) {
         var kindLabel = a.kind === "ppt" ? "PPT"
           : a.kind === "html_ppt" ? "HTML " + t("幻灯片") : t("思维导图");
         return "<div class=item><b>" + esc(a.title) + "</b> " +
          "<span class='badge info'>" + esc(kindLabel) + "</span> " +
          "<span class=meta>" + esc(fmtTime(a.created_at)) +
          (a.pages ? " · " + a.pages + t(" 页") : "") + "</span>" +
          "<div class=actions>" +
          "<button class='btn sm' data-preview='" + esc(a.id) + "'>" + t("预览") + "</button>" +
          "<button class='btn sm' data-dl='" + esc(a.id) + "' data-fn='" + esc(a.file) + "'>" + t("下载") + "</button></div></div>";
       }).join("") : "<div class=empty>" + t("(还没有生成物)") + "</div>") + "</div>";
      body.querySelectorAll("[data-gen]").forEach(function (b) {
        b.onclick = async function () {
          var hint = body.querySelector("#nb-gen-hint");
          hint.textContent = t("生成中…（几十秒，请稍候）");
          try {
            var r = await api("POST", "/api/notebooks/" + n.id + "/generate", {
              kind: b.dataset.gen,
              instruction: body.querySelector("#nb-gen-instruction").value.trim()
            });
            toast(t("已生成") + ": " + r.artifact.title);
            await reload(); renderMain(); renderTab();
          } catch (e) { hint.textContent = ""; toast(e.message, true); }
        };
      });
      body.querySelectorAll("[data-preview]").forEach(function (b) {
        b.onclick = function () { openPreview(n.id, arts.find(function (x) { return x.id === b.dataset.preview; })); };
      });
      body.querySelectorAll("[data-dl]").forEach(function (b) {
        b.onclick = function () {
          nbDownload("/api/notebooks/" + n.id + "/artifacts/" + b.dataset.dl + "/download", b.dataset.fn);
        };
      });
    }

    renderTab();
  }

  /* ── 来源查看 ── */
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

  /* ── 生成物预览 ── */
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

  /* ── 新建 / 编辑 ── */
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
