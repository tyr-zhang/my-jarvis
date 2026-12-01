/* schedules.js — 定时任务：技能 / 脚本 / 快捷指令 / 工作流 / LLM 推理 */
"use strict";

register("schedules",{title:"定时任务",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>定时任务</h1>'+
   '<div class="sub">按 cron 定时执行：技能（按方法论跑）、脚本、快捷指令、工作流、LLM 推理；结果推送到指定入口，执行状态回写列表。</div></div>'+
   '<div class=page-body>' +
   '<div class="panel"><h3>新建任务</h3><div id="sc-form"></div>'+
   '<div style="margin-top:12px"><button class="btn primary" id="sc-add">添加任务</button></div></div>'+
   '<div id="sc-list"></div>' + '</div>';

  var skills=await api("GET","/api/skills").catch(function(){return[]});
  var flows=await api("GET","/api/workflows").catch(function(){return[]});
  var shortcuts=await api("GET","/api/shortcuts").catch(function(){return[]});
  var form=el.querySelector("#sc-form");
  form.innerHTML=
   '<div class="form-row">'+
   '<div><label>任务名</label><input type=text id=sc-name placeholder='+"'可选，如：每日巡检'"+'></div>'+
   '<div><label>cron</label><input type=text id=sc-cron value="0 8 * * *"></div>'+
   '<div><label>类型</label><select id=sc-kind>'+
   '<option value="llm">LLM 推理</option><option value="skill">技能</option>'+
   '<option value="shortcut">快捷指令</option>'+
   '<option value="workflow">工作流</option><option value="script">脚本</option></select></div>'+
   '<div><label>推送入口</label><select id=sc-entrance><option>web</option><option>cli</option><option>wecom</option><option>whatsapp</option></select></div>'+
   '</div><div id="sc-payload" style="margin-top:6px"></div>';

  var payloadBox=form.querySelector("#sc-payload");
  function renderPayload(){
    var k=form.querySelector("#sc-kind").value;
    if(k==="llm"){
      payloadBox.innerHTML="<label>提示词</label><textarea id=sc-p-prompt rows=3 placeholder='例：汇总今日事项，给出三条建议'></textarea>";
    }else if(k==="skill"){
      payloadBox.innerHTML="<label>技能</label><select id=sc-p-skill>"+
        skills.filter(function(s){return s.status==="active"}).map(function(s){
          return "<option value='"+esc(s.name)+"'>"+esc(s.name)+" · "+esc(String(s.description).slice(0,30))+"</option>"
        }).join("")+"</select>"+
        "<label>任务内容（可选，默认按方法论执行）</label><input type=text id=sc-p-task>";
    }else if(k==="shortcut"){
      payloadBox.innerHTML="<label>快捷指令</label><select id=sc-p-sc>"+
        shortcuts.filter(function(s){return s.status==="active"}).map(function(s){
          return "<option value='"+esc(s.id)+"'>"+esc(s.name)+" · "+esc(s.category)+
            (s.subcategory?"/"+esc(s.subcategory):"")+" · "+esc(s.risk)+"</option>"
        }).join("")+"</select>"+
        "<label>参数（JSON，可选）</label><input type=text id=sc-p-scparams placeholder='{}'>"+
        "<div class=meta>定时执行无人值守：需确认的快捷指令 1 分钟内未批准即记失败。</div>";
    }else if(k==="workflow"){
      payloadBox.innerHTML="<label>工作流</label><select id=sc-p-wf>"+
        flows.filter(function(w){return w.status==="active"}).map(function(w){
          return "<option value='"+esc(w.id)+"'>"+esc(w.id)+" · "+esc(String(w.description).slice(0,30))+"</option>"
        }).join("")+"</select>"+
        "<label>参数（JSON，可选）</label><input type=text id=sc-p-params placeholder='{}'>";
    }else{
      payloadBox.innerHTML="<div class=form-row><div><label>脚本类型</label><select id=sc-p-kind>"+
        "<option>shell</option><option>applescript</option><option>jxa</option></select></div>"+
        "<div><label>风险级</label><select id=sc-p-risk><option>readonly</option><option>write</option>"+
        "<option>destructive</option></select></div></div>"+
        "<label>脚本内容</label><textarea id=sc-p-text rows=3 placeholder='例：df -h'></textarea>";
    }
  }
  form.querySelector("#sc-kind").onchange=renderPayload;
  renderPayload();

  el.querySelector("#sc-add").onclick=async function(){
    var kind=form.querySelector("#sc-kind").value,payload={};
    try{
      if(kind==="llm")payload={prompt:form.querySelector("#sc-p-prompt").value.trim()};
      else if(kind==="skill")payload={skill:form.querySelector("#sc-p-skill").value,
        task:form.querySelector("#sc-p-task").value.trim()};
      else if(kind==="shortcut")payload={shortcut:form.querySelector("#sc-p-sc").value,
        params:JSON.parse(form.querySelector("#sc-p-scparams").value||"{}")};
      else if(kind==="workflow")payload={workflow:form.querySelector("#sc-p-wf").value,
        params:JSON.parse(form.querySelector("#sc-p-params").value||"{}")};
      else payload={kind:form.querySelector("#sc-p-kind").value,
        risk:form.querySelector("#sc-p-risk").value,
        text:form.querySelector("#sc-p-text").value.trim()};
    }catch(e){toast("参数 JSON 不合法",true);return}
    try{
      await api("POST","/api/schedules",{name:form.querySelector("#sc-name").value.trim(),
        cron:form.querySelector("#sc-cron").value.trim(),kind:kind,payload:payload,
        push_entrance:form.querySelector("#sc-entrance").value});
      toast("已添加定时任务");load();
    }catch(e){toast(e.message,true)}
  };

  var KIND_LABEL={llm:"LLM 推理",skill:"技能",shortcut:"快捷指令",workflow:"工作流",script:"脚本"};
  async function load(){
    var d=await api("GET","/api/schedules");
    el.querySelector("#sc-list").innerHTML=d.items.length?
     "<table><tr><th>名称</th><th>cron</th><th>类型/目标</th><th>入口</th><th>状态</th><th>下次</th><th>上次</th><th></th></tr>"+
     d.items.map(function(s){
       var p=s.payload||{};
       var target=s.kind==="skill"?p.skill:(s.kind==="workflow"?p.workflow:
         (s.kind==="shortcut"?p.shortcut:(s.kind==="script"?p.kind:"LLM")));
       var last=s.last_run_at?("<span class='badge "+(s.last_status==="ok"?"active":"destructive")+"'>"+
         esc(s.last_status||"")+"</span> "+fmtTime(s.last_run_at).slice(5,16)):"—";
       return "<tr><td>"+esc(s.name||s.id)+"<div class=meta>"+esc(s.id)+"</div></td>"+
        "<td class=mono>"+esc(s.cron)+"</td>"+
        "<td><span class='badge info'>"+esc(KIND_LABEL[s.kind]||s.kind||"?")+"</span> "+
        "<span class=meta>"+esc(String(target||"").slice(0,40))+"</span></td>"+
        "<td class=mono>"+esc(s.push_entrance)+"</td>"+
        "<td><span class='badge "+(s.enabled?"active":"disabled")+"'>"+(s.enabled?"启用":"停用")+"</span></td>"+
        "<td class=mono>"+esc(s.next_run_at?fmtTime(s.next_run_at).slice(5,16):"—")+"</td>"+
        "<td>"+last+"</td>"+
        "<td style='white-space:nowrap'><button class='btn sm' data-run='"+esc(s.id)+"'>立即</button> "+
        "<button class='btn sm' data-tg='"+esc(s.id)+"'>启/停</button> "+
        "<button class='btn sm danger' data-rm='"+esc(s.id)+"'>删除</button></td></tr>";
     }).join("")+"</table>":"<div class=empty>(无定时任务)</div>";

    el.querySelectorAll("[data-run]").forEach(function(b){
      b.onclick=async function(){try{await api("POST","/api/schedules/"+b.dataset.run+"/run");
        toast("已投递执行")}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-tg]").forEach(function(b){
      b.onclick=async function(){try{await api("POST","/api/schedules/"+b.dataset.tg+"/toggle");
        load()}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-rm]").forEach(function(b){
      b.onclick=async function(){if(!confirm("删除该任务？"))return;
        try{await api("DELETE","/api/schedules/"+b.dataset.rm);load()}catch(e){toast(e.message,true)}}});
  }
  load();
}});
