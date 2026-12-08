/* app.js — 核心：token / API / 路由 / 主题 / 提示 */
"use strict";

var TOKEN = localStorage.getItem("jarvis-token") || "";
var ROUTES = {};
var THEMES = ["night", "paper", "amber", "forest"];

/* HTML 转义。textContent→innerHTML 只管文本节点（& < >），而本文件大量把
   esc() 的结果拼进单/双引号属性（data-cok='…'、title="…"）：引号不转义就是
   属性注入面——服务端数据里一个 ' 就能闭合属性、挂上新事件处理器。 */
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

/* ── 主题 ── */
function applyTheme(name){
  if(THEMES.indexOf(name)<0)name="night";
  document.documentElement.setAttribute("data-theme",name);
  localStorage.setItem("jarvis-theme",name);
}

/* ── 登录/退出 ── */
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

/* ── 路由 ── */
function route(){
  var name=(location.hash||"#/workspaces").slice(2).split("?")[0]||"workspaces";
  // 开关关闭的功能页重定向回工作区（配置保存后 features 会随 pollStatus 刷新）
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

/* ── 功能开关驱动的导航显隐（开发区）──
   FEATURES 来自 /api/status 的 features 段，随 pollStatus 刷新：
   配置页保存开关后最多 8 秒（或保存时主动触发）菜单即显隐。 */
var FEATURES={debug:false,devzones:true};
function applyNavFeatures(){
  var dz=document.querySelector('#nav a[data-route="devzones"]');
  if(dz)dz.style.display=FEATURES.devzones?"":"none";
}

async function pollStatus(){
  try{
    var s=await api("GET","/api/status");
    // 网关更新后自动刷新一次：静态资源指纹变化 = 部署了新前端，旧页面不再残留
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
      t(" · 流程 ")+s.scripts_active+t(" · 连接器 ")+(s.connectors_online||0)+t(" · 定时 ")+s.schedules;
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

  // 修复闪烁：有 token 也先验证再展示——避免 401→showGate 的 UI 抖动
  if(TOKEN){
    api("GET","/api/status")
      .then(function(){hideGate();route();})
      .catch(function(){showGate()});
  }else{
    showGate();
  }
  pollStatus();setInterval(pollStatus,8000);
}

/* ── WebSocket（工作区对话用）── */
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

/* ── 确认队列监视（运行抽屉用）──
   试跑/演练命中确认时，HTTP 请求会挂起等批准，而确认提示只经 WS 广播到
   工作区聊天页——运行抽屉所在的页面看不见。就地轮询 /api/confirm，
   把属于本次运行（按 session_id 匹配）的待确认项渲染成批准/拒绝按钮。 */
function confirmWatch(el, sessionId){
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
