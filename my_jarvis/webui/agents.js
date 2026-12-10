
"use strict";

var _AG_TEMPLATE =
  "# 自定义执行 agent：保存到 ~/.my-jarvis/subagents/<name>.yaml，下一条对话消息生效。\n" +
  "# 完整字段见仓库 my_jarvis/subagents/builtin/ 下的内置定义。\n" +
  "name: my_agent\n" +
  "kind: executor\n" +
  "title: 我的执行 agent\n" +
  "description:\n" +
  "  zh-CN: 一句话说明这个 agent 做什么（给调度中心的工具描述）\n" +
  "# instructions 直接写一份提示词即可；也可以写成 {zh-CN: …, en: …} 按语言区分\n" +
  "instructions: |\n" +
  "  你是执行 agent：完成派发给你的单一任务，把结果如实返回给调度中心。\n" +
  "# gateway: 留空走当前启用的模型网关；也可填 models.gateways 里的网关名指定专属网关\n" +
  "tools: []\n" +
  "inputs:\n" +
  "  - name: task\n" +
  "    type: string\n" +
  "    required: true\n" +
  "    description: 任务描述（含约束与参数）\n";

async function renderAgentPanel(container, mode) {
  container.innerHTML =
   '<div class="page-head" style="margin-bottom:10px">' +
   '<div class="sub">' +
   (mode === "main"
     ? t("主 Agent 是调度中心：理解意图、把任务分派给子 Agent 并合成答复。只允许修改（name 与 kind 不可改），不支持禁用、删除或新增第二个。")
     : t("子 Agent 是被调度中心派发的执行 agent：内置定义随包提供，自定义定义存 ~/.my-jarvis/subagents/。内置定义可用同名 YAML 深合并覆盖；保存后下一条对话消息即生效。开关即时落盘。")) +
   '</div></div>' +
   '<div id="ag-errors"></div><div id="ag-list">' + t("加载中…") + '</div>' +
   (mode === "sub" ? '<div class=pick-foot><button class="btn primary" id="ag-new">＋ ' +
     t("新建 Agent") + '</button></div>' : "");

  var listing = null;

  async function reload() {
    listing = await api("GET", "/api/subagents").catch(function () {
      return {items: [], errors: {}};
    });
    render();
  }

  function renderErrors() {
    var keys = Object.keys((listing && listing.errors) || {});
    container.querySelector("#ag-errors").innerHTML = keys.length ?
     '<div class="warn-box" style="margin-bottom:12px"><b>' + t("以下定义未生效") + '</b>' +
     '<ul style="margin:6px 0 0 18px">' + keys.map(function (k) {
       return "<li><code>" + esc(k) + "</code> — " + esc(listing.errors[k]) + "</li>";
     }).join("") + '</ul></div>' : "";
  }

  function statusBadge(d) {
    if (d.cyclic)
      return "<span class='badge destructive'>" + t("引用成环") + "</span>";
    if (!d.enabled)
      return "<span class='badge disabled'>" +
        (d.status === "disabled" ? t("已停用") : t("平台不适用")) + "</span>";
    return "<span class='badge active'>" + t("启用") + "</span>";
  }

  function metaLine(d) {
    var bits = [];
    bits.push(t("轮数上限") + ": " + d.max_turns);
    if (d.inputs && d.inputs.length) bits.push(t("入参") + ": " + d.inputs.join(", "));
    if (d.runtime && d.runtime.length) bits.push(t("运行时注入") + ": " + d.runtime.join(", "));
    return bits.map(function (x) { return "<span class=meta>" + esc(x) + "</span>"; }).join(" · ");
  }

  function card(d) {
    var orch = d.kind === "orchestrator";
    var tools = (d.tools || []).map(function (x) {
      return "<span class='badge readonly'>" + esc(x) + "</span>";
    }).join(" ") || "<span class=meta>(" + t("无工具") + ")</span>";
    var subs = (d.subagents || []).map(function (x) {
      return "<span class='badge info'>" + esc(x) + "</span>";
    }).join(" ");
    // 路由徽章提到卡头：这个 agent 跑在哪个模型/网关上一眼可见
    var routing = "";
    if (d.model) routing += "<span class='badge info'>" + esc(t("模型") + " " + d.model) + "</span>";
    if (d.model_id) routing += "<span class='badge info'>" + esc(t("指定模型") + " " + d.model_id) + "</span>";
    var head = "<div class=pick-head>" +
     "<b>" + esc(d.title) + "</b> <span class='mono meta'>" + esc(d.name) + "</span> " +
     (orch ? "<span class='badge info'>" + t("调度中心") + "</span>"
           : "<span class='badge readonly'>" + t("执行 agent") + "</span>") + " " +
     (d.source === "builtin"
       ? "<span class='badge info'>" + t("内置") + "</span>"
       : "<span class='badge active'>" + t("自定义") + "</span>") +
     (d.overridden ? " <span class='badge warn'>" + t("已覆盖") + "</span>" : "") +
     routing + " " + statusBadge(d) +
     "<span class=spacer></span>";
    // 子 Agent：卡头右侧启停开关（主 Agent 锁定，不给开关）
    if (mode === "sub")
      head += "<label class=switch data-act=toggle title='" +
        esc(d.status === "disabled" ? t("启用") : t("停用")) + "'>" +
        "<input type=checkbox data-act=toggle " + (d.status !== "disabled" ? "checked" : "") + ">" +
        "<span class=tr></span></label>";
    head += "</div>";
    var btns = "<div class=pick-foot style='margin-top:8px'>" +
     "<button class='btn sm' data-act=edit>" + t("编辑 YAML") + "</button>";
    if (mode === "sub") {           // 主 Agent 只有「编辑」：禁用/删除/恢复都不给
      if (d.overridden)
        btns += "<button class='btn sm danger' data-act=restore>" + t("恢复内置") + "</button>";
      else if (d.source === "user")
        btns += "<button class='btn sm danger' data-act=del>" + t("删除") + "</button>";
    }
    btns += "<span class=grow></span>" + metaLine(d) + "</div>";
    return "<div class='pick-card" + (d.enabled ? "" : " off") + "' data-name='" + esc(d.name) + "'>" +
     head +
     "<div style='margin-top:8px'>" + esc(d.description || "") + "</div>" +
     "<div style='margin-top:6px'><b class=meta>" + t("工具") + ":</b> " + tools + "</div>" +
     (subs ? "<div style='margin-top:4px'><b class=meta>" + t("子 Agent") + ":</b> " + subs + "</div>" : "") +
     btns +
     "</div>";
  }

  function render() {
    if (!listing) return;
    renderErrors();
    var items = listing.items || [];
    var shown = mode === "main" ?
      items.filter(function (d) { return d.kind === "orchestrator"; }) :
      items.filter(function (d) { return d.kind !== "orchestrator"; });
    container.querySelector("#ag-list").innerHTML =
      shown.map(card).join("") || "<div class=empty>" + t("(无)") + "</div>";
    bindCards();
  }

  function bindCards() {
    container.querySelectorAll(".pick-card[data-name]").forEach(function (node) {
      var name = node.dataset.name;
      var d = (listing.items || []).find(function (x) { return x.name === name; });
      if (!d) return;
      node.querySelectorAll("[data-act=edit]").forEach(function (b) {
        b.onclick = function () { openEditor(d.name, mode === "main"); };
      });
      node.querySelectorAll("input[data-act=toggle]").forEach(function (inp) {
        inp.onchange = async function () {
          var next = inp.checked ? "active" : "disabled";
          try {
            await api("POST", "/api/subagents/" + name + "/status", {status: next});
            toast(t("已保存（下一条对话消息生效）")); await reload();
          } catch (e) { toast(e.message, true); await reload(); }
        };
      });
      node.querySelectorAll("[data-act=del]").forEach(function (b) {
        b.onclick = async function () {
          if (!confirm(t("删除自定义 Agent ") + name + t("？（定义文件一并删除）"))) return;
          try { await api("DELETE", "/api/subagents/" + name); toast(t("已删除")); await reload(); }
          catch (e) { toast(e.message, true); }
        };
      });
      node.querySelectorAll("[data-act=restore]").forEach(function (b) {
        b.onclick = async function () {
          if (!confirm(t("恢复内置定义？") + t("（删除你的覆盖文件，内置定义原样生效）"))) return;
          try { await api("DELETE", "/api/subagents/" + name); toast(t("已恢复内置")); await reload(); }
          catch (e) { toast(e.message, true); }
        };
      });
    });
  }

  
  async function openEditor(name, isMain) {
    var isNew = !name;
    var doc = isNew ? null : await api("GET", "/api/subagents/" + name).catch(function () { return null; });
    if (!isNew && !doc) { toast(t("定义不存在"), true); return; }
    var w = document.createElement("div"); w.className = "drawer";
    var title = isNew ? t("新建 Agent") : t("编辑 ") + name;
    var hint = isNew ? "" :
     (doc.source === "builtin" ? t("内置定义（只读参考，保存即成为你的覆盖文件，深合并生效）")
                               : t("用户定义（自定义或对内置的覆盖）"));
    if (isMain)
      hint += " " + t("调度中心（主 Agent）：name 与 kind 不可修改，也不支持禁用/删除；其余字段可改。");
    w.innerHTML = "<div class=drawer-body style='max-width:860px'>" +
     "<div class=drawer-head><h2>" + esc(title) + "</h2>" +
     "<button class='btn' id=ae-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ae-save>" + t("保存") + "</button></div>" +
     (isNew ? "<label>" + t("定义名（小写字母/数字/下划线/连字符，须与 yaml 的 name 一致）") + "</label>" +
      "<input type=text id=ae-name placeholder='my_agent'>" : "") +
     (hint ? "<div class=meta style='margin-top:6px'>" + esc(hint) + "</div>" : "") +
     "<label>YAML</label>" +
     "<textarea id=ae-yaml rows=22 class=mono spellcheck=false>" +
       esc(isNew ? _AG_TEMPLATE : doc.yaml) + "</textarea>" +
     "<div class=meta style='margin-top:6px'>" + t("校验失败会直接报错不落盘；保存成功后下一条对话消息生效。") + "</div>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#ae-close").onclick = function () { w.remove(); };
    w.querySelector("#ae-save").onclick = async function () {
      var target = isNew ? w.querySelector("#ae-name").value.trim() : name;
      if (isNew && !target) { toast(t("定义名必填"), true); return; }
      try {
        await api("PUT", "/api/subagents/" + target,
                  {yaml_text: w.querySelector("#ae-yaml").value});
        toast(t("已保存（下一条对话消息生效）")); w.remove(); await reload();
      } catch (e) {
        toast(e.message, true);   // 校验错误直接报出来：不落盘，抽屉留着改
      }
    };
  }

  var newBtn = container.querySelector("#ag-new");
  if (newBtn) newBtn.onclick = function () { openEditor(null, false); };
  await reload();
}

function renderMainAgentTab(container) { return renderAgentPanel(container, "main"); }
function renderSubAgentTab(container) { return renderAgentPanel(container, "sub"); }
