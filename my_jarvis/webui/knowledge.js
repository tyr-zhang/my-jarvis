
"use strict";

register("knowledge", {title: t("知识库"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>'+t("知识库")+'</h1>'+
   '<button class="btn" id="kb-sync-all">↻ '+t("同步全部")+'</button>'+
   '<div class="sub">'+t("登记公开 Git 仓库，自动克隆到本机并定时更新；AI 通过内置技能与 codegraph 只读工具查询代码结构与调用关系。")+
   t("代码同步时会自动更新 codegraph 索引（首次 init -y，之后 sync -q）；未安装 CLI 时跳过并提示。")+'</div></div>'+
   '<div class=page-body>'+
   '<div class="tabs" id="kb-tabs">'+
   '<button data-t="repos" class="on">'+t("代码仓库")+'</button>'+
   '<button data-t="wiki">WIKI</button></div>'+
   '<div id="kb-tab-repos">'+
   '<div class="panel" id="kb-status">'+t("加载中…")+'</div>'+
   '<div class="panel"><h3>'+t("添加仓库")+'</h3>'+
   '<div class=form-row>'+
   '<div><label>'+t("仓库地址 (https / git)")+'</label><input type="text" id="kb-url" placeholder="https://github.com/user/repo 或 git://host/repo.git"></div>'+
   '<div><label>'+t("分支（可选）")+'</label><input type="text" id="kb-ref" placeholder="main"></div></div>'+
   '<div style="margin-top:10px"><button class="btn primary" id="kb-add">'+t("登记并克隆")+'</button></div></div>'+
   '<div id="kb-list" style="margin-top:12px"></div>'+
   '</div>'+
   '<div id="kb-tab-wiki" class="hidden">'+
   '<div class="panel kb-wiki-soon"><h3>WIKI</h3>'+
   '<p><b>'+t("功能建设中")+'</b></p>'+
   '<p class=meta>'+t("WIKI 将提供 llm-iwiki 式的语义索引与知识整理，本期尚未实现。")+'</p></div>'+
   '</div></div>';

  var statusBox=el.querySelector("#kb-status");
  var listBox=el.querySelector("#kb-list");
  var lastItems=[];
  var pollTimer=null;
  var activeTab="repos";

  function stopPolling(){if(pollTimer){clearInterval(pollTimer);pollTimer=null}}
  onViewUnmount(stopPolling);

  el.querySelectorAll("#kb-tabs button").forEach(function(b){
    b.onclick=function(){
      activeTab=b.dataset.t;
      el.querySelectorAll("#kb-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      el.querySelector("#kb-tab-repos").classList.toggle("hidden",activeTab!=="repos");
      el.querySelector("#kb-tab-wiki").classList.toggle("hidden",activeTab!=="wiki");
      el.querySelector("#kb-sync-all").classList.toggle("hidden",activeTab!=="repos");
      if(activeTab==="repos")refresh(); else stopPolling();
    };
  });

  async function loadStatus(){
    var s=await api("GET","/api/knowledge/status").catch(function(e){
      statusBox.textContent=e.message;return null});
    if(!s)return;
    statusBox.innerHTML="<b>"+t("codegraph：")+"</b> "+
      (s.codegraph_installed?t("已安装"):t("未安装"))+
      (s.codegraph_path?" <code>"+esc(s.codegraph_path)+"</code>":"")+
      " · <b>"+t("同步 cron：")+"</b> <code>"+esc(s.cron)+"</code>"+
      " · <b>"+t("下次运行：")+"</b> "+esc(s.next_run_at?fmtTime(s.next_run_at):"—")+
      " · "+t("已登记 ")+s.count+" / "+s.max_repos+t(" 个仓库")+
      (s.sync_running?" · "+t("同步中"):"");
  }

  function statusBadge(r){
    if(r.sync_state==="running")return "<span class='badge info'>"+t("同步中")+"</span>";
    if(r.status==="ready")return "<span class='badge active'>"+t("就绪")+"</span>";
    if(r.status==="error")return "<span class='badge destructive'>"+t("错误")+"</span>";
    return "<span class='badge disabled'>"+t("缺失")+"</span>";
  }

  function indexBadge(r){
    var s=r.index_state||"pending";
    if(s==="ready")return "<span class='badge active'>"+t("索引")+" "+t("已更新")+"</span>";
    if(s==="error")return "<span class='badge destructive'>"+t("索引")+" "+t("更新失败")+"</span>";
    if(s==="skipped")return "<span class='badge disabled'>"+t("索引")+" "+t("跳过")+"</span>";
    return "<span class='badge disabled'>"+t("索引")+" "+t("待更新")+"</span>";
  }

  function renderRepos(items){
    lastItems=items||[];
    listBox.innerHTML=lastItems.length?lastItems.map(function(r){
      return "<div class='panel kb-card' data-id='"+esc(r.id)+"'>"+
        "<div style='display:flex;align-items:center;gap:8px;flex-wrap:wrap'>"+
        "<b>"+esc(r.name)+"</b> "+statusBadge(r)+" "+indexBadge(r)+
        "<span class=meta><code>"+esc(r.id)+"</code></span></div>"+
        "<div class=meta style='margin-top:6px;word-break:break-all'>"+esc(r.url)+
        (r.ref?" · "+t("分支（可选）")+" "+esc(r.ref):"")+"</div>"+
        "<div class=meta style='margin-top:4px'>"+t("上次同步")+" "+
        esc(r.last_sync_at?fmtTime(r.last_sync_at):"—")+" · "+t("提交")+" "+
        esc(r.last_commit||"—")+" · "+t("文件")+" "+esc(r.file_count||0)+"</div>"+
        (r.last_error?"<div class='meta' style='color:var(--bad);margin-top:4px'>"+esc(r.last_error)+"</div>":"")+
        (r.index_error?"<div class='meta' style='color:var(--bad);margin-top:4px'>"+t("索引")+": "+esc(r.index_error)+"</div>":"")+
        "<div style='margin-top:8px;display:flex;gap:8px'>"+
        "<button class='btn sm' data-act='sync'>↻ "+t("立即同步")+"</button>"+
        "<button class='btn sm danger' data-act='del'>"+t("删除")+"</button></div></div>";
    }).join(""):"<div class=empty>"+t("(无仓库——先登记一个公开 Git 仓库)")+"</div>";
    listBox.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var card=b.closest(".kb-card"),rid=card.dataset.id;
        if(b.dataset.act==="sync"){
          b.disabled=true;
          try{await api("POST","/api/knowledge/repos/"+encodeURIComponent(rid)+"/sync");
            toast(t("同步完成"));await refresh()}
          catch(e){toast(e.message,true)}finally{b.disabled=false}
        }else{
          var r=lastItems.find(function(x){return x.id===rid});
          if(!confirm(t("确认删除仓库 ")+(r?r.name:rid)+t("？本地克隆将一并删除。")))return;
          try{await api("DELETE","/api/knowledge/repos/"+encodeURIComponent(rid));
            await refresh()}catch(e){toast(e.message,true)}
        }
      };
    });
    if(activeTab==="repos" && lastItems.some(function(r){return r.sync_state==="running"})){
      if(!pollTimer)pollTimer=setInterval(refresh,6000);
    }else stopPolling();
  }

  async function refresh(){
    if(activeTab!=="repos"){stopPolling();return}
    await loadStatus();
    var d=await api("GET","/api/knowledge/repos").catch(function(){return{items:[]}});
    renderRepos(d.items||[]);
  }

  el.querySelector("#kb-add").onclick=async function(){
    var btn=this;
    var url=el.querySelector("#kb-url").value.trim();
    var ref=el.querySelector("#kb-ref").value.trim();
    if(!url){toast(t("请填仓库地址"),true);return}
    btn.disabled=true;btn.textContent=t("登记并克隆")+"…";
    try{
      await api("POST","/api/knowledge/repos",{url:url,ref:ref});
      el.querySelector("#kb-url").value="";
      el.querySelector("#kb-ref").value="";
      toast(t("已登记，正在克隆"));
      await refresh();
    }catch(e){toast(e.message,true)}finally{btn.disabled=false;btn.textContent=t("登记并克隆")}
  };
  el.querySelector("#kb-sync-all").onclick=async function(){
    var btn=this;btn.disabled=true;
    try{var r=await api("POST","/api/knowledge/sync");toast(r.summary||t("同步完成"));await refresh()}
    catch(e){toast(e.message,true)}finally{btn.disabled=false}
  };

  await refresh();
}});
