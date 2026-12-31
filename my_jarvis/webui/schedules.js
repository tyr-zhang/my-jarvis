
"use strict";

register("schedules",{title:t("定时任务"),render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>'+t("定时任务")+'</h1>'+
   '<div class="sub">'+t("按 cron 定时执行：技能（按方法论跑）、脚本、快捷指令、工作流、LLM 推理；结果推送到指定入口，执行状态回写列表。")+'</div></div>'+
   '<div class=page-body>' +
   '<div class="panel" id="sc-hb-panel" style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">' +
   '<span>💓 <b>'+t("内置心跳简报")+'</b></span>' +
   '<span class="meta" id="sc-hb-meta">'+t("加载中…")+'</span>' +
   '<span class="spacer"></span>' +
   '<button class="btn sm" id="sc-hb-toggle">'+t("切换启用")+'</button>' +
   '<button class="btn sm" id="sc-hb-cfg">'+t("编辑提示词")+'</button></div>' +
   '<div class="panel"><h3 id="sc-form-title">'+t("新建任务")+'</h3>'+
   '<div class="tabs" id="sc-create-tabs" style="margin-bottom:10px">'+
   '<button data-t="form" class="on">'+t("表单创建")+'</button>'+
   '<button data-t="nl">✨ '+t("描述创建")+'</button></div>'+
   '<div id="sc-tab-nl" style="display:none;margin-top:8px">'+
   '<textarea id="sc-nl-text" rows=2 placeholder="'+t("例：每天早上 8 点汇总今日事项，给出三条建议")+'"></textarea>'+
   '<div style="margin-top:8px;display:flex;gap:8px;align-items:center">'+
   '<button class="btn primary" id="sc-nl-go">✨ '+t("生成草稿")+'</button>'+
   '<span class="meta" id="sc-nl-out"></span></div>'+
   '<div class="meta" style="margin-top:6px">'+t("AI 解析 cron 与执行方式；草稿会填入表单，确认后再点「添加任务」。")+'</div></div>'+
   '<div id="sc-tab-form" style="margin-top:8px">'+
   '<div id="sc-form"></div>'+
   '<div style="margin-top:12px;display:flex;gap:8px;align-items:center">'+
   '<button class="btn primary" id="sc-add">'+t("添加任务")+'</button>'+
   '<button class="btn" id="sc-cancel-edit" style="display:none">'+t("取消编辑")+'</button></div></div></div>'+
   '<div id="sc-list"></div>' + '</div>';

  var skills=await api("GET","/api/skills").catch(function(){return[]});
  var flows=await api("GET","/api/workflows").catch(function(){return[]});
  var shortcuts=await api("GET","/api/shortcuts").catch(function(){return[]});
  var botGroups=await api("GET","/api/bot-groups").catch(function(){return[]});
  var hbCfg=((await api("GET","/api/config").catch(function(){return{}})).heartbeat)||{};
  function paintHeartbeat(){
    var meta=el.querySelector("#sc-hb-meta");
    var tgl=el.querySelector("#sc-hb-toggle");
    if(!meta||!tgl)return;
    meta.textContent=(hbCfg.enabled?t("已启用"):t("未启用"))+" · cron "+(hbCfg.cron||"0 8 * * *");
    tgl.textContent=hbCfg.enabled?t("停用心跳"):t("启用心跳");
  }
  paintHeartbeat();
  el.querySelector("#sc-hb-toggle").onclick=async function(){
    var next=!hbCfg.enabled;
    try{
      await api("PUT","/api/config",{heartbeat:{enabled:next,cron:hbCfg.cron||"0 8 * * *",prompt:hbCfg.prompt||""}});
      hbCfg.enabled=next;paintHeartbeat();toast(t("已保存（重启生效）"));
    }catch(e){toast(e.message,true)}
  };
  el.querySelector("#sc-hb-cfg").onclick=function(){location.hash="#/config"};
  var editing=null;   // 正在编辑的任务 id（null=新建）
  function setEditMode(sc){
    editing=sc?sc.id:null;
    var titleEl=el.querySelector("#sc-form-title");
    var addBtn=el.querySelector("#sc-add");
    var cancelBtn=el.querySelector("#sc-cancel-edit");
    if(titleEl)titleEl.textContent=sc?(t("编辑任务 · ")+(sc.name||sc.id)):t("新建任务");
    if(addBtn)addBtn.textContent=sc?t("保存修改"):t("添加任务");
    if(cancelBtn)cancelBtn.style.display=sc?"":"none";
  }
  el.querySelector("#sc-cancel-edit").onclick=function(){
    setEditMode(null);
    applyScheduleForm({name:"",cron:"0 8 * * *",kind:"llm",payload:{prompt:""}});
    toast(t("已退出编辑模式"));
  };
  var form=el.querySelector("#sc-form");
  form.innerHTML=
   '<div class="form-row">'+
   '<div><label>'+t("任务名")+'</label><input type=text id=sc-name placeholder='+"'"+t("可选，如：每日巡检")+"'"+'></div>'+
   '<div><label>cron（5 段；秒级可用 6 段「秒 分 时 日 月 周」）</label><input type=text id=sc-cron value="0 8 * * *">'+
   '<div class="chip-bar" id="sc-cron-chips">'+
   '<button type="button" class="chip-btn" data-cron="0 8 * * *">'+t("每天 08:00")+'</button>'+
   '<button type="button" class="chip-btn" data-cron="30 9 * * 1-5">'+t("工作日 09:30")+'</button>'+
   '<button type="button" class="chip-btn" data-cron="0 10 * * 1">'+t("每周一 10:00")+'</button>'+
   '<button type="button" class="chip-btn" data-cron="0 * * * *">'+t("每小时")+'</button>'+
   '<button type="button" class="chip-btn" data-cron="*/30 * * * *">'+t("每 30 分钟")+'</button>'+
   '</div><div class="meta" id="sc-cron-preview" style="margin-top:4px"></div></div>'+
   '<div><label>'+t("类型")+'</label><select id=sc-kind>'+
   '<option value="llm">'+t("LLM 推理")+'</option><option value="skill">'+t("技能")+'</option>'+
   '<option value="shortcut">'+t("快捷指令")+'</option>'+
   '<option value="workflow">'+t("工作流")+'</option><option value="script">'+t("脚本")+'</option>'+
   '<option value="bot_group">'+t("群聊发言")+'</option></select></div>'+
   
   '</div><div id="sc-payload" style="margin-top:6px"></div>';

  var cronTimer=null;
  async function updateCronPreview(){
    var pv=form.querySelector("#sc-cron-preview");
    var val=(form.querySelector("#sc-cron").value||"").trim();
    if(!pv)return;
    if(!val){pv.textContent="";return}
    try{
      var r=await api("GET","/api/schedules/preview?cron="+encodeURIComponent(val));
      if(r.ok&&r.next_runs&&r.next_runs.length){
        pv.style.color="var(--dim)";
        pv.textContent=t("后续触发：")+r.next_runs.map(function(x){return fmtTime(x).slice(5,16)}).join(" · ");
      }else{
        pv.style.color="var(--bad)";
        pv.textContent=r.error||t("cron 表达式不合法");
      }
    }catch(e){
      pv.style.color="var(--bad)";
      pv.textContent=e.message||t("cron 校验失败");
    }
  }
  form.querySelector("#sc-cron").oninput=function(){
    clearTimeout(cronTimer);
    cronTimer=setTimeout(updateCronPreview,250);
  };
  form.querySelectorAll("#sc-cron-chips [data-cron]").forEach(function(b){
    b.onclick=function(){
      form.querySelector("#sc-cron").value=b.dataset.cron;
      updateCronPreview();
    };
  });
  updateCronPreview();

  var payloadBox=form.querySelector("#sc-payload");
  function renderPayload(){
    var k=form.querySelector("#sc-kind").value;
    if(k==="llm"){
      payloadBox.innerHTML="<label>"+t("提示词")+"</label><textarea id=sc-p-prompt rows=3 placeholder='"+t("例：汇总今日事项，给出三条建议")+"'></textarea>";
    }else if(k==="skill"){
      payloadBox.innerHTML="<label>"+t("技能")+"</label><select id=sc-p-skill>"+
        skills.filter(function(s){return s.status==="active"}).map(function(s){
          return "<option value='"+esc(s.name)+"'>"+esc(s.name)+" · "+esc(String(s.description).slice(0,30))+"</option>"
        }).join("")+"</select>"+
        "<label>"+t("任务内容（可选，默认按方法论执行）")+"</label><input type=text id=sc-p-task>";
    }else if(k==="shortcut"){
      payloadBox.innerHTML="<label>"+t("快捷指令")+"</label><select id=sc-p-sc>"+
        shortcuts.filter(function(s){return s.status==="active"}).map(function(s){
          return "<option value='"+esc(s.id)+"'>"+esc(s.name)+" · "+esc(s.category)+
            (s.subcategory?"/"+esc(s.subcategory):"")+" · "+esc(s.risk)+"</option>"
        }).join("")+"</select>"+
        "<label>"+t("参数（JSON，可选）")+"</label><input type=text id=sc-p-scparams placeholder='{}'>"+
        "<div class=meta>"+t("定时执行无人值守：需确认的快捷指令 1 分钟内未批准即记失败。")+"</div>";
    }else if(k==="workflow"){
      payloadBox.innerHTML="<label>"+t("工作流")+"</label><select id=sc-p-wf>"+
        flows.filter(function(w){return w.status==="active"}).map(function(w){
          return "<option value='"+esc(w.id)+"'>"+esc(w.id)+" · "+esc(String(w.description).slice(0,30))+"</option>"
        }).join("")+"</select>"+
        "<label>"+t("参数（JSON，可选）")+"</label><input type=text id=sc-p-params placeholder='{}'>";
    }else if(k==="bot_group"){
      payloadBox.innerHTML="<label>"+t("目标群聊")+"</label><select id=sc-p-grp>"+
        botGroups.map(function(g){
          return "<option value='"+esc(g.id)+"'>👥 "+esc(g.name)+" · "+(g.members||[]).length+t(" 个成员")+"</option>"
        }).join("")+"</select>"+
        "<label>"+t("消息内容（以你的口吻发进群聊，由调度器正常点名/接力）")+"</label>"+
        "<textarea id=sc-p-gmsg rows=3 placeholder='"+t("例：@幕僚长 汇总一下今天的事项")+"'></textarea>";
    }else{
      payloadBox.innerHTML="<div class=form-row><div><label>"+t("脚本类型")+"</label><select id=sc-p-kind>"+
        "<option>shell</option><option>applescript</option><option>jxa</option></select></div>"+
        "<div><label>"+t("风险级")+"</label><select id=sc-p-risk><option>readonly</option><option>write</option>"+
        "<option>destructive</option></select></div></div>"+
        "<label>"+t("脚本内容")+"</label><textarea id=sc-p-text rows=3 placeholder='"+t("例：df -h")+"'></textarea>";
    }
  }
  form.querySelector("#sc-kind").onchange=renderPayload;
  renderPayload();

  // 把一条任务（编辑目标或 NL 草稿）填进表单；editing 由调用方决定
  function applyScheduleForm(sc){
    form.querySelector("#sc-name").value=sc.name||"";
    form.querySelector("#sc-cron").value=sc.cron||"";
    updateCronPreview();
    var k=form.querySelector("#sc-kind");k.value=sc.kind;
    renderPayload();
    var p=sc.payload||{};
    if(sc.kind==="llm"){var el2=form.querySelector("#sc-p-prompt");if(el2)el2.value=p.prompt||""}
    else if(sc.kind==="skill"){var sel=form.querySelector("#sc-p-skill");if(sel)sel.value=p.skill||"";
      var t2=form.querySelector("#sc-p-task");if(t2)t2.value=p.task||""}
    else if(sc.kind==="workflow"){var sel2=form.querySelector("#sc-p-wf");if(sel2)sel2.value=p.workflow||"";
      var pp=form.querySelector("#sc-p-params");if(pp)pp.value=p.params?JSON.stringify(p.params):"{}"}
    else if(sc.kind==="shortcut"){var sel3=form.querySelector("#sc-p-sc");if(sel3)sel3.value=p.shortcut||"";
      var sp=form.querySelector("#sc-p-scparams");if(sp)sp.value=p.params?JSON.stringify(p.params):"{}"}
    else if(sc.kind==="bot_group"){var sel5=form.querySelector("#sc-p-grp");if(sel5)sel5.value=p.group_id||"";
      var ta5=form.querySelector("#sc-p-gmsg");if(ta5)ta5.value=p.message||""}
    else if(sc.kind==="script"){var kk=form.querySelector("#sc-p-kind");if(kk)kk.value=p.kind||"shell";
      var rr=form.querySelector("#sc-p-risk");if(rr)rr.value=p.risk||"readonly";
      var tx=form.querySelector("#sc-p-text");if(tx)tx.value=p.text||""}
  }

  // 创建方式页签：表单创建 / ✨ 描述创建
  var tabs=el.querySelector("#sc-create-tabs");
  function switchTab(t){
    tabs.querySelectorAll("button").forEach(function(b){
      b.classList.toggle("on",b.dataset.t===t)});
    el.querySelector("#sc-tab-nl").style.display=t==="nl"?"":"none";
    el.querySelector("#sc-tab-form").style.display=t==="form"?"":"none";
  }
  tabs.querySelectorAll("button").forEach(function(b){
    b.onclick=function(){switchTab(b.dataset.t)}});

  el.querySelector("#sc-nl-go").onclick=async function(){
    var text=el.querySelector("#sc-nl-text").value.trim();
    if(!text){toast(t("先描述一下任务"),true);return}
    var out=el.querySelector("#sc-nl-out");
    out.textContent=t("AI 解析中…");
    try{
      var r=await api("POST","/api/schedules/draft-from-nl",{text:text});
      out.textContent="";
      if(!r.ok){toast(r.error,true);return}
      applyScheduleForm(r.draft||{});
      switchTab("form");
      toast(t("草稿已填入表单，确认后点「添加任务」"));
    }catch(e){out.textContent="";toast(e.message,true)}
  };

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
      else if(kind==="bot_group")payload={group_id:form.querySelector("#sc-p-grp").value,
        message:form.querySelector("#sc-p-gmsg").value.trim()};
      else payload={kind:form.querySelector("#sc-p-kind").value,
        risk:form.querySelector("#sc-p-risk").value,
        text:form.querySelector("#sc-p-text").value.trim()};
    }catch(e){toast(t("参数 JSON 不合法"),true);return}
    // body 只构建一次、只发一次请求——旧逻辑先 POST 一次正确的请求再 POST/PUT
    // 一个未定义的 body，导致每次添加都报错、每次编辑都误建一条重复任务
    var body={name:form.querySelector("#sc-name").value.trim(),
      cron:form.querySelector("#sc-cron").value.trim(),kind:kind,payload:payload,
      push_entrance:"web"};
    try{
      if(editing){await api("PUT","/api/schedules/"+editing,body);toast(t("已更新"));setEditMode(null)}
      else{await api("POST","/api/schedules",body);toast(t("已添加"))}
      load();
    }catch(e){toast(e.message,true)}
  };

  var KIND_LABEL={llm:t("LLM 推理"),skill:t("技能"),shortcut:t("快捷指令"),workflow:t("工作流"),script:t("脚本"),bot_group:t("群聊发言"),knowledge_sync:t("知识库同步")};
  async function load(){
    var d=await api("GET","/api/schedules");
    el.querySelector("#sc-list").innerHTML=d.items.length?
     "<table><tr><th>"+t("名称")+"</th><th>cron</th><th>"+t("类型/目标")+"</th><th>"+t("状态")+"</th><th>"+t("下次")+"</th><th>"+t("上次")+"</th><th></th></tr>"+
     d.items.map(function(s){
       var p=s.payload||{};
       var target=s.kind==="skill"?p.skill:(s.kind==="workflow"?p.workflow:
         (s.kind==="shortcut"?p.shortcut:(s.kind==="bot_group"?(p.group_id||""):
          (s.kind==="script"?p.kind:"LLM"))));
       var last=s.last_run_at?("<span class='badge "+(s.last_status==="ok"?"active":"destructive")+"'>"+
         esc(s.last_status||"")+"</span> "+fmtTime(s.last_run_at).slice(5,16)):"—";
       return "<tr><td>"+esc(s.name||s.id)+"<div class=meta>"+esc(s.id)+"</div></td>"+
        "<td class=mono>"+esc(s.cron)+"</td>"+
        "<td><span class='badge info'>"+esc(KIND_LABEL[s.kind]||s.kind||"?")+"</span> "+
        "<span class=meta>"+esc(String(target||"").slice(0,40))+"</span></td>"+
        
        "<td><span class='badge "+(s.enabled?"active":"disabled")+"'>"+(s.enabled?t("启用"):t("停用"))+"</span></td>"+
        "<td class=mono>"+esc(s.next_run_at?fmtTime(s.next_run_at).slice(5,16):"—")+"</td>"+
        "<td>"+last+"</td>"+
        "<td style='white-space:nowrap'><button class='btn sm' data-edit='"+esc(s.id)+"'>"+t("编辑")+"</button> "+
        "<button class='btn sm' data-logs='"+esc(s.id)+"'>"+t("记录")+"</button> "+
        "<button class='btn sm' data-run='"+esc(s.id)+"'>"+t("立即")+"</button> "+
        "<button class='btn sm"+(s.enabled?"":" primary")+"' data-tg='"+esc(s.id)+"'>"+
        (s.enabled?t("停用"):t("启用"))+"</button> "+
        "<button class='btn sm danger' data-rm='"+esc(s.id)+"'>"+t("删除")+"</button></td></tr>";
     }).join("")+"</table>":"<div class=empty>"+t("(无定时任务)")+"</div>";

    el.querySelectorAll("[data-run]").forEach(function(b){
      b.onclick=async function(){try{await api("POST","/api/schedules/"+b.dataset.run+"/run");
        toast(t("已投递执行"))}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-tg]").forEach(function(b){
      b.onclick=async function(){try{await api("POST","/api/schedules/"+b.dataset.tg+"/toggle");
        load()}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-rm]").forEach(function(b){
      b.onclick=async function(){if(!confirm(t("删除该任务？")))return;
        try{await api("DELETE","/api/schedules/"+b.dataset.rm);load()}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-edit]").forEach(function(b){
      b.onclick=async function(){
        try{
          var items=(await api("GET","/api/schedules")).items;
          var sc=items.find(function(x){return x.id===b.dataset.edit});
          if(!sc)return;
          setEditMode(sc);
          applyScheduleForm(sc);
          switchTab("form");
          form.scrollIntoView({behavior:"smooth"});
        }catch(e){toast(e.message,true)}
      };});
    el.querySelectorAll("[data-logs]").forEach(function(b){
      b.onclick=function(){openRuns(b.dataset.logs)};});
  }

  function openRuns(sid){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body><div class=drawer-head><h2>"+t("执行记录")+"</h2>"+
     "<button class='btn' id=sr-close>"+t("关闭")+"</button></div><div id=sr-list>"+t("加载中…")+"</div></div>";
    document.body.appendChild(d);
    d.querySelector("#sr-close").onclick=function(){d.remove()};
    api("GET","/api/schedules/"+sid+"/runs").then(function(runs){
      d.querySelector("#sr-list").innerHTML=runs.length?
       "<table><tr><th>"+t("时间")+"</th><th>"+t("状态")+"</th><th>"+t("摘要")+"</th></tr>"+
       runs.map(function(r){
         var cls=r.status==="ok"?"active":"destructive";
         return "<tr><td class=mono>"+esc(fmtTime(r.started_at).slice(0,16))+"</td>"+
          "<td><span class='badge "+cls+"'>"+esc(r.status||"")+"</span></td>"+
          "<td><span class=meta>"+esc(String(r.summary||"").slice(0,80))+"</span></td></tr>";
       }).join("")+"</table>":
       "<div class=empty>"+t("(无执行记录)")+"</div>";
    }).catch(function(e){
      d.querySelector("#sr-list").textContent=t("加载失败: ")+e.message;
    });
  }
  load();
}});
