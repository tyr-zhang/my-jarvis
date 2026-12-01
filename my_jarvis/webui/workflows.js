/* workflows.js — 工作流：流程定义（节点+连线）编排、运行、历史 */
"use strict";

var WF_SKILLS=[];
var WF_SHORTCUTS=[];
var WF_CONNECTORS=[];

register("workflows",{title:"工作流",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>工作流</h1>'+
   '<button class="btn primary" id="wf-new">新建流程</button>'+
   '<button class="btn" id="wf-nl">自然语言创建</button>'+
   '<div class="sub">流程式编排（JBPM 风格）：节点 = 脚本 / LLM 推理 / 技能 / 快捷指令 / 连接器 / 人工任务 / 排他网关 / 并行网关；连线决定流转。可用<b>流程图</b>直观维护，也可用一句话让 AI 生成草稿。保存后可在对话中命中执行，或由定时任务触发。</div></div>'+
   '<div class=page-body>' +
   '<div class="tabs" id="wf-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">已启用</button>'+
   '<button data-f="candidate">草稿</button><button data-f="disabled">已禁用</button></div>'+
   '<div id="wf-list"></div>' + '</div>';

  WF_SKILLS=await api("GET","/api/skills").catch(function(){return[]});
  WF_SHORTCUTS=await api("GET","/api/shortcuts").catch(function(){return[]});
  WF_CONNECTORS=await api("GET","/api/connectors").catch(function(){return[]});
  var filter="all";
  el.querySelectorAll("#wf-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#wf-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});load();};
  });
  el.querySelector("#wf-new").onclick=function(){openEditor(null)};
  el.querySelector("#wf-nl").onclick=openNL;

  async function load(){
    var wfs=await api("GET","/api/workflows").catch(function(){return[]});
    var rows=filter==="all"?wfs:wfs.filter(function(w){return w.status===filter});
    el.querySelector("#wf-list").innerHTML=rows.length?rows.map(card).join(""):
      "<div class=empty>(无流程——点「新建流程」开始编排)</div>";
    bind();
  }

  function nodeLabel(n){
    var t=n.type||"?";
    if(t==="script")return "脚本";
    if(t==="llm")return "LLM";
    if(t==="skill")return "技能:"+esc(n.skill||"?");
    if(t==="human")return "人工";
    if(t==="exclusive")return "排他网关";
    if(t==="parallel")return "并行";
    return t;
  }
  function card(w){
    var strip=(w.nodes||[]).filter(function(n){
      return ["script","llm","skill","human","exclusive","parallel"].indexOf(n.type)>=0;
    }).slice(0,8).map(function(n){
      return "<span class='n'>"+esc(n.id)+"·"+nodeLabel(n)+"</span>";
    }).join("<span class=arr>→</span>");
    return "<div class=item data-id='"+esc(w.id)+"'>"+
     "<b>"+esc(w.id)+"</b> <span class='badge "+esc(w.status)+"'>"+esc(w.status)+"</span>"+
     " <span class=meta>v"+(w.version||1)+" · "+(w.nodes||[]).length+" 节点 · 失败策略 "+
     esc(w.on_failure)+((w.on||{}).schedule?" · 定时 "+esc(w.on.schedule):"")+"</span><br>"+
     esc(w.description)+
     "<div class=flow-strip>"+(strip||"<span class=meta>(空流程)</span>")+"</div>"+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>流程图编排</button>"+
     "<button class='btn sm' data-act=run>运行</button>"+
     "<button class='btn sm' data-act=history>历史</button>"+
     (w.status!=="active"?"<button class='btn sm primary' data-act=promote>启用</button>":
       "<button class='btn sm danger' data-act=disable>禁用</button>")+
     (w.source==="user"?"<button class='btn sm danger' data-act=del>删除</button>":"")+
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
            await api("POST","/api/scripts/"+id+"/status",{status:"active"});toast("已启用");load()}
          else if(act==="disable"){
            await api("POST","/api/scripts/"+id+"/status",{status:"disabled"});toast("已禁用");load()}
          else if(act==="del"){if(!confirm("删除流程 "+id+"？"))return;
            await api("DELETE","/api/workflows/"+id);toast("已删除");load()}
        }catch(e){toast(e.message,true)}
      };
    });
  }

  /* ══ 自然语言创建 ══ */
  function openNL(){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:660px'>"+
     "<div class=drawer-head><h2>自然语言创建流程</h2>"+
     "<button class=btn id=nl-close>关闭</button><button class='btn primary' id=nl-go>生成草稿</button></div>"+
     "<label>描述你想要的流程（越具体越好：做什么、何时确认、用哪些技能/命令）</label>"+
     "<textarea id=nl-prompt rows=7 placeholder='例：每天检查磁盘空间，若使用率超过 85% 先让我确认，再清理下载目录中 30 天前的安装包，最后生成一份简报'></textarea>"+
     "<div class=meta style='margin-top:8px'>生成的是草稿流程（不执行），会直接打开流程图编排器供你调整。</div>"+
     "<div class=test-out id=nl-out style='display:none'></div></div>";
    document.body.appendChild(d);
    d.querySelector("#nl-close").onclick=function(){d.remove()};
    d.querySelector("#nl-go").onclick=async function(){
      var out=d.querySelector("#nl-out");out.style.display="block";
      out.textContent="生成中…（模型规划节点与连线）";
      try{
        var r=await api("POST","/api/workflows/draft-from-nl",
          {prompt:d.querySelector("#nl-prompt").value.trim()});
        out.textContent="✔ 已生成草稿，正在打开流程图编排器…";
        d.remove();
        openFlowEditor({id:null,description:r.draft.description,
          trigger_examples:r.draft.trigger_examples||[],
          params:r.draft.params||{},nodes:r.draft.nodes,
          start:r.draft.start||"start",on:r.draft.on||{},
          on_failure:r.draft.on_failure||"abort",status:"candidate"},
          function(){load();});
      }catch(e){out.textContent="✘ "+e.message}
    };
  }

  /* ══ 可视化编排 ══ */
  function openEditor(w){
    openFlowEditor(w, function(){load();});
  }

  /* 运行 */
  function openRun(w){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>运行 · "+esc(w.id)+"</h2><span class='badge "+esc(w.status)+"'>"+
     esc(w.status)+"</span><button class=btn id=wr-close>关闭</button></div>"+
     (Object.keys(w.params||{}).length?Object.keys(w.params).map(function(k){
       var p=w.params[k];
       return "<label>"+esc(k)+(p.description?" · "+esc(p.description):"")+"</label>"+
         "<input type=text data-pk='"+esc(k)+"' value=\""+esc(p.default!=null?p.default:"")+"\">";
     }).join(""):"")+
     "<div style='margin:14px 0'><button class='btn primary' id=wr-dry>演练（只读）</button> "+
     (w.status==="active"?"<button class='btn danger' id=wr-full>全量运行</button>":"")+
     " <span id=wr-state class=meta></span></div><div class=test-out id=wr-out></div></div>";
    document.body.appendChild(d);
    d.querySelector("#wr-close").onclick=function(){d.remove()};
    async function run(mode){
      var params={};
      d.querySelectorAll("[data-pk]").forEach(function(i){params[i.dataset.pk]=i.value});
      var out=d.querySelector("#wr-out");
      // 命中 human / shortcut / connector 确认闸门时请求会挂起等批准：
      // 就地轮询确认队列（session= workflow-<id>），把批准/拒绝按钮渲染在这里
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
        }).join("\n")+(rec.error?"\n<div class=fail>中止: "+esc(rec.error)+"</div>":"");
      }catch(e){watch.stop();out.textContent="错误: "+e.message}
    }
    d.querySelector("#wr-dry").onclick=function(){run("dry")};
    var f=d.querySelector("#wr-full");
    if(f)f.onclick=function(){if(confirm("全量运行将真实执行全部节点，继续？"))run("full")};
  }

  /* 历史 */
  async function openHistory(id){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body><div class=drawer-head><h2>运行历史 · "+esc(id)+"</h2>"+
      "<button class=btn id=wh-close>关闭</button></div><div id=wh-list>加载中…</div></div>";
    document.body.appendChild(d);
    d.querySelector("#wh-close").onclick=function(){d.remove()};
    var runs=await api("GET","/api/workflows/"+id+"/runs?limit=30").catch(function(){return[]});
    d.querySelector("#wh-list").innerHTML=runs.length?
     "<table><tr><th>run</th><th>状态</th><th>模式</th><th>触发</th><th>开始</th><th>耗时</th><th></th></tr>"+
     runs.map(function(r){
       var cls=r.status==="succeeded"?"active":(r.status==="failed"?"destructive":"candidate");
       var dur=r.finished_at&&r.started_at?Math.round((new Date(r.finished_at)-new Date(r.started_at))/1000)+"s":"—";
       return "<tr><td class=mono>"+esc(r.run_id)+"</td><td><span class='badge "+cls+"'>"+esc(r.status)+
         "</span></td><td class=mono>"+esc(r.mode)+"</td><td class=mono>"+esc(r.trigger||"")+
         "</td><td class=mono>"+esc(fmtTime(r.started_at).slice(5))+"</td><td class=mono>"+dur+
         "</td><td><button class='btn sm' data-run='"+esc(r.run_id)+"'>详情</button></td></tr>";
     }).join("")+"</table>":"<div class=empty>(无运行记录)</div>";
    d.querySelectorAll("[data-run]").forEach(function(b){
      b.onclick=async function(){
        var det=await api("GET","/api/runs/"+b.dataset.run);
        d.querySelector("#wh-list").innerHTML="<div class=test-out>"+(det.steps_json||[]).map(function(st){
          var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
          return "<div class='"+cls+"'>◆ "+esc(st.id)+" "+esc(st.type||"")+"\n"+
            esc(String(st.output||"").slice(0,500))+"</div>";
        }).join("\n")+(det.error?"\n<div class=fail>中止: "+esc(det.error)+"</div>":"")+"</div>";
      };
    });
  }

  load();
}});
