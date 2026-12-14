
"use strict";

var FE = {W: 176, H: 60, R: 28, GAPX: 78, GAPY: 26};

var FE_COLORS = {
  start: "var(--ok)", end: "var(--bad)", script: "var(--accent)",
  llm: "var(--warn)", skill: "var(--ok)", human: "var(--warn)",
  shortcut: "var(--accent)", connector: "var(--warn)",
  exclusive: "var(--dim)", parallel: "var(--dim)"
};
var FE_LABELS = {
  script: t("脚本"), llm: "LLM", skill: t("技能"), human: t("人工任务"),
  shortcut: t("快捷指令"), connector: t("连接器"),
  exclusive: t("排他网关"), parallel: t("并行网关"), start: t("开始"), end: t("结束")
};
var FE_TASK = ["script", "llm", "skill", "shortcut", "connector", "human"];

function feParseLines(text) {
  return String(text || "").split(/\r?\n/).map(function (line) {
    return line.trim();
  }).filter(Boolean);
}

function feParseExitCodes(text) {
  var codes = [];
  var parts = String(text || "").split(",").map(function (part) {
    return part.trim();
  }).filter(Boolean);
  for (var i = 0; i < parts.length; i++) {
    if (!/^\d+$/.test(parts[i]) || Number(parts[i]) > 255) return null;
    codes.push(Number(parts[i]));
  }
  return codes;
}


function feShape(n) {
  return n && (n.type === "start" || n.type === "end" || n.type === "exclusive") ? n.type : "rect";
}
function feCenterY(n) { return n.pos.y + FE.H / 2; }
function feRound(n) { return n && (n.type === "start" || n.type === "end"); }
function feOutX(n) { return feRound(n) ? n.pos.x + FE.W / 2 + FE.R : n.pos.x + FE.W; }
function feInX(n) { return feRound(n) ? n.pos.x + FE.W / 2 - FE.R : n.pos.x; }
function feShort(s, max) { s = String(s || ""); return s.length > max ? s.slice(0, max - 1) + "…" : s; }

function feParseJSON(input, fallback) {
  var raw = input.value.trim();
  if (!raw) { input.classList.remove("bad"); return {}; }
  try {
    var v = JSON.parse(raw);
    if (v === null || typeof v !== "object" || Array.isArray(v)) throw new Error("须为对象");
    input.classList.remove("bad");
    return v;
  } catch (e) {
    input.classList.add("bad");
    return fallback || {};
  }
}
function feHit(n, x, y) {
  var cx = n.pos.x + FE.W / 2, cy = feCenterY(n);
  if (feRound(n)) {
    var dx = x - cx, dy = y - cy, r = FE.R + 8;
    return dx * dx + dy * dy <= r * r;
  }
  if (feShape(n) === "exclusive") {
    return Math.abs(x - cx) / (FE.W / 2 + 6) + Math.abs(y - cy) / (FE.H / 2 + 6) <= 1;
  }
  return x >= n.pos.x && x <= n.pos.x + FE.W && y >= n.pos.y && y <= n.pos.y + FE.H;
}


function feLayout(nodes, startId) {
  var byId = {}; nodes.forEach(function (n) { byId[n.id] = n; });
  var adj = {};
  nodes.forEach(function (n) {
    var outs = [];
    if (n.type === "parallel") outs = (n.branches || []).slice();
    else if (n.type === "exclusive") (n.transitions || []).forEach(function (t) { if (t.to) outs.push(t.to); });
    else if (n.next) outs.push(n.next);
    adj[n.id] = outs;
  });
  var start = startId || (nodes.find(function (n) { return n.type === "start"; }) || {}).id;
  var depth = {};
  var q = start ? [start] : [];
  if (start) depth[start] = 0;
  while (q.length) {
    var cur = q.shift();
    (adj[cur] || []).forEach(function (nx) {
      if (depth[nx] === undefined && byId[nx]) { depth[nx] = depth[cur] + 1; q.push(nx); }
    });
  }
  var maxD = 0;
  Object.keys(depth).forEach(function (k) { maxD = Math.max(maxD, depth[k]); });
  nodes.forEach(function (n) { if (depth[n.id] === undefined) depth[n.id] = maxD + 1; });
  var rows = {};
  nodes.forEach(function (n) {
    var d = depth[n.id];
    rows[d] = (rows[d] || 0) + 1;
    if (!n.pos || typeof n.pos.x !== "number") {
      var i = rows[d] - 1;
      n.pos = {x: 40 + d * (FE.W + FE.GAPX), y: 30 + i * (FE.H + FE.GAPY)};
    }
  });
}


function feRenameRefs(nodes, oldId, newId) {
  nodes.forEach(function (n) {
    if (n.next === oldId) n.next = newId;
    if (n.join === oldId) n.join = newId;
    (n.transitions || []).forEach(function (t) { if (t.to === oldId) t.to = newId; });
    if (n.branches) n.branches = n.branches.map(function (b) { return b === oldId ? newId : b; });
  });
}
function feDropRefs(nodes, id) {
  nodes.forEach(function (n) {
    if (n.next === id) n.next = null;
    if (n.join === id) n.join = null;
    if (n.transitions) n.transitions = n.transitions.filter(function (t) { return t.to !== id; });
    if (n.branches) n.branches = n.branches.filter(function (b) { return b !== id; });
  });
}


