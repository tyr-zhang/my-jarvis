/* app.js — 核心客户端：token / API / 路由 / 对话视图 */
"use strict";

var TOKEN = localStorage.getItem("jarvis-token") || "";
var ROUTES = {};            // name -> {render(el), title}
var currentSession = localStorage.getItem("jarvis-session") || null;

function esc(s){var d=document.createElement("div");d.textContent=s==null?"":String(s);return d.innerHTML}
function toast(msg, isErr){
  var t=document.createElement("div");t.className="toast"+(isErr?" err":"");t.textContent=msg;
  document.body.appendChild(t);setTimeout(function(){t.remove()},2600);
}
async function api(method, path, body){
  var opts={method:method,headers:{"X-Jarvis-Token":TOKEN}};
  if(body!==undefined){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body)}
  var r=await fetch(path,opts);
  if(r.status===401){showGate();throw new Error("token 无效")}
  var data=await r.json().catch(function(){return{}});
  if(!r.ok){throw new Error(data.detail||("HTTP "+r.status))}
  return data;
}
function showGate(){document.getElementById("token-gate").classList.remove("hidden")}
function hideGate(){document.getElementById("token-gate").classList.add("hidden")}

document.getElementById("gate-btn").onclick=async function(){
  TOKEN=document.getElementById("gate-input").value.trim();
  try{
    await api("GET","/api/status");
    localStorage.setItem("jarvis-token",TOKEN);hideGate();route();
  }catch(e){toast("token 无效",true)}
};
document.getElementById("gate-input").onkeydown=function(e){if(e.key==="Enter")document.getElementById("gate-btn").click()};

/* ── 路由 ── */
function route(){
  var name=(location.hash||"#/chat").slice(2).split("?")[0];
  var r=ROUTES[name]||ROUTES.chat;
  document.querySelectorAll("#nav a").forEach(function(a){
    a.classList.toggle("active",a.dataset.route===name)});
  var el=document.getElementById("view");el.innerHTML="";
  Promise.resolve(r.render(el)).catch(function(e){
    // 渲染异常显式呈现，不再无声卡在加载中
    el.innerHTML='<div class="panel"><h3>视图渲染失败</h3><pre style="color:var(--red)">'+
      esc((e&&e.stack)||String(e))+'</pre><div class="empty">刷新重试；持续报错请检查 gateway 日志</div></div>';
    console.error("view render failed:",e);
  });
}
window.addEventListener("hashchange",route);

function register(name,view){ROUTES[name]=view}

async function pollStatus(){
  try{
    var s=await api("GET","/api/status");
    document.getElementById("pill").textContent=
      "v"+s.version+" · "+s.status+" · 待确认 "+s.pending+" · SOP "+s.scripts_active+" · 定时 "+s.schedules;
    document.getElementById("ver").textContent="v"+s.version;
  }catch(e){document.getElementById("pill").textContent="离线"}
}

function boot(){
  if(!TOKEN){showGate()}else{hideGate()}
  route();pollStatus();setInterval(pollStatus,8000);
}

/* ── 对话视图 ── */
var ws=null;
function connectWS(onMsg){
  if(ws){try{ws.close()}catch(e){}}
  ws=new WebSocket("ws://"+location.host+"/api/ws?token="+encodeURIComponent(TOKEN));
  ws.onmessage=onMsg;
  ws.onclose=function(){setTimeout(function(){connectWS(onMsg)},3000)};
}

