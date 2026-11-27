/* workflows.js — 工作流管理：编排（技能引用/agent/条件/并行/闸门）+ 运行 + 运行历史 */
"use strict";

var ACTIVE_SKILLS=[];  // 工作流编辑器引用下拉用

register("workflows",{title:"工作流",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>工作流</h1>'+
   '<button class="btn primary" id="wf-new">新建工作流</button>'+
   '<button class="btn" id="wf-from-session">从会话提炼</button>'+
   '<div class="sub">多步骤编排：技能引用（确定性）· agent 步骤（LLM）· 条件分支 · 并行 · 人工闸门。每次运行入历史，可演练后转正。</div></div>'+
   '<div class="tabs" id="wf-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">已转正</button>'+
   '<button data-f="candidate">候选</button><button data-f="disabled">已禁用</button></div>'+
   '<div id="wf-list"></div><div id="wf-cand-list"></div>';

  ACTIVE_SKILLS=(await api("GET","/api/skills").catch(function(){return[]}))
    .filter(function(s){return s.status==="active"});
  var filter="all";
  el.querySelectorAll("#wf-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#wf-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      load();};
  });
  el.querySelector("#wf-new").onclick=function(){openEditor(null)};
  el.querySelector("#wf-from-session").onclick=async function(){
    var sid=prompt("会话 id（对话页左上角可见）：");
    if(!sid)return;
    try{
      var d=await api("POST","/api/candidates/from-session",{session_id:sid.trim()});
      toast("已提炼候选（"+d.candidate.steps_json.length+" 步）");
      filter="candidate";load();
    }catch(e){toast(e.message,true)}
  };

  async function load(){
    var wfs=await api("GET","/api/workflows").catch(function(){return[]});
    var cands=await api("GET","/api/candidates?status=candidate").catch(function(){return[]});
    var rows=filter==="all"?wfs:wfs.filter(function(w){return w.status===filter});
    el.querySelector("#wf-list").innerHTML=rows.length?rows.map(card).join(""):"<div class=empty>(无)</div>";
    var flowCands=cands.filter(function(c){return (c.kind||"")==="workflow"||c.steps_json.length});
    el.querySelector("#wf-cand-list").innerHTML=(filter==="all"||filter==="candidate")&&flowCands.length?
      '<div class="panel"><h3>流程候选（对话沉淀，转正为工作流）</h3>'+flowCands.map(candCard).join("")+'</div>':"";
    bind();
  }

  function card(w){
    var on=w.on||{};
    return "<div class=item data-id='"+esc(w.id)+"'>"+
     "<b>"+esc(w.id)+"</b> <span class='badge "+esc(w.status)+"'>"+esc(w.status)+"</span>"+
     " <span class=badge readonly>工作流·"+(w.steps||[]).length+"步</span> <span class=meta>"+esc(w.source)+"</span><br>"+
     esc(w.description)+
     "<div class=meta>"+(w.steps||[]).map(stepBrief).join(" → ")+"</div>"+
     (on.schedule?"<div class=meta>⏰ 触发: "+esc(on.schedule)+" · 推送 "+esc(on.entrance||"web")+"</div>":"")+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>编排/编辑</button>"+
     "<button class='btn sm' data-act=run>运行</button>"+
     "<button class='btn sm' data-act=history>运行历史</button>"+
     (w.status!=="active"?"<button class='btn sm primary' data-act=promote>转正</button>":
       "<button class='btn sm danger' data-act=disable>禁用</button>")+
     (w.source==="user"?"<button class='btn sm danger' data-act=del>删除</button>":"")+
     "</div></div>";
  }
  function stepBrief(st){
    if(st.use)return "⚙ "+esc(st.use.slice(6));
    if(st.agent)return "🤖 "+esc((st.agent||"").slice(0,16));
    if(st.confirm)return "🔒 确认";
    if(st.if)return "⑂ "+esc((st.if||"").slice(0,14));
    if(st.parallel)return "⇶ 并行×"+(st.parallel||[]).length;
    if(st.inline)return "▸ "+esc((st.inline.script_text||"").slice(0,14));
    return "?";
  }
  function candCard(c){
    var steps=c.steps_json||[];
    return "<div class=item><b>"+esc(c.description)+"</b> <span class=meta>· "+esc(c.origin_tool)+"</span>"+
     (steps.length?"<pre class=test-out>"+esc(steps.map(function(st){
        return "["+esc(st.kind)+"/"+esc(st.risk)+"] "+esc(st.script_text)}).join("\n"))+"</pre>":"")+
     "<div class=actions><button class='btn sm primary' data-cid='"+esc(c.id)+"' data-cact=promote>转正为工作流</button>"+
     "<button class='btn sm' data-cid='"+esc(c.id)+"' data-cact=edit>编排后转正</button>"+
     "<button class='btn sm danger' data-cid='"+esc(c.id)+"' data-cact=del>丢弃</button></div></div>";
  }

  function bind(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var id=b.closest(".item").dataset.id,act=b.dataset.act;
        try{
          if(act==="edit"){var w=await api("GET","/api/workflows/"+id);openEditor(w)}
          else if(act==="run"){var w2=await api("GET","/api/workflows/"+id);openRun(w2)}
          else if(act==="history"){openHistory(id)}
          else if(act==="promote"){await api("POST","/api/scripts/"+id+"/status",{status:"active"});toast("已转正");load()}
          else if(act==="disable"){await api("POST","/api/scripts/"+id+"/status",{status:"disabled"});toast("已禁用");load()}
          else if(act==="del"){if(!confirm("删除工作流 "+id+"？"))return;
            await api("DELETE","/api/workflows/"+id);toast("已删除");load()}
        }catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-cact]").forEach(function(b){
      b.onclick=async function(){
        var cid=b.dataset.cid;
        try{
          if(b.dataset.cact==="promote"){var d=await api("POST","/api/candidates/"+cid+"/promote");
            toast("已转正工作流: "+d.script_id);load()}
          else if(b.dataset.cact==="del"){if(!confirm("丢弃该候选？"))return;
            await api("DELETE","/api/candidates/"+cid);toast("已丢弃");load()}
          else{
            var c=(await api("GET","/api/candidates")).find(function(x){return x.id===cid});
            openEditor({id:null,description:c.description,steps:(c.steps_json||[]).map(function(st,i){
              return {id:(st.name||"step")+"-"+(i+1),inline:{type:st.kind,script_text:st.script_text,risk:st.risk}}
            }),params:c.params_json||{},trigger_examples:[],on:{},on_failure:"abort"});
          }
        }catch(e){toast(e.message,true)}
      };
    });
  }

  /* ── 编辑器 ── */
  function openEditor(w){
    var isNew=!w;
    w=w||{id:null,description:"",steps:[],params:{},trigger_examples:[],on:{},on_failure:"abort",timeout:1800};
    var draft=JSON.parse(JSON.stringify(w));
    var dw=document.createElement("div");dw.className="drawer";
    dw.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+(isNew?"新建工作流":"编排 · "+esc(w.id))+"</h2>"+
     "<span class='badge "+esc(w.status||"candidate")+"'>"+esc(w.status||"candidate")+"</span>"+
     "<button class='btn' id=dw-close>关闭</button><button class='btn primary' id=dw-save>保存</button></div>"+
     "<label>用途描述</label><input type=text id=dw-desc value=\""+esc(w.description)+"\">"+
     "<label>触发说法（每行一条）</label><textarea id=dw-trig rows=2>"+esc((w.trigger_examples||[]).join("\n"))+"</textarea>"+
     "<div class=form-row><div><label>失败策略</label><select id=dw-onfail>"+
     ["abort","continue","notify"].map(function(x){return "<option"+(w.on_failure===x?" selected":"")+">"+x+"</option>"}).join("")+
     "</select></div><div><label>定时触发 cron（留空不触发）</label><input type=text id=dw-cron value=\""+esc((w.on||{}).schedule||"")+"\"></div>"+
     "<div><label>触发推送入口</label><select id=dw-entrance><option>web</option><option>cli</option><option>wecom</option></select></div></div>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:18px 0 8px'>全局参数（{{params.x}} / {{steps.y.output}} 注入）</h3>"+
     "<div id=dw-params></div><button class='btn sm' id=dw-addparam>+ 参数</button>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:18px 0 8px'>步骤</h3>"+
     "<div id=dw-steps></div><button class='btn sm' id=dw-addstep>+ 步骤</button></div>";
    document.body.appendChild(dw);
    dw.querySelector("#dw-close").onclick=function(){dw.remove()};
    if((w.on||{}).entrance)dw.querySelector("#dw-entrance").value=w.on.entrance;

    function renderParams(){
      var box=dw.querySelector("#dw-params");box.innerHTML="";
      Object.keys(draft.params||{}).forEach(function(k){
        var p=draft.params[k];
        var row=document.createElement("div");row.className="param-row";
        row.innerHTML="<input data-pk value=\""+esc(k)+"\">"+
         "<select data-pt>"+["string","integer","number","boolean"].map(function(t){
           return "<option"+(p.type===t?" selected":"")+">"+t+"</option>"}).join("")+"</select>"+
         "<input data-pd value=\""+esc(p.default!=null?p.default:"")+"\" placeholder=默认值>"+
         "<label style='margin:0;display:flex;align-items:center;gap:4px'><input type=checkbox data-pr "+(p.required?" checked":"")+" style=width:auto>必填</label>"+
         "<input data-pdesc value=\""+esc(p.description||"")+"\" placeholder=说明><button data-prm>×</button>";
        row.querySelector("[data-prm]").onclick=function(){delete draft.params[k];renderParams()};
        box.appendChild(row);
      });
    }
    dw.querySelector("#dw-addparam").onclick=function(){
      draft.params=draft.params||{};
      draft.params["param_"+(Object.keys(draft.params).length+1)]={type:"string"};renderParams()};
    renderParams();

    function renderSteps(){
      var box=dw.querySelector("#dw-steps");box.innerHTML="";
      renderStepList(draft.steps,box,false);
    }
    function renderStepList(steps,box,nested){
      steps.forEach(function(st,i){
        var c=document.createElement("div");c.className="step-card";
        var type=st.use?"use":st.agent?"agent":st.confirm?"confirm":st.if?"if":st.parallel?"parallel":st.inline?"inline":"use";
        var html="<div class=step-head><span class=idx>"+(nested?"·":"#")+(i+1)+"</span>"+
         "<select data-stype>"+["use","agent","confirm","if","parallel","inline"].map(function(t){
           return "<option value='"+t+"'"+(t===type?" selected":"")+">"+t+"</option>"}).join("")+"</select>"+
         "<input data-sid value=\""+esc(st.id||"")+"\" placeholder=步骤id>"+
         "<button class='btn sm danger' data-sdel>删除</button></div><div class=step-body></div>";
        c.innerHTML=html;
        var body=c.querySelector(".step-body");
        if(type==="use"){
          body.innerHTML="<select data-suse>"+ACTIVE_SKILLS.map(function(s){
            return "<option value='"+esc(s.id)+"'"+(st.use==="skill:"+s.id?" selected":"")+">"+esc(s.id)+" · "+esc(s.description.slice(0,20))+"</option>"
          }).join("")+"</select> "+
          "<input data-sargs placeholder='参数 JSON（可含 {{params.x}}）' value=\""+esc(JSON.stringify(st.args||{}))+"\">";
        }else if(type==="agent"){
          body.innerHTML="<textarea data-sagent rows=2 placeholder='提示词（可含 {{...}} 变量）'>"+esc(st.agent||"")+"</textarea>"+
          "<input data-sout placeholder='产出变量名（可选）' value=\""+esc(st.output||"")+"\">";
        }else if(type==="confirm"){
          body.innerHTML="<input data-sconfirm placeholder='闸门说明（发给用户批准）' value=\""+esc(st.confirm||"")+"\">";
        }else if(type==="if"){
          body.innerHTML="<input data-sif placeholder='条件，如 {{steps.a.output}} < 15' value=\""+esc(st.if||"")+"\">"+
          "<div class=meta style='margin:6px 0 2px'>then 步骤</div><div data-then></div><button class='btn sm' data-addthen>+ then 步骤</button>";
        }else if(type==="parallel"){
          body.innerHTML="<div class=meta style='margin:6px 0 2px'>并行分支</div><div data-par></div><button class='btn sm' data-addpar>+ 分支</button>";
        }else if(type==="inline"){
          body.innerHTML="<div class=step-grid><select data-itype>"+["shell","applescript","jxa","browser"].map(function(t){
            return "<option"+((st.inline||{}).type===t?" selected":"")+">"+t+"</option>"}).join("")+"</select>"+
          "<select data-irisk>"+["readonly","write","destructive"].map(function(r){
            return "<option"+((st.inline||{}).risk===r?" selected":"")+">"+r+"</option>"}).join("")+"</select>"+
          "<span class=meta style='align-self:center'>{{...}} 变量注入</span></div>"+
          "<textarea data-iscript rows=3 placeholder='脚本文本'>"+esc((st.inline||{}).script_text||"")+"</textarea>";
        }
        // 子步骤（if/parallel，一层嵌套）
        if(type==="if"){
          st.then=st.then||[];
          renderStepList(st.then,body.querySelector("[data-then]"),true);
          body.querySelector("[data-addthen]").onclick=function(){st.then.push({id:"t"+st.then.length,agent:""});renderSteps()};
        }
        if(type==="parallel"){
          st.parallel=st.parallel||[];
          renderStepList(st.parallel,body.querySelector("[data-par]"),true);
          body.querySelector("[data-addpar]").onclick=function(){st.parallel.push({id:"p"+st.parallel.length,agent:""});renderSteps()};
        }
        // 事件绑定
        c.querySelector("[data-sdel]").onclick=function(){steps.splice(i,1);renderSteps()};
        c.querySelector("[data-stype]").onchange=function(){
          var nid=st.id||("s"+(i+1));
          var fresh={id:nid};
          if(this.value==="use")fresh.use=ACTIVE_SKILLS[0]?"skill:"+ACTIVE_SKILLS[0].id:"skill:";
          else if(this.value==="agent")fresh.agent="";
          else if(this.value==="confirm")fresh.confirm="";
          else if(this.value==="if")fresh={id:nid,if:"",then:[]};
          else if(this.value==="parallel")fresh={id:nid,parallel:[]};
          else if(this.value==="inline")fresh={id:nid,inline:{type:"shell",script_text:"",risk:"readonly"}};
          steps[i]=fresh;renderSteps()};
        c.querySelector("[data-sid]").oninput=function(){st.id=this.value.trim()};
        if(type==="use"){
          body.querySelector("[data-suse]").onchange=function(){st.use="skill:"+this.value};
          body.querySelector("[data-sargs]").oninput=function(){try{st.args=JSON.parse(this.value||"{}")}catch(e){}};
        }else if(type==="agent"){
          body.querySelector("[data-sagent]").oninput=function(){st.agent=this.value};
          body.querySelector("[data-sout]").oninput=function(){st.output=this.value.trim()||undefined};
        }else if(type==="confirm"){
          body.querySelector("[data-sconfirm]").oninput=function(){st.confirm=this.value};
        }else if(type==="if"){
          body.querySelector("[data-sif]").oninput=function(){st.if=this.value};
        }else if(type==="inline"){
          body.querySelector("[data-itype]").onchange=function(){st.inline.type=this.value};
          body.querySelector("[data-irisk]").onchange=function(){st.inline.risk=this.value};
          body.querySelector("[data-iscript]").oninput=function(){st.inline.script_text=this.value};
        }
        box.appendChild(c);
      });
    }
    dw.querySelector("#dw-addstep").onclick=function(){
      draft.steps.push({id:"s"+(draft.steps.length+1),agent:""});renderSteps()};
    renderSteps();

    dw.querySelector("#dw-save").onclick=async function(){
      // 参数收集
      var params={};
      dw.querySelectorAll("#dw-params .param-row").forEach(function(row){
        var k=row.querySelector("[data-pk]").value.trim();
        if(!k)return;
        params[k]={type:row.querySelector("[data-pt]").value,
          default:row.querySelector("[data-pd]").value||undefined,
          required:row.querySelector("[data-pr]").checked,
          description:row.querySelector("[data-pdesc]").value};
      });
      var on={};
      if(dw.querySelector("#dw-cron").value.trim())on={schedule:dw.querySelector("#dw-cron").value.trim(),
        entrance:dw.querySelector("#dw-entrance").value};
      // 清理子步骤里的临时空值（agent 空提示词会被校验拒绝）
      function clean(steps){return steps.filter(function(st){return st&&(st.use||st.agent||st.confirm||st.if||st.parallel||st.inline)}).map(function(st){
        if(st.if){st.then=clean(st.then||[]);st.else=clean(st.else||[])}
        if(st.parallel)st.parallel=clean(st.parallel);
        return st})}
      var body={description:dw.querySelector("#dw-desc").value.trim(),
        trigger_examples:dw.querySelector("#dw-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean),
        params:params,steps:clean(draft.steps),on:on,
        on_failure:dw.querySelector("#dw-onfail").value};
      try{
        if(isNew){var d=await api("POST","/api/workflows",body);toast("已创建候选工作流: "+d.id)}
        else{await api("PUT","/api/workflows/"+w.id,body);toast("已保存（版本+1）")}
        dw.remove();load();
      }catch(e){toast(e.message,true)}
    };
  }

  /* ── 运行 ── */
  function openRun(w){
    var dw=document.createElement("div");dw.className="drawer";
    dw.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>运行 · "+esc(w.id)+"</h2><span class='badge "+esc(w.status)+"'>"+esc(w.status)+"</span>"+
     "<button class='btn' id=rw-close>关闭</button></div>"+
     (Object.keys(w.params||{}).length?Object.keys(w.params).map(function(k){
       var p=w.params[k];
       return "<label>"+esc(k)+(p.description?" · "+esc(p.description):"")+"</label>"+
         "<input type=text data-pk='"+esc(k)+"' value=\""+esc(p.default!=null?p.default:"")+"\">"}).join(""):"")+
     "<div style='margin:14px 0'><button class='btn primary' id=rw-dry>演练运行</button> "+
     (w.status==="active"?"<button class='btn danger' id=rw-full>全量运行</button>":"")+
     " <span id=rw-state class=meta></span></div><div class=test-out id=rw-out></div></div>";
    document.body.appendChild(dw);
    dw.querySelector("#rw-close").onclick=function(){dw.remove()};
    async function run(mode){
      var params={};
      dw.querySelectorAll("[data-pk]").forEach(function(i){params[i.dataset.pk]=i.value});
      dw.querySelector("#rw-out").textContent="运行中…";
      try{
        var d=await api("POST","/api/workflows/"+w.id+"/run",{params:params,mode:mode});
        if(d.error){dw.querySelector("#rw-out").textContent=d.error;return}
        dw.querySelector("#rw-state").textContent="run "+d.run_id+" · "+d.status;
        dw.querySelector("#rw-out").innerHTML=(d.steps||[]).map(function(st){
          var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
          return "<div class='"+cls+"'>◆ "+esc(st.id)+" "+({ok:"✔",failed:"✘",skipped:"⏭"}[st.status]||"?")+
            (st.branch?"（分支 "+esc(st.branch)+"）":"")+"\n"+esc((st.output||"").slice(0,400))+"</div>";
        }).join("\n");
      }catch(e){dw.querySelector("#rw-out").textContent="错误: "+e.message}
    }
    dw.querySelector("#rw-dry").onclick=function(){run("dry")};
    var f=dw.querySelector("#rw-full");if(f)f.onclick=function(){if(confirm("全量运行将真实执行全部步骤，继续？"))run("full")};
  }

  /* ── 运行历史 ── */
  async function openHistory(id){
    var dw=document.createElement("div");dw.className="drawer";
    dw.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>运行历史 · "+esc(id)+"</h2><button class='btn' id=hw-close>关闭</button></div>"+
     "<div id=hw-list>加载中…</div></div>";
    document.body.appendChild(dw);
    dw.querySelector("#hw-close").onclick=function(){dw.remove()};
    var runs=await api("GET","/api/workflows/"+id+"/runs?limit=30").catch(function(){return[]});
    dw.querySelector("#hw-list").innerHTML=runs.length?
     "<table><tr><th>run</th><th>状态</th><th>模式</th><th>开始</th><th>耗时</th><th></th></tr>"+
     runs.map(function(r){
       var cls=r.status==="succeeded"?"active":(r.status==="failed"?"destructive":"candidate");
       var dur=r.finished_at&&r.started_at?
         Math.round((new Date(r.finished_at)-new Date(r.started_at))/1000)+"s":"—";
       return "<tr><td class=mono>"+esc(r.run_id)+"</td>"+
        "<td><span class='badge "+cls+"'>"+esc(r.status)+"</span></td>"+
        "<td class=mono>"+esc(r.mode)+"</td><td class=mono>"+esc((r.started_at||"").slice(5,19))+"</td>"+
        "<td class=mono>"+dur+"</td>"+
        "<td><button class='btn sm' data-run='"+esc(r.run_id)+"'>详情</button></td></tr>"}).join("")+"</table>"
     :"<div class=empty>(还没有运行记录)</div>";
    dw.querySelectorAll("[data-run]").forEach(function(b){
      b.onclick=async function(){
        var d=await api("GET","/api/runs/"+b.dataset.run);
        dw.querySelector("#hw-list").innerHTML=
         "<button class='btn sm' id=hw-back>‹ 返回列表</button>"+
         "<div class=test-out>"+(d.steps_json||[]).map(function(st){
           var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
           return "<div class='"+cls+"'>◆ "+esc(st.id)+" "+({ok:"✔",failed:"✘",skipped:"⏭"}[st.status]||"?")+
             "\n"+esc((st.output||"").slice(0,500))+"</div>"}).join("\n")+
         (d.error?"\n<div class=fail>中止: "+esc(d.error)+"</div>":"")+"</div>";
        dw.querySelector("#hw-back").onclick=function(){openHistory(id);dw.remove()};
      };
    });
  }

  load();
}});
