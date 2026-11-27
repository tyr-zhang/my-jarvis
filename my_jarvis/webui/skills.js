/* skills.js — 技能管理：Claude Code Skill 形态（SKILL.md 方法论文档） */
"use strict";

register("skills",{title:"技能",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>技能</h1>'+
   '<button class="btn primary" id="sk-new">新建技能</button>'+
   '<div class="sub">方法论文档（SKILL.md）：教 jarvis 怎么做一类事。对话中相关任务会自动 use_skill 取指引后执行——<b>灵活适应情境</b>；要<b>固化精确重放</b>请用工作流。</div></div>'+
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
