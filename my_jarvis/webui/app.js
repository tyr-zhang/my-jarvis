/* app.js — 核心：token / API / 路由 / 主题 / 提示 */
"use strict";

var TOKEN = localStorage.getItem("jarvis-token") || "";
var ROUTES = {};
var THEMES = ["night", "paper", "amber", "forest"];

function esc(s){var d=document.createElement("div");d.textContent=s==null?"":String(s);return d.innerHTML}
function toast(msg, isErr){
  var t=document.createElement("div");t.className="toast"+(isErr?" err":"");t.textContent=msg;
  document.body.appendChild(t);setTimeout(function(){t.remove()},2800);
}
function fmtTime(iso){return iso?String(iso).slice(0,19).replace("T"," "):"—"}

async function api(method, path, body){
  var opts={method:method,headers:{"X-Jarvis-Token":TOKEN}};
  if(body!==undefined){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body)}
  var r=await fetch(path,opts);
  if(r.status===401){showGate();throw new Error("token 无效")}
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
  var p=document.getElementById("theme-pick");if(p)p.value=name;
}

/* ── token gate ── */
function showGate(){document.getElementById("token-gate").classList.remove("hidden")}
function hideGate(){document.getElementById("token-gate").classList.add("hidden")}

/* ── 路由 ── */
function route(){
  var name=(location.hash||"#/workspaces").slice(2).split("?")[0]||"workspaces";
  var r=ROUTES[name]||ROUTES.workspaces;
  document.querySelectorAll("#nav a").forEach(function(a){
    a.classList.toggle("active",a.dataset.route===name)});
  var el=document.getElementById("view");
  el.innerHTML="";
  el.classList.toggle("full",!!(r&&r.full));
  Promise.resolve(r.render(el)).catch(function(e){
    el.innerHTML='<div class="panel"><h3>视图渲染失败</h3><pre style="color:var(--bad)">'+
      esc((e&&e.stack)||String(e))+'</pre></div>';
    console.error("view render failed:",e);
  });
}
window.addEventListener("hashchange",route);

function register(name,view){ROUTES[name]=view}

async function pollStatus(){
  try{
    var s=await api("GET","/api/status");
    document.getElementById("pill").textContent=
      "v"+s.version+" · 待确认 "+s.pending+" · 流程 "+s.scripts_active+" · 定时 "+s.schedules;
    document.getElementById("ver").textContent="v"+s.version;
  }catch(e){document.getElementById("pill").textContent="离线"}
}

function boot(){
  applyTheme(localStorage.getItem("jarvis-theme")||"night");
  document.getElementById("theme-pick").onchange=function(){applyTheme(this.value)};
  document.getElementById("gate-btn").onclick=async function(){
    TOKEN=document.getElementById("gate-input").value.trim();
    try{await api("GET","/api/status");localStorage.setItem("jarvis-token",TOKEN);
      hideGate();route()}catch(e){toast("token 无效",true)}
  };
  document.getElementById("gate-input").onkeydown=function(e){
    if(e.key==="Enter")document.getElementById("gate-btn").click()};
  if(!TOKEN)showGate();else hideGate();
  route();pollStatus();setInterval(pollStatus,8000);
}

/* ── WebSocket（工作区对话用）── */
var ws=null, wsHandler=null;
function connectWS(onMsg){
  wsHandler=onMsg;
  if(ws){try{ws.close()}catch(e){}}
  if(!TOKEN)return;
  ws=new WebSocket("ws://"+location.host+"/api/ws?token="+encodeURIComponent(TOKEN));
  ws.onmessage=function(e){try{wsHandler(JSON.parse(e.data))}catch(err){console.error(err)}};
  ws.onclose=function(){setTimeout(function(){if(wsHandler)connectWS(wsHandler)},3000)};
}
function sendWS(payload){
  if(ws&&ws.readyState===1){ws.send(JSON.stringify(payload));return true}
  return false;
}
