
"use strict";

var _AG_TEMPLATE =
  "# 自定义执行 agent：保存到 ~/.my-jarvis/subagents/<name>.yaml，下一条对话消息生效。\n" +
  "# 完整字段见仓库 my_jarvis/subagents/builtin/ 下的内置定义。\n" +
  "name: my_agent\n" +
  "kind: executor\n" +
  "title: 我的执行 agent\n" +
  "# instructions 直接写一份提示词即可；也可以写成 {zh-CN: …, en: …} 按语言区分\n" +
  "instructions: |\n" +
  "  你是执行 agent：完成派发给你的单一任务，把结果如实返回给调度中心。\n" +
  "tools: []\n" +
  "inputs:\n" +
  "  - name: task\n" +
  "    type: string\n" +
  "    required: true\n" +
  "    description: 任务描述（含约束与参数）\n";

var _AG_NEW_FORM = {
  name: "",
  kind: "executor",
  title: "我的执行 agent",
  tool_name: "",
  instructions_kind: "text",
  instructions_lang: "en",
  instructions_text: "你是执行 agent：完成派发给你的单一任务，把结果如实返回给调度中心。",
  tools: [], subagents: [], platforms: [],
  inputs: [{name: "task", type: "string", required: true,
            description: "任务描述（含约束与参数）"}],
  max_turns: 25, model: "", gateway: "", status: "active", model_settings: {}
};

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
    if (d.skills && d.skills.length) bits.push(t("技能") + ": " + d.skills.join(", "));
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
    if (mode === "sub")
      head += "<label class=switch data-act=toggle title='" +
        esc(d.status === "disabled" ? t("启用") : t("停用")) + "'>" +
        "<input type=checkbox data-act=toggle " + (d.status !== "disabled" ? "checked" : "") + ">" +
        "<span class=tr></span></label>";
    head += "</div>";
    var btns = "<div class=pick-foot style='margin-top:8px'>" +
     "<button class='btn sm primary' data-act=form>" + t("表单编辑") + "</button>" +
     "<button class='btn sm' data-act=edit>" + t("编辑 YAML") + "</button>";
    if (mode === "sub") {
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
      node.querySelectorAll("[data-act=form]").forEach(function (b) {
        b.onclick = function () { openEditor(d.name, mode === "main", "form"); };
      });
      node.querySelectorAll("[data-act=edit]").forEach(function (b) {
        b.onclick = function () { openEditor(d.name, mode === "main", "yaml"); };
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

  async function openEditor(name, isMain, startMode) {
    var isNew = !name;
    var doc = isNew ? null : await api("GET", "/api/subagents/" + name).catch(function () { return null; });
    var formDoc = isNew ? null : await api("GET", "/api/subagents/" + name + "/form")
      .catch(function () { return null; });
    var cfg = await api("GET", "/api/config").catch(function () { return {}; });
    var modelRoutes = cfg.model_routes || [];
    var toolDoc = await api("GET", "/api/subagents/tool-choices").catch(function () { return {}; });
    var toolChoices = toolDoc.tools || [];
    var skillList = await api("GET", "/api/skills").catch(function () { return []; });
    var skillChoices = (skillList || []).filter(function (s) {
      return s && s.status === "active";
    }).map(function (s) { return s.name; });
    if (!isNew && !doc) { toast(t("定义不存在"), true); return; }
    var w = document.createElement("div"); w.className = "drawer";
    var title = isNew ? t("新建 Agent") : t("编辑 ") + name;
    var hint = isNew ? "" :
     (doc.source === "builtin" ? t("内置定义（只读参考，保存即成为你的覆盖文件，深合并生效）")
                               : t("用户定义（自定义或对内置的覆盖）"));
    if (isMain)
      hint += " " + t("调度中心（主 Agent）：name 与 kind 不可修改，也不支持禁用/删除；其余字段可改。");
    w.innerHTML = "<div class=drawer-body style='max-width:900px'>" +
     "<div class=drawer-head><h2>" + esc(title) + "</h2>" +
     "<button class='btn' id=ae-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=ae-save>" + t("保存") + "</button></div>" +
     (isNew ? "<label>" + t("定义名（小写字母/数字/下划线/连字符，须与 yaml 的 name 一致）") + "</label>" +
      "<input type=text id=ae-name placeholder='my_agent'>" : "") +
     (hint ? "<div class=meta style='margin-top:6px'>" + esc(hint) + "</div>" : "") +
     "<div class='tabs ag-mode' id=ae-tabs>" +
     "<button data-m=form" + (startMode !== "yaml" ? " class=on" : "") + ">" + t("表单") + "</button>" +
     "<button data-m=yaml" + (startMode === "yaml" ? " class=on" : "") + ">YAML</button></div>" +
     "<div id=ae-form class=ag-form></div>" +
     "<div id=ae-yaml-wrap><label>" + t("YAML 原文（可直接修改）") + "</label>" +
     "<textarea id=ae-yaml rows=24 class=mono spellcheck=false></textarea></div>" +
     "<div class=meta style='margin-top:6px'>" +
       t("切换模式会带入当前未保存内容；校验失败会直接报错不落盘，保存成功后下一条对话消息生效。") +
     "</div></div>";
    document.body.appendChild(w);
    var yamlBox = w.querySelector("#ae-yaml");
    yamlBox.value = isNew ? _AG_TEMPLATE : doc.yaml;
    var form = formDoc ? JSON.parse(JSON.stringify(formDoc.form)) :
      JSON.parse(JSON.stringify(_AG_NEW_FORM));
    var currentMode = startMode === "yaml" ? "yaml" : "form";
    var tabs = w.querySelectorAll("#ae-tabs button");

    function target(){
      return isNew ? w.querySelector("#ae-name").value.trim() : name;
    }
    function collect(){
      var f = w.querySelector("#ae-form");
      var out = JSON.parse(JSON.stringify(form));
      out.name = target();
      ["title","tool_name","instructions_text","instructions_kind",
       "status"].forEach(function(k){
        var el=f.querySelector("#af-"+k); if(el)out[k]=el.value;
      });
      var mid=f.querySelector("#af-model_id");
      if(mid){out.gateway=mid.value;out.model="";}
      var turns=f.querySelector("#af-max_turns");
      if(turns)out.max_turns=parseInt(turns.value,10)||25;
      out.inputs=form.inputs||[];
      return out;
    }
    function renderInputs(){
      var body=w.querySelector("#af-inputs");
      if(!body)return;
      body.innerHTML=(form.inputs||[]).map(function(x,i){
        return "<div class='ag-input-row' data-i='"+i+"'>"+
          "<input data-k=name placeholder='"+esc(t("入参名"))+"' value=\""+esc(x.name||"")+"\">"+
          "<select data-k=type>"+["string","integer","number","boolean"].map(function(k){
            return "<option value='"+k+"'"+(x.type===k?" selected":"")+">"+k+"</option>";
          }).join("")+"</select>"+
          "<label class=inline><input type=checkbox data-k=required"+(x.required?" checked":"")+"> "+
            t("必填")+"</label>"+
          "<input data-k=description placeholder='"+esc(t("说明"))+"' value=\""+esc(x.description||"")+"\">"+
          "<button class='btn sm danger' data-del='"+i+"'>×</button></div>";
      }).join("")||"<div class=empty>"+t("(无参数)")+"</div>";
      body.querySelectorAll(".ag-input-row").forEach(function(row){
        var i=+row.dataset.i;
        row.querySelectorAll("[data-k]").forEach(function(inp){
          inp.oninput=inp.onchange=function(){
            form.inputs[i][inp.dataset.k]=inp.dataset.k==="required"?inp.checked:inp.value;
          };
        });
        row.querySelector("[data-del]").onclick=function(){
          form.inputs.splice(i,1);renderInputs();
        };
      });
    }
    function renderForm(){
      var box=w.querySelector("#ae-form");
      var multiSelect=function(field,label,options){
        var selected=form[field]||[];
        var choices=options.slice();
        selected.forEach(function(v){if(choices.indexOf(v)<0)choices.push(v)});
        return "<details class='ag-multi wide'><summary>"+esc(label)+" ("+selected.length+")</summary>"+
          "<div class=ag-multi-menu data-field='"+esc(field)+"' data-label='"+esc(label)+"'>"+
          (choices.length?choices.map(function(opt){
            return "<label class=ag-multi-item><input type=checkbox value='"+esc(opt)+"'"+
              (selected.indexOf(opt)>=0?" checked":"")+"> "+esc(opt)+"</label>";
          }).join(""):"<div class=empty>"+t("(无)")+"</div>")+
          "</div></details>";
      };
      var modelOptions=[{value:"",label:t("跟随默认模型")}];
      modelRoutes.forEach(function(r){
        var id=r.id||"";
        if(id)modelOptions.push({value:id,label:id+(r.model?" · "+r.model:"")});
      });
      if(form.gateway&&!modelOptions.some(function(o){return o.value===form.gateway}))
        modelOptions.push({value:form.gateway,label:form.gateway});
      if(modelOptions.length===1)modelOptions.push({value:"",label:t("(无已配置模型)"),disabled:true});
      var modelSelect="<select id=af-model_id>"+modelOptions.map(function(o){
        return "<option value='"+esc(o.value)+"'"+(form.gateway===o.value?" selected":"")+
          (o.disabled?" disabled":"")+">"+esc(o.label)+"</option>";
      }).join("")+"</select>";
      box.innerHTML=
       "<div class=ag-form-grid>"+
       "<label>"+esc(t("显示名称"))+"<input type=text id=af-title value=\""+esc(form.title||"")+"\"></label>"+
       "<label>"+esc(t("名称"))+"<input type=text id=af-tool_name value=\""+esc(form.tool_name||"")+
         "\" placeholder='execute_…'></label>"+
       "<label>"+esc(t("最大轮数"))+"<input type=number id=af-max_turns min=1 max=60 value=\""+
         esc(form.max_turns||25)+"\"></label>"+
       "<label>"+esc(t("状态"))+"<select id=af-status"+(isMain?" disabled":"")+">"+
         ["active","disabled"].map(function(s){
           return "<option value='"+s+"'"+(form.status===s?" selected":"")+">"+
             esc(s==="active"?t("启用"):t("已停用"))+"</option>";
         }).join("")+"</select></label>"+
       "<label class=wide>"+esc(t("模型"))+modelSelect+
         "<span class=meta>"+esc(t("从配置页的模型列表选择；留空跟随默认模型"))+"</span></label>"+
       "<input type=hidden id=af-instructions_kind value=\""+esc(form.instructions_kind||"text")+"\">"+
       multiSelect("tools",t("工具"),toolChoices)+
       multiSelect("subagents",t("子 Agent"),(listing&&listing.items||[]).filter(function(x){
         return x.kind!=="orchestrator"&&x.name!==name;
       }).map(function(x){return x.name}))+
       multiSelect("skills",t("技能"),skillChoices)+
       "<span class='meta wide'>"+esc(t("未配置时可见全部技能；全部取消勾选则无技能。"))+"</span>"+
       "<label class=wide>"+esc(t("系统提示词"))+
         "<textarea id=af-instructions_text rows=12 spellcheck=false>"+esc(form.instructions_text||"")+
         "</textarea><span class=meta>"+esc(t("多语言映射请切换到 YAML 模式编辑"))+"</span></label>"+
       "</div>"+
       (isMain ? "" :
         "<h3 class=ag-form-section>"+esc(t("入参"))+"</h3>"+
         "<div id=af-inputs></div>"+
         "<button class='btn sm' id=af-add-input>＋ "+esc(t("添加入参"))+"</button>");
      box.querySelectorAll(".ag-multi-menu").forEach(function(menu){
        var field=menu.dataset.field;
        menu.querySelectorAll("input[type=checkbox]").forEach(function(cb){
          cb.onchange=function(){
            form[field]=Array.from(menu.querySelectorAll("input[type=checkbox]:checked"))
              .map(function(x){return x.value});
            var details=menu.closest("details");
            details.querySelector("summary").textContent=menu.dataset.label+" ("+form[field].length+")";
          };
        });
      });
      if(!isMain)w.querySelector("#af-add-input").onclick=function(){
        form.inputs=form.inputs||[];
        form.inputs.push({name:"",type:"string",required:true,description:""});
        renderInputs();
      };
      renderInputs();
    }
    async function setMode(next){
      if(next===currentMode){showMode();return}
      try{
        if(next==="yaml"){
          var r=await api("POST","/api/subagents/render-yaml",{name:target()||"preview_agent",form:collect()});
          yamlBox.value=r.yaml_text;form=collect();
        }else{
          var p=await api("POST","/api/subagents/parse-yaml",{yaml_text:yamlBox.value});
          var merged=JSON.parse(JSON.stringify(formDoc?formDoc.form:_AG_NEW_FORM));
          (p.fields||[]).forEach(function(k){
            if(Object.prototype.hasOwnProperty.call(p.form,k))merged[k]=p.form[k];
          });
          if(isMain){merged.name=name;merged.kind="orchestrator"}
          form=merged;renderForm();
        }
        currentMode=next;showMode();
      }catch(e){toast(e.message,true)}
    }
    function showMode(){
      tabs.forEach(function(b){b.classList.toggle("on",b.dataset.m===currentMode)});
      w.querySelector("#ae-form").style.display=currentMode==="form"?"":"none";
      w.querySelector("#ae-yaml-wrap").style.display=currentMode==="yaml"?"":"none";
    }
    tabs.forEach(function(b){b.onclick=function(){setMode(b.dataset.m)}});
    renderForm();showMode();
    w.querySelector("#ae-close").onclick=function(){w.remove()};
    w.querySelector("#ae-save").onclick=async function(){
      var id=target();
      if(isNew&&!id){toast(t("定义名必填"),true);return}
      var body=currentMode==="yaml"?{yaml_text:yamlBox.value}:{form:collect()};
      try{
        await api("PUT","/api/subagents/"+id,body);
        toast(t("已保存（下一条对话消息生效）"));w.remove();await reload();
      }catch(e){toast(e.message,true)}
    };
  }

  var newBtn = container.querySelector("#ag-new");
  if (newBtn) newBtn.onclick = function () { openEditor(null, false, "form"); };
  await reload();
}

function renderMainAgentTab(container) { return renderAgentPanel(container, "main"); }
function renderSubAgentTab(container) { return renderAgentPanel(container, "sub"); }
