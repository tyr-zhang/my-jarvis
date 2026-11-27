/* skills.js — 技能管理：原子能力（单动作 + 参数 + 风险级） */
"use strict";

register("skills",{title:"技能",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>技能</h1>'+
   '<button class="btn primary" id="sk-new">新建技能</button>'+
   '<div class="sub">原子能力：一条命令/脚本/AppleScript + 参数 + 风险级。转正后 agent 直接调用，也是工作流的编排素材。</div></div>'+
   '<div class="tabs" id="sk-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">已转正</button>'+
   '<button data-f="candidate">候选</button><button data-f="disabled">已禁用</button></div>'+
   '<div id="sk-list"></div><div id="sk-cand-list"></div>';

  var filter="all";
  el.querySelectorAll("#sk-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#sk-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      load();};
  });
  el.querySelector("#sk-new").onclick=function(){openEditor(null)};

  async function load(){
    var skills=await api("GET","/api/skills").catch(function(){return[]});
    var cands=await api("GET","/api/candidates?status=candidate").catch(function(){return[]});
    var rows=filter==="all"?skills:skills.filter(function(s){return s.status===filter});
    el.querySelector("#sk-list").innerHTML=rows.length?rows.map(card).join(""):"<div class=empty>(无)</div>";
    var scriptCands=cands.filter(function(c){return (c.kind||"script")==="script"});
    el.querySelector("#sk-cand-list").innerHTML=(filter==="all"||filter==="candidate")&&scriptCands.length?
      '<div class="panel"><h3>单命令候选（转正为技能）</h3>'+scriptCands.map(candCard).join("")+'</div>':"";
    bind();
  }

  function card(s){
    var ex=s.exec||{};
    var isEntry=!!ex.entry;
    return "<div class=item data-id='"+esc(s.id)+"'>"+
     "<b>"+esc(s.id)+"</b> <span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     " <span class=badge readonly>技能</span> <span class=meta>"+esc(s.source)+"</span><br>"+
     esc(s.description)+
     "<div class=meta>"+(isEntry?("legacy: "+esc(ex.entry)):
       ("["+esc(ex.type||"shell")+"/"+esc(ex.risk||"write")+"] "+esc((ex.script_text||"").slice(0,60))))+
     " · 参数: "+esc(Object.keys(s.params||{}).join("、")||"无")+"</div>"+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>编排/编辑</button>"+
     "<button class='btn sm' data-act=test>试跑</button>"+
     (s.status!=="active"?"<button class='btn sm primary' data-act=promote>转正</button>":
       "<button class='btn sm danger' data-act=disable>禁用</button>")+
     (s.source==="user"?"<button class='btn sm danger' data-act=del>删除</button>":"")+
     "</div></div>";
  }
  function candCard(c){
    return "<div class=item><b>"+esc(c.description)+"</b> <span class=meta>· "+esc(c.origin_tool)+"</span>"+
     "<pre class=test-out>"+esc((c.script_text||"").slice(0,240))+"</pre>"+
     "<div class=actions><button class='btn sm primary' data-cid='"+esc(c.id)+"' data-cact=promote>转正为技能</button>"+
     "<button class='btn sm danger' data-cid='"+esc(c.id)+"' data-cact=del>丢弃</button></div></div>";
  }

  function bind(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var id=b.closest(".item").dataset.id,act=b.dataset.act;
        try{
          if(act==="edit"){var s=await api("GET","/api/skills/"+id);openEditor(s)}
          else if(act==="test"){var s2=await api("GET","/api/skills/"+id);openTest(s2)}
          else if(act==="promote"){await api("POST","/api/scripts/"+id+"/status",{status:"active"});toast("已转正");load()}
          else if(act==="disable"){await api("POST","/api/scripts/"+id+"/status",{status:"disabled"});toast("已禁用");load()}
          else if(act==="del"){if(!confirm("删除技能 "+id+"？"))return;
            await api("DELETE","/api/skills/"+id);toast("已删除");load()}
        }catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-cact]").forEach(function(b){
      b.onclick=async function(){
        try{
          if(b.dataset.cact==="promote"){var d=await api("POST","/api/candidates/"+b.dataset.cid+"/promote");
            toast("已转正: "+d.script_id)}
          else{if(!confirm("丢弃该候选？"))return;await api("DELETE","/api/candidates/"+b.dataset.cid)}
          load();
        }catch(e){toast(e.message,true)}
      };
    });
  }

  function openEditor(s){
    var isNew=!s;
    s=s||{id:null,description:"",params:{},trigger_examples:[],
      exec:{type:"shell",script_text:"",risk:"readonly"},timeout:120};
    var draft=JSON.parse(JSON.stringify(s));
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+(isNew?"新建技能":"编排 · "+esc(s.id))+"</h2>"+
     "<span class='badge "+esc(s.status||"candidate")+"'>"+esc(s.status||"candidate")+"</span>"+
     "<button class='btn' id=dk-close>关闭</button><button class='btn primary' id=dk-save>保存</button></div>"+
     "<label>用途描述（意图匹配与审核依据）</label><input type=text id=dk-desc value=\""+esc(s.description)+"\">"+
     "<label>触发说法（每行一条）</label><textarea id=dk-trig rows=2>"+esc((s.trigger_examples||[]).join("\n"))+"</textarea>"+
     "<div class=step-grid><select id=dk-type>"+["shell","applescript","jxa","browser"].map(function(t){
       return "<option"+((s.exec||{}).type===t?" selected":"")+">"+t+"</option>"}).join("")+"</select>"+
     "<select id=dk-risk>"+["readonly","write","destructive"].map(function(r){
       return "<option"+((s.exec||{}).risk===r?" selected":"")+">"+r+"</option>"}).join("")+"</select>"+
     "<input type=number id=dk-timeout value="+(s.timeout||120)+" title=超时秒></div>"+
     "<label>动作脚本文本（{{参数}} 占位注入）</label><textarea id=dk-script rows=6>"+esc((s.exec||{}).script_text||"")+"</textarea>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:18px 0 8px'>参数</h3>"+
     "<div id=dk-params></div><button class='btn sm' id=dk-addparam>+ 参数</button></div>";
    document.body.appendChild(w);
    w.querySelector("#dk-close").onclick=function(){w.remove()};

    function renderParams(){
      var box=w.querySelector("#dk-params");box.innerHTML="";
      Object.keys(draft.params||{}).forEach(function(k){
        var p=draft.params[k];
        var row=document.createElement("div");row.className="param-row";
        row.innerHTML="<input data-pk value=\""+esc(k)+"\" placeholder=参数名>"+
         "<select data-pt>"+["string","integer","number","boolean"].map(function(t){
           return "<option"+(p.type===t?" selected":"")+">"+t+"</option>"}).join("")+"</select>"+
         "<input data-pd value=\""+esc(p.default!=null?p.default:"")+"\" placeholder=默认值>"+
         "<label style='margin:0;display:flex;align-items:center;gap:4px'><input type=checkbox data-pr "+(p.required?" checked":"")+" style=width:auto>必填</label>"+
         "<input data-pdesc value=\""+esc(p.description||"")+"\" placeholder=说明>"+
         "<button data-prm>×</button>";
        row.querySelector("[data-prm]").onclick=function(){delete draft.params[k];renderParams()};
        box.appendChild(row);
      });
    }
    w.querySelector("#dk-addparam").onclick=function(){
      draft.params=draft.params||{};
      draft.params["param_"+(Object.keys(draft.params).length+1)]={type:"string"};
      renderParams()};
    renderParams();

    w.querySelector("#dk-save").onclick=async function(){
      var params={};
      w.querySelectorAll("#dk-params .param-row").forEach(function(row){
        var k=row.querySelector("[data-pk]").value.trim();
        if(!k)return;
        params[k]={type:row.querySelector("[data-pt]").value,
          default:row.querySelector("[data-pd]").value||undefined,
          required:row.querySelector("[data-pr]").checked,
          description:row.querySelector("[data-pdesc]").value};
      });
      var body={description:w.querySelector("#dk-desc").value.trim(),
        trigger_examples:w.querySelector("#dk-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean),
        params:params,timeout:parseInt(w.querySelector("#dk-timeout").value||120),
        exec:{type:w.querySelector("#dk-type").value,
          script_text:w.querySelector("#dk-script").value,
          risk:w.querySelector("#dk-risk").value}};
      try{
        if(isNew){var d=await api("POST","/api/skills",body);toast("已创建候选技能: "+d.id)}
        else{await api("PUT","/api/skills/"+s.id,body);toast("已保存")}
        w.remove();load();
      }catch(e){toast(e.message,true)}
    };
  }

  function openTest(s){
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>试跑 · "+esc(s.id)+"</h2><span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     "<button class='btn' id=tk-close>关闭</button></div>"+
     (Object.keys(s.params||{}).length?Object.keys(s.params).map(function(k){
       var p=s.params[k];
       return "<label>"+esc(k)+(p.description?" · "+esc(p.description):"")+"</label>"+
         "<input type=text data-pk='"+esc(k)+"' value=\""+esc(p.default!=null?p.default:"")+"\">"}).join(""):"")+
     "<div style='margin:14px 0'><button class='btn primary' id=tk-dry>演练试跑</button> "+
     (s.status==="active"?"<button class='btn danger' id=tk-full>全量执行</button>":"")+
     " <span id=tk-state class=meta></span></div><div class=test-out id=tk-out></div></div>";
    document.body.appendChild(w);
    w.querySelector("#tk-close").onclick=function(){w.remove()};
    async function run(mode){
      var params={};
      w.querySelectorAll("[data-pk]").forEach(function(i){params[i.dataset.pk]=i.value});
      w.querySelector("#tk-out").textContent="执行中…";
      try{
        var d=await api("POST","/api/skills/"+s.id+"/test",{params:params,mode:mode});
        if(d.error){w.querySelector("#tk-out").textContent=d.error;return}
        w.querySelector("#tk-state").textContent=(d.executed?(d.ok?"✔ 成功":"✘ 失败"):"⏭ 演练跳过")+"（"+mode+"）";
        w.querySelector("#tk-out").textContent=d.output||"";
      }catch(e){w.querySelector("#tk-out").textContent="错误: "+e.message}
    }
    w.querySelector("#tk-dry").onclick=function(){run("dry")};
    var f=w.querySelector("#tk-full");if(f)f.onclick=function(){if(confirm("全量执行将真实执行，继续？"))run("full")};
  }

  load();
}});
