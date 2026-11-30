/* skills.js — 技能管理：Claude Code Skill 形态（SKILL.md 方法论文档） */
"use strict";

register("skills",{title:"技能",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>技能</h1>'+
   '<button class="btn primary" id="sk-new">新建技能</button>'+
   '<button class="btn" id="sk-upload">上传技能包 (zip)</button>'+
   '<button class="btn" id="sk-market-toggle">技能市场</button>'+
   '<input type="file" id="sk-zip" accept=".zip" class="hidden">'+
   '<div class="sub">技能 = 方法论包（SKILL.md + 附件脚本/参考资料）：教 jarvis 怎么做一类事，对话中自动 use_skill 取指引执行——<b>灵活适应情境</b>；要<b>固化精确重放</b>请用工作流。</div></div>'+
   '<div id="sk-market" class="panel hidden"><h3>技能市场</h3>'+
   '<div id="sk-market-sources">加载中…</div>'+
   '<div id="sk-market-list" style="margin-top:10px"></div></div>'+
   '<div class="tabs" id="sk-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">启用</button>'+
   '<button data-f="disabled">禁用</button></div>'+
   '<div id="sk-list"></div>';

  var filter="all";
  el.querySelectorAll("#sk-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#sk-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      load();};
  });
  el.querySelector("#sk-new").onclick=function(){openEditor(null)};
  el.querySelector("#sk-market-toggle").onclick=function(){
    var m=el.querySelector("#sk-market");
    m.classList.toggle("hidden");
    if(!m.classList.contains("hidden"))loadMarket();};
  el.querySelector("#sk-upload").onclick=function(){el.querySelector("#sk-zip").click()};
  el.querySelector("#sk-zip").onchange=async function(){
    var f=this.files[0];this.value="";
    if(!f)return;
    var fd=new FormData();fd.append("file",f);
    try{
      var r=await fetch("/api/skills/upload",{method:"POST",
        headers:{"X-Jarvis-Token":TOKEN},body:fd});
      var d=await r.json();
      if(!r.ok)throw new Error(d.detail||r.status);
      toast("已安装技能包: "+d.name+(d.files.length?"（"+d.files.length+" 个附件）":""));
      load();
    }catch(e){toast("上传失败: "+e.message,true)}
  };

  async function loadMarket(){
    try{
      var d=await api("GET","/api/market");
      var srcs=d.sources.map(function(x){
        return "<span class='badge "+(x.enabled?"active":"disabled")+"'>"+esc(x.name)+"</span> "+
          "<span class=meta>"+esc(x.type)+(x.url?" · "+esc(x.url.slice(0,50)):"")+"</span> "+
          (x.type==="git"?"<button class='btn sm' data-refresh='"+esc(x.name)+"'>刷新</button>":"");
      }).join("<br>");
      el.querySelector("#sk-market-sources").innerHTML=srcs;
      el.querySelectorAll("[data-refresh]").forEach(function(b){
        b.onclick=async function(){
          b.textContent="同步中…";b.disabled=true;
          try{var r=await api("POST","/api/market/refresh",{source:b.dataset.refresh});
            toast(r.detail||(r.ok?"已同步":"失败"),!r.ok)}
          catch(e){toast(e.message,true)}
          b.textContent="刷新";b.disabled=false;loadMarket();
        };
      });
      el.querySelector("#sk-market-list").innerHTML=d.skills.length?d.skills.map(function(k){
        return "<div class=item><b>"+esc(k.name)+"</b>"+
          (k.installed?" <span class='badge active'>已安装</span>":"")+
          " <span class=meta>"+esc(k.source)+(k.files.length?" · "+k.files.length+" 附件":"")+"</span><br>"+
          esc(k.description)+
          "<div class=actions>"+
          (k.installed?
            "<button class='btn sm' data-mup='"+esc(k.name)+"'>更新</button>"+
            "<button class='btn sm danger' data-mun='"+esc(k.name)+"'>卸载</button>":
            "<button class='btn sm primary' data-minst='"+esc(k.name)+"' data-msrc='"+esc(k.source)+"'>安装</button>")+
          "</div></div>";
      }).join(""):"<div class=empty>(市场源为空——git 源需先「刷新」同步，或在配置页添加市场)</div>";
      el.querySelectorAll("[data-minst]").forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/market/install",{name:b.dataset.minst,source:b.dataset.msrc});
            toast("已安装 "+b.dataset.minst);loadMarket();load()}
          catch(e){toast(e.message,true)}
        };
      });
      el.querySelectorAll("[data-mup]").forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/market/update",{name:b.dataset.mup});
            toast("已更新 "+b.dataset.mup);loadMarket()}
          catch(e){toast(e.message,true)}
        };
      });
      el.querySelectorAll("[data-mun]").forEach(function(b){
        b.onclick=async function(){
          if(!confirm("卸载技能 "+b.dataset.mun+"？"))return;
          try{await api("DELETE","/api/skills/"+b.dataset.mun);toast("已卸载");loadMarket();load()}
          catch(e){toast(e.message,true)}
        };
      });
    }catch(e){el.querySelector("#sk-market-sources").textContent="市场加载失败: "+e.message}
  }

  async function load(){
    var skills=await api("GET","/api/skills").catch(function(){return[]});
    var rows=filter==="all"?skills:skills.filter(function(s){return s.status===filter});
    el.querySelector("#sk-list").innerHTML=rows.length?rows.map(card).join(""):"<div class=empty>(无——点「新建技能」写下你的第一份方法论)</div>";
    bind();
  }

  function card(s){
    return "<div class=item data-name='"+esc(s.name)+"'>"+
     "<b>"+esc(s.name)+"</b> <span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     " <span class=badge readonly>技能·文档</span> <span class=meta>"+esc(s.source)+" · 正文 "+s.body_len+" 字"+(s.files.length?" · 附件 "+s.files.length:"")+"</span><br>"+
     esc(s.description)+
     (s.triggers&&s.triggers.length?"<div class=meta>触发: "+esc(s.triggers.join("、"))+"</div>":"")+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>编辑</button>"+
     (s.status!=="active"?"<button class='btn sm primary' data-act=enable>启用</button>":
       "<button class='btn sm danger' data-act=disable>禁用</button>")+
     (s.source==="user"?"<button class='btn sm danger' data-act=del>删除</button>":"")+
     "</div></div>";
  }

  function bind(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var name=b.closest(".item").dataset.name,act=b.dataset.act;
        try{
          if(act==="edit"){var s=await api("GET","/api/skills/"+name);openEditor(s)}
          else if(act==="enable"||act==="disable"){
            await api("POST","/api/skills/"+name+"/status",{status:act==="enable"?"active":"disabled"});
            toast("已"+(act==="enable"?"启用":"禁用"));load()}
          else if(act==="del"){if(!confirm("删除技能 "+name+"？"))return;
            await api("DELETE","/api/skills/"+name);toast("已删除");load()}
        }catch(e){toast(e.message,true)}
      };
    });
  }

  function openEditor(s){
    var isNew=!s;
    s=s||{name:"",description:"",triggers:[],status:"active",body:""};
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:860px'>"+
     "<div class=drawer-head><h2>"+(isNew?"新建技能":"编辑 · "+esc(s.name))+"</h2>"+
     "<span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     "<button class='btn' id=dk-close>关闭</button><button class='btn primary' id=dk-save>保存</button></div>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:0 0 8px'>技能包附件（脚本/参考资料，正文可引用，agent 可 cat）</h3>"+
     "<div id=dk-files style='margin-bottom:8px'>"+((s.files||[]).map(function(f){
       return "<div class=item style='padding:6px 12px'><span class=mono>"+esc(f)+"</span> "+
         "<button class='btn sm danger' data-fdel='"+esc(f)+"'>删除</button></div>";
     }).join("")||"<div class=empty style='padding:4px 0'>(无附件)</div>")+"</div>"+
     "<input type=file id=dk-file multiple style='margin-bottom:6px'>"+
     "<div class=meta style='margin-bottom:10px'>上传的文件进入技能包；SKILL.md 里可写「见附件 xxx」。</div>"+
     "<label>技能名（小写字母/数字/连字符，agent 用它调用 use_skill）</label>"+
     "<input type=text id=dk-name value=\""+esc(s.name)+"\" "+(isNew?"":"disabled")+
     (s.files&&s.files.length?"<div class=meta style='margin:4px 0 0'>附件: "+esc(s.files.join("、"))+"（正文可引用，agent 可 cat）</div>":"")+
     "<label>一句话描述（何时使用——这是 agent 命中匹配的依据）</label>"+
     "<input type=text id=dk-desc value=\""+esc(s.description)+"\">"+
     "<label>触发说法（每行一条，可选）</label><textarea id=dk-trig rows=2>"+esc((s.triggers||[]).join("\n"))+"</textarea>"+
     "<label>正文（markdown 方法论：步骤、注意事项、参数约定。可写 {{示例}} 引用附件）</label>"+
     "<textarea id=dk-body rows=18 style='font-family:var(--mono);font-size:12.5px'>"+esc(s.body||"")+"</textarea>"+
     "<div class=meta style='margin-top:8px'>保存后 agent 对话立即生效（系统提示词注入清单）。技能教方法；需要免确认精确重放请编排成工作流。</div></div>";
    document.body.appendChild(w);
    w.querySelector("#dk-close").onclick=function(){w.remove()};
    // 附件管理
    w.querySelectorAll("[data-fdel]").forEach(function(b){
      b.onclick=async function(){
        if(!confirm("删除附件 "+b.dataset.fdel+"？"))return;
        try{await api("DELETE","/api/skills/"+(s.name||w.querySelector("#dk-name").value.trim())+"/files",
          {path:b.dataset.fdel});toast("已删除附件");w.remove();load()}
        catch(e){toast(e.message,true)}
      };
    });
    w.querySelector("#dk-file").onchange=async function(){
      var name=s.name||w.querySelector("#dk-name").value.trim();
      if(!name){toast("先填技能名",true);return}
      for(var i=0;i<this.files.length;i++){
        var fd=new FormData();fd.append("file",this.files[i]);
        try{
          var r=await fetch("/api/skills/"+name+"/files",{method:"POST",
            headers:{"X-Jarvis-Token":TOKEN},body:fd});
          var d=await r.json();
          if(!r.ok)throw new Error(d.detail||r.status);
        }catch(e){toast("附件上传失败: "+e.message,true)}
      }
      this.value="";toast("附件已上传");w.remove();load();
    };

    w.querySelector("#dk-save").onclick=async function(){
      var body={name:w.querySelector("#dk-name").value.trim(),
        description:w.querySelector("#dk-desc").value.trim(),
        triggers:w.querySelector("#dk-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean),
        status:s.status||"active",
        body:w.querySelector("#dk-body").value};
      try{
        if(isNew){await api("POST","/api/skills",body);toast("技能已创建")}
        else{body.name=s.name;await api("PUT","/api/skills/"+s.name,body);toast("已保存")}
        w.remove();load();
      }catch(e){toast(e.message,true)}
    };
  }

  load();
}});
