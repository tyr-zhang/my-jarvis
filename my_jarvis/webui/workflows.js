/* workflows.js — 工作流：流程定义（节点+连线）编排、运行、历史 */
"use strict";

var WF_SKILLS=[];

register("workflows",{title:"工作流",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>工作流</h1>'+
   '<button class="btn primary" id="wf-new">新建流程</button>'+
   '<button class="btn" id="wf-nl">自然语言创建</button>'+
   '<div class="sub">流程式编排（JBPM 风格）：节点 = 脚本 / LLM 推理 / 技能 / 人工任务 / 排他网关 / 并行网关；连线决定流转。可用<b>流程图</b>直观维护，也可用一句话让 AI 生成草稿。保存后可在对话中命中执行，或由定时任务触发。</div></div>'+
   '<div class="tabs" id="wf-tabs">'+
   '<button data-f="all" class="on">全部</button><button data-f="active">已启用</button>'+
   '<button data-f="candidate">草稿</button><button data-f="disabled">已禁用</button></div>'+
   '<div id="wf-list"></div>';

  WF_SKILLS=await api("GET","/api/skills").catch(function(){return[]});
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
     "<button class='btn sm' data-act=edit>编排</button>"+
     "<button class='btn sm' data-act=diagram>流程图</button>"+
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
          else if(act==="diagram"){openDiagram(await api("GET","/api/workflows/"+id))}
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

  /* ══ 流程图（SVG 分层布局）══ */
  function diagramSVG(nodes,start){
    nodes=nodes||[];
    var byId={};nodes.forEach(function(n){byId[n.id]=n});
    var edges=[];
    nodes.forEach(function(n){
      if(n.type==="parallel"){
        (n.branches||[]).forEach(function(b){edges.push({from:n.id,to:b,kind:"branch"})});
      }else if(n.type==="exclusive"){
        (n.transitions||[]).forEach(function(t){
          if(t.to)edges.push({from:n.id,to:t.to,kind:t.default?"default":"cond"});
        });
      }else if(n.next){
        edges.push({from:n.id,to:n.next,kind:"next"});
      }
    });
    // BFS 分层
    var depth={},startId=start||(nodes.find(function(n){return n.type==="start"})||{}).id;
    var adj={};edges.forEach(function(e){(adj[e.from]=adj[e.from]||[]).push(e.to)});
    var q=startId?[startId]:[];
    if(startId)depth[startId]=0;
    while(q.length){
      var cur=q.shift();
      (adj[cur]||[]).forEach(function(nx){
        if(depth[nx]===undefined){depth[nx]=depth[cur]+1;q.push(nx)}
      });
    }
    var maxD=0;Object.keys(depth).forEach(function(k){maxD=Math.max(maxD,depth[k])});
    nodes.forEach(function(n){if(depth[n.id]===undefined){depth[n.id]=maxD+1}});
    // 坐标
    var layers={};
    nodes.forEach(function(n){(layers[depth[n.id]]=layers[depth[n.id]]||[]).push(n)});
    var W=180,H=54,GX=90,GY=26,PX=30,PY=24;
    var pos={},maxRow=0;
    Object.keys(layers).forEach(function(d){
      layers[d].forEach(function(n,i){
        pos[n.id]={x:PX+parseInt(d)*(W+GX), y:PY+i*(H+GY)};
        maxRow=Math.max(maxRow,i);
      });
    });
    var width=PX*2+(maxD+2)*(W+GX), height=PY*2+(maxRow+1)*(H+GY);
    function color(t){
      return {start:"var(--ok)",end:"var(--bad)",script:"var(--accent)",
        llm:"var(--warn)",skill:"var(--ok)",human:"var(--warn)",
        exclusive:"var(--dim)",parallel:"var(--dim)"}[t]||"var(--dim)";
    }
    var svg='<svg xmlns="http://www.w3.org/2000/svg" width="'+width+'" height="'+height+
      '" style="max-width:100%;height:auto;background:var(--input);border:1px solid var(--line);border-radius:6px">';
    svg+='<defs><marker id="ah" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto">'+
      '<path d="M0,0 L9,4.5 L0,9 z" fill="var(--dim)"/></marker></defs>';
    // 边
    edges.forEach(function(e){
      var a=pos[e.from],b=pos[e.to];if(!a||!b)return;
      var dash=e.kind==="cond"?" stroke-dasharray='4 3'":"";
      svg+='<line x1="'+(a.x+W)+'" y1="'+(a.y+H/2)+'" x2="'+(b.x-2)+'" y2="'+(b.y+H/2)+
        '" stroke="var(--dim)" stroke-width="1.4"'+dash+' marker-end="url(#ah)"/>';
    });
    // 节点
    nodes.forEach(function(n){
      var p=pos[n.id];if(!p)return;
      var label={script:"脚本",llm:"LLM",skill:"技能",human:"人工",
        exclusive:"排他",parallel:"并行",start:"开始",end:"结束"}[n.type]||n.type;
      var sub=n.type==="script"?((n.script||{}).text||"").slice(0,18):
        n.type==="skill"?(n.skill||""):n.type==="llm"?(n.prompt||"").slice(0,18):
        n.type==="human"?(n.summary||"").slice(0,18):"";
      svg+='<g class="dg" data-node="'+esc(n.id)+'" style="cursor:pointer">'+
        '<rect x="'+p.x+'" y="'+p.y+'" width="'+W+'" height="'+H+'" rx="6" '+
        'fill="var(--panel2)" stroke="'+color(n.type)+'" stroke-width="1.6"/>'+
        '<text x="'+(p.x+10)+'" y="'+(p.y+20)+'" fill="var(--bright)" font-size="12" '+
        'font-family="ui-monospace,monospace">'+esc(n.id)+' · '+label+'</text>'+
        '<text x="'+(p.x+10)+'" y="'+(p.y+38)+'" fill="var(--dim)" font-size="10.5" '+
        'font-family="ui-monospace,monospace">'+esc(sub)+'</text></g>';
    });
    svg+="</svg>";
    return svg;
  }

  function openDiagram(w){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body><div class=drawer-head><h2>流程图 · "+esc(w.id)+"</h2>"+
      "<button class=btn id=wd-close>关闭</button></div>"+
      "<div class=meta style='margin-bottom:10px'>"+esc(w.description||"")+"</div>"+
      "<div style='overflow:auto'>"+diagramSVG(w.nodes,w.start)+"</div></div>";
    document.body.appendChild(d);
    d.querySelector("#wd-close").onclick=function(){d.remove()};
  }

  /* ══ 自然语言创建 ══ */
  function openNL(){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:640px'>"+
     "<div class=drawer-head><h2>自然语言创建流程</h2>"+
     "<button class=btn id=nl-close>关闭</button><button class='btn primary' id=nl-go>生成草稿</button></div>"+
     "<label>描述你想要的流程（越具体越好：做什么、何时确认、用哪些技能/命令）</label>"+
     "<textarea id=nl-prompt rows=7 placeholder='例：每天检查磁盘空间，若使用率超过 85% 先让我确认，再清理下载目录中 30 天前的安装包，最后生成一份简报'></textarea>"+
     "<div class=meta style='margin-top:8px'>生成的是草稿流程（不执行），可在编排器中调整后再启用。</div>"+
     "<div class=test-out id=nl-out style='display:none'></div></div>";
    document.body.appendChild(d);
    d.querySelector("#nl-close").onclick=function(){d.remove()};
    d.querySelector("#nl-go").onclick=async function(){
      var out=d.querySelector("#nl-out");out.style.display="block";
      out.textContent="生成中…（模型规划节点与连线）";
      try{
        var r=await api("POST","/api/workflows/draft-from-nl",
          {prompt:d.querySelector("#nl-prompt").value.trim()});
        out.textContent="✔ 已生成草稿，正在打开编排器…";
        d.remove();
        openEditor({id:null,description:r.draft.description,trigger_examples:r.draft.trigger_examples||[],
          params:r.draft.params||{},nodes:r.draft.nodes,start:r.draft.start||"start",
          on:r.draft.on||{},on_failure:r.draft.on_failure||"abort",status:"candidate"});
      }catch(e){out.textContent="✘ "+e.message}
    };
  }

  /* ══ 编排器 ══ */
  function openEditor(w){
    var isNew=!w;
    w=w||{id:null,description:"",trigger_examples:[],params:{},on_failure:"abort",
      on:{},start:"start",status:"candidate",nodes:[]};
    var draft=JSON.parse(JSON.stringify(w));
    if(!draft.nodes||!draft.nodes.length){
      draft.nodes=[{id:"start",type:"start",next:"end"},{id:"end",type:"end"}];
    }
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+(isNew?"新建流程":"编排 · "+esc(w.id))+"</h2>"+
     "<span class='badge "+esc(draft.status||"candidate")+"'>"+esc(draft.status||"candidate")+"</span>"+
     "<button class=btn id=wz-close>关闭</button><button class='btn primary' id=wz-save>保存</button></div>"+
     "<label>流程说明</label><input type=text id=wz-desc value=\""+esc(draft.description)+"\">"+
     "<label>触发说法（每行一条，供对话命中）</label><textarea id=wz-trig rows=2>"+esc((draft.trigger_examples||[]).join("\n"))+"</textarea>"+
     "<div class=form-row>"+
     "<div><label>失败策略</label><select id=wz-onfail>"+
     ["abort","continue","notify"].map(function(x){
       return "<option "+(draft.on_failure===x?"selected":"")+">"+x+"</option>"}).join("")+"</select></div>"+
     "<div><label>定时触发 cron（留空不触发）</label><input type=text id=wz-cron value=\""+esc((draft.on||{}).schedule||"")+"\"></div>"+
     "<div><label>触发推送入口</label><select id=wz-entrance>"+
     ["web","cli","wecom"].map(function(x){
       return "<option "+(draft.on.entrance===x?"selected":"")+">"+x+"</option>"}).join("")+"</select></div></div>"+
     "<h3 style='font:600 12.5px var(--mono);color:var(--accent);letter-spacing:.16em;margin:18px 0 8px'>全局参数</h3>"+
     "<div id=wz-params></div><button class='btn sm' id=wz-addparam>+ 参数</button>"+
     "<h3 style='font:600 12.5px var(--mono);color:var(--accent);letter-spacing:.16em;margin:18px 0 8px'>节点定义</h3>"+
     "<div id=wz-nodes></div><button class='btn sm' id=wz-addnode>+ 节点</button>"+
     "</div>";
    document.body.appendChild(d);
    d.querySelector("#wz-close").onclick=function(){d.remove()};
    if((draft.on||{}).entrance)d.querySelector("#wz-entrance").value=draft.on.entrance;

    var TYPES=["script","llm","skill","human","exclusive","parallel","start","end"];
    function nodeIds(){return draft.nodes.map(function(n){return n.id})}

    function renderParams(){
      var box=d.querySelector("#wz-params");box.innerHTML="";
      Object.keys(draft.params||{}).forEach(function(k){
        var p=draft.params[k]||{};
        var row=document.createElement("div");row.className="param-row";
        row.innerHTML="<input data-pk value=\""+esc(k)+"\">"+
         "<select data-pt>"+["string","integer","number","boolean"].map(function(t){
           return "<option "+(p.type===t?"selected":"")+">"+t+"</option>"}).join("")+"</select>"+
         "<input data-pd value=\""+esc(p.default!=null?p.default:"")+"\" placeholder=默认值>"+
         "<label style='margin:0;display:flex;align-items:center;gap:4px'><input type=checkbox data-pr "+
         (p.required?"checked":"")+" style=width:auto>必填</label>"+
         "<input data-pdesc value=\""+esc(p.description||"")+"\" placeholder=说明><button data-prm>×</button>";
        row.querySelector("[data-prm]").onclick=function(){delete draft.params[k];renderParams()};
        box.appendChild(row);
      });
    }
    d.querySelector("#wz-addparam").onclick=function(){
      draft.params=draft.params||{};
      draft.params["param_"+(Object.keys(draft.params).length+1)]={type:"string"};renderParams();};

    function nextSelect(cur){
      return "<select data-next>"+[""].concat(nodeIds()).map(function(x){
        return "<option value='"+esc(x)+"' "+(cur===x?"selected":"")+">→ "+(x||"(无)")+"</option>";
      }).join("")+"</select>";
    }

    function renderNodes(){
      var box=d.querySelector("#wz-nodes");box.innerHTML="";
      draft.nodes.forEach(function(n,i){
        var c=document.createElement("div");c.className="node-card";
        var isTask=["script","llm","skill","human"].indexOf(n.type)>=0;
        var html="<div class=node-head><span class=idx>"+(i+1)+"</span>"+
         "<input data-nid value=\""+esc(n.id)+"\" style='max-width:180px' placeholder=节点id>"+
         "<select data-ntype>"+TYPES.map(function(t){
           return "<option value='"+t+"' "+(n.type===t?"selected":"")+">"+
             ({script:"脚本",llm:"LLM 推理",skill:"技能",human:"人工任务",
               exclusive:"排他网关",parallel:"并行网关",start:"开始",end:"结束"})[t]+"</option>";
         }).join("")+"</select>"+
         "<div class=spacer></div><button class='btn sm danger' data-ndel>删除</button></div>";
        // 类型专属字段
        if(n.type==="script"){
          var sc=n.script||{};
          html+="<div class=node-grid>"+
           "<select data-skind>"+["shell","applescript","jxa","browser"].map(function(k){
             return "<option "+(sc.kind===k?"selected":"")+">"+k+"</option>"}).join("")+"</select>"+
           "<select data-srisk>"+["readonly","write","destructive"].map(function(r){
             return "<option "+(sc.risk===r?"selected":"")+">"+r+"</option>"}).join("")+"</select></div>"+
           "<textarea data-stext rows=3 placeholder='脚本内容，可用 {{params.x}} / {{steps.节点id.output}}'>"+
           esc(sc.text||"")+"</textarea>";
        } else if(n.type==="llm"){
          html+="<textarea data-prompt rows=3 placeholder='提示词，可用变量'>"+esc(n.prompt||"")+"</textarea>"+
           "<input data-nout value=\""+esc(n.output||"")+"\" placeholder='输出变量名（可选）' style='margin-top:6px'>";
        } else if(n.type==="skill"){
          var opts=WF_SKILLS.map(function(s){
            return "<option value='"+esc(s.name)+"' "+(n.skill===s.name?"selected":"")+">"+
              esc(s.name)+" · "+esc(String(s.description).slice(0,24))+"</option>"}).join("");
          html+="<select data-skill>"+(opts||"<option>(无可用技能)</option>")+"</select>"+
           "<textarea data-stask rows=2 placeholder='交给技能执行的任务（可选，默认“按方法论完成”）' style='margin-top:6px'>"+
           esc(n.task||"")+"</textarea>"+
           "<input data-nout value=\""+esc(n.output||"")+"\" placeholder='输出变量名（可选）' style='margin-top:6px'>";
        } else if(n.type==="human"){
          html+="<input data-summary value=\""+esc(n.summary||"")+"\" placeholder='确认说明（发给用户）'>"+
           "<input data-hto type=number value=\""+(n.timeout_min||10)+"\" placeholder='超时分钟' style='margin-top:6px'>";
        } else if(n.type==="exclusive"){
          html+="<div class=meta style='margin-top:6px'>条件分支（按序求值，默认分支兜底）</div>";
          (n.transitions||[]).forEach(function(tr,j){
            html+="<div class=node-grid><input data-when value=\""+esc(tr.when||"")+"\" placeholder='条件 如 {{params.n}} > 10'>"+
             "<select data-to>"+nodeIds().map(function(x){
               return "<option value='"+esc(x)+"' "+(tr.to===x?"selected":"")+">→ "+esc(x)+"</option>"}).join("")+"</select></div>"+
             "<div class=meta><label style='display:inline'><input type=checkbox data-default "+
             (tr.default?"checked":"")+" style=width:auto> 默认分支</label> "+
             "<button class='btn sm danger' data-trdel='"+j+"'>删除分支</button></div>";
          });
          html+="<button class='btn sm' data-tr add style='margin-top:6px'>+ 分支</button>";
        } else if(n.type==="parallel"){
          html+="<div class=meta style='margin-top:6px'>并行分支起点（选中多个）</div>"+
           "<select data-branches multiple size=4>"+nodeIds().map(function(x){
             return "<option value='"+esc(x)+"' "+((n.branches||[]).indexOf(x)>=0?"selected":"")+">"+esc(x)+"</option>"
           }).join("")+"</select>"+
           "<div class=meta style='margin-top:6px'>汇合节点（各分支走到它时暂停并汇集）</div>"+
           nextSelect(n.join);
        } else if(n.type==="start"){
          html+="<div class=meta style='margin-top:6px'>起始节点 → 第一跳</div>"+nextSelect(n.next);
        } else if(n.type==="end"){
          html+="<div class=meta style='margin-top:6px'>流程结束</div>";
        }
        if(isTask){
          html+="<div class=meta style='margin-top:6px'>后继节点</div>"+nextSelect(n.next);
        }
        c.innerHTML=html;
        // 绑定
        c.querySelector("[data-ndel]").onclick=function(){draft.nodes.splice(i,1);renderNodes()};
        c.querySelector("[data-nid]").oninput=function(){
          var old=n.id;n.id=this.value.trim()||old;};
        c.querySelector("[data-ntype]").onchange=function(){
          var t=this.value;var fresh={id:n.id,type:t};
          if(t==="script")fresh.script={kind:"shell",text:"",risk:"readonly"};
          if(t==="llm")fresh.prompt="";
          if(t==="skill")fresh.skill=(WF_SKILLS[0]||{}).name||"";
          if(t==="human")fresh.summary="";
          if(t==="exclusive")fresh.transitions=[{when:"",to:nodeIds()[0]||""},{default:true,to:nodeIds()[0]||""}];
          if(t==="parallel")fresh.branches=[],fresh.join="end";
          draft.nodes[i]=fresh;renderNodes();
        };
        var nx=c.querySelector("[data-next]");
        if(nx)nx.onchange=function(){n.next=this.value};
        if(n.type==="script"){
          c.querySelector("[data-skind]").onchange=function(){n.script.kind=this.value};
          c.querySelector("[data-srisk]").onchange=function(){n.script.risk=this.value};
          c.querySelector("[data-stext]").oninput=function(){n.script.text=this.value};
        } else if(n.type==="llm"){
          c.querySelector("[data-prompt]").oninput=function(){n.prompt=this.value};
          c.querySelector("[data-nout]").oninput=function(){n.output=this.value.trim()};
        } else if(n.type==="skill"){
          c.querySelector("[data-skill]").onchange=function(){n.skill=this.value};
          c.querySelector("[data-stask]").oninput=function(){n.task=this.value};
          c.querySelector("[data-nout]").oninput=function(){n.output=this.value.trim()};
        } else if(n.type==="human"){
          c.querySelector("[data-summary]").oninput=function(){n.summary=this.value};
          c.querySelector("[data-hto]").oninput=function(){n.timeout_min=parseInt(this.value||10)};
        } else if(n.type==="exclusive"){
          var whens=c.querySelectorAll("[data-when]"),tos=c.querySelectorAll("[data-to]"),
              defs=c.querySelectorAll("[data-default]");
          whens.forEach(function(inp,j){inp.oninput=function(){n.transitions[j].when=this.value}});
          tos.forEach(function(sel,j){sel.onchange=function(){n.transitions[j].to=this.value}});
          defs.forEach(function(cb,j){cb.onchange=function(){
            n.transitions.forEach(function(t,k){t.default=(k===j&&this.checked)}.bind(this))}});
          var addBtn=c.querySelector("[data-tr]");
          if(addBtn)addBtn.onclick=function(){
            n.transitions=n.transitions||[];
            n.transitions.push({when:"",to:nodeIds()[0]||""});renderNodes()};
          c.querySelectorAll("[data-trdel]").forEach(function(b){
            b.onclick=function(){n.transitions.splice(parseInt(b.dataset.trdel),1);renderNodes()}});
        } else if(n.type==="parallel"){
          var sel=c.querySelector("[data-branches]");
          sel.onchange=function(){
            n.branches=Array.from(this.selectedOptions).map(function(o){return o.value})};
        }
        box.appendChild(c);
      });
    }
    d.querySelector("#wz-addnode").onclick=function(){
      var n=0;while(nodeIds().indexOf("node-"+(++n))>=0){}
      draft.nodes.push({id:"node-"+n,type:"script",
        script:{kind:"shell",text:"",risk:"readonly"},next:"end"});renderNodes();};
    renderParams();renderNodes();

    d.querySelector("#wz-save").onclick=async function(){
      var params={};
      d.querySelectorAll("#wz-params .param-row").forEach(function(row){
        var k=row.querySelector("[data-pk]").value.trim();if(!k)return;
        params[k]={type:row.querySelector("[data-pt]").value,
          default:row.querySelector("[data-pd]").value||undefined,
          required:row.querySelector("[data-pr]").checked,
          description:row.querySelector("[data-pdesc]").value};
      });
      var on={};
      var cron=d.querySelector("#wz-cron").value.trim();
      if(cron)on={schedule:cron,entrance:d.querySelector("#wz-entrance").value};
      var body={description:d.querySelector("#wz-desc").value.trim(),
        trigger_examples:d.querySelector("#wz-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean),
        params:params,nodes:draft.nodes,
        start:(draft.nodes.find(function(n){return n.type==="start"})||{}).id||"start",
        on:on,on_failure:d.querySelector("#wz-onfail").value};
      try{
        if(isNew){var r=await api("POST","/api/workflows",body);toast("已创建流程: "+r.id)}
        else{await api("PUT","/api/workflows/"+w.id,body);toast("已保存（版本+1）")}
        d.remove();load();
      }catch(e){toast(e.message,true)}
    };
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
      d.querySelector("#wr-out").textContent="运行中…";
      try{
        var rec=await api("POST","/api/workflows/"+w.id+"/run",{params:params,mode:mode});
        if(rec.error){d.querySelector("#wr-out").textContent=rec.error;return}
        d.querySelector("#wr-state").textContent="run "+rec.run_id+" · "+rec.status;
        d.querySelector("#wr-out").innerHTML=(rec.steps||[]).map(function(st){
          var cls=st.status==="ok"?"ok":(st.status==="failed"?"fail":"skip");
          var icon={ok:"✔",failed:"✘",skipped:"⏭"}[st.status]||"?";
          return "<div class='"+cls+"'>◆ "+esc(st.id)+" ["+esc(st.type||"")+"] "+icon+"\n"+
            esc(String(st.output||"").slice(0,400))+"</div>";
        }).join("\n");
      }catch(e){d.querySelector("#wr-out").textContent="错误: "+e.message}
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
