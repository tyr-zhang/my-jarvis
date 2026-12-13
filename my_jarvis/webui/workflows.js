
"use strict";

var WF_SKILLS=[];
var WF_SHORTCUTS=[];
var WF_CONNECTORS=[];

function workflowMatches(w, query) {
  var needle = String(query || "").trim().toLowerCase();
  if (!needle) return true;
  var hay = [w.id, w.description].map(function (value) {
    return String(value || "");
  }).join(" ").toLowerCase();
  return hay.indexOf(needle) >= 0;
}

register("workflows",{title:t("工作流"),render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>'+esc(t("工作流"))+'</h1>'+
   '<button class="btn primary" id="wf-new">'+esc(t("新建流程"))+'</button>'+
   '<button class="btn" id="wf-nl">'+esc(t("自然语言创建"))+'</button>'+
   '<button class="btn" id="wf-export">'+esc(t("导出"))+'</button>'+
   '<button class="btn" id="wf-import">'+esc(t("导入"))+'</button>'+
   '<input type="file" id="wf-import-file" accept=".json,application/json" class="hidden">'+
   '<div class="sub">'+t("流程式编排（JBPM 风格）：节点 = 脚本 / LLM 推理 / 技能 / 快捷指令 / 连接器 / 人工任务 / 排他网关 / 并行网关；连线决定流转。可用<b>流程图</b>直观维护，也可用一句话让 AI 生成草稿。保存后可在对话中命中执行，或由定时任务触发。")+'</div></div>'+
   '<div class=page-body>' +
   '<div class="tabs" id="wf-tabs">'+
   '<button data-f="all" class="on">'+esc(t("全部"))+'</button><button data-f="active">'+esc(t("已启用"))+'</button>'+
   '<button data-f="candidate">'+esc(t("草稿"))+'</button><button data-f="disabled">'+esc(t("已禁用"))+'</button></div>'+
   '<div style="display:flex;gap:10px;align-items:center;margin:10px 0;flex-wrap:wrap">'+
   '<input type="text" id="wf-search" autocomplete="off" placeholder="'+t("搜索（ID/描述）")+
   '" aria-label="'+t("搜索（ID/描述）")+'" style="flex:1;min-width:200px">'+
   '<span class="meta" id="wf-count"></span></div>'+
   '<div id="wf-list"></div>' + '</div>';

  WF_SKILLS=await api("GET","/api/skills").catch(function(){return[]});
  WF_SHORTCUTS=await api("GET","/api/shortcuts").catch(function(){return[]});
  WF_CONNECTORS=await api("GET","/api/connectors").catch(function(){return[]});
  var filter="all",kw="",items=[],scriptItems=[],composing=false;
  el.querySelectorAll("#wf-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#wf-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});renderList();};
  });
  el.querySelector("#wf-new").onclick=function(){openEditor(null)};
  el.querySelector("#wf-nl").onclick=openNL;
  el.querySelector("#wf-export").onclick=openExport;
  el.querySelector("#wf-import").onclick=function(){el.querySelector("#wf-import-file").click()};
  el.querySelector("#wf-import-file").onchange=onImportFile;
  var search=el.querySelector("#wf-search");
  search.addEventListener("compositionstart",function(){composing=true});
  search.addEventListener("compositionend",function(){
    composing=false;kw=this.value;renderList();
  });
  el.querySelector("#wf-search").oninput=function(ev){
    if(composing||ev.isComposing)return;
    kw=this.value;renderList();
  };

  async function load(){
    items=await api("GET","/api/workflows").catch(function(){return[]});
    scriptItems=await api("GET","/api/scripts").catch(function(){return[]});
    renderList();
  }

  function renderList(){
    // 主列表 = 用户工作流；脚本库（内置 + 用户配置目录脚本）折叠在底部——
    // 脚本经 script 节点 kind=builtin 被工作流直接调用，不占用工作流注册表
    var rows=items.filter(function(w){
      if(filter!=="all"&&w.status!==filter)return false;
      return workflowMatches(w,kw);
    });
    el.querySelector("#wf-count").textContent=rows.length===items.length?
      items.length+t(" 个"):rows.length+" / "+items.length+t(" 个");
    var html=rows.length?rows.map(card).join(""):
      (items.length?"<div class=empty>"+esc(t("(无匹配工作流——调整搜索或过滤条件)"))+"</div>":
       "<div class=empty>"+esc(t("(无流程——点「新建流程」开始编排)"))+"</div>");
    if(scriptItems.length){
      html+="<details class=builtin-group><summary class=meta>"+
        esc(t("脚本库（")+scriptItems.length+t(" 个：内置随包发布 + 配置目录自建，供工作流 kind=builtin 调用）"))+
        "</summary>"+scriptItems.map(scriptCard).join("")+"</details>";
    }
    el.querySelector("#wf-list").innerHTML=html;
    bind();
  }

  function nodeLabel(n){
    var ty=n.type||"?";
    if(ty==="script")return t("脚本");
    if(ty==="llm")return "LLM";
    if(ty==="skill")return t("技能:")+esc(n.skill||"?");
    if(ty==="human")return t("人工");
    if(ty==="exclusive")return t("排他网关");
    if(ty==="parallel")return t("并行");
    return ty;
  }
  function card(w){
    var strip=(w.nodes||[]).filter(function(n){
      return ["script","llm","skill","human","exclusive","parallel"].indexOf(n.type)>=0;
    }).slice(0,8).map(function(n){
      return "<span class='n'>"+esc(n.id)+"·"+nodeLabel(n)+"</span>";
    }).join("<span class=arr>→</span>");
    return "<div class=item data-id='"+esc(w.id)+"'>"+
     "<b>"+esc(w.id)+"</b> "+(w.source==="builtin"?"<span class=badge>"+esc(t("内置"))+"</span> ":"")+
     "<span class='badge "+esc(w.status)+"'>"+esc(w.status)+"</span>"+
     " <span class=meta>v"+(w.version||1)+" · "+(w.nodes||[]).length+" "+t("节点")+" · "+t("失败策略")+" "+
     esc(w.on_failure)+((w.on||{}).schedule?" · "+t("定时")+" "+esc(w.on.schedule):"")+"</span><br>"+
     esc(w.description)+
     "<div class=flow-strip>"+(strip||"<span class=meta>"+esc(t("(空流程)"))+"</span>")+"</div>"+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>"+esc(t("流程图编排"))+"</button>"+
     "<button class='btn sm' data-act=run>"+esc(t("运行"))+"</button>"+
     "<button class='btn sm' data-act=history>"+esc(t("执行记录"))+"</button>"+
     (w.status!=="active"?"<button class='btn sm primary' data-act=promote>"+esc(t("启用"))+"</button>":
       "<button class='btn sm danger' data-act=disable>"+esc(t("禁用"))+"</button>")+
     (w.source==="user"?"<button class='btn sm danger' data-act=del>"+esc(t("删除"))+"</button>":"")+
     "</div></div>";
  }

  function scriptCard(s){
    return "<div class=item data-id='"+esc(s.id)+"'>"+
     "<b>"+esc(s.id)+"</b> "+(s.source==="builtin"?"<span class=badge>"+esc(t("内置"))+"</span> ":"")+
     "<span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     "<div class=meta>"+esc(s.description)+"</div>"+
     "<div class=actions>"+
     (s.status!=="active"?"<button class='btn sm primary' data-sact=enable>"+esc(t("启用"))+"</button>":
       "<button class='btn sm' data-sact=disable>"+esc(t("禁用"))+"</button>")+
     (s.source==="user"?"<button class='btn sm danger' data-sact=del>"+esc(t("删除"))+"</button>":"")+
     "</div></div>";
  }

  function bind(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var id=b.closest(".item").dataset.id,act=b.dataset.act;
        try{
          if(act==="edit"){openEditor(await api("GET","/api/workflows/"+id))}
          else if(act==="run"){openRun(await api("GET","/api/workflows/"+id))}
          else if(act==="history"){openHistory(id)}
          else if(act==="promote"){
            await api("POST","/api/workflows/"+id+"/status",{status:"active"});toast(t("已启用"));load()}
          else if(act==="disable"){
            await api("POST","/api/workflows/"+id+"/status",{status:"disabled"});toast(t("已禁用"));load()}
          else if(act==="del"){if(!confirm(t("删除流程")+" "+id+"？"))return;
            await api("DELETE","/api/workflows/"+id);toast(t("已删除"));load()}
        }catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-sact]").forEach(function(b){
      b.onclick=async function(){
        var id=b.closest(".item").dataset.id,act=b.dataset.sact;
        try{
          if(act==="enable"){
            await api("POST","/api/scripts/"+id+"/status",{status:"active"});toast(t("已启用"));load()}
          else if(act==="disable"){
            await api("POST","/api/scripts/"+id+"/status",{status:"disabled"});toast(t("已禁用"));load()}
          else if(act==="del"){if(!confirm(t("删除脚本")+" "+id+"？"))return;
            await api("DELETE","/api/scripts/"+id);toast(t("已删除"));load()}
        }catch(e){toast(e.message,true)}
      };
    });
  }

  
  function openNL(){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:660px'>"+
     "<div class=drawer-head><h2>"+esc(t("自然语言创建流程"))+"</h2>"+
     "<button class=btn id=nl-close>"+esc(t("关闭"))+"</button><button class='btn primary' id=nl-go>"+esc(t("生成草稿"))+"</button></div>"+
     "<label>"+esc(t("描述你想要的流程（越具体越好：做什么、何时确认、用哪些技能/命令）"))+"</label>"+
     "<textarea id=nl-prompt rows=7 placeholder='"+esc(t("例：每天检查磁盘空间，若使用率超过 85% 先让我确认，再清理下载目录中 30 天前的安装包，最后生成一份简报"))+"'></textarea>"+
     "<div class=meta style='margin-top:8px'>"+esc(t("生成的是草稿流程（不执行），会直接打开流程图编排器供你调整。"))+"</div>"+
     "<div class=test-out id=nl-out style='display:none'></div></div>";
    document.body.appendChild(d);
    d.querySelector("#nl-close").onclick=function(){d.remove()};
    d.querySelector("#nl-go").onclick=async function(){
      var out=d.querySelector("#nl-out");out.style.display="block";
      out.textContent=t("生成中…（模型规划节点与连线）");
      try{
        var r=await api("POST","/api/workflows/draft-from-nl",
          {prompt:d.querySelector("#nl-prompt").value.trim()});
        out.textContent=t("✔ 已生成草稿，正在打开流程图编排器…");
        d.remove();
        openFlowEditor({id:null,description:r.draft.description,
          params:r.draft.params||{},nodes:r.draft.nodes,
          start:r.draft.start||"start",on:r.draft.on||{},
          on_failure:r.draft.on_failure||"abort",status:"candidate"},
          function(){load();});
      }catch(e){out.textContent="✘ "+e.message}
    };
  }

  
  function openEditor(w){
    openFlowEditor(w, function(){load();});
  }

  
  function openRun(w){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+t("运行")+" · "+esc(w.id)+"</h2><span class='badge "+esc(w.status)+"'>"+
     esc(w.status)+"</span><button class=btn id=wr-close>"+esc(t("关闭"))+"</button></div>"+
     (Object.keys(w.params||{}).length?Object.keys(w.params).map(function(k){
       var p=w.params[k];
       return "<label>"+esc(k)+(p.description?" · "+esc(p.description):"")+"</label>"+
         "<input type=text data-pk='"+esc(k)+"' value=\""+esc(p.default!=null?p.default:"")+"\">";
     }).join(""):"")+
     "<div style='margin:14px 0'><button class='btn primary' id=wr-dry>"+esc(t("演练（只读）"))+"</button> "+
     (w.status==="active"?"<button class='btn danger' id=wr-full>"+esc(t("全量运行"))+"</button>":"")+
     " <span id=wr-state class=meta></span></div><div class=test-out id=wr-out></div></div>";
    document.body.appendChild(d);
    d.querySelector("#wr-close").onclick=function(){d.remove()};
    async function run(mode){
      var params={};
      d.querySelectorAll("[data-pk]").forEach(function(i){params[i.dataset.pk]=i.value});
      var out=d.querySelector("#wr-out");
      var watch=confirmWatch(out,"workflow-"+w.id);
      try{
        var rec=await api("POST","/api/workflows/"+w.id+"/run",{params:params,mode:mode});
        watch.stop();
        if(rec.error){out.textContent=rec.error;return}
        d.querySelector("#wr-state").textContent="run "+rec.run_id+" · "+rec.status;
        out.innerHTML=(rec.steps||[]).map(function(st){
          var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
          var icon={ok:"✔",failed:"✘",skipped:"⏭"}[st.status]||"?";
          return "<div class='"+cls+"'>◆ "+esc(st.id)+" ["+esc(st.type||"")+"] "+icon+
            (st.duration_ms!=null?" · "+st.duration_ms+"ms":"")+"\n"+
            esc(String(st.output||"").slice(0,600))+"</div>";
        }).join("\n")+(rec.error?"\n<div class=fail>"+t("中止")+": "+esc(rec.error)+"</div>":"");
      }catch(e){watch.stop();out.textContent=t("错误")+": "+e.message}
    }
    d.querySelector("#wr-dry").onclick=function(){run("dry")};
    var f=d.querySelector("#wr-full");
    if(f)f.onclick=function(){if(confirm(t("全量运行将真实执行全部节点，继续？")))run("full")};
  }

  
  async function openHistory(id){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body><div class=drawer-head><h2>"+t("执行记录")+" · "+esc(id)+"</h2>"+
      "<button class=btn id=wh-close>"+esc(t("关闭"))+"</button></div><div id=wh-list>"+esc(t("加载中…"))+"</div></div>";
    document.body.appendChild(d);
    d.querySelector("#wh-close").onclick=function(){d.remove()};
    var runs=await api("GET","/api/workflows/"+id+"/runs?limit=30").catch(function(){return[]});
    d.querySelector("#wh-list").innerHTML=runs.length?
     "<table><tr><th>run</th><th>"+t("状态")+"</th><th>"+t("模式")+"</th><th>"+t("触发")+"</th><th>"+t("开始")+"</th><th>"+t("耗时")+"</th><th></th></tr>"+
     runs.map(function(r){
       var cls=r.status==="succeeded"?"active":(r.status==="failed"?"destructive":"candidate");
       var dur=r.finished_at&&r.started_at?Math.round((new Date(r.finished_at)-new Date(r.started_at))/1000)+"s":"—";
       return "<tr><td class=mono>"+esc(r.run_id)+"</td><td><span class='badge "+cls+"'>"+esc(r.status)+
         "</span></td><td class=mono>"+esc(r.mode)+"</td><td class=mono>"+esc(r.trigger||"")+
         "</td><td class=mono>"+esc(fmtTime(r.started_at).slice(5))+"</td><td class=mono>"+dur+
         "</td><td><button class='btn sm' data-run='"+esc(r.run_id)+"'>"+esc(t("详情"))+"</button>"+
         (r.status==="failed"?" <button class='btn sm' data-fix='"+esc(r.run_id)+"'>🔧 "+t("AI 修复")+"</button>":"")+"</td></tr>";
     }).join("")+"</table>":"<div class=empty>"+esc(t("(无运行记录)"))+"</div>";
    d.querySelectorAll("[data-fix]").forEach(function(b){
      b.onclick=async function(){
        if(!confirm(t("让 AI 分析失败原因并修复失败的 script 节点？修复会自动写回工作流。")))return;
        b.disabled=true;b.textContent="⏳";
        var res=await api("POST","/api/workflows/"+id+"/fix",{run_id:b.dataset.fix,apply:true})
          .catch(function(e){return{ok:false,error:e.message}});
        if(res.ok&&res.applied){
          toast(t("已应用修复")+": "+String(res.explanation||"").slice(0,80));
          d.remove();openHistory(id);
        }else if(res.ok&&res.message){
          toast(res.message);b.disabled=false;b.textContent="🔧 "+t("AI 修复");
        }else{
          toast((res.error||t("修复失败")).slice(0,140));b.disabled=false;b.textContent="🔧 "+t("AI 修复");
        }
      };
    });
    d.querySelectorAll("[data-run]").forEach(function(b){
      b.onclick=async function(){
        var det=await api("GET","/api/runs/"+b.dataset.run);
        d.querySelector("#wh-list").innerHTML="<div class=test-out>"+(det.steps_json||[]).map(function(st){
          var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
          return "<div class='"+cls+"'>◆ "+esc(st.id)+" "+esc(st.type||"")+"\n"+
            esc(String(st.output||"").slice(0,500))+"</div>";
        }).join("\n")+(det.error?"\n<div class=fail>"+t("中止")+": "+esc(det.error)+"</div>":"")+"</div>";
      };
    });
  }

  function openExport() {
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:640px'>"+
     "<div class=drawer-head><h2>"+t("导出工作流")+"</h2>"+
     "<button class=btn id=wfe-close>"+t("关闭")+"</button></div>"+
     "<div class=meta>"+t("勾选要导出的流程（全选即全量导出），生成一个含全部节点定义的 JSON 文件。")+"</div>"+
     "<div class=actions style='margin:10px 0'>"+
     "<button class='btn sm' id=wfe-all>"+t("全选")+"</button>"+
     "<button class='btn sm' id=wfe-none>"+t("全不选")+"</button></div>"+
     "<div id=wfe-list>"+t("加载中…")+"</div>"+
     "<div class=actions style='margin-top:14px'>"+
     "<button class='btn primary' id=wfe-go>"+t("导出所选")+"</button>"+
     "<span class=meta id=wfe-out style='margin-left:10px'></span></div></div>";
    document.body.appendChild(w);
    w.querySelector("#wfe-close").onclick=function(){w.remove()};
    var items=[];
    function rows(){
      return items.map(function(x){
        return "<label class=item style='display:flex;gap:8px;align-items:center;padding:6px 10px;margin:4px 0'>"+
         "<input type=checkbox data-x='"+esc(x.id)+"' checked> <b>"+esc(x.description||x.id)+"</b>"+
         " <span class=meta>"+esc(x.id)+" · "+esc(x.status||"")+"</span></label>";
      }).join("");
    }
    api("GET","/api/workflows").then(function(list){
      items=list||[];
      w.querySelector("#wfe-list").innerHTML=items.length?rows():
        "<div class=empty>"+t("(还没有工作流)")+"</div>";
    }).catch(function(e){
      w.querySelector("#wfe-list").innerHTML="<div class=warn-box>"+esc(e.message)+"</div>";
    });
    function setAll(on){
      w.querySelectorAll("#wfe-list [data-x]").forEach(function(c){c.checked=on});
    }
    w.querySelector("#wfe-all").onclick=function(){setAll(true)};
    w.querySelector("#wfe-none").onclick=function(){setAll(false)};
    w.querySelector("#wfe-go").onclick=async function(){
      var ids=[];
      w.querySelectorAll("#wfe-list [data-x]").forEach(function(c){if(c.checked)ids.push(c.dataset.x)});
      if(!ids.length){toast(t("请至少勾选一条"),true);return}
      var out=w.querySelector("#wfe-out");
      out.textContent=t("导出中…");
      try{
        var d=await api("POST","/api/workflows/export",{ids:ids});
        var blob=new Blob([JSON.stringify(d,null,2)],{type:"application/json"});
        var a=document.createElement("a");
        a.href=URL.createObjectURL(blob);
        a.download="my-jarvis-workflows-"+new Date().toISOString().slice(0,10)+".json";
        document.body.appendChild(a);a.click();a.remove();
        URL.revokeObjectURL(a.href);
        out.textContent="";
        toast(t("已导出 ")+d.workflows.length+t(" 条"));
      }catch(e){out.textContent="";toast(e.message,true)}
    };
  }

  async function onImportFile() {
    var inp=el.querySelector("#wf-import-file");
    var f=inp.files[0];
    inp.value="";
    if(!f)return;
    var d;
    try{d=JSON.parse(await f.text())}
    catch(e){toast(t("文件不是合法 JSON"),true);return}
    if(!d||d.format!=="jarvis-workflows"||!Array.isArray(d.workflows)){
      toast(t("文件不是工作流导出包（format 不符）"),true);return}
    if(!d.workflows.length){toast(t("导出包里没有工作流"),true);return}
    var existing={};
    try{
      (await api("GET","/api/workflows")||[]).forEach(function(x){existing[x.id]=true});
    }catch(e){}
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:680px'>"+
     "<div class=drawer-head><h2>"+t("导入工作流")+"</h2>"+
     "<button class=btn id=wfi-close>"+t("关闭")+"</button></div>"+
     "<div class=meta>"+t("共 ")+d.workflows.length+t(" 条 · 导出于 ")+
     esc(String(d.exported_at||"").slice(0,16).replace("T"," "))+"</div>"+
     "<div id=wfi-list style='margin:10px 0'>"+d.workflows.map(function(x){
       var dup=existing[x.id];
       return "<div class=item style='padding:6px 10px;margin:4px 0'>"+
        "<b>"+esc(x.description||x.id)+"</b> <span class=meta>"+esc(x.id)+
        " · "+esc((x.nodes||[]).length)+t(" 节点")+"</span>"+
        (dup?" <span class='badge disabled'>"+t("已存在")+"</span>":
             " <span class='badge active'>"+t("新建")+"</span>")+"</div>";
     }).join("")+"</div>"+
     "<label>"+t("同名处理")+"</label>"+
     "<div style='margin:6px 0'>"+
     "<label style='display:inline-flex;gap:6px;margin-right:18px'><input type=radio name=wfi-mode value=skip checked> "+
     t("跳过已存在")+"</label>"+
     "<label style='display:inline-flex;gap:6px'><input type=radio name=wfi-mode value=overwrite> "+
     t("覆盖已存在")+"</label></div>"+
     "<div class=actions style='margin-top:12px'>"+
     "<button class='btn primary' id=wfi-go>"+t("开始导入")+"</button>"+
     "<span class=meta id=wfi-out style='margin-left:10px'></span></div>"+
     "<div id=wfi-result></div></div>";
    document.body.appendChild(w);
    w.querySelector("#wfi-close").onclick=function(){w.remove()};
    w.querySelector("#wfi-go").onclick=async function(){
      var mode=(w.querySelector("input[name=wfi-mode]:checked")||{}).value||"skip";
      var out=w.querySelector("#wfi-out");
      out.textContent=t("导入中…");
      try{
        var r=await api("POST","/api/workflows/import",
                        {workflows:d.workflows,mode:mode});
        out.textContent="";
        var line=t("导入完成：")+t("新建 ")+r.created.length+" · "+
          t("覆盖 ")+r.updated.length+" · "+t("跳过 ")+r.skipped.length+
          " · "+t("失败 ")+r.failed.length;
        w.querySelector("#wfi-result").innerHTML=
          "<div class=meta style='margin-top:8px'>"+esc(line)+"</div>"+
          (r.failed.length?"<div class=warn-box style='margin-top:8px'>"+
            r.failed.map(function(x){
              return "<div>"+esc(x.id||"?")+"："+esc(x.error)+"</div>";
            }).join("")+"</div>":"");
        toast(line);
        load();
        if(!r.failed.length){
          setTimeout(function(){w.remove()},1200);
        }
      }catch(e){out.textContent="";toast(e.message,true)}
    };
  }

  load();
}});
