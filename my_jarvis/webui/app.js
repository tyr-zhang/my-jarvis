
"use strict";

var TOKEN = localStorage.getItem("jarvis-token") || "";
var ROUTES = {};
var THEMES = ["night", "paper", "amber", "forest"];


function esc(s){
  return (s==null?"":String(s)).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
}
function toast(msg, isErr){
  var t=document.createElement("div");t.className="toast"+(isErr?" err":"");t.textContent=msg;
  document.body.appendChild(t);setTimeout(function(){t.remove()},2800);
}
function fmtTime(iso){return iso?String(iso).slice(0,19).replace("T"," "):"—"}

var API_PREFIX = window.JARVIS_PREFIX || "";
async function api(method, path, body){
  var opts={method:method,headers:{"X-Jarvis-Token":TOKEN}};
  if(body!==undefined){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body)}
  var r=await fetch(API_PREFIX+path,opts);
  if(r.status===401){showGate();throw new Error(t("token 无效"))}
  var data=await r.json().catch(function(){return{}});
  if(!r.ok){
    var d=data.detail;
    if(Array.isArray(d))d=d.map(function(x){return x.msg||JSON.stringify(x)}).join("; ");
    throw new Error(d||("HTTP "+r.status));
  }
  return data;
}


function applyTheme(name){
  if(THEMES.indexOf(name)<0)name="night";
  document.documentElement.setAttribute("data-theme",name);
  localStorage.setItem("jarvis-theme",name);
}


function showGate(){
  document.getElementById("token-gate").classList.remove("hidden");
  document.querySelector(".topbar").style.display="none";
  document.getElementById("view").style.display="none";
}
function hideGate(){
  document.getElementById("token-gate").classList.add("hidden");
  document.querySelector(".topbar").style.display="";
  document.getElementById("view").style.display="";
}
document.getElementById("logout-btn").onclick=function(){
  localStorage.removeItem("jarvis-token");
  TOKEN="";
  showGate();
  toast(t("已退出登录"));
};


function route(){
  var name=(location.hash||"#/workspaces").slice(2).split("?")[0]||"workspaces";
  if(name==="devzones"&&!FEATURES.devzones){
    location.hash="#/workspaces";return}
  var r=ROUTES[name]||ROUTES.workspaces;
  document.querySelectorAll("#nav a").forEach(function(a){
    a.classList.toggle("active",a.dataset.route===name)});
  var el=document.getElementById("view");
  el.innerHTML="";
  el.classList.add("full");   // 统一全幅脚手架：顶栏/页头固定，内容区内部滚动
  Promise.resolve(r.render(el)).catch(function(e){
    el.innerHTML='<div class="panel"><h3>'+t("视图渲染失败")+'</h3><pre style="color:var(--bad)">'+
      esc((e&&e.stack)||String(e))+'</pre></div>';
    console.error("view render failed:",e);
  });
}
window.addEventListener("hashchange",route);

function register(name,view){ROUTES[name]=view}


var FEATURES={debug:false,devzones:true,bots:true};
function applyNavFeatures(){
  var dz=document.querySelector('#nav a[data-route="devzones"]');
  if(dz)dz.style.display=FEATURES.devzones?"":"none";
  var bt=document.querySelector('#nav a[data-route="bots"]');
  if(bt)bt.style.display=FEATURES.bots?"":"none";
}

async function pollStatus(){
  try{
    var s=await api("GET","/api/status");
    if(s.ui_version){
      var seen=sessionStorage.getItem("jarvis-ui-ver");
      if(seen&&seen!==s.ui_version){
        sessionStorage.setItem("jarvis-ui-ver",s.ui_version);
        location.reload();return;
      }
      if(!seen)sessionStorage.setItem("jarvis-ui-ver",s.ui_version);
    }
    if(s.features){FEATURES=s.features;applyNavFeatures();}
    var pill=document.getElementById("pill");
    if(!s.authenticated){pill.textContent="v"+s.version+t(" · 未登录")}
    else pill.textContent=
      "v"+s.version+t(" · 待确认 ")+s.pending+t(" · 指令 ")+(s.shortcuts_active||0)+
      t(" · 流程 ")+(s.scripts_active||0)+t(" · 连接器 ")+(s.connectors_online||0)+t(" · 定时 ")+s.schedules;
    if(s.ui_version)pill.title="ui build: "+s.ui_version;
    document.getElementById("ver").textContent="v"+s.version;
  }catch(e){document.getElementById("pill").textContent=t("离线")}
}

