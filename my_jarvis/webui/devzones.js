
"use strict";

var _dz_agents = [];       // 已安装代理档案（面板/表单共用）
var _goalWatchers = [];    // 目标卡片的 confirmWatch 句柄（重渲染时统一 stop）

var _dz_lastZone = null;   // 上次选中的开发区 id（跨路由记忆，回来直接落回）

register("devzones", {title: t("开发区"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("开发区") + '</h1>' +
   '<button class="btn primary" id="dz-new">' + t("新建开发区") + '</button>' +
   '<button class="btn" id="dz-agents-btn">' + t("代理档案") + '</button>' +
   '<div class="sub">' + t("一个开发区 = 一个代码目录 + 编码代理的终端与任务。") +
   t("<b>终端</b>=交互式会话（TUI，和本机终端一致）；<b>任务</b>=一次性派发（-p 单发，") +
   t("后台执行、完成推送）。启动都过权限引擎（写级默认确认）。") + '</div></div>' +
   '<div class="page-body fill"><div class="dz-layout">' +
   '<div class="dz-side" id="dz-side"></div>' +
   '<div class="dz-main" id="dz-main">' + t("选择或新建一个开发区") + '</div></div></div>';

  // 回到本页时自动落回上次的开发区（无记忆则选第一个），终端会话自动重连
  var zones = await api("GET", "/api/devzones").catch(function () { return []; });
  var selected = (_dz_lastZone && zones.some(function (z) { return z.id === _dz_lastZone }))
    ? _dz_lastZone : (zones[0] ? zones[0].id : null);
  _dz_lastZone = selected;
  _dz_agents = (await api("GET", "/api/agents").catch(function () { return []; }))
    .filter(function (a) { return a.installed; });

  el.querySelector("#dz-new").onclick = function () { openZoneEditor(null); };
  el.querySelector("#dz-agents-btn").onclick = function () { openAgentsDrawer(); };

  
  function renderSide() {
    var side = el.querySelector("#dz-side");
    side.innerHTML = zones.map(function (z) {
      return "<div class='dz-item" + (z.id === selected ? " on" : "") +
        "' data-id='" + esc(z.id) + "'>" +
        "<div class=nm>" + esc(z.name) +
        (z.running ? " <span class='badge info'>" + z.running + " " + t("运行中") + "</span>" : "") +
        "</div><div class=mt>" + esc(z.workdir) + "</div></div>";
    }).join("") || "<div class=empty style='padding:14px'>" + t("(无开发区)") + "</div>";
    side.querySelectorAll("[data-id]").forEach(function (n) {
      n.onclick = function () {
        selected = n.dataset.id;
        _dz_lastZone = selected;
        renderSide(); renderMain();
      };
    });
  }

  
  function renderMain() {
    var main = el.querySelector("#dz-main");
    var z = zones.find(function (x) { return x.id === selected; });
    if (!z) { main.innerHTML = "<div class=empty>" + t("选择或新建一个开发区") + "</div>"; return; }
    main.innerHTML =
     '<div class="dz-head"><h2>' + esc(z.name) + '</h2>' +
     '<span class=meta>' + esc(z.workdir) + '</span>' +
     '<span class=spacer></span>' +
     '<button class="btn sm" id=dz-edit>' + t("编辑") + '</button>' +
     '<button class="btn sm danger" id=dz-del>' + t("删除") + '</button></div>' +
     '<div class="tabs" id="dz-tabs">' +
     '<button data-t="term" class="on">' + t("终端") + '</button>' +
     '<button data-t="tasks">' + t("任务") + '</button></div>' +
     '<div id="dz-body"></div>';
    main.querySelector("#dz-edit").onclick = async function () {
      openZoneEditor(await api("GET", "/api/devzones/" + z.id));
    };
    main.querySelector("#dz-del").onclick = async function () {
      if (!confirm(t("删除开发区 ") + z.name + t("？（运行日志一并删除）"))) return;
      try {
        await api("DELETE", "/api/devzones/" + z.id);
        selected = null; await reload(); renderSide(); renderMain();
      } catch (e) { toast(e.message, true); }
    };
    var tab = "term";
    main.querySelectorAll("#dz-tabs button").forEach(function (b) {
      b.onclick = function () {
        tab = b.dataset.t;
        main.querySelectorAll("#dz-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
        renderTab();
      };
    });

    async function renderTab() {
      var body = main.querySelector("#dz-body");
      _goalWatchers.forEach(function (w) { w.stop(); });
      _goalWatchers = [];
      if (tab === "term") { renderTerm(body, z); }
      else { renderTasks(body, z); }
    }
    renderTab();
  }

  
  function renderTerm(body, z) {
    body.innerHTML = '<div id="dz-term"></div>';
    mountTermPanel(body.querySelector("#dz-term"), {
      zoneId: z.id, zoneName: z.name, workdir: z.workdir, agents: _dz_agents
    });
  }

  async function renderTasks(body, z) {
    // 任务 Tab：创建任务 / 设立目标 两个入口（弹窗填内容）+ 运行列表（带类型列）+ 目标列表
    body.innerHTML =
     '<div class=dz-task-bar>' +
     '<button class="btn primary" id=dzrk-new>' + t("创建任务") + '</button>' +
     '<button class="btn" id=dzgl-new>' + t("设立目标") + '</button>' +
     '<span class=meta style="margin-left:8px">' +
     t("创建任务=一次性派发；设立目标=后台循环直到输出结束标志 DONE") + '</span></div>' +
     '<div id=dzrk-out></div>' +
     '<h3 style="margin-top:6px">' + t("运行列表") + '</h3>' +
     '<div id=dzrk-list>' + t("加载中…") + '</div>' +
     '<h3 style="margin-top:14px">' + t("目标") + '</h3>' +
     '<div id=dzgl-list>' + t("加载中…") + '</div>';
    var runTimer = null, goalTimer = null;

    async function loadRuns() {
      var runs = await api("GET", "/api/devzones/" + z.id + "/runs?limit=50")
        .catch(function () { return []; });
      var live = runs.some(function (r) { return r.status === "running"; });
      var list = body.querySelector("#dzrk-list");
      if (!list) return;
      list.innerHTML = runs.length ?
       "<table><tr><th>" + t("运行") + "</th><th>" + t("类型") + "</th><th>" + t("代理") + "</th><th>" + t("任务") + "</th><th>" + t("状态") + "</th><th>exit</th><th>" + t("开始") + "</th><th>" + t("耗时") + "</th><th></th></tr>" +
       runs.map(function (r) {
         var cls = r.status === "done" ? "active" :
           (r.status === "running" ? "info" : "destructive");
         var dur = r.duration_ms != null ? Math.round(r.duration_ms / 1000) + "s" : "—";
         var isGoal = r.kind === "goal";
         return "<tr><td class=mono>" + esc(r.run_id) + "</td>" +
          "<td><span class='badge " + (isGoal ? "info" : "readonly") + "'>" +
          (isGoal ? t("目标任务") : t("简单任务")) + "</span></td>" +
          "<td class=mono>" + esc(r.agent) + "</td>" +
          "<td><span class=meta>" + esc(String(r.prompt).slice(0, 40)) + "</span></td>" +
          "<td><span class='badge " + cls + "'>" + esc(r.status) + "</span></td>" +
          "<td class=mono>" + (r.exit_code == null ? "—" : r.exit_code) + "</td>" +
          "<td class=mono>" + esc(fmtTime(r.started_at).slice(5, 16)) + "</td>" +
          "<td class=mono>" + dur + "</td>" +
          "<td style='white-space:nowrap'>" +
          "<button class='btn sm' data-view='" + esc(r.run_id) + "'>" + t("输出") + "</button> " +
          (r.status === "running" && !isGoal
            ? "<button class='btn sm danger' data-stop='" + esc(r.run_id) + "'>" + t("停止") + "</button>" : "") +
          "</td></tr>";
       }).join("") + "</table>" : "<div class=empty>" + t("(无运行记录)") + "</div>";
      body.querySelectorAll("[data-view]").forEach(function (b) {
        b.onclick = function () { openRunViewer(b.dataset.view); };
      });
      body.querySelectorAll("[data-stop]").forEach(function (b) {
        b.onclick = async function () {
          try { await api("POST", "/api/agent-runs/" + b.dataset.stop + "/stop"); loadRuns(); }
          catch (e) { toast(e.message, true); }
        };
      });
      if (runTimer) clearInterval(runTimer);
      if (live) runTimer = setInterval(loadRuns, 3000);
    }

    function metaRounds(g) {
      if (g.engine === "ralph-loop")
        return t("派发") + " " + g.rounds + " " + t("轮") + " · " +
          t("插件迭代上限") + " " + g.max_rounds;
      return g.rounds + "/" + g.max_rounds + " " + t("轮");
    }

    async function loadGoals() {
      var goals = await api("GET", "/api/devzones/" + z.id + "/goals")
        .catch(function () { return []; });
      var list = body.querySelector("#dzgl-list");
      if (!list) return;   // 已切走
      var live = goals.some(function (g) { return g.status === "running"; });
      list.innerHTML = goals.length ? goals.map(function (g) {
        var cls = g.status === "done" ? "active" :
          (g.status === "running" ? "info" : "destructive");
        var stat = {exhausted: t("轮数用尽"), cancelled: t("已取消"),
                    interrupted: t("已中断（网关重启）")}[g.status] || g.status;
        return "<div class='item' style='margin:8px 0'>" +
         "<div class=pick-head><b class=mono>" + esc(g.gid) + "</b> " +
         "<span class='badge " + cls + "'>" + esc(stat) + "</span> " +
         "<span class='badge readonly'>" + esc(g.agent) + "</span> " +
         "<span class=meta>" + metaRounds(g) +
         " · " + t("结束标志") + " <b class=mono>" + esc(g.promise) + "</b></span>" +
         "<span class=spacer></span>" +
         "<button class='btn sm' data-glout='" + esc(g.gid) + "'>" + t("输出") + "</button> " +
         (g.status === "running"
           ? "<button class='btn sm danger' data-glcancel='" + esc(g.gid) + "'>" + t("取消") + "</button>"
           : "<button class='btn sm danger' data-gldel='" + esc(g.gid) + "'>" + t("删除") + "</button>") +
         "</div>" +
         "<div class=meta style='margin-top:6px'>" + esc(String(g.prompt).slice(0, 120)) + "</div>" +
         (g.error ? "<div class=meta style='color:var(--bad);margin-top:4px'>" + esc(g.error) + "</div>" : "") +
         (g.last_output ? "<pre class='mono' style='margin:6px 0 0;font-size:11px;white-space:pre-wrap;max-height:120px;overflow:auto'>" +
           esc(String(g.last_output).slice(-600)) + "</pre>" : "") +
         "<div data-glcw='" + esc(g.gid) + "'></div>" +
         "</div>";
      }).join("") : "<div class=empty>" + t("(暂无目标——点「设立目标」创建)") + "</div>";

      // 上一轮的 watcher 全停（列表重渲染了），只为 running 的目标重挂
      _goalWatchers.forEach(function (w) { w.stop(); });
      _goalWatchers = [];
      goals.filter(function (g) { return g.status === "running"; }).forEach(function (g) {
        var cw = list.querySelector("[data-glcw='" + g.gid + "']");
        if (cw) _goalWatchers.push(confirmWatch(cw, "goal-" + g.gid));
      });
      body.querySelectorAll("[data-glout]").forEach(function (b) {
        b.onclick = function () { openGoalOutput(z, b.dataset.glout); };
      });
      body.querySelectorAll("[data-glcancel]").forEach(function (b) {
        b.onclick = async function () {
          try { await api("POST", "/api/devzones/" + z.id + "/goals/" + b.dataset.glcancel + "/cancel"); loadGoals(); }
          catch (e) { toast(e.message, true); }
        };
      });
      body.querySelectorAll("[data-gldel]").forEach(function (b) {
        b.onclick = async function () {
          if (!confirm(t("删除该目标记录？"))) return;
          try { await api("DELETE", "/api/devzones/" + z.id + "/goals/" + b.dataset.gldel); loadGoals(); }
          catch (e) { toast(e.message, true); }
        };
      });
      if (goalTimer) clearInterval(goalTimer);
      if (live) goalTimer = setInterval(loadGoals, 3000);
    }

    // ── 创建任务弹窗 ──
    body.querySelector("#dzrk-new").onclick = function () {
      var w = document.createElement("div"); w.className = "drawer";
      w.innerHTML = "<div class=drawer-body style='max-width:680px'>" +
       "<div class=drawer-head><h2>" + t("创建任务") + "</h2>" +
       "<button class='btn' id=tk-close>" + t("关闭") + "</button></div>" +
       '<div class=dz-task-bar>' +
       '<select id=tk-agent class=dz-input>' +
         _dz_agents.map(function (a) {
           return "<option value='" + esc(a.name) + "'>" + esc(a.name) + "</option>";
         }).join("") + '</select>' +
       '<label class=inline>' + t("超时（分钟，0=默认）") +
         '<input type=number id=tk-to class=dz-input style="width:90px" value=0></label></div>' +
       '<div><textarea id=tk-prompt rows=5 class=dz-wide ' +
       'placeholder="' + t("给代理的任务（目标、验收、约束）") + '"></textarea></div>' +
       '<div class=actions style="margin-top:12px">' +
       '<button class="btn primary" id=tk-go>' + t("启动") + '</button>' +
       '<span class=meta id=tk-out style="margin-left:10px">' + t("确认请求会出现在这里") + '</span></div>' +
       '<div id=tk-confirms></div></div>';
      document.body.appendChild(w);
      w.querySelector("#tk-close").onclick = function () { w.remove(); loadRuns(); };
      w.querySelector("#tk-prompt").focus();
      w.querySelector("#tk-go").onclick = async function () {
        var out = w.querySelector("#tk-out");
        var prompt = w.querySelector("#tk-prompt").value.trim();
        if (!prompt) { toast(t("任务内容不能为空"), true); return; }
        var nonce = Math.random().toString(36).slice(2, 8);
        var watch = confirmWatch(w.querySelector("#tk-confirms"),
                                 "devzone-" + z.id + "-" + nonce);
        try {
          var r = await api("POST", "/api/devzones/" + z.id + "/run", {
            agent: w.querySelector("#tk-agent").value, prompt: prompt,
            launch_id: nonce,
            timeout_min: parseInt(w.querySelector("#tk-to").value || 0)});
          watch.stop();
          if (r.ok === false) { out.innerHTML = "<div class=warn-box>" + esc(r.error) + "</div>"; return; }
          toast(t("已启动任务（运行 ") + r.run_id + t("），完成推送结果"));
          w.remove(); loadRuns();
        } catch (e) { watch.stop(); out.innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>"; }
      };
    };

    // ── 设立目标弹窗 ──
    body.querySelector("#dzgl-new").onclick = function () {
      var w = document.createElement("div"); w.className = "drawer";
      w.innerHTML = "<div class=drawer-body style='max-width:680px'>" +
       "<div class=drawer-head><h2>" + t("设立目标") + "</h2>" +
       "<button class='btn' id=gl-close>" + t("关闭") + "</button></div>" +
       '<div class=dz-task-bar>' +
       '<label class=inline>' + t("循环次数（默认 5）") +
         '<input type=number id=gl-rounds class=dz-input style="width:90px" value=5 min=1 max=50></label></div>' +
       '<div><textarea id=gl-prompt rows=5 class=dz-wide ' +
       'placeholder="' + t("目标（要达成什么；结束标志 DONE 出现在代理输出里即视为完成）") + '"></textarea></div>' +
       '<div class=actions style="margin-top:12px">' +
       '<button class="btn primary" id=gl-go>' + t("启动目标") + '</button>' +
       '<span class=meta id=gl-out style="margin-left:10px"></span></div></div>';
      document.body.appendChild(w);
      w.querySelector("#gl-close").onclick = function () { w.remove(); loadGoals(); };
      w.querySelector("#gl-prompt").focus();
      w.querySelector("#gl-go").onclick = async function () {
        var out = w.querySelector("#gl-out");
        var prompt = w.querySelector("#gl-prompt").value.trim();
        var rounds = parseInt(w.querySelector("#gl-rounds").value || 5, 10);
        if (!prompt) { toast(t("目标不能为空"), true); return; }
        try {
          await api("POST", "/api/devzones/" + z.id + "/goals",
                    {prompt: prompt, max_rounds: rounds});
          toast(t("目标已启动：每轮完成后自动检查结束标志，轮数用尽即停"));
          w.remove(); loadGoals();
        } catch (e) { out.textContent = "✘ " + e.message; out.style.color = "var(--bad)"; }
      };
    };

    await loadRuns();
    await loadGoals();
  }

  
  function openAgentsDrawer() {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:920px'>" +
     "<div class=drawer-head><h2>" + t("代理档案") + "</h2>" +
     "<button class='btn' id=ag-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ag-new>" + t("新建档案") + "</button></div>" +
     '<div class=meta>' + t("命令模板数组直接 exec（不经 shell）；<code>{prompt}</code> 是唯一占位符。") +
     t("交互形态（终端 tab 启动代理用）独立声明；编辑存的是用户目录副本。") + '</div>' +
     "<div id=ag-list>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    w.querySelector("#ag-close").onclick = function () { w.remove(); };
    w.querySelector("#ag-new").onclick = function () { openProfileEditor(null, load); };

    function card(a) {
      return "<div class=item data-name='" + esc(a.name) + "'>" +
       "<b>" + esc(a.name) + "</b>" +
       (a.installed ? " <span class='badge active'>" + t("已安装") + "</span>" : " <span class='badge disabled'>" + t("未安装") + "</span>") +
       (a.builtin ? " <span class='badge info'>" + t("内置") + "</span>" : "") +
       " <span class=badge " + esc(a.risk) + ">" + esc(a.risk) + "</span>" +
       " <span class=meta>" + t("超时 ") + a.timeout_min + t(" 分钟 · 探测 ") + esc(a.detect || "—") + "</span><br>" +
       esc(a.description) +
       '<div class=meta style="margin-top:4px">' + t("单发: ") + '<code>' + esc(a.command.join(" ")) + '</code>' +
       (a.interactive && a.interactive.length && a.interactive.join(" ") !== a.command.join(" ")
         ? t(" · 交互: ") + '<code>' + esc(a.interactive.join(" ")) + '</code>' : '') + '</div>' +
       "<div class=actions><button class='btn sm' data-act=edit>" + t("编辑模板") + "</button></div>" +
       "</div>";
    }

    async function load() {
      var agents = await api("GET", "/api/agents").catch(function () { return []; });
      _dz_agents = agents.filter(function (x) { return x.installed; });
      w.querySelector("#ag-list").innerHTML = agents.length ? agents.map(card).join("") :
        "<div class=empty>" + t("(无档案——点「新建档案」)") + "</div>";
      w.querySelectorAll("[data-act=edit]").forEach(function (b) {
        b.onclick = function () {
          openProfileEditor(agents.find(function (x) {
            return x.name === b.closest(".item").dataset.name; }), load);
        };
      });
    }
    load();
  }

  
  function openZoneEditor(z) {
    var isNew = !z;
    z = z || {name: "", workdir: "", description: "", id: ""};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建开发区") : t("编辑 ") + esc(z.name)) + "</h2>" +
     "<button class='btn' id=ze-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ze-save>" + t("保存") + "</button></div>" +
     "<div class=form-row>" +
     "<div><label>id" + (isNew ? t("（小写字母/数字/连字符）") : "") + "</label>" +
     "<input type=text id=ze-id value='" + esc(z.id || "") + "'" + (isNew ? "" : " disabled") + "></div>" +
     "<div><label>" + t("名字") + "</label><input type=text id=ze-name value='" + esc(z.name) + "'></div></div>" +
     "<label>" + t("代码目录（绝对路径或 ~/ 开头，须已存在）") + "</label>" +
     "<input type=text id=ze-dir value='" + esc(z.workdir || "") + "' placeholder='~/work/my-project'>" +
     "<label>" + t("说明") + "</label>" +
     "<input type=text id=ze-desc value='" + esc(z.description || "") + "'></div>";
    document.body.appendChild(w);
    w.querySelector("#ze-close").onclick = function () { w.remove(); };
    w.querySelector("#ze-save").onclick = async function () {
      var body = {id: w.querySelector("#ze-id").value.trim(),
                  name: w.querySelector("#ze-name").value.trim(),
                  workdir: w.querySelector("#ze-dir").value.trim(),
                  description: w.querySelector("#ze-desc").value.trim()};
      try {
        if (isNew) await api("POST", "/api/devzones", body);
        else await api("PUT", "/api/devzones/" + z.id, body);
        toast(t("已保存")); w.remove();
        await reload();
        if (isNew) selected = body.id;
        renderSide(); renderMain();
      } catch (e) { toast(e.message, true); }
    };
  }

  
  function openProfileEditor(a, onSaved) {
    var isNew = !a;
    a = a || {name: "", description: "", command: [], interactive: [],
              detect: "", timeout_min: 30, risk: "write"};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建代理档案") : t("代理档案 · ") + esc(a.name)) + "</h2>" +
     "<button class='btn' id=ap-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ap-save>" + t("保存") + "</button></div>" +
     (isNew ? "<label>" + t("档案名（小写字母/数字/连字符）") + "</label>" +
             "<input type=text id=ap-name placeholder='my-agent'>" : "") +
     "<label>" + t("说明") + "</label><input type=text id=ap-desc value='" + esc(a.description) + "'>" +
     "<label>" + t("单发命令模板（每行一个参数，须含 {prompt}）") + "</label>" +
     "<textarea id=ap-cmd rows=4>" + esc(a.command.join("\n")) + "</textarea>" +
     "<label>" + t("交互形态（终端用；每行一个参数，可留空=单发去掉 {prompt}）") + "</label>" +
     "<textarea id=ap-ic rows=3>" + esc((a.interactive || []).join("\n")) + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>" + t("探测命令（留空=命令首项）") + "</label>" +
     "<input type=text id=ap-detect value='" + esc(a.detect || "") + "'></div>" +
     "<div><label>" + t("超时（分钟）") + "</label><input type=number id=ap-to value='" + a.timeout_min + "'></div>" +
     "<div><label>" + t("风险级") + "</label><select id=ap-risk>" +
       ["readonly", "write", "destructive"].map(function (r) {
         return "<option" + (a.risk === r ? " selected" : "") + ">" + r + "</option>";
       }).join("") + "</select></div></div></div>";
    document.body.appendChild(w);
    w.querySelector("#ap-close").onclick = function () { w.remove(); };
    w.querySelector("#ap-save").onclick = async function () {
      function lines(id) {
        return w.querySelector(id).value.split("\n")
          .map(function (x) { return x.trim(); }).filter(Boolean);
      }
      var name = isNew ? w.querySelector("#ap-name").value.trim() : a.name;
      if (isNew && !name) { toast(t("档案名必填"), true); return; }
      try {
        await api("PUT", "/api/agents/" + name, {
          name: name, description: w.querySelector("#ap-desc").value.trim(),
          command: lines("#ap-cmd"), interactive: lines("#ap-ic"),
          detect: w.querySelector("#ap-detect").value.trim(),
          timeout_min: parseInt(w.querySelector("#ap-to").value || 30),
          risk: w.querySelector("#ap-risk").value});
        toast(t("已保存")); w.remove();
        _dz_agents = (await api("GET", "/api/agents")).filter(function (x) { return x.installed; });
        if (onSaved) onSaved();     // 抽屉里的列表刷新；不再强刷右侧
      } catch (e) { toast(e.message, true); }
    };
  }

  
  async function openGoalOutput(z, gid) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:900px'>" +
     "<div class=drawer-head><h2>" + t("目标 ") + esc(gid) + "</h2>" +
     "<button class='btn' id=go-close>" + t("关闭") + "</button>" +
     "<span id=go-state class=meta></span></div>" +
     "<div id=go-out>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    var timer = null;
    var live = false;
    w.querySelector("#go-close").onclick = function () {
      if (timer) clearInterval(timer);
      w.remove();
    };
    async function load() {
      var goals = await api("GET", "/api/devzones/" + z.id + "/goals")
        .catch(function () { return []; });
      var g = goals.find(function (x) { return x.gid === gid; });
      var out = w.querySelector("#go-out");
      if (!g) { out.textContent = t("(目标不存在)"); if (timer) clearInterval(timer); return; }
      live = g.status === "running";
      w.querySelector("#go-state").textContent =
        g.status + " · " + metaRounds(g) +
        " · " + t("结束标志") + " " + g.promise;
      var roundsHtml = "";
      for (var i = 0; i < (g.run_ids || []).length; i++) {
        var rid = g.run_ids[i];
        var r = await api("GET", "/api/agent-runs/" + rid).catch(function () { return null; });
        var stat = r ? r.status : "?";
        var tail = r && r.tail ? String(r.tail).slice(-300) : "";
        roundsHtml += "<div class=item style='margin:6px 0'>" +
         "<div class=pick-head><b>" + t("轮") + " " + (i + 1) + "</b> " +
         "<span class='badge " + (stat === "done" ? "active" : stat === "running" ? "info" : "destructive") + "'>" +
         esc(stat) + "</span> " +
         (r && r.exit_code != null ? "<span class=meta>exit " + esc(r.exit_code) + "</span>" : "") +
         "<span class=spacer></span>" +
         "<button class='btn sm' data-rv='" + esc(rid) + "'>" + t("查看完整日志") + "</button></div>" +
         (tail ? "<pre class='mono' style='margin:6px 0 0;font-size:11px;white-space:pre-wrap;max-height:100px;overflow:auto'>" +
           esc(tail) + "</pre>" : "") +
         "</div>";
      }
      out.innerHTML =
       "<div class=meta>" + esc(String(g.prompt).slice(0, 200)) + "</div>" +
       (g.error ? "<div class=warn-box style='margin-top:8px'>" + esc(g.error) + "</div>" : "") +
       "<h3 style='margin-top:10px'>" + t("最新输出") + "</h3>" +
       "<pre class='mono' style='white-space:pre-wrap;max-height:40vh;overflow:auto;border:1px solid var(--line);padding:8px;border-radius:6px'>" +
       esc(g.last_output || t("(暂无输出)")) + "</pre>" +
       "<h3 style='margin-top:12px'>" + t("各轮运行") + "</h3>" +
       (roundsHtml || "<div class=empty>" + t("(无)") + "</div>");
      out.querySelectorAll("[data-rv]").forEach(function (b) {
        b.onclick = function () { openRunViewer(b.dataset.rv); };
      });
      if (timer) clearInterval(timer);
      if (live) timer = setInterval(load, 3000);
    }
    await load();
  }

  async function openRunViewer(runId) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:900px'>" +
     "<div class=drawer-head><h2>" + t("运行 ") + esc(runId) + "</h2>" +
     "<button class='btn' id=rv-close>" + t("关闭") + "</button>" +
     "<span id=rv-state class=meta></span></div>" +
     "<div id=rv-out class=out style='max-height:60vh'>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    var timer = null;
    w.querySelector("#rv-close").onclick = function () { if (timer) clearInterval(timer); w.remove(); };
    async function load() {
      var r = await api("GET", "/api/agent-runs/" + runId).catch(function () { return null; });
      if (!r) { w.querySelector("#rv-out").textContent = t("(运行不存在)"); return; }
      w.querySelector("#rv-state").textContent =
        r.agent + " @ " + r.zone_id + " · " + r.status +
        (r.live ? t("（进行中）") : "") + (r.exit_code != null ? " · exit " + r.exit_code : "");
      w.querySelector("#rv-out").textContent = r.tail || t("(暂无输出)");
      if (timer) clearInterval(timer);
      if (r.live) timer = setInterval(load, 2500);
    }
    await load();
  }

  async function reload() {
    zones = await api("GET", "/api/devzones").catch(function () { return zones; });
  }

  if (!selected && zones.length) selected = zones[0].id;
  renderSide();
  renderMain();
}});
