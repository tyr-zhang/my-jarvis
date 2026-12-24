
"use strict";

var WS_STATE = {
  current: localStorage.getItem("jarvis-ws") || null,
  list: [], filter: "all", assetItems: [], assetDrawer: null, assetDrawerEl: null, assetWorkspace: ""
};

function fmtTok(n){
  if(n>=10000)return Math.round(n/1000)+"k";
  if(n>=1000)return (n/1000).toFixed(1)+"k";
  return String(n);
}

register("workspaces",{title:t("工作区"),full:true,render:async function(el){
  el.innerHTML=
   '<div class="page-head">'+
   '<h1>'+t("工作区")+'</h1>'+
   '<button class="btn primary" id="ws-new">'+t("新建会话")+'</button>'+
   '<button class="btn" id="ws-new-proj">'+t("新建项目")+'</button>'+
   '<div class="spacer"></div>'+
   '<div class="tabs" id="ws-tabs" style="border:none;margin:0">'+
   '<button data-f="all" class="on">'+t("全部")+'</button><button data-f="ephemeral">'+t("临时会话")+'</button>'+
   '<button data-f="project">'+t("项目")+'</button></div></div>'+
   '<div class="page-body fill"><div class="ws-layout">'+
   '<div class="ws-side"><div class="ws-list" id="ws-list"></div></div>'+
   '<div class="ws-main"><div class="ws-head" id="ws-head"></div>'+
   '<div id="chat-log"></div>'+
   '<form class="chat-form" id="chat-form"><input id="chat-inp" placeholder="'+t("对 jarvis 说点什么…")+'" autocomplete="off">'+
   '<button class="btn primary">SEND</button></form></div></div></div>';

  el.querySelectorAll("#ws-tabs button").forEach(function(b){
    b.onclick=function(){WS_STATE.filter=b.dataset.f;
      el.querySelectorAll("#ws-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      loadList();};
  });
  el.querySelector("#ws-new").onclick=function(){openCreate("ephemeral")};
  el.querySelector("#ws-new-proj").onclick=function(){openCreate("project")};

  var log=el.querySelector("#chat-log");
  function add(cls,text){
    var d=document.createElement("div");d.className="msg "+cls;d.textContent=text;
    log.appendChild(d);log.scrollTop=1e9;return d;
  }

  connectWS(function(o){
    if(o.session_id && WS_STATE.current && o.session_id!==WS_STATE.current)return;
    if(o.session_id){WS_STATE.current=o.session_id;localStorage.setItem("jarvis-ws",o.session_id)}
    if(o.type==="confirm_request"){
      var c=o.confirm;
      var d=add("confirm","["+t("需要确认 ")+c.risk_level+"] "+c.summary);
      var opts=[[t("批准"),"approve"],[t("本次会话允许"),"approve_session"],
                [t("本次运行允许"),"approve_run"],[t("始终允许"),"approve_always"],[t("拒绝"),"reject"]];
      opts.forEach(function(pair){
        var b=document.createElement("button");
        b.textContent=pair[0];
        if(pair[1]==="reject")b.className="no";
        b.onclick=function(){
          api("POST","/api/confirm",{action_id:c.action_id,decision:pair[1]})
            .catch(function(e){toast(e.message,true)});
          d.textContent="["+t("已")+(pair[1]==="reject"?t("拒绝"):t("批准"))+"] "+c.summary};
        d.appendChild(b);
      });
    } else if(o.type==="asset_candidate"){
      if(o.candidate){toast(t("识别到候选知识，请在工作区「沉淀」中查看"));loadAssetCandidates()}
    } else if(o.type==="error"){add("confirm",o.text||"")}
    else if(o.type==="debug"){add("debug",o.text||"")}
    else if(o.text){add("jarvis",o.text);loadList()}
  });

  el.querySelector("#chat-form").onsubmit=function(e){
    e.preventDefault();
    var inp=el.querySelector("#chat-inp"),txt=inp.value;if(!txt)return;
    if(!WS_STATE.current){toast(t("先选择或新建一个工作区"),true);return}
    add("user",txt);inp.value="";
    if(!sendWS({entrance:"web",text:txt,workspace_id:WS_STATE.current})){
      api("POST","/api/chat",{text:txt,workspace_id:WS_STATE.current})
        .then(function(d){add("jarvis",d.reply)}).catch(function(e){add("confirm",t("发送失败: ")+e.message)});
    }
  };

  async function loadList(){
    var items=await api("GET","/api/workspaces"+
      (WS_STATE.filter==="all"?"":"?type="+WS_STATE.filter)).catch(function(){return[]});
    WS_STATE.list=items;
    if(!WS_STATE.current && items.length){WS_STATE.current=items[0].id;
      localStorage.setItem("jarvis-ws",WS_STATE.current)}
    el.querySelector("#ws-list").innerHTML=items.length?items.map(function(w){
      var badge=w.type==="project"?
        "<span class='badge info'>"+t("项目")+"</span>":"<span class='badge disabled'>"+t("临时")+"</span>";
      var ctx=(w.context&&w.context.tokens)?t("上下文 ")+"≈"+fmtTok(w.context.tokens)+" tok · ":"";
      return "<div class='ws-item "+(w.id===WS_STATE.current?"on":"")+"' data-id='"+esc(w.id)+"'>"+
        "<div class='nm'>"+esc(w.name)+"</div>"+
        "<div class='mt'>"+badge+" "+w.message_count+t(" 条 · ")+ctx+fmtTime(w.last_active_at).slice(5,16)+"</div></div>";
    }).join(""):"<div class=empty>"+t("(无工作区)")+"</div>";
    el.querySelectorAll(".ws-item").forEach(function(it){
      it.onclick=function(){WS_STATE.current=it.dataset.id;
        localStorage.setItem("jarvis-ws",WS_STATE.current);loadList();renderHead()};
    });
  }

  function renderHead(){
    var w=WS_STATE.list.find(function(x){return x.id===WS_STATE.current});
    var head=el.querySelector("#ws-head");
    if(!w){head.innerHTML='<span class="meta" style="color:var(--dim)">'+t("未选择工作区")+'</span>';
      WS_STATE.assetItems=[];WS_STATE.assetWorkspace="";updateAssetButton();return}
    if(WS_STATE.assetDrawer&&WS_STATE.assetDrawer!==w.id&&WS_STATE.assetDrawerEl){
      WS_STATE.assetDrawerEl.remove();WS_STATE.assetDrawer=null;WS_STATE.assetDrawerEl=null;
    }
    head.innerHTML="<h2>"+esc(w.name)+"</h2>"+
      (w.type==="project"?"<span class='badge info'>"+t("项目")+"</span>":"<span class='badge disabled'>"+t("临时会话")+"</span>")+
      (w.workdir?"<span class='meta'><code>"+esc(w.workdir)+"</code></span>":"")+
      (w.context?"<span class='meta'"+
        (w.context.percent>=80?" style='color:var(--bad);font-weight:600'":"")+
        ">"+t("上下文 ")+"≈"+fmtTok(w.context.tokens)+" tok · "+
        w.context.percent+"%</span>":"")+
      "<div class='spacer'></div>"+
      "<button class='btn sm' id='ws-distill' title='"+t("打开候选知识侧栏")+"'>✨ "+t("沉淀")+"</button>"+
      (FEATURES.debug?"<button class='btn sm' id='ws-debug'>"+t("调试")+"</button>":"")+
      "<button class='btn sm danger' id='ws-clear'>"+t("清除上下文")+"</button>"+
      "<button class='btn sm' id='ws-compact'>"+t("压缩上下文")+"</button>"+
      "<button class='btn sm"+(w.auto_compact?" primary":"")+"' id='ws-auto' title='"+t("上下文超阈值时自动压缩（阈值可配 agent.auto_compact_tokens）")+"'>"+t("自动压缩")+(w.auto_compact?" ✓":"")+"</button>"+
      "<button class='btn sm' id='ws-edit'>"+t("设置")+"</button>"+
      "<button class='btn sm danger' id='ws-del'>"+t("删除")+"</button>";
    if(WS_STATE.assetWorkspace!==w.id){
      WS_STATE.assetWorkspace=w.id;WS_STATE.assetItems=[];
    }
    updateAssetButton();
    head.querySelector("#ws-distill").onclick=function(){openAssets(w)};
    if(FEATURES.debug)head.querySelector("#ws-debug").onclick=function(){openSessionDebug(w)};
    head.querySelector("#ws-clear").onclick=async function(){
      if(!confirm(t("清除该会话的上下文记忆？agent 将忘记之前的内容（聊天记录保留）。")))return;
      try{
        await api("POST","/api/workspaces/"+w.id+"/context/clear");
        add("debug","["+t("上下文已清除")+"]");
        toast(t("已清除"));await loadList();renderHead();
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#ws-compact").onclick=async function(){
      var b=head.querySelector("#ws-compact");b.disabled=true;
      try{
        var r=await api("POST","/api/workspaces/"+w.id+"/context/compact");
        if(r.ok===false){toast(r.error||t("压缩失败"),true);return}
        if(r.skipped){toast(t("上下文很短，无需压缩"));return}
        var memN=(r.memory_saved||[]).length;
        var memTxt=memN?t("已存记忆 ")+memN+t(" 条")+"（"+
          (r.memory_saved.map(function(m){return m.key}).join("、")).slice(0,60)+"）":"";
        add("debug","["+t("上下文已压缩 ")+fmtTok(r.before.tokens)+" → "+
          fmtTok(r.after.tokens)+" tok]"+(memTxt?" "+esc(memTxt):""));
        toast(t("已压缩 ")+fmtTok(r.before.tokens)+" → "+fmtTok(r.after.tokens)+
          " tok"+(memN?" · "+t("已存记忆 ")+memN+t(" 条"):""));
        await loadList();renderHead();
      }catch(e){toast(e.message,true)}finally{b.disabled=false}
    };
    head.querySelector("#ws-auto").onclick=async function(){
      try{
        await api("PUT","/api/workspaces/"+w.id,{auto_compact:!w.auto_compact});
        toast(w.auto_compact?t("已关闭自动压缩"):t("已开启自动压缩"));
        await loadList();renderHead();
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#ws-edit").onclick=function(){openEdit(w)};
    head.querySelector("#ws-del").onclick=async function(){
      if(!confirm(t("删除工作区 ")+w.name+t("？（对话记忆一并清除）")))return;
      try{await api("DELETE","/api/workspaces/"+w.id);
        WS_STATE.current=null;localStorage.removeItem("jarvis-ws");
        log.innerHTML="";loadList();renderHead()}catch(e){toast(e.message,true)}
    };
    log.innerHTML="";
    api("GET","/api/workspaces/"+w.id+"/history").then(function(msgs){
      if(WS_STATE.current!==w.id)return;   // 等待期间已切换工作区
      if(!msgs||!msgs.length){readyHint(w);return}
      msgs.forEach(function(m){add(m.role==="user"?"user":"jarvis",m.text)});
    }).catch(function(){readyHint(w)});
    function readyHint(w){
      add("jarvis", t("工作区「")+w.name+t("」已就绪")+
        (w.description?"\n"+w.description:"")+
        (w.type==="project"&&w.workdir?"\n"+t("工作目录: ")+w.workdir:"")+
      "\n"+t("（对话上下文按工作区隔离）"));
    }
    loadAssetCandidates();
  }

  function assetKindLabel(kind){
    return {skill:t("技能"),shortcut:t("快捷指令"),workflow:t("工作流")}[kind]||kind;
  }

  function updateAssetButton(){
    var btn=el.querySelector("#ws-distill");
    if(!btn)return;
    var count=WS_STATE.assetWorkspace===WS_STATE.current?WS_STATE.assetItems.length:0;
    btn.innerHTML="✨ "+t("沉淀")+(count?" <span class='badge info'>"+count+"</span>":"");
  }

  async function loadAssetCandidates(wid){
    wid=wid||WS_STATE.current;
    if(!wid){WS_STATE.assetItems=[];WS_STATE.assetWorkspace="";updateAssetButton();return}
    var items=await api("GET","/api/candidates?status=candidate&session_id="+encodeURIComponent(wid))
      .catch(function(e){toast(e.message,true);return[]});
    if(WS_STATE.assetWorkspace!==wid)return;
    WS_STATE.assetItems=items;
    updateAssetButton();
    if(WS_STATE.assetDrawer===wid)renderAssetCandidates();
  }

  function renderAssetCandidates(){
    var box=document.querySelector("#asset-candidates");
    if(!box)return;
    var items=WS_STATE.assetItems;
    var count=document.querySelector("#ak-count");
    if(count)count.textContent=items.length?t("共 ")+items.length+t(" 条"):"";
    box.innerHTML=items.length?items.map(function(c){
      var p=c.payload_json||{},src=c.source_json||{},v=c.validation_json||{};
      var aid=c.kind==="skill"?p.name:p.id;
      var risk=c.kind==="shortcut"?((p.script||{}).risk||""):(p.risk||"");
      var errors=(v.errors||[]).slice(0,2);
      var dry=v.dry_run?(" · "+(v.dry_run.ok?t("演练通过"):t("演练未通过"))):"";
      return "<div class='asset-card' data-cid='"+esc(c.id)+"'>"+
        "<div class='asset-card-head'><span class='badge info'>"+esc(assetKindLabel(c.kind))+"</span>"+
        (risk?"<span class='badge "+esc(risk)+"'>"+esc(risk)+"</span>":"")+
        "<span class='asset-card-title'>"+esc(c.description)+"</span>"+
        "<span class='asset-card-id'>"+esc(aid||c.id)+"</span></div>"+
        "<div class='asset-card-meta'>"+t("来源 ")+(src.message_ids||[]).length+t(" 条消息 / ")+
        (src.audit_ids||[]).length+t(" 条审计")+(src.model?" · "+esc(src.model):"")+dry+"</div>"+
        (errors.length?"<div class='asset-validation'>"+esc(errors.join("；"))+"</div>":"")+
        "<div class='asset-card-actions'>"+
        "<button class='btn sm' data-action='edit'>"+t("查看/编辑")+"</button>"+
        "<button class='btn sm' data-action='dry'>"+t("演练（只读）")+"</button>"+
        "<button class='btn sm primary' data-action='publish'>"+t("确认发布")+"</button>"+
        "<button class='btn sm danger' data-action='delete'>"+t("忽略")+"</button>"+
        "</div></div>";
    }).join(""):"<div class=empty>"+t("(还没有候选知识)")+"<br><span class=meta>"+
      t("可前往 配置 → 会话沉淀 生成，或等待 agent 在成功任务后提议。")+"<br>"+
      t("稳定偏好、常用路径与项目约定属于长期记忆，请到「记忆」页保存，不生成候选。")+"</span></div>";
    box.querySelectorAll("[data-action]").forEach(function(btn){
      btn.onclick=function(){
        var card=btn.closest(".asset-card"),cid=card.dataset.cid;
        var c=items.find(function(x){return x.id===cid});
        if(!c)return;
        if(btn.dataset.action==="edit")openAssetEditor(c);
        else if(btn.dataset.action==="dry")openAssetDry(c);
        else if(btn.dataset.action==="publish")publishAsset(c,btn);
        else dismissAsset(c);
      };
    });
  }

  function openAssets(w){
    if(WS_STATE.assetWorkspace!==w.id){
      WS_STATE.assetWorkspace=w.id;WS_STATE.assetItems=[];updateAssetButton();
    }
    WS_STATE.assetDrawer=w.id;
    var d=document.createElement("div");d.className="drawer";
    WS_STATE.assetDrawerEl=d;
    d.innerHTML="<div class=drawer-body style='max-width:720px'>"+
      "<div class=drawer-head><h2>"+t("候选知识")+" · "+esc(w.name)+"</h2>"+
      "<span class=meta id=ak-count></span>"+
      "<button class='btn' id=ak-refresh>"+t("刷新")+"</button>"+
      "<button class='btn' id=ak-close>"+t("关闭")+"</button></div>"+
      "<p class=meta>"+t("生成新候选请前往 配置 → 会话沉淀；此处只展示当前工作区已识别内容。")+"<br>"+
      t("稳定偏好、常用路径与项目约定属于长期记忆，请到「记忆」页保存，不生成候选。")+"</p>"+
      "<div id=asset-candidates class=asset-candidates></div></div>";
    document.body.appendChild(d);
    d.querySelector("#ak-close").onclick=function(){
      WS_STATE.assetDrawer=null;WS_STATE.assetDrawerEl=null;d.remove()
    };
    d.querySelector("#ak-refresh").onclick=loadAssetCandidates;
    renderAssetCandidates();
    loadAssetCandidates(w.id);
  }

  function openAssetEditor(c){
    var d=document.createElement("div");d.className="drawer";
    var src=c.source_json||{};
    d.innerHTML="<div class=drawer-body style='max-width:960px'>"+
      "<div class=drawer-head><h2>"+esc(assetKindLabel(c.kind))+" · "+t("候选草稿")+"</h2>"+
      "<button class='btn' id=ae-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=ae-save>"+t("校验并保存")+"</button></div>"+
      "<p class=meta>"+t("候选 ID ")+esc(c.id)+" · "+t("来源消息 ")+
      esc((src.message_ids||[]).join(", ")||"—")+" · "+t("审计 ")+esc((src.audit_ids||[]).join(", ")||"—")+"</p>"+
      "<label>"+t("用途描述")+"</label><input type=text id=ae-desc value=\""+esc(c.description)+"\">"+
      "<label>"+t("资产草稿 JSON")+"</label><textarea id=ae-payload rows=22 spellcheck=false></textarea>"+
      "<p class=meta>"+t("保存会重新规整并调用对应资产校验器；status 和定时触发由服务端控制。")+"</p>"+
      "<pre id=ae-result class=test-out></pre></div>";
    d.querySelector("#ae-payload").value=JSON.stringify(c.payload_json||{},null,2);
    d.querySelector("#ae-result").textContent=JSON.stringify(c.validation_json||{},null,2);
    document.body.appendChild(d);
    d.querySelector("#ae-close").onclick=function(){d.remove()};
    d.querySelector("#ae-save").onclick=async function(){
      var payload;
      try{payload=JSON.parse(d.querySelector("#ae-payload").value)}
      catch(e){toast(t("草稿 JSON 不合法"),true);return}
      var btn=d.querySelector("#ae-save");btn.disabled=true;
      try{
        var r=await api("PUT","/api/candidates/"+c.id,{
          description:d.querySelector("#ae-desc").value.trim(),payload:payload});
        c=r.candidate;d.querySelector("#ae-payload").value=JSON.stringify(c.payload_json,null,2);
        d.querySelector("#ae-result").textContent=JSON.stringify(c.validation_json,null,2);
        await loadAssetCandidates(c.created_from_session);toast(t("草稿已保存并通过校验"));
      }catch(e){d.querySelector("#ae-result").textContent=e.message;toast(e.message,true)}
      finally{btn.disabled=false}
    };
  }

  function openAssetDry(c){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:760px'>"+
      "<div class=drawer-head><h2>"+t("候选演练")+" · "+esc(c.description)+"</h2>"+
      "<button class='btn' id=adry-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=adry-run>"+t("开始演练")+"</button></div>"+
      "<p class=meta>"+t("只读 shell 可能真实执行；prompt 仅预览，其他生成脚本及写入、LLM、技能、连接器步骤均跳过。")+"</p>"+
      "<label>"+t("参数 JSON")+"</label><textarea id=adry-params rows=5>{}</textarea>"+
      "<pre id=adry-result class=test-out>"+t("尚未运行")+"</pre></div>";
    document.body.appendChild(d);
    d.querySelector("#adry-close").onclick=function(){d.remove()};
    d.querySelector("#adry-run").onclick=async function(){
      var params;
      try{params=JSON.parse(d.querySelector("#adry-params").value)}
      catch(e){toast(t("参数 JSON 不合法"),true);return}
      var btn=d.querySelector("#adry-run");btn.disabled=true;
      d.querySelector("#adry-result").textContent=t("演练中…");
      try{
        var r=await api("POST","/api/candidates/"+c.id+"/dry-run",{params:params});
        d.querySelector("#adry-result").textContent=JSON.stringify(r,null,2);
        await loadAssetCandidates(c.created_from_session);
      }catch(e){d.querySelector("#adry-result").textContent=e.message;toast(e.message,true)}
      finally{btn.disabled=false}
    };
  }

  async function publishAsset(c,btn){
    if(!confirm(t("确认发布并启用「")+c.description+t("」？同名资产不会被覆盖。")))return;
    btn.disabled=true;
    try{
      var r=await api("POST","/api/candidates/"+c.id+"/promote");
      toast(t("已发布 ")+assetKindLabel(r.kind)+" · "+r.id);
      await loadAssetCandidates(c.created_from_session);
    }catch(e){toast(e.message,true);btn.disabled=false}
  }

  async function dismissAsset(c){
    if(!confirm(t("忽略这条候选？此操作只删除草稿，不影响已发布资产。")))return;
    try{await api("DELETE","/api/candidates/"+c.id);await loadAssetCandidates(c.created_from_session);toast(t("已忽略"))}
    catch(e){toast(e.message,true)}
  }


  function openSessionDebug(w){
    var drw=document.createElement("div");drw.className="drawer";
    drw.innerHTML="<div class=drawer-body style='max-width:1200px'>"+
     "<div class=drawer-head><h2>"+t("会话调试")+" · "+esc(w.name)+"</h2>"+
     "<button class='btn' id=sd-close>"+t("关闭")+"</button>"+
     "<button class='btn' id=sd-refresh>"+t("刷新")+"</button></div>"+
     '<div class="tabs" id="sd-tabs">'+
     '<button data-t="timeline" class="on">'+t("上下文时间线")+'</button>'+
     '<button data-t="calls">'+t("原始报文")+'</button>'+
     '<button data-t="react">'+t("推理过程")+'</button></div>'+
     '<div class=meta style="color:var(--dim)">'+
       t("仅显示本会话（工作区）开启调试之后的记录；旧记录随日志轮转消失。")+'</div>'+
     '<div id="sd-body">'+t("加载中…")+'</div></div>';
    document.body.appendChild(drw);
    var tab="timeline";
    drw.querySelectorAll("#sd-tabs button").forEach(function(b){
      b.onclick=function(){tab=b.dataset.t;
        drw.querySelectorAll("#sd-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
        render()};
    });
    function render(){
      var body=drw.querySelector("#sd-body");
      body.onmouseover=null;body.onmouseout=null;body.onclick=null;body.oninput=null;
      if(tab==="timeline")debugRenderTimeline(body,WS_STATE.current);
      else if(tab==="calls")debugRenderCalls(body,WS_STATE.current);
      else debugRenderReact(body,WS_STATE.current);
    }
    drw.querySelector("#sd-close").onclick=function(){drw.remove()};
    drw.querySelector("#sd-refresh").onclick=render;
    render();
  }

  function openCreate(type){
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+(type==="project"?t("新建项目"):t("新建临时会话"))+"</h2>"+
     "<button class='btn' id=cw-close>"+t("关闭")+"</button><button class='btn primary' id=cw-save>"+t("创建")+"</button></div>"+
     "<label>"+t("名称")+"</label><input type=text id=cw-name placeholder='"+(type==="project"?t("项目名（如：网银改造）"):t("会话名"))+"'>"+
     "<label>"+t("说明（可选）")+"</label><input type=text id=cw-desc>"+
     "<label style='display:flex;gap:8px;align-items:center'><input type=checkbox id=cw-auto> "+t("自动压缩上下文")+"</label>"+
     (type==="project"?
      "<label>"+t("工作目录（文件类操作优先在此目录）")+"</label><input type=text id=cw-dir placeholder='~/Documents/project-x'>"+
      "<label>"+t("项目笔记（注入上下文）")+"</label><textarea id=cw-notes rows=5 placeholder='"+t("背景、约定、常用命令…")+"'></textarea>"+
      "<label>"+t("固定技能（逗号分隔技能名）")+"</label><input type=text id=cw-skills placeholder='pdf'>":"")+
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#cw-close").onclick=function(){w.remove()};
    w.querySelector("#cw-save").onclick=async function(){
      var body={name:w.querySelector("#cw-name").value.trim(),type:type,
        description:w.querySelector("#cw-desc").value.trim(),
        auto_compact:w.querySelector("#cw-auto").checked};
      if(type==="project"){
        body.workdir=w.querySelector("#cw-dir").value.trim();
        body.notes=w.querySelector("#cw-notes").value;
        body.pinned_skills=w.querySelector("#cw-skills").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
      }
      try{
        var d=await api("POST","/api/workspaces",body);
        WS_STATE.current=d.workspace.id;localStorage.setItem("jarvis-ws",WS_STATE.current);
        w.remove();await loadList();renderHead();toast(t("已创建"));
      }catch(e){toast(e.message,true)}
    };
  }

  function openEdit(w){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+t("工作区设置")+"</h2>"+
     "<button class='btn' id=ew-close>"+t("关闭")+"</button><button class='btn primary' id=ew-save>"+t("保存")+"</button></div>"+
     "<label>"+t("名称")+"</label><input type=text id=ew-name value=\""+esc(w.name)+"\">"+
     "<label>"+t("说明")+"</label><input type=text id=ew-desc value=\""+esc(w.description||"")+"\">"+
     "<label style='display:flex;gap:8px;align-items:center'><input type=checkbox id=ew-auto"+(w.auto_compact?" checked":"")+"> "+t("自动压缩上下文")+"</label>"+
     (w.type==="project"?
      "<label>"+t("工作目录")+"</label><input type=text id=ew-dir value=\""+esc(w.workdir||"")+"\">"+
      "<label>"+t("项目笔记")+"</label><textarea id=ew-notes rows=6>"+esc(w.notes||"")+"</textarea>"+
      "<label>"+t("固定技能（逗号分隔）")+"</label><input type=text id=ew-skills value=\""+esc((w.pinned_skills||[]).join(","))+"\">":"")+
     "</div>";
    document.body.appendChild(d);
    d.querySelector("#ew-close").onclick=function(){d.remove()};
    d.querySelector("#ew-save").onclick=async function(){
      var body={name:d.querySelector("#ew-name").value.trim(),type:w.type,
        description:d.querySelector("#ew-desc").value.trim(),
        auto_compact:d.querySelector("#ew-auto").checked};
      if(w.type==="project"){
        body.workdir=d.querySelector("#ew-dir").value.trim();
        body.notes=d.querySelector("#ew-notes").value;
        body.pinned_skills=d.querySelector("#ew-skills").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
      }
      try{await api("PUT","/api/workspaces/"+w.id,body);d.remove();
        await loadList();renderHead();toast(t("已保存"))}catch(e){toast(e.message,true)}
    };
  }

  await loadList();renderHead();
}});