function boot(){
  applyTheme(localStorage.getItem("jarvis-theme")||"night");
  translateStatic();
  document.getElementById("gate-btn").onclick=async function(){
    var btn=document.getElementById("gate-btn");
    TOKEN=document.getElementById("gate-input").value.trim();
    if(!TOKEN){toast(t("请输入 token"),true);return}
    btn.disabled=true;btn.textContent=t("验证中…");
    try{
      await api("GET","/api/status");
      localStorage.setItem("jarvis-token",TOKEN);
      hideGate();route();pollStatus();
      btn.disabled=false;btn.textContent=t("登 录");
    }catch(e){
      btn.disabled=false;btn.textContent=t("登 录");
      document.getElementById("gate-input").classList.add("bad");
      setTimeout(function(){document.getElementById("gate-input").classList.remove("bad")},800);
      toast(t("Token 无效"),true);
    }
  };
  document.getElementById("gate-input").onkeydown=function(e){
    if(e.key==="Enter"&&!document.getElementById("gate-btn").disabled)
      document.getElementById("gate-btn").click()};

  if(TOKEN){
    api("GET","/api/status")
      .then(function(){hideGate();route();})
      .catch(function(){showGate()});
  }else{
    showGate();
  }
  pollStatus();setInterval(pollStatus,8000);
}


var ws=null, wsHandler=null;
function connectWS(onMsg){
  wsHandler=onMsg;
  if(ws){try{ws.close()}catch(e){}}
  if(!TOKEN)return;
  ws=new WebSocket("ws://"+location.host+API_PREFIX+"/api/ws?token="+encodeURIComponent(TOKEN));
  ws.onmessage=function(e){try{wsHandler(JSON.parse(e.data))}catch(err){console.error(err)}};
  ws.onclose=function(){setTimeout(function(){if(wsHandler)connectWS(wsHandler)},3000)};
}
function sendWS(payload){
  if(ws&&ws.readyState===1){ws.send(JSON.stringify(payload));return true}
  return false;
}


function confirmWatch(el, sessionId, opts){
  opts = opts || {};
  var timer=null, stopped=false, seen={};
  async function tick(){
    if(stopped)return;
    var mine;
    try{
      var items=await api("GET","/api/confirm");
      mine=items.filter(function(a){return a.session_id===sessionId});
    }catch(e){return}
    if(stopped)return;
    if(!mine.length){
      // silentEmpty：调用方自绘运行状态（避免一行灰字占住版面）
      if(opts.silentEmpty){el.innerHTML="";return}
      var had=Object.keys(seen).length>0;
      el.innerHTML="<div class=meta style='margin-top:12px'>"+
        (had?t("已批准，正在执行…（脚本含延时与界面搜索，长流程请稍候）")
            :t("执行中…（如需确认会出现在这里）"))+"</div>";
      return;
    }
    mine.forEach(function(a){seen[a.action_id]=1;});
    el.innerHTML=mine.length?mine.map(function(a){
      return "<div class=warn-box>"+t("⏸ 等待确认：")+esc(a.summary||a.tool_name)+
        "<div class=actions style='margin-top:6px'>"+
        "<button class='btn sm primary' data-cok='"+esc(a.action_id)+"'>"+t("批准")+"</button> "+
        "<button class='btn sm' data-cses='"+esc(a.action_id)+"'>"+t("本次会话允许")+"</button> "+
        "<button class='btn sm' data-crun='"+esc(a.action_id)+"'>"+t("本次运行允许")+"</button> "+
        "<button class='btn sm' data-calw='"+esc(a.action_id)+"'>"+t("始终允许")+"</button> "+
        "<button class='btn sm danger' data-cno='"+esc(a.action_id)+"'>"+t("拒绝")+"</button></div>"+
        "<div class=meta style='margin:0'>"+t("工具 ")+esc(a.tool_name)+t(" · 风险 ")+esc(a.risk_level||"")+
        t(" · 超时时间 ")+esc(fmtTime(a.expires_at).slice(11,16))+"</div></div>";
    }).join(""):"<div class=meta style='margin-top:12px'>"+t("执行中…（如需确认会出现在这里）")+"</div>";
    [["[data-cok]","cok","approve"],["[data-cses]","cses","approve_session"],
     ["[data-crun]","crun","approve_run"],
     ["[data-calw]","calw","approve_always"],["[data-cno]","cno","reject"]
    ].forEach(function(spec){
      el.querySelectorAll(spec[0]).forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/confirm",{action_id:b.dataset[spec[1]],decision:spec[2]})}
          catch(e){toast(e.message,true)}tick();
        };
      });
    });
  }
  tick();
  timer=setInterval(tick,1500);
  return {stop:function(){stopped=true;if(timer)clearInterval(timer);el.innerHTML="";}};
}
