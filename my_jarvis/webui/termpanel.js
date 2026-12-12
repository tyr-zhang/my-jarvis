
"use strict";


var _tp_poller = null, _tp_term = null, _tp_fit = null, _tp_ws = null;
var _tp_winResize = null, _tp_ro = null;

function _tp_cleanup() {
  if (_tp_poller) clearInterval(_tp_poller);
  if (_tp_winResize) window.removeEventListener("resize", _tp_winResize);
  if (_tp_ro) { try { _tp_ro.disconnect(); } catch (e) {} }
  if (_tp_ws) { try { _tp_ws.onclose = null; _wsCloseQuiet(_tp_ws); } catch (e) {} }
  if (_tp_term) { try { _tp_term.dispose(); } catch (e) {} }
  _tp_poller = _tp_term = _tp_fit = _tp_ws = _tp_winResize = _tp_ro = null;
}

function _wsCloseQuiet(ws) {
  ws.onmessage = null; ws.onerror = null;
  try { ws.close(); } catch (e) {}
}


function mountTermPanel(box, opts) {
  _tp_cleanup();
  box.innerHTML =
    '<div class=dz-term-bar>' +
    '<select id=dzta-agent class=dz-input>' +
      opts.agents.map(function (a) {
        return "<option value='" + esc(a.name) + "'>" + esc(a.name) + "</option>";
      }).join("") +
    '</select>' +
    '<button class="btn sm primary" id=dzta-open>' + t("启动代理（交互）") + '</button>' +
    '<button class="btn sm" id=dzta-shell>Shell</button>' +
    '<button class="btn sm" id=dzta-full>' + t("⤢ 全屏") + '</button>' +
    '<button class="btn sm danger" id=dzta-kill>' + t("结束会话") + '</button>' +
    '<span id=dzta-info class=meta></span></div>' +
    '<div id=dzta-tabs class=dz-term-tabs></div>' +
    '<div id=dzta-term class=dz-term-box></div>';

  var sessions = [];
  var current = null;
  var zoneSessions = function () {
    return sessions.filter(function (s) { return s.zone_id === opts.zoneId; });
  };

  box.querySelector("#dzta-open").onclick = async function () {
    await launch({zone: opts.zoneId, agent: box.querySelector("#dzta-agent").value});
  };
  box.querySelector("#dzta-shell").onclick = async function () {
    await launch({shell: true, cwd: opts.workdir, zone: opts.zoneId});
  };
  var isFull = false;
  function notifyPtySize() {
    try {
      if (_tp_ws && _tp_ws.readyState === 1 && _tp_term) {
        _tp_ws.send(JSON.stringify({t: "r", c: _tp_term.cols, w: _tp_term.rows}));
      }
    } catch (e) {}
  }
  // PTY 尺寸通知去重：部分 TUI（codebuddy）只处理第一次 SIGWINCH——
  // 连续多条不同尺寸的通知会让它停在中间态。fit 即时做视觉校正，
  // 通知延迟合并，布局稳定后只发最终尺寸一次。
  var _notifyTimer = null;
  function schedulePtyNotify() {
    if (_notifyTimer) clearTimeout(_notifyTimer);
    _notifyTimer = setTimeout(function () {
      _notifyTimer = null;
      try { if (_tp_fit && _tp_term) _tp_fit.fit(); } catch (e) {}
      notifyPtySize();
    }, 200);
  }
  function toggleFull(on) {
    isFull = on;
    // 全屏 = 整个面板：启动栏（agent 下拉 + 启动代理/Shell + 退出全屏）
    // 保留在顶部——先全屏再启动代理，TUI 从出生就是全屏尺寸
    // （codebuddy 不响应 resize，launch-while-fullscreen 是唯一可靠路径）；
    // 会话页签 / 结束会话 / 信息隐藏。
    box.classList.toggle("fullscreen", on);
    var fullBtn = box.querySelector("#dzta-full");
    if (fullBtn) fullBtn.textContent = on ? t("⤡ 退出全屏") : t("⤢ 全屏");
    ["#dzta-tabs", "#dzta-kill", "#dzta-info"].forEach(function (sel) {
      var n = box.querySelector(sel);
      if (n) n.style.display = on ? "none" : "";
    });
    // 全屏放大字体（13px→20px）：大屏上 13px 太密、人眼难以分辨；
    // 行数由 fit 自动适配（约 101x36），退出后恢复
    if (_tp_term) {
      try { _tp_term.updateOptions({fontSize: on ? 20 : 13}); } catch (e) {}
    }
    // 多轮 fit 校正视觉（布局稳定时机不定）；PTY 通知由合并器延迟发出，
    // 保证 TUI 只收到最终尺寸的一次 resize。
    [0, 150, 500].forEach(function (delay) {
      setTimeout(function () {
        try { if (_tp_fit && _tp_term) _tp_fit.fit(); } catch (e) {}
      }, delay);
    });
    schedulePtyNotify();
  }
  box.querySelector("#dzta-full").onclick = function () {
    toggleFull(!isFull);
  };
  var escHandler = function (e) {
    if (e.key === "Escape" && isFull) {
      e.preventDefault();
      e.stopPropagation();
      toggleFull(false);
    }
  };
  window.addEventListener("keydown", escHandler, true);

  box.querySelector("#dzta-kill").onclick = async function () {
    if (!current) return;
    if (!confirm(t("结束该会话？（进程组终止）"))) return;
    try { await api("POST", "/api/term/sessions/" + current + "/kill"); toast(t("已结束")); refresh(); }
    catch (e) { toast(e.message, true); }
  };

  var pending = null;    // 启动等待时的确认监视
  async function launch(body) {
    if (pending) return;
    // 启动即带终端实际网格：PTY 一出生就设 winsize，TUI（codebuddy/claude）
    // 按正确尺寸初始化——否则 24x80/120x32 的启动竞态会让输入框位置错乱
    if (_tp_term && _tp_term.cols) {
      body.cols = _tp_term.cols;
      body.rows = _tp_term.rows;
    } else {
      var boxEl = box.querySelector("#dzta-term");
      if (boxEl) {
        var rect = boxEl.getBoundingClientRect();
        if (rect.width > 60 && rect.height > 80) {
          body.cols = Math.max(20, Math.floor((rect.width - 26) / 9.5));
          body.rows = Math.max(8, Math.floor((rect.height - 18) / 14));
        }
      }
    }
    var info = box.querySelector("#dzta-info");
    var nonce = Math.random().toString(36).slice(2, 8);
    body.launch_id = nonce;
    pending = confirmWatch(info, "term-launch-" + nonce);
    try {
      var r = await api("POST", "/api/term/sessions", body);
      pending.stop(); pending = null;
      if (r.ok === false) {
        info.innerHTML = "<span style='color:var(--bad)'>" + esc(r.error) + "</span>";
        return;
      }
      await refresh();
      connect(r.sid);
    } catch (e) {
      if (pending) { pending.stop(); pending = null; }
      info.innerHTML = "<span style='color:var(--bad)'>" + esc(e.message) + "</span>";
    }
  }

  function connect(sid) {
    if (_tp_ws) _wsCloseQuiet(_tp_ws);
    if (_tp_term) { try { _tp_term.dispose(); } catch (e) {} }
    current = sid;
    var s = zoneSessions().find(function (x) { return x.sid === sid; }) || {};
    var term = new Terminal({
      // 具体字体栈（不能传 var()——xterm 用 canvas 测量字宽，canvas 不支持
      // CSS 变量，度量会用错误回退字体，导致行列数与渲染字形不匹配）
      fontFamily: 'ui-monospace, "SF Mono", "SFMono-Regular", Menlo, Monaco, "Cascadia Mono", "Courier New", monospace',
      fontSize: 13, cursorBlink: true,
      theme: { background: "#000000", foreground: "#e8e8e8" }
    });
    var fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    var tbody = box.querySelector("#dzta-term");
    tbody.innerHTML = "";
    term.open(tbody);
    _tp_term = term; _tp_fit = fit;
    requestAnimationFrame(function () {
      try { fit.fit(); } catch (e) {}
      term.focus();          // 新会话直接可打字
    });
    box.querySelector("#dzta-info").textContent =
      (s.agent ? s.agent + " · " : "") +
      (s.command || []).join(" ").slice(0, 70) + " · " + (s.cwd || "");
    var ws = new WebSocket("ws://" + location.host + "/api/term/" + sid +
                           "/ws?token=" + encodeURIComponent(TOKEN));
    _tp_ws = ws;
    var opened = false;
    ws.onopen = function () {
      opened = true;
      ws.send(JSON.stringify({t: "r", c: term.cols, w: term.rows}));
    };
    ws.onmessage = function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.t === "o") {
        var bin = atob(m.d);
        var bytes = new Uint8Array(bin.length);
        for (var j = 0; j < bin.length; j++) bytes[j] = bin.charCodeAt(j);
        term.write(new TextDecoder().decode(bytes));
      } else if (m.t === "e") {
        term.write("\r\n\x1b[90m" + t("—— 会话已结束") +
                   (m.code != null ? " · exit " + m.code : "") + " ——\x1b[0m\r\n");
        _wsCloseQuiet(ws);
      }
    };
    ws.onclose = function () {
      if (opened) return;
      term.write("\r\n\x1b[31m" + t("（连接断开——会话可能在后台运行，稍候刷新会话列表）") + "\x1b[0m\r\n");
    };
    term.onData(function (d) {
      if (ws.readyState === 1) {
        var bytes = new TextEncoder().encode(d);
        var bin = "";
        for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        ws.send(JSON.stringify({t: "i", d: btoa(bin)}));
      }
    });
    function onWin() {
      if (!fit || !term || ws.readyState !== 1) return;
      try { fit.fit(); } catch (e) {}
      schedulePtyNotify();
    }
    if (_tp_winResize) window.removeEventListener("resize", _tp_winResize);
    _tp_winResize = onWin;
    window.addEventListener("resize", onWin);
    // 容器尺寸观察器：进出全屏/窗口缩放/面板布局变化都会触发 fit + PTY 同步。
    // 全屏切换靠一次性双 rAF re-fit 会在布局未稳定时拿到旧尺寸（终端不自适应），
    // 观察器在任何尺寸变化落地后都会再校正一次（防抖合并连续触发）。
    if (_tp_ro) { try { _tp_ro.disconnect(); } catch (e) {} }
    var tbodyEl = box.querySelector("#dzta-term");
    _tp_ro = new ResizeObserver(function () {
      if (_tp_fit !== fit || !term || ws.readyState !== 1) return;
      onWin();
    });
    _tp_ro.observe(tbodyEl);
    renderTabs();
  }

  function renderTabs() {
    var tabs = box.querySelector("#dzta-tabs");
    var mine = zoneSessions();
    tabs.innerHTML = mine.length ? mine.map(function (s) {
      var label = s.agent || (s.command || []).slice(0, 2).join(" ") || "shell";
      return '<button class="btn sm' + (s.sid === current ? " primary" : "") +
        '" data-sid="' + esc(s.sid) + '">' + esc(label) +
        " <span class=meta>" + (s.clients ? "●" : "○") + "</span></button>";
    }).join("") : '<span class="meta">' + t("（本区无会话）") + '</span>';
    tabs.querySelectorAll("[data-sid]").forEach(function (b) {
      b.onclick = function () { connect(b.dataset.sid); };
    });
  }

  async function refresh() {
    sessions = await api("GET", "/api/term/sessions").catch(function () { return []; });
    renderTabs();
    if (current && !zoneSessions().some(function (s) { return s.sid === current; })) {
      current = null;
    }
    // 自动重连：回到本页/本区时直接接到最近的会话（PTY 一直在后台跑）
    if (!autoConnected && !current && zoneSessions().length) {
      autoConnected = true;
      connect(zoneSessions()[zoneSessions().length - 1].sid);
    }
  }

  var autoConnected = false;   // 挂载后自动重连一次（切换页面回来直达活终端）
  _tp_poller = setInterval(refresh, 5000);
  refresh();
  return { refresh: refresh, connect: connect, current: function () { return current; } };
}