register("chat",{title:"对话",render:function(el){
  el.innerHTML=
   '<div class="page-head"><h1>对话</h1>'+
   '<button class="btn" id="btn-train">训练新 SOP</button>'+
   '<button class="btn" id="btn-capture">把本会话固化为 SOP</button>'+
   '<div class="spacer"></div><span class="sub" id="chat-sid">'+esc(currentSession||"新会话")+'</div></div>'+
   '<div class="chat-wrap">'+
   '<div><div id="chat-log"></div>'+
   '<form class="chat-form" id="chat-form"><input id="chat-inp" placeholder="对 jarvis 说点什么…" autocomplete="off">'+
   '<button class="btn primary" style="border:none;border-radius:0">SEND</button></form></div>'+
   '<div class="chat-side"><div class="panel"><h3>待确认</h3><div id="chat-confirms" class="empty">(无)</div></div>'+
   '<div class="panel"><h3>说明</h3><div style="font-size:12px;color:var(--dim);line-height:2">'+
   '「训练新 SOP」开启新模式：jarvis 逐步执行并自动把成功步骤整理成候选 SOP，到 <a href="#/sop">SOP 流程</a> 页审核转正。<br>'+
   '写操作会弹出确认按钮，拒绝不影响其他任务。</div></div></div></div>';

  var log=el.querySelector("#chat-log");
  function add(cls,text){var d=document.createElement("div");d.className="msg "+cls;d.textContent=text;log.appendChild(d);log.scrollTop=1e9;return d}

  connectWS(function(e){
    var o=JSON.parse(e.data);
    if(o.session_id){currentSession=o.session_id;localStorage.setItem("jarvis-session",currentSession);
      el.querySelector("#chat-sid").textContent=currentSession}
    if(o.type==="confirm_request"){var c=o.confirm;
      var d=add("confirm","[需要确认 "+c.risk_level+"] "+c.summary);
      var y=document.createElement("button");y.textContent="批准";
      var n=document.createElement("button");n.textContent="拒绝";n.className="no";
      y.onclick=n.onclick=function(ev){
        api("POST","/api/confirm",{action_id:c.action_id,decision:ev.target===y?"approve":"reject"})
          .then(loadConfirms).catch(function(e){toast(e.message,true)});
        d.textContent="[已"+(ev.target===y?"批准":"拒绝")+"] "+c.summary};
      d.appendChild(y);d.appendChild(n)}
    else if(o.type==="error"){add("confirm",o.text||"")}
    else if(o.text){add("jarvis",o.text)}
  });

  el.querySelector("#chat-form").onsubmit=function(e){
    e.preventDefault();
    var inp=el.querySelector("#chat-inp"),t=inp.value;if(!t)return;
    add("user",t);inp.value="";
    if(ws&&ws.readyState===1){
      ws.send(JSON.stringify({entrance:"web",text:t,session_id:currentSession}));
    }else{
      api("POST","/api/chat",{text:t,entrance:"web",session_id:currentSession})
        .then(function(d){if(d.reply)add("jarvis",d.reply)}).catch(function(e){add("confirm","发送失败: "+e.message)});
    }
  };

  el.querySelector("#btn-train").onclick=function(){
    add("user","【SOP 训练】开始训练模式：我会描述一个流程，你逐步执行；成功后请调用 propose_sop 把每一步成功命令整理成候选 SOP。");
    var text="【SOP 训练】进入 SOP 训练模式。我将描述一个流程，请你：1) 逐步执行（先说明将执行的命令）；"+
      "2) 全部成功后必须调用 propose_sop 生成候选（每步 name/kind/script_text/risk，可参数化值写成 {{参数}} 形式并定义 params）；"+
      "3) 若中途失败，总结失败步骤并停止。请先回复确认，等我描述流程。";
    if(ws&&ws.readyState===1){
      ws.send(JSON.stringify({entrance:"web",text:text,session_id:currentSession}));
    }else{api("POST","/api/chat",{text:text,entrance:"web",session_id:currentSession})}
  };

  el.querySelector("#btn-capture").onclick=async function(){
    if(!currentSession){toast("还没有会话",true);return}
    try{
      var d=await api("POST","/api/sops/from-session",{session_id:currentSession});
      toast("已提炼候选 SOP（"+d.candidate.steps_json.length+" 步），到 SOP 流程页审核");
    }catch(e){toast(e.message,true)}
  };

  async function loadConfirms(){
    try{
      var cf=await api("GET","/api/confirm");
      el.querySelector("#chat-confirms").innerHTML=cf.length?cf.map(function(a){
        return "<div class=item><b>"+esc(a.tool_name)+"</b> <span class='badge "+esc(a.risk_level)+"'>"+esc(a.risk_level)+"</span><br>"+esc(a.summary)+"</div>"}).join(""):"<div class=empty>(无)</div>";
    }catch(e){}
  }
  loadConfirms();setInterval(loadConfirms,8000);
}});