function openFlowEditor(wf, onSaved) {
  var isNew = !wf || !wf.id;
  var st = {
    wf: JSON.parse(JSON.stringify(wf || {})),
    origId: (wf && wf.id) || null,   // 打开时的原始 id：改名比较基准，不改
    nodes: [],
    scale: 1, tx: 30, ty: 26,
    sel: null, selEdge: null, pending: null, drag: null, pan: null, moved: false
  };
  st.nodes = (st.wf.nodes && st.wf.nodes.length) ? st.wf.nodes : [
    {id: "start", type: "start", next: null},
    {id: "end", type: "end"}
  ];
  feLayout(st.nodes, st.wf.start);

  var d = document.createElement("div");
  d.className = "drawer";
  d.innerHTML =
    '<div class="drawer-body fe-drawer">' +
    '<div class="drawer-head"><h2 id="fe-title">' + (isNew ? esc(t("新建流程")) : esc(t("编排")) + " · " + esc(st.wf.id)) + '</h2>' +
    '<span class="badge ' + esc(st.wf.status || "candidate") + '">' + esc(st.wf.status || "candidate") + '</span>' +
    '<button class="btn" id="fe-close">' + esc(t("关闭")) + '</button>' +
    '<button class="btn primary" id="fe-save">' + esc(t("保存")) + '</button></div>' +
    '<div class="fe-toolbar" id="fe-toolbar"></div>' +
    '<div class="fe-main"><div class="fe-canvas" id="fe-canvas">' +
    '<svg id="fe-svg"><defs><marker id="fe-arrow" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto">' +
    '<path d="M0,0 L9,4.5 L0,9 z" fill="var(--dim)"/></marker></defs>' +
    '<g id="fe-world"><rect id="fe-grid" x="-4000" y="-4000" width="8000" height="8000" fill="transparent"/></g></svg>' +
    '</div><div class="fe-inspector" id="fe-inspector"></div></div></div>';
  document.body.appendChild(d);

  var svg = d.querySelector("#fe-svg");
  var world = d.querySelector("#fe-world");
  var canvas = d.querySelector("#fe-canvas");
  var insp = d.querySelector("#fe-inspector");

  d.querySelector("#fe-close").onclick = function () { d.remove(); };
  d.querySelector("#fe-save").onclick = save;

  
  var pal = d.querySelector("#fe-toolbar");
  pal.innerHTML = '<span class="fe-hint">' + esc(t("添加节点：")) + '</span>' +
    [["script", "+ " + t("脚本")], ["llm", "+ LLM"], ["skill", "+ " + t("技能")],
     ["shortcut", "+ " + t("快捷指令")], ["connector", "+ " + t("连接器")], ["human", "+ " + t("人工")],
     ["exclusive", "+ " + t("排他")], ["parallel", "+ " + t("并行")], ["end", "+ " + t("结束")]]
      .map(function (x) {
        return '<button class="btn sm" data-add="' + x[0] + '">' + esc(x[1]) + '</button>';
      }).join("") +
    '<span class="spacer"></span>' +
    '<span class="fe-hint">' + esc(t("菱形=排他网关 · 圆形=开始 · 双圆=结束 · 拖动节点移动 · 从右侧圆点拉线连接 · 选中后按 Delete 删除")) + '</span>';
  pal.querySelectorAll("[data-add]").forEach(function (b) {
    b.onclick = function () { addNode(b.dataset.add); };
  });

  function newNodeId(prefix) {
    var i = 1;
    var ids = st.nodes.map(function (n) { return n.id; });
    while (ids.indexOf(prefix + "-" + i) >= 0) i++;
    return prefix + "-" + i;
  }

  function addNode(type) {
    var id = type === "end" ? newNodeId("end") : newNodeId(type);
    var n = {id: id, type: type,
             pos: {x: 60 + Math.random() * 120, y: 60 + Math.random() * 160}};
    if (type === "script") n.script = {kind: "shell", text: "", risk: "readonly"};
    if (type === "llm") n.prompt = "";
    if (type === "skill") n.skill = "";
    if (type === "shortcut") { n.shortcut = ""; n.params = {}; }
    if (type === "connector") { n.connector = ""; n.tool = ""; n.arguments = {}; }
    if (type === "human") n.summary = "";
    if (type === "exclusive") n.transitions = [];
    if (type === "parallel") { n.branches = []; n.join = null; }
    st.nodes.push(n);
    var sel = nodeById(st.sel);
    if (sel && (FE_TASK.indexOf(sel.type) >= 0 || sel.type === "start")
        && (!sel.next || !nodeById(sel.next))) {
      sel.next = id;
    }
    if (FE_TASK.indexOf(type) >= 0) {
      var endN = st.nodes.find(function (x) { return x.type === "end"; });
      if (endN && !n.next) n.next = endN.id;
    }
    st.sel = id;
    render(); renderInspector();
  }

  
  function edgeList() {
    var out = [];
    st.nodes.forEach(function (n) {
      if (n.type === "parallel") {
        (n.branches || []).forEach(function (b) {
          out.push({from: n.id, to: b, kind: "branch"});
        });
      } else if (n.type === "exclusive") {
        (n.transitions || []).forEach(function (t, i) {
          if (t.to) out.push({from: n.id, to: t.to, kind: t.default ? "default" : "cond", idx: i});
        });
      } else if (n.next) {
        out.push({from: n.id, to: n.next, kind: "next"});
      }
    });
    return out;
  }

  function nodeById(id) {
    return st.nodes.find(function (n) { return n.id === id; });
  }

  function render() {
    var world_html = '<rect id="fe-grid2" x="-4000" y="-4000" width="8000" height="8000" fill="transparent"/>';
    world.innerHTML = world_html;
    var defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
    defs.innerHTML = '<pattern id="fe-dots" width="24" height="24" patternUnits="userSpaceOnUse">' +
      '<circle cx="1" cy="1" r="1" fill="var(--line2)" opacity=".55"/></pattern>' +
      '<marker id="fe-arrow" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto">' +
      '<path d="M0,0 L9,4.5 L0,9 z" fill="var(--dim)"/></marker>';
    svg.insertBefore(defs, svg.firstChild);
    var gridRect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    gridRect.setAttribute("x", "-4000"); gridRect.setAttribute("y", "-4000");
    gridRect.setAttribute("width", "8000"); gridRect.setAttribute("height", "8000");
    gridRect.setAttribute("fill", "url(#fe-dots)");
    gridRect.id = "fe-grid";
    world.appendChild(gridRect);

    world.setAttribute("transform", "translate(" + st.tx + "," + st.ty + ") scale(" + st.scale + ")");

    edgeList().forEach(function (e) {
      var a = nodeById(e.from), b = nodeById(e.to);
      if (!a || !b) return;
      var x1 = feOutX(a), y1 = feCenterY(a);
      var x2 = feInX(b), y2 = feCenterY(b);
      var mx = (x1 + x2) / 2;
      var p = document.createElementNS("http://www.w3.org/2000/svg", "path");
      p.setAttribute("d", "M" + x1 + "," + y1 + " C" + mx + "," + y1 + " " + mx + "," + y2 + " " + x2 + "," + y2);
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", "var(--dim)");
      p.setAttribute("stroke-width", "1.5");
      if (e.kind === "cond") p.setAttribute("stroke-dasharray", "5 3");
      if (e.kind === "default") p.setAttribute("stroke", "var(--warn)");
      p.setAttribute("marker-end", "url(#fe-arrow)");
      if (st.selEdge && st.selEdge.from === e.from && st.selEdge.to === e.to) {
        p.setAttribute("stroke", "var(--bad)");
        p.setAttribute("stroke-width", "2.4");
      }
      world.appendChild(p);
      var hit = document.createElementNS("http://www.w3.org/2000/svg", "path");
      hit.setAttribute("d", p.getAttribute("d"));
      hit.setAttribute("fill", "none");
      hit.setAttribute("stroke", "transparent");
      hit.setAttribute("stroke-width", "14");
      hit.style.cursor = "pointer";
      hit.addEventListener("pointerdown", function (ev) {
        ev.stopPropagation();
        st.selEdge = {from: e.from, to: e.to, kind: e.kind, idx: e.idx};
        st.sel = null;
        render(); renderInspector();
      });
      world.appendChild(hit);
      var src = nodeById(e.from);
      if (src && src.type === "exclusive" && typeof e.idx === "number") {
        var tr = (src.transitions || [])[e.idx];
        var lab = tr && tr.default ? t("默认") : (tr && tr.when ? tr.when : "");
        if (lab) {
          var tEl = document.createElementNS("http://www.w3.org/2000/svg", "text");
          tEl.setAttribute("x", mx); tEl.setAttribute("y", (y1 + y2) / 2 - 6);
          tEl.setAttribute("fill", "var(--warn)");
          tEl.setAttribute("font-size", "10.5");
          tEl.setAttribute("text-anchor", "middle");
          tEl.setAttribute("font-family", "ui-monospace,monospace");
          tEl.textContent = lab.length > 26 ? lab.slice(0, 26) + "…" : lab;
          world.appendChild(tEl);
        }
      }
    });

    st.nodes.forEach(function (n) {
      var g = document.createElementNS("http://www.w3.org/2000/svg", "g");
      g.setAttribute("class", "fe-node");
      g.dataset.node = n.id;
      g.style.cursor = "move";
      var isSel = st.sel === n.id;
      var shape = feShape(n);
      var stroke = isSel ? "var(--accent)" : (FE_COLORS[n.type] || "var(--dim)");
      var cx = n.pos.x + FE.W / 2, cy = feCenterY(n);
      var outline;
      if (shape === "exclusive") {
        outline = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
        outline.setAttribute("points", cx + "," + n.pos.y + " " + (n.pos.x + FE.W) + "," + cy +
          " " + cx + "," + (n.pos.y + FE.H) + " " + n.pos.x + "," + cy);
      } else if (shape === "start" || shape === "end") {
        outline = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        outline.setAttribute("cx", cx); outline.setAttribute("cy", cy);
        outline.setAttribute("r", FE.R);
      } else {
        outline = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        outline.setAttribute("x", n.pos.x); outline.setAttribute("y", n.pos.y);
        outline.setAttribute("width", FE.W); outline.setAttribute("height", FE.H);
        outline.setAttribute("rx", "7");
      }
      outline.setAttribute("fill", "var(--panel2)");
      outline.setAttribute("stroke", stroke);
      outline.setAttribute("stroke-width", isSel ? "2.4" : "1.6");
      g.appendChild(outline);
      if (shape === "end") {
        var inner = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        inner.setAttribute("cx", cx); inner.setAttribute("cy", cy);
        inner.setAttribute("r", FE.R - 7);
        inner.setAttribute("fill", "none");
        inner.setAttribute("stroke", stroke);
        inner.setAttribute("stroke-width", "1.2");
        g.appendChild(inner);
      }

      var special = shape !== "rect";
      var t1 = document.createElementNS("http://www.w3.org/2000/svg", "text");
      t1.setAttribute("fill", "var(--bright)");
      t1.setAttribute("font-family", "ui-monospace,monospace");
      if (special) {
        t1.setAttribute("x", cx); t1.setAttribute("y", cy - (shape === "exclusive" ? 8 : 6));
        t1.setAttribute("text-anchor", "middle"); t1.setAttribute("font-size", "11.5");
        t1.textContent = feShort(n.id, shape === "exclusive" ? 14 : 10);
      } else {
        t1.setAttribute("x", n.pos.x + 11); t1.setAttribute("y", n.pos.y + 22);
        t1.setAttribute("font-size", "12.5");
        t1.textContent = n.id;
      }
      g.appendChild(t1);

      var sub = "";
      if (n.type === "script") sub = (n.script || {}).kind + " · " + ((n.script || {}).text || "").slice(0, 22);
      else if (n.type === "llm") sub = (n.prompt || "").slice(0, 24);
      else if (n.type === "skill") sub = n.skill || t("(未选技能)");
      else if (n.type === "shortcut") sub = n.shortcut || t("(未选快捷指令)");
      else if (n.type === "connector") sub = (n.connector || t("(未选连接器)")) + " · " + (n.tool || "?");
      else if (n.type === "human") sub = (n.summary || "").slice(0, 24);
      else if (n.type === "exclusive") sub = (n.transitions || []).length + " " + t("个分支");
      else if (n.type === "parallel") sub = (n.branches || []).length + " " + t("路并行");
      else sub = FE_LABELS[n.type] || n.type;

      var t2 = document.createElementNS("http://www.w3.org/2000/svg", "text");
      t2.setAttribute("fill", "var(--dim)");
      t2.setAttribute("font-family", "ui-monospace,monospace");
      if (special) {
        t2.setAttribute("x", cx); t2.setAttribute("y", cy + (shape === "exclusive" ? 11 : 10));
        t2.setAttribute("text-anchor", "middle"); t2.setAttribute("font-size", "10");
      } else {
        t2.setAttribute("x", n.pos.x + 11); t2.setAttribute("y", n.pos.y + 41);
        t2.setAttribute("font-size", "10.5");
      }
      t2.textContent = sub;
      g.appendChild(t2);

      if (!special) {
        var badge = document.createElementNS("http://www.w3.org/2000/svg", "text");
        badge.setAttribute("x", n.pos.x + FE.W - 9); badge.setAttribute("y", n.pos.y + 20);
        badge.setAttribute("fill", FE_COLORS[n.type] || "var(--dim)");
        badge.setAttribute("font-size", "10");
        badge.setAttribute("text-anchor", "end");
        badge.textContent = FE_LABELS[n.type] || n.type;
        g.appendChild(badge);
      }

      if (n.type !== "end") {
        var port = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        port.setAttribute("cx", feOutX(n)); port.setAttribute("cy", feCenterY(n));
        port.setAttribute("r", "6.5");
        port.setAttribute("fill", "var(--bg2)");
        port.setAttribute("stroke", "var(--accent)");
        port.setAttribute("stroke-width", "1.8");
        port.style.cursor = "crosshair";
        port.addEventListener("pointerdown", function (ev) {
          ev.stopPropagation();
          ev.preventDefault();
          st.pending = {from: n.id};
          startTempLine(ev);
        });
        g.appendChild(port);
      }

      g.addEventListener("pointerdown", function (ev) {
        if (ev.target === port) return;
        ev.stopPropagation();
        st.sel = n.id; st.selEdge = null;
        st.drag = {id: n.id, sx: ev.clientX, sy: ev.clientY,
                   ox: n.pos.x, oy: n.pos.y};
        st.moved = false;
        render(); renderInspector();
      });
      world.appendChild(g);
    });
  }

  
  svg.addEventListener("pointerdown", function (ev) {
    if (ev.target.closest(".fe-node")) return;
    st.sel = null; st.selEdge = null; render(); renderInspector();
    st.pan = {sx: ev.clientX, sy: ev.clientY, tx: st.tx, ty: st.ty};
  });
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);

  function onMove(ev) {
    if (st.drag) {
      var n = nodeById(st.drag.id);
      if (!n) return;
      var dx = (ev.clientX - st.drag.sx) / st.scale;
      var dy = (ev.clientY - st.drag.sy) / st.scale;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) st.moved = true;
      n.pos.x = Math.max(-40, Math.round(st.drag.ox + dx));
      n.pos.y = Math.max(-20, Math.round(st.drag.oy + dy));
      render();
    } else if (st.pan) {
      st.tx = st.pan.tx + (ev.clientX - st.pan.sx);
      st.ty = st.pan.ty + (ev.clientY - st.pan.sy);
      world.setAttribute("transform", "translate(" + st.tx + "," + st.ty + ") scale(" + st.scale + ")");
    } else if (st.pending) {
      var t = document.getElementById("fe-temp");
      if (t) {
        var r = svg.getBoundingClientRect();
        var x = (ev.clientX - r.left - st.tx) / st.scale;
        var y = (ev.clientY - r.top - st.ty) / st.scale;
        t.setAttribute("x2", x); t.setAttribute("y2", y);
      }
    }
  }

  function onUp(ev) {
    if (st.pending) {
      var target = hitNodeAt(ev.clientX, ev.clientY);
      connect(st.pending.from, target);
      st.pending = null;
      var t = document.getElementById("fe-temp");
      if (t) t.remove();
    }
    st.drag = null;
    st.pan = null;
  }

  function hitNodeAt(clientX, clientY) {
    var r = svg.getBoundingClientRect();
    var x = (clientX - r.left - st.tx) / st.scale;
    var y = (clientY - r.top - st.ty) / st.scale;
    for (var i = st.nodes.length - 1; i >= 0; i--) {
      var n = st.nodes[i];
      if (feHit(n, x, y)) return n.id;
    }
    return null;
  }

  function startTempLine(ev) {
    var a = nodeById(st.pending.from);
    var r = svg.getBoundingClientRect();
    var line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.id = "fe-temp";
    line.setAttribute("x1", feOutX(a));
    line.setAttribute("y1", feCenterY(a));
    line.setAttribute("x2", (ev.clientX - r.left - st.tx) / st.scale);
    line.setAttribute("y2", (ev.clientY - r.top - st.ty) / st.scale);
    line.setAttribute("stroke", "var(--accent)");
    line.setAttribute("stroke-dasharray", "5 4");
    line.setAttribute("stroke-width", "1.8");
    line.setAttribute("pointer-events", "none");
    world.appendChild(line);
  }

  function connect(fromId, toId) {
    if (!toId || fromId === toId) return;
    var from = nodeById(fromId), to = nodeById(toId);
    if (!from || !to || to.type === "start") return;
    if (from.type === "exclusive") {
      from.transitions = from.transitions || [];
      var dup = from.transitions.some(function (t) { return t.to === toId; });
      if (!dup) from.transitions.push({when: "", to: toId});
    } else if (from.type === "parallel") {
      from.branches = from.branches || [];
      if (from.branches.indexOf(toId) < 0) from.branches.push(toId);
    } else {
      from.next = toId;
    }
    render(); renderInspector();
  }

  canvas.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var r = svg.getBoundingClientRect();
    var mx = ev.clientX - r.left, my = ev.clientY - r.top;
    var old = st.scale;
    var next = Math.min(2.2, Math.max(0.35, old * (ev.deltaY < 0 ? 1.12 : 0.89)));
    st.tx = mx - (mx - st.tx) * (next / old);
    st.ty = my - (my - st.ty) * (next / old);
    st.scale = next;
    render();
  }, {passive: false});

  window.addEventListener("keydown", onKey);
  function onKey(ev) {
    if (!document.body.contains(d)) { removeListeners(); return; }
    var tag = (ev.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (ev.key !== "Delete" && ev.key !== "Backspace") return;
    if (st.selEdge) {
      removeEdge(st.selEdge);
      st.selEdge = null; render(); renderInspector(); ev.preventDefault();
    } else if (st.sel) {
      var n = nodeById(st.sel);
      if (!n || n.type === "start") return;
      if (!confirm(t("删除节点") + " " + n.id + "？")) return;
      st.nodes = st.nodes.filter(function (x) { return x.id !== n.id; });
      feDropRefs(st.nodes, n.id);
      st.sel = null; render(); renderInspector(); ev.preventDefault();
    }
  }
  function removeListeners() {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    window.removeEventListener("keydown", onKey);
  }
  d.querySelector("#fe-close").addEventListener("click", removeListeners);

  function removeEdge(e) {
    var from = nodeById(e.from);
    if (!from) return;
    if (e.kind === "next") from.next = null;
    else if (e.kind === "branch") from.branches = (from.branches || []).filter(function (b) { return b !== e.to; });
    else if (typeof e.idx === "number") from.transitions.splice(e.idx, 1);
  }

  
  function renderInspector() {
    if (st.selEdge) return renderEdgeInspector();
    if (st.sel) return renderNodeInspector(nodeById(st.sel));
    renderFlowInspector();
  }

  function renderEdgeInspector() {
    var e = st.selEdge;
    var from = nodeById(e.from);
    insp.innerHTML = '<h3>' + esc(t("连线")) + '</h3><div class="item"><b>' + esc(e.from) + '</b> → <b>' +
      esc(e.to) + '</b><div class="meta">' + t("类型") + ': ' + esc(e.kind) + '</div>' +
      '<div class="actions"><button class="btn sm danger" id="fe-edgedel">' + esc(t("删除连线")) + '</button></div></div>' +
      '<div class="meta">' + esc(t("提示：选中连线后按 Delete 也可删除。")) + '</div>';
    insp.querySelector("#fe-edgedel").onclick = function () {
      removeEdge(e); st.selEdge = null; render(); renderInspector();
    };
  }

  function nextOptions(cur, excludeId) {
    return '<option value=""' + (!cur ? " selected" : "") + '>' + esc(t("(无)")) + '</option>' +
      st.nodes.filter(function (n) { return n.id !== excludeId; }).map(function (n) {
        return '<option value="' + esc(n.id) + '"' + (cur === n.id ? " selected" : "") + '>→ ' +
          esc(n.id) + ' · ' + (FE_LABELS[n.type] || n.type) + '</option>';
      }).join("");
  }

  function renderNodeInspector(n) {
    if (!n) return renderFlowInspector();
    var h = '<h3>' + t("节点") + ' · ' + esc(n.id) + '</h3>' +
      '<label>' + esc(t("节点 id")) + '</label><input type="text" id="fe-nid" value="' + esc(n.id) + '">' +
      '<label>' + esc(t("类型")) + '</label><div class="meta">' + (FE_LABELS[n.type] || n.type) + '</div>';

    if (n.type === "script") {
      var s = n.script || {};
      var pathKind = s.kind === "builtin" || s.kind === "entry";
      h += '<label>' + esc(t("脚本类型")) + '</label><select id="fe-skind">' +
        ["shell", "applescript", "jxa", "browser", "playwright", "entry", "builtin"].map(function (k) {
          return '<option' + ((s.kind || "shell") === k ? " selected" : "") + '>' + k + '</option>';
        }).join("") + '</select>' +
        '<label>' + esc(t("风险级")) + '</label><select id="fe-srisk">' +
        ["readonly", "write", "destructive", "network"].map(function (r) {
          return '<option' + ((s.risk || "write") === r ? " selected" : "") + '>' + r + '</option>';
        }).join("") + '</select>' +
        '<label>' + esc(pathKind ? t("脚本路径（builtin / entry）") :
          t("脚本内容（可用 {{params.x}} / {{steps.节点id.output}}）")) + '</label>' +
        '<textarea id="fe-stext" rows="6">' + esc(s.text || "") + '</textarea>';
      if (pathKind) {
        h += '<label>' + esc(t("脚本参数（每行一个）")) + '</label>' +
          '<textarea id="fe-sargs" rows="3">' + esc((s.args || []).join("\n")) + '</textarea>';
      }
      h += '<label>' + esc(t("允许的业务退出码（逗号分隔，留空表示非零即失败）")) + '</label>' +
        '<textarea id="fe-sexit" rows="2">' + esc((s.allowed_exit_codes || []).join(", ")) + '</textarea>';
    } else if (n.type === "llm") {
      h += '<label>' + esc(t("提示词")) + '</label><textarea id="fe-prompt" rows="5">' + esc(n.prompt || "") + '</textarea>' +
        '<label>' + esc(t("输出变量名（可选）")) + '</label><input type="text" id="fe-nout" value="' + esc(n.output || "") + '">';
    } else if (n.type === "skill") {
      h += '<label>' + esc(t("技能")) + '</label><select id="fe-skill">' +
        (WF_SKILLS.filter(function (s) { return s.status === "active"; }).map(function (s) {
          return '<option value="' + esc(s.name) + '"' + (n.skill === s.name ? " selected" : "") + '>' +
            esc(s.name) + ' · ' + esc(String(s.description).slice(0, 26)) + '</option>';
        }).join("") || "<option>" + esc(t("(无可用技能)")) + "</option>") + '</select>' +
        '<label>' + esc(t("任务内容")) + '</label><textarea id="fe-task" rows="3" placeholder="' + esc(t("默认：按技能方法论执行")) + '">' +
        esc(n.task || "") + '</textarea>' +
        '<label>' + esc(t("输出变量名（可选）")) + '</label><input type="text" id="fe-nout" value="' + esc(n.output || "") + '">';
    } else if (n.type === "shortcut") {
      h += '<label>' + esc(t("快捷指令")) + '</label><select id="fe-sc">' +
        '<option value="">' + esc(t("(未选)")) + '</option>' +
        (WF_SHORTCUTS.filter(function (s) { return s.status === "active"; }).map(function (s) {
          return '<option value="' + esc(s.id) + '"' + (n.shortcut === s.id ? " selected" : "") + '>' +
            esc(s.name) + ' · ' + esc(s.category) + (s.subcategory ? "/" + esc(s.subcategory) : "") +
            ' · ' + esc(s.risk) + '</option>';
        }).join("") || "") + '</select>' +
        '<label>' + esc(t("参数 JSON（值可用 {{params.x}} / {{steps.节点id.output}}）")) + '</label>' +
        '<textarea id="fe-scparams" rows="4">' + esc(JSON.stringify(n.params || {}, null, 2)) + '</textarea>' +
        '<div class="meta">' + esc(t("快捷指令按自身风险级单独过权限引擎，可能触发确认。")) + '</div>' +
        '<label>' + esc(t("输出变量名（可选）")) + '</label><input type="text" id="fe-nout" value="' + esc(n.output || "") + '">';
    } else if (n.type === "connector") {
      var conn = WF_CONNECTORS.find(function (c) { return c.id === n.connector; });
      h += '<label>' + esc(t("连接器")) + '</label><select id="fe-cn">' +
        '<option value="">' + esc(t("(未选)")) + '</option>' +
        WF_CONNECTORS.filter(function (c) { return c.status === "active"; }).map(function (c) {
          return '<option value="' + esc(c.id) + '"' + (n.connector === c.id ? " selected" : "") + '>' +
            esc(c.name) + (c.online ? " · " + t("在线") : " · " + t("离线")) + '</option>';
        }).join("") + '</select>' +
        '<label>' + esc(t("工具")) + '</label><select id="fe-cntool">' +
        '<option value="">' + esc(t("(未选)")) + '</option>' +
        ((conn && conn.tools || []).map(function (tl) {
          return '<option value="' + esc(tl.name) + '"' + (n.tool === tl.name ? " selected" : "") + '>' +
            esc(tl.name) + '</option>';
        }).join("")) + '</select>' +
        (conn && !conn.online ? '<div class="meta" style="color:var(--warn)">' + esc(t("该连接器当前离线，工具清单可能为空；先到「连接器」页测试连接。")) + '</div>' : '') +
        '<label>' + esc(t("调用参数 JSON（值可用 {{params.x}} / {{steps.节点id.output}}）")) + '</label>' +
        '<textarea id="fe-cnargs" rows="4">' + esc(JSON.stringify(n.arguments || {}, null, 2)) + '</textarea>' +
        '<div class="meta">' + esc(t("连接器调用是对外副作用，每次单独过权限引擎（默认需确认）。")) + '</div>' +
        '<label>' + esc(t("输出变量名（可选）")) + '</label><input type="text" id="fe-nout" value="' + esc(n.output || "") + '">';
    } else if (n.type === "human") {
      h += '<label>' + esc(t("确认说明")) + '</label><input type="text" id="fe-summary" value="' + esc(n.summary || "") + '">' +
        '<label>' + esc(t("超时（分钟）")) + '</label><input type="number" id="fe-hto" value="' + (n.timeout_min || 10) + '">';
    } else if (n.type === "exclusive") {
      h += '<label>' + esc(t("分支条件（按序求值；勾选默认分支兜底）")) + '</label><div id="fe-trs"></div>' +
        '<button class="btn sm" id="fe-tradd">+ ' + esc(t("分支")) + '</button>';
    } else if (n.type === "parallel") {
      h += '<label>' + esc(t("汇合节点（各分支走到它时汇集）")) + '</label><select id="fe-join">' + nextOptions(n.join, null) + '</select>' +
        '<div class="meta">' + esc(t("并行分支：从节点右侧圆点拉线到各分支起点。")) + '</div>';
    }
    if (FE_TASK.indexOf(n.type) >= 0 || n.type === "start") {
      h += '<label>' + esc(t("后继节点")) + '</label><select id="fe-next">' + nextOptions(n.next, n.id) + '</select>';
    }
    h += '<div class="actions" style="margin-top:14px">' +
      (n.type !== "start" ? '<button class="btn sm danger" id="fe-ndel">' + esc(t("删除节点")) + '</button>' : "") + '</div>';

    insp.innerHTML = h;

    function bind(id, ev, fn) { var e = insp.querySelector(id); if (e) e.addEventListener(ev, fn); }
    bind("#fe-nid", "change", function () {
      var v = this.value.trim();
      if (!v || !/^[A-Za-z_][A-Za-z0-9_-]*$/.test(v)) { toast(t("id 不合法"), true); renderInspector(); return; }
      if (v !== n.id && nodeById(v)) { toast(t("id 已存在"), true); renderInspector(); return; }
      var old = n.id; n.id = v;
      feRenameRefs(st.nodes, old, v);
      st.sel = v;
      render(); renderInspector();
    });
    bind("#fe-skind", "change", function () {
      n.script = n.script || {}; n.script.kind = this.value;
      render(); renderInspector();
    });
    bind("#fe-srisk", "change", function () { n.script = n.script || {}; n.script.risk = this.value; render(); });
    bind("#fe-stext", "input", function () { n.script = n.script || {}; n.script.text = this.value; });
    bind("#fe-sargs", "input", function () {
      n.script = n.script || {}; n.script.args = feParseLines(this.value);
    });
    bind("#fe-sexit", "change", function () {
      var codes = feParseExitCodes(this.value);
      if (codes === null) { toast(t("退出码须为 0-255 的整数，逗号分隔"), true); return; }
      n.script = n.script || {}; n.script.allowed_exit_codes = codes;
    });
    bind("#fe-prompt", "input", function () { n.prompt = this.value; });
    bind("#fe-nout", "input", function () { n.output = this.value.trim() || undefined; });
    bind("#fe-skill", "change", function () { n.skill = this.value; render(); });
    bind("#fe-sc", "change", function () { n.shortcut = this.value; render(); });
    bind("#fe-cn", "change", function () {
      n.connector = this.value; n.tool = ""; render(); renderInspector();
    });
    bind("#fe-cntool", "change", function () { n.tool = this.value; render(); });
    bind("#fe-scparams", "input", function () { n.params = feParseJSON(this, n.params); });
    bind("#fe-cnargs", "input", function () { n.arguments = feParseJSON(this, n.arguments); });
    bind("#fe-task", "input", function () { n.task = this.value; });
    bind("#fe-summary", "input", function () { n.summary = this.value; });
    bind("#fe-hto", "input", function () { n.timeout_min = parseInt(this.value || 10); });
    bind("#fe-next", "change", function () { n.next = this.value || null; render(); });
    bind("#fe-join", "change", function () { n.join = this.value || null; });
    bind("#fe-ndel", "click", function () {
      if (!confirm(t("删除节点") + " " + n.id + "？")) return;
      st.nodes = st.nodes.filter(function (x) { return x.id !== n.id; });
      feDropRefs(st.nodes, n.id);
      st.sel = null; render(); renderInspector();
    });

    if (n.type === "exclusive") {
      var box = insp.querySelector("#fe-trs");
      n.transitions = n.transitions || [];
      box.innerHTML = n.transitions.map(function (tr, i) {
        return '<div class="fe-tr"><input type="text" data-when="' + i + '" value="' + esc(tr.when || "") +
          '" placeholder="' + esc(t("条件，如 {{params.n}} > 10")) + '"><select data-to="' + i + '">' +
          nextOptions(tr.to, n.id) + '</select>' +
          '<label class="fe-def"><input type="checkbox" data-def="' + i + '"' +
          (tr.default ? " checked" : "") + '>' + esc(t("默认")) + '</label>' +
          '<button class="btn sm danger" data-trdel="' + i + '">×</button></div>';
      }).join("");
      box.querySelectorAll("[data-when]").forEach(function (e) {
        e.addEventListener("input", function () { n.transitions[+this.dataset.when].when = this.value; });
      });
      box.querySelectorAll("[data-to]").forEach(function (e) {
        e.addEventListener("change", function () { n.transitions[+this.dataset.to].to = this.value; render(); });
      });
      box.querySelectorAll("[data-def]").forEach(function (e) {
        e.addEventListener("change", function () {
          var i = +this.dataset.def;
          if (this.checked) n.transitions.forEach(function (t, k) { t.default = (k === i); });
          else n.transitions[i].default = false;
          renderInspector();
        });
      });
      box.querySelectorAll("[data-trdel]").forEach(function (e) {
        e.addEventListener("click", function () {
          n.transitions.splice(+this.dataset.trdel, 1); render(); renderInspector();
        });
      });
      insp.querySelector("#fe-tradd").onclick = function () {
        n.transitions.push({when: "", to: null}); renderInspector();
      };
    }
  }

  function renderFlowInspector() {
    var w = st.wf;
    insp.innerHTML = '<h3>' + esc(t("流程属性")) + '</h3>' +
      '<label>' + esc(t("id（修改后保存即重命名）")) + '</label><input type="text" id="fv-id" value="' + esc(st.wf.id || "") + '" placeholder="' + esc(t("新建留空自动生成")) + '">' +
      '<label>' + esc(t("说明")) + '</label><input type="text" id="fv-desc" value="' + esc(w.description || "") + '">' +
      '<label>' + esc(t("风险级（决定是否需要确认）")) + '</label><select id="fv-risk">' +
      ["readonly", "write", "destructive", "network"].map(function (x) {
        return '<option' + ((w.risk || "write") === x ? " selected" : "") + '>' + x + '</option>';
      }).join("") + '</select>' +
      '<div class="meta">' + esc(t("工作流风险级只控制入口；节点命令仍独立判定。")) + '</div>' +
      '<label>' + esc(t("触发推送入口")) + '</label><select id="fv-entrance">' +
      ["web", "cli", "wecom", "whatsapp"].map(function (x) {
        return '<option' + (((w.on || {}).entrance || "web") === x ? " selected" : "") + '>' + x + '</option>';
      }).join("") + '</select>' +
      '<h3 style="margin-top:18px">' + esc(t("全局参数")) + '</h3><div id="fv-params"></div>' +
      '<button class="btn sm" id="fv-addparam">+ ' + esc(t("参数")) + '</button>' +
      '<div class="meta" style="margin-top:14px">' + esc(t("提示：点击画布空白处取消选中；滚轮缩放；拖动空白处平移。")) + '</div>';

    function bind(id, ev, fn) { var e = insp.querySelector(id); if (e) e.addEventListener(ev, fn); }
    bind("#fv-id", "input", function () { st.wf.id = this.value.trim(); });
    bind("#fv-desc", "input", function () { w.description = this.value; });
    bind("#fv-risk", "change", function () { w.risk = this.value; });
    bind("#fv-entrance", "change", function () { w.on = w.on || {}; w.on.entrance = this.value; });

    var pbox = insp.querySelector("#fv-params");
    w.params = w.params || {};
    function renderParams() {
      pbox.innerHTML = Object.keys(w.params).map(function (k) {
        var p = w.params[k] || {};
        return '<div class="fe-param"><input type="text" data-pk="' + esc(k) + '" value="' + esc(k) + '">' +
          '<select data-pt="' + esc(k) + '">' + ["string", "integer", "number", "boolean"].map(function (t) {
            return '<option' + (p.type === t ? " selected" : "") + '>' + t + '</option>';
          }).join("") + '</select>' +
          '<input type="text" data-pd="' + esc(k) + '" value="' + esc(p.default != null ? p.default : "") +
          '" placeholder="' + esc(t("默认值")) + '">' +
          '<button class="btn sm danger" data-pdel="' + esc(k) + '">×</button></div>';
      }).join("") || '<div class="empty" style="padding:4px 0">' + esc(t("(无参数)")) + '</div>';
      pbox.querySelectorAll("[data-pd]").forEach(function (e) {
        e.addEventListener("input", function () { w.params[this.dataset.pd].default = this.value; });
      });
      pbox.querySelectorAll("[data-pt]").forEach(function (e) {
        e.addEventListener("change", function () { w.params[this.dataset.pt].type = this.value; });
      });
      pbox.querySelectorAll("[data-pdel]").forEach(function (e) {
        e.addEventListener("click", function () { delete w.params[this.dataset.pdel]; renderParams(); });
      });
    }
    renderParams();
    insp.querySelector("#fv-addparam").onclick = function () {
      var n = 1;
      while (w.params["param_" + n]) n++;
      w.params["param_" + n] = {type: "string"};
      renderParams();
    };
  }

  
  async function save() {
    var nodes = st.nodes.map(function (n) {
      var c = JSON.parse(JSON.stringify(n));
      return c;
    });
    var startNode = nodes.find(function (n) { return n.type === "start"; });
    if (startNode && !startNode.next) {
      var incoming = {};
      nodes.forEach(function (n) {
        if (n.next) incoming[n.next] = true;
        (n.transitions || []).forEach(function (t) { if (t.to) incoming[t.to] = true; });
        (n.branches || []).forEach(function (b) { incoming[b] = true; });
      });
      var orphan = nodes.find(function (n) {
        return ["script", "llm", "skill", "human", "exclusive", "parallel"].indexOf(n.type) >= 0
          && !incoming[n.id];
      });
      if (orphan) startNode.next = orphan.id;
    }
    var body = {
      description: st.wf.description || "",
      params: st.wf.params || {},
      nodes: nodes,
      start: startNode ? startNode.id : "start",
      risk: st.wf.risk || "write",
      on: st.wf.on || {},
      on_failure: st.wf.on_failure || "abort"
    };
    try {
      var newId = (st.wf.id || "").trim();
      if (!isNew) {
        // 属性面板改了 id → 先重命名（校验/撞名由后端定），再保存内容
        if (!newId) { newId = st.origId; st.wf.id = newId; }
        if (newId !== st.origId) {
          await api("POST", "/api/workflows/" + st.origId + "/rename", {new_id: newId});
        }
        await api("PUT", "/api/workflows/" + newId, body);
        toast(t("已保存（版本 +1）"));
      } else {
        if (newId) body.id = newId;
        var r = await api("POST", "/api/workflows", body);
        toast(t("已创建流程") + ": " + r.id);
      }
      removeListeners();
      d.remove();
      if (onSaved) onSaved();
    } catch (e) {
      toast(e.message, true);
      var old = d.querySelector("#fe-err");
      if (old) old.remove();
      var bar = document.createElement("div");
      bar.id = "fe-err";
      bar.className = "fe-err";
      bar.textContent = t("保存失败：") + e.message;
      d.querySelector(".fe-toolbar").after(bar);
    }
  }

  render();
  renderInspector();
}
