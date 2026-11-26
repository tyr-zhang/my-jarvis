/* sop.js — SOP 流程管理：列表 / 编辑器 / 试跑 / 候选审核 */
"use strict";

register("sop",{title:"SOP 流程",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>SOP 流程</h1>'+
   '<button class="btn primary" id="sop-new">新建 SOP</button>'+
   '<button class="btn" id="sop-from-session">从会话提炼</button>'+
   '<div class="sub">把重复操作固化为多步骤流程：手动编排 / 对话训练 / 会话提炼 → 试跑审核 → 转正后免确认重放</div></div>'+
   '<div class="tabs" id="sop-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">已转正</button>'+
   '<button data-f="candidate">候选</button><button data-f="disabled">已禁用</button></div>'+
   '<div id="sop-list"></div><div id="sop-cand-list"></div>';

  var filter="all";
  el.querySelectorAll("#sop-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#sop-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      load();};
  });

  el.querySelector("#sop-new").onclick=function(){openEditor(null)};
  el.querySelector("#sop-from-session").onclick=async function(){
    var sid=prompt("会话 id（对话页左上角可见，如 web-ab12cd34）：");
    if(!sid)return;
    try{
      var d=await api("POST","/api/sops/from-session",{session_id:sid.trim()});
      toast("已提炼候选（"+d.candidate.steps_json.length+" 步）");
      filter="candidate";load();
    }catch(e){toast(e.message,true)}
  };

  async function load(){
    var sops=await api("GET","/api/sops").catch(function(){return[]});
    var cands=await api("GET","/api/candidates?status=candidate").catch(function(){return[]});
    var rows=filter==="all"?sops:sops.filter(function(s){return s.status===filter});
    el.querySelector("#sop-list").innerHTML=rows.length?rows.map(sopCard).join(""):"<div class=empty>(无)</div>";
    el.querySelector("#sop-cand-list").innerHTML=(filter==="all"||filter==="candidate")&&cands.length?
      '<div class="panel"><h3>候选模板（对话沉淀，未生成 SOP 文件）</h3>'+cands.map(candCard).join("")+'</div>':"";
    bindCards();
  }

  function sopCard(s){
    var steps=s.steps||[];
    return "<div class=item data-id='"+esc(s.id)+"'>"+
     "<b>"+esc(s.id)+"</b> <span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     (s.kind==="sop"?" <span class='badge readonly'>SOP·"+steps.length+"步</span>":" <span class='badge disabled'>script</span>")+
     " <span class=meta>"+esc(s.source)+"</span><br>"+esc(s.description)+
     "<div class=meta>参数: "+esc(Object.keys(s.params||{}).join("、")||"无")+"</div>"+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>编排/编辑</button>"+
     "<button class='btn sm' data-act=test>试跑</button>"+
     (s.status!=="active"?"<button class='btn sm primary' data-act=promote>转正</button>":
       "<button class='btn sm danger' data-act=disable>禁用</button>")+
     (s.source==="user"?"<button class='btn sm danger' data-act=del>删除</button>":"")+
     "</div></div>";
  }
  function candCard(c){
    var steps=c.steps_json||[];
    return "<div class=item><b>"+esc(c.description)+"</b> <span class=meta>· "+esc(c.origin_tool)+
     " · "+esc((c.created_at||"").slice(0,16))+"</span>"+
     (steps.length?"<pre class=test-out>"+esc(steps.map(function(st){
        return "["+esc(st.kind)+"/"+esc(st.risk)+"] "+esc(st.name)+"\n  "+esc(st.script_text)}).join("\n"))+"</pre>":
      "<pre class=test-out>"+esc((c.script_text||"").slice(0,300))+"</pre>")+
     "<div class=actions><button class='btn sm primary' data-cid='"+esc(c.id)+"' data-cact=promote>转正为 SOP</button>"+
     "<button class='btn sm' data-cid='"+esc(c.id)+"' data-cact=edit>编排后转正</button>"+
     "<button class='btn sm danger' data-cid='"+esc(c.id)+"' data-cact=del>丢弃</button></div></div>";
  }

  function bindCards(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var id=b.closest(".item").dataset.id,act=b.dataset.act;
        try{
          if(act==="edit"){var s=await api("GET","/api/sops/"+id);openEditor(s)}
          else if(act==="test"){var s2=await api("GET","/api/sops/"+id);openTest(s2)}
          else if(act==="promote"){await api("POST","/api/scripts/"+id+"/status",{status:"active"});toast("已转正");load()}
          else if(act==="disable"){await api("POST","/api/scripts/"+id+"/status",{status:"disabled"});toast("已禁用");load()}
          else if(act==="del"){if(!confirm("删除 SOP "+id+"？"))return;
            await api("DELETE","/api/sops/"+id);toast("已删除");load()}
        }catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-cact]").forEach(function(b){
      b.onclick=async function(){
        var cid=b.dataset.cid;
        try{
          if(b.dataset.cact==="promote"){var d=await api("POST","/api/candidates/"+cid+"/promote");
            toast("已转正: "+d.script_id);load()}
          else if(b.dataset.cact==="del"){if(!confirm("丢弃该候选？"))return;
            await api("DELETE","/api/candidates/"+cid);toast("已丢弃");load()}
          else if(b.dataset.cact==="edit"){
            var c=(await api("GET","/api/candidates")).find(function(x){return x.id===cid});
            openEditor({id:null,description:c.description,steps:c.steps_json||[],params:c.params_json||{},
              trigger_examples:[],status:"candidate"},{script_text:c.script_text});
          }
        }catch(e){toast(e.message,true)}
      };
    });
  }

  /* ── 编辑器（新建 / 编排）── */
  function openEditor(s,extra){
    extra=extra||{};
    var isNew=!s;
    s=s||{id:null,description:"",steps:[{name:"step-1",kind:"shell",script_text:"",risk:"readonly"}],
      params:{},trigger_examples:[],timeout:300};
    var draft=JSON.parse(JSON.stringify(s));

    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+(isNew?"新建 SOP":"编排 · "+esc(s.id))+"</h2>"+
     "<span class='badge "+esc(s.status||"candidate")+"'>"+esc(s.status||"candidate")+"</span>"+
     "<button class='btn' id=dw-close>关闭</button><button class='btn primary' id=dw-save>保存</button></div>"+
     "<label>用途描述（意图匹配与审核依据）</label><input type=text id=dw-desc value=\""+esc(s.description)+"\">"+
     "<label>触发说法（每行一条）</label><textarea id=dw-trig rows=2>"+esc((s.trigger_examples||[]).join("\n"))+"</textarea>"+
     "<div class=form-row><div><label>超时（秒）</label><input type=number id=dw-timeout value="+(s.timeout||300)+"></div>"+
     (extra.script_text?"<div><label>原始脚本文本（参考）</label><input type=text value=\""+esc(extra.script_text.slice(0,80))+"\" disabled></div>":"")+"</div>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:18px 0 8px'>全局参数（{{参数}} 占位注入）</h3>"+
     "<div id=dw-params></div><button class='btn sm' id=dw-addparam>+ 参数</button>"+
     "<h3 style='font:600 13px var(--mono);color:var(--cyan);letter-spacing:.18em;margin:18px 0 8px'>步骤</h3>"+
     "<div id=dw-steps></div><button class='btn sm' id=dw-addstep>+ 步骤</button>"+
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#dw-close").onclick=function(){w.remove()};

    function renderParams(){
      var box=w.querySelector("#dw-params");box.innerHTML="";
      Object.keys(draft.params).forEach(function(k){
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
    w.querySelector("#dw-addparam").onclick=function(){draft.params["param_"+(Object.keys(draft.params).length+1)]={type:"string",description:""};renderParams()};

    function renderSteps(){
      var box=w.querySelector("#dw-steps");box.innerHTML="";
      draft.steps.forEach(function(st,i){
        var card=document.createElement("div");card.className="step-card";
        card.innerHTML="<div class=step-head><span class=idx>#"+(i+1)+"</span>"+
         "<input data-sn value=\""+esc(st.name||"")+"\" placeholder=步骤名>"+
         "<button class='btn sm danger' data-sdel>删除</button></div>"+
         "<div class=step-grid><select data-sk>"+["shell","applescript","jxa","playwright"].map(function(k){
           return "<option"+(st.kind===k?" selected":"")+">"+k+"</option>"}).join("")+"</select>"+
         "<select data-sr>"+["readonly","write","destructive"].map(function(r){
           return "<option"+(st.risk===r?" selected":"")+">"+r+"</option>"}).join("")+"</select>"+
         "<span class=meta style='align-self:center'>{{参数}} 将被全局参数替换</span></div>"+
         "<textarea data-st rows=3 placeholder='脚本文本，可用 {{参数}} 占位'>"+esc(st.script_text||"")+"</textarea>";
        card.querySelector("[data-sdel]").onclick=function(){draft.steps.splice(i,1);renderSteps()};
        card.querySelector("[data-sn]").oninput=function(){draft.steps[i].name=this.value};
        card.querySelector("[data-sk]").onchange=function(){draft.steps[i].kind=this.value};
        card.querySelector("[data-sr]").onchange=function(){draft.steps[i].risk=this.value};
        card.querySelector("[data-st]").oninput=function(){draft.steps[i].script_text=this.value};
        box.appendChild(card);
      });
    }
    w.querySelector("#dw-addstep").onclick=function(){
      draft.steps.push({name:"step-"+(draft.steps.length+1),kind:"shell",script_text:"",risk:"readonly"});renderSteps()};
    renderParams();renderSteps();

    w.querySelector("#dw-save").onclick=async function(){
      // 参数行收集（键可能被改名）
      var newParams={};
      w.querySelectorAll("#dw-params .param-row").forEach(function(row){
        var k=row.querySelector("[data-pk]").value.trim();
        if(!k)return;
        newParams[k]={type:row.querySelector("[data-pt]").value,
          default:row.querySelector("[data-pd]").value||undefined,
          required:row.querySelector("[data-pr]").checked,
          description:row.querySelector("[data-pdesc]").value};
      });
      draft.params=newParams;
      draft.description=w.querySelector("#dw-desc").value.trim();
      draft.trigger_examples=w.querySelector("#dw-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean);
      draft.timeout=parseInt(w.querySelector("#dw-timeout").value||300);
      var body={description:draft.description,trigger_examples:draft.trigger_examples,
        params:draft.params,steps:draft.steps,timeout:draft.timeout};
      try{
        if(isNew){var d=await api("POST","/api/sops",body);toast("已创建候选 SOP: "+d.id)}
        else{await api("PUT","/api/sops/"+s.id,body);toast("已保存（版本+1）")}
        w.remove();load();
      }catch(e){toast(e.message,true)}
    };
  }

  /* ── 试跑 ── */
  function openTest(s){
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>试跑 · "+esc(s.id)+"</h2><span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     "<button class='btn' id=tw-close>关闭</button></div>"+
     "<div class=sub style=color:var(--dim);font-size:12px>演练模式只实际执行 readonly 步骤；full 全量执行（仅已转正 SOP）。</div>"+
     (Object.keys(s.params||{}).length?Object.keys(s.params).map(function(k){
       var p=s.params[k];
       return "<label>"+esc(k)+(p.description?" · "+esc(p.description):"")+"</label>"+
         "<input type=text data-pk='"+esc(k)+"' value=\""+esc(p.default!=null?p.default:"")+"\">"}).join(""):"")+
     "<div style='margin:14px 0'><button class='btn primary' id=tw-dry>演练试跑</button> "+
     (s.status==="active"?"<button class='btn danger' id=tw-full>全量执行</button>":"")+
     " <span id=tw-state class=meta></span></div><div class=test-out id=tw-out></div></div>";
    document.body.appendChild(w);
    w.querySelector("#tw-close").onclick=function(){w.remove()};

    async function run(mode){
      var params={};
      w.querySelectorAll("[data-pk]").forEach(function(i){params[i.dataset.pk]=i.value});
      w.querySelector("#tw-out").innerHTML="执行中…";
      try{
        var d=await api("POST","/api/sops/"+s.id+"/test",{params:params,mode:mode});
        w.querySelector("#tw-state").textContent=(d.ok?"全部通过":"存在失败/跳过")+"（"+mode+"）";
        w.querySelector("#tw-out").innerHTML=(d.steps||[]).map(function(st){
          var cls=st.executed?(st.ok?"ok":"fail"):"skip";
          return "<div class='"+cls+"'>◆ "+esc(st.name)+" "+(st.executed?(st.ok?"✔":"✘"):"⏭")+"\n"+esc(st.output)+"</div>";
        }).join("\n");
      }catch(e){w.querySelector("#tw-out").innerHTML="<span class=fail>"+esc(e.message)+"</span>"}
    }
    w.querySelector("#tw-dry").onclick=function(){run("dry")};
    var f=w.querySelector("#tw-full");if(f)f.onclick=function(){if(confirm("全量执行将真实执行全部步骤，继续？"))run("full")};
  }

  load();
}});
