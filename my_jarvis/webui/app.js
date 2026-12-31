
"use strict";

var TOKEN = localStorage.getItem("jarvis-token") || "";
var ROUTES = {};
var THEMES = ["night", "paper", "amber", "forest"];
var VIEW_CLEANUPS = [];
function onViewUnmount(fn){VIEW_CLEANUPS.push(fn)}
function runViewCleanups(){
  VIEW_CLEANUPS.splice(0).forEach(function(fn){try{fn()}catch(e){console.error(e)}});
}


function esc(s){
  return (s==null?"":String(s)).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
}
function toast(msg, isErr){
  var t=document.createElement("div");t.className="toast"+(isErr?" err":"");t.textContent=msg;
  document.body.appendChild(t);setTimeout(function(){t.remove()},2800);
}
function fmtTime(iso){return iso?String(iso).slice(0,19).replace("T"," "):"—"}

function copyText(text){
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(function(){toast(t("已复制"))}).catch(function(){fallbackCopy(text)});
  }else{fallbackCopy(text)}
}
function fallbackCopy(text){
  var ta=document.createElement("textarea");ta.value=text;ta.style.position="fixed";ta.style.opacity="0";
  document.body.appendChild(ta);ta.select();
  try{document.execCommand("copy");toast(t("已复制"))}catch(e){toast(t("复制失败"),true)}
  ta.remove();
}

function renderMarkdown(raw){
  var s=String(raw==null?"":raw).replace(/\r\n/g,"\n");
  var blocks=[];
  s=s.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\n([\s\S]*?)```/g,function(_,lang,code){
    var idx=blocks.length;
    var safeLang=esc(lang||"code");
    var cleanCode=code.replace(/\n$/,"");
    blocks.push(
      '<div class="md-code-wrap"><div class="md-code-head"><span>'+safeLang+'</span>'+
      '<button type="button" class="md-copy-btn" data-copy-code="'+idx+'">'+t("复制")+'</button></div>'+
      '<pre><code>'+esc(cleanCode)+'</code></pre></div>'
    );
    return "\u0000CODE"+idx+"\u0000";
  });
  function safeImgSrc(url){
    var u=String(url||"").replace(/&amp;/g,"&");
    if(/[&<>"']/.test(u))return "";  // 实体/引号一律拒绝，避免拼 src 属性时越界
    if(/^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$/i.test(u))return u;
    if(/^https?:\/\/[^\s"'<>]+$/i.test(u))return u;
    if(/^\/(?!\/)[^\s"'<>]*$/i.test(u))return u;
    return "";
  }
  var lines=s.split("\n"), out=[], i=0;
  function inline(txt){
    var h=esc(txt);
    h=h.replace(/`([^`\n]+)`/g,"<code>$1</code>");
    h=h.replace(/\*\*([^*\n]+)\*\*/g,"<strong>$1</strong>");
    h=h.replace(/\*([^*\n]+)\*/g,"<em>$1</em>");
    // 图片先于链接处理；只允许 http(s)、同源绝对路径与 data:image/*（杜绝 javascript: 等）
    var imgs=[];
    h=h.replace(/!\[([^\]\n]*)\]\(([^)\s]+)\)/g,function(m,alt,url){
      var src=safeImgSrc(url);
      if(!src)return m;
      var idx=imgs.length;
      imgs.push('<img class="md-img" src="'+src+'" alt="'+alt+'" loading="lazy">');
      return "\u0000IMG"+idx+"\u0000";
    });
    // 消息里出现的本机图片路径直接展示（服务端按 DATA_DIR / Documents 白名单校验）
    h=h.replace(/(^|[\s(])(~?\/[\w./\-]+\.(?:png|jpg|jpeg|gif|webp))/gi,function(m,pre,path){
      return pre+'<img class="md-img" src="'+API_PREFIX+'/api/media?path='+
        encodeURIComponent(path)+'&token='+encodeURIComponent(TOKEN)+
        '" alt="'+path+'" loading="lazy" onerror="this.remove()">';
    });
    h=h.replace(/\u0000IMG(\d+)\u0000/g,function(_,idx){return imgs[Number(idx)]||""});
    h=h.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return h;
  }
  while(i<lines.length){
    var line=lines[i];
    if(/^\u0000CODE(\d+)\u0000$/.test(line.trim())){
      out.push(line.trim());i++;continue;
    }
    var hm=line.match(/^(#{1,4})\s+(.+)$/);
    if(hm){
      var lvl=hm[1].length;
      out.push("<h"+lvl+" class='md-h'>"+inline(hm[2])+"</h"+lvl+">");
      i++;continue;
    }
    if(/^>\s?/.test(line)){
      var bq=[];
      while(i<lines.length&&/^>\s?/.test(lines[i])){bq.push(inline(lines[i].replace(/^>\s?/,"")));i++}
      out.push("<blockquote class='md-quote'>"+bq.join("<br>")+"</blockquote>");
      continue;
    }
    if(/^\s*[-*]\s+/.test(line)){
      var ul=[];
      while(i<lines.length&&/^\s*[-*]\s+/.test(lines[i])){ul.push("<li>"+inline(lines[i].replace(/^\s*[-*]\s+/,""))+"</li>");i++}
      out.push("<ul class='md-list'>"+ul.join("")+"</ul>");
      continue;
    }
    if(/^\s*\d+\.\s+/.test(line)){
      var ol=[];
      while(i<lines.length&&/^\s*\d+\.\s+/.test(lines[i])){ol.push("<li>"+inline(lines[i].replace(/^\s*\d+\.\s+/,""))+"</li>");i++}
      out.push("<ol class='md-list'>"+ol.join("")+"</ol>");
      continue;
    }
    if(line.indexOf("|")>=0 && i+1<lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i+1])){
      var splitRow=function(r){return r.trim().replace(/^\||\|$/g,"").split("|").map(function(c){return inline(c.trim())})};
      var ths=splitRow(line);
      i+=2;
      var trs=[];
      while(i<lines.length && lines[i].indexOf("|")>=0 && lines[i].trim()){
        trs.push("<tr>"+splitRow(lines[i]).map(function(c){return "<td>"+c+"</td>"}).join("")+"</tr>");
        i++;
      }
      out.push("<table class='md-table'><thead><tr>"+ths.map(function(c){return "<th>"+c+"</th>"}).join("")+
        "</tr></thead><tbody>"+trs.join("")+"</tbody></table>");
      continue;
    }
    if(/^\s*([-*_])\1{2,}\s*$/.test(line)){
      out.push("<hr class='md-hr'>");
      i++;continue;
    }
    if(!line.trim()){out.push("");i++;continue;}
    var para=[];
    while(i<lines.length && lines[i].trim() && !/^(#{1,4}\s|>\s?|\s*[-*]\s+|\s*\d+\.\s+|\s*([-*_])\1{2,}\s*$|\u0000CODE\d+\u0000$)/.test(lines[i])){
      para.push(inline(lines[i]));i++;
    }
    out.push("<p class='md-p'>"+para.join("<br>")+"</p>");
  }
  var html=out.join("\n").replace(/\u0000CODE(\d+)\u0000/g,function(_,idx){return blocks[Number(idx)]||""});
  return html;
}

function bindCopyButtons(root){
  root.querySelectorAll("[data-copy-code]").forEach(function(btn){
    btn.onclick=function(){
      var wrap=btn.closest(".md-code-wrap");
      var code=wrap&&wrap.querySelector("pre code");
      if(code)copyText(code.textContent||"");
    };
  });
}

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

var CONN_STATE="offline";
function setConnStatus(state){
  CONN_STATE=state;
  var el=document.getElementById("conn-status");
  if(!el)return;
  el.classList.remove("online","reconnecting","offline");
  el.classList.add(state);
  var label=t(state==="online"?"在线":(state==="reconnecting"?"重连中":"离线"));
  var tip=t(state==="online"?"实时连接正常":(state==="reconnecting"?"WebSocket 断开，正在自动重连…":"与网关失去连接，请检查服务是否运行"));
  var txt=el.querySelector(".conn-label");
  if(txt)txt.textContent=label;
  el.title=tip;
}

function showGate(){
  document.getElementById("token-gate").classList.remove("hidden");
  document.querySelector(".topbar").style.display="none";
  var sh=document.querySelector(".app-shell");
  if(sh)sh.style.display="none";
  setConnStatus("offline");
}
function hideGate(){
  document.getElementById("token-gate").classList.add("hidden");
  document.querySelector(".topbar").style.display="";
  var sh=document.querySelector(".app-shell");
  if(sh)sh.style.display="";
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
  runViewCleanups();
  document.querySelectorAll("#nav a").forEach(function(a){
    a.classList.toggle("active",a.dataset.route===name)});
  var sb=document.getElementById("sidebar");
  if(sb && window.innerWidth<860 && !sb.classList.contains("collapsed")){
    sb.classList.add("collapsed");
    localStorage.setItem("jarvis-sidebar-collapsed","1");
  }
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
var FROZEN=false;
var PENDING_COUNT=0;
function applyNavFeatures(){
  var dz=document.querySelector('#nav a[data-route="devzones"]');
  if(dz)dz.style.display=FEATURES.devzones?"":"none";
  var bt=document.querySelector('#nav a[data-route="bots"]');
  if(bt)bt.style.display=FEATURES.bots?"":"none";
}

function updateGlobalControls(pending, frozen){
  var prevPending=PENDING_COUNT;
  PENDING_COUNT=Number(pending||0);
  FROZEN=!!frozen;
  var pBtn=document.getElementById("pending-btn");
  var pCnt=document.getElementById("pending-count");
  if(pBtn&&pCnt){
    pCnt.textContent=String(PENDING_COUNT);
    pCnt.classList.toggle("hidden", PENDING_COUNT<=0);
    pBtn.classList.toggle("has-pending", PENDING_COUNT>0);
  }
  if(PENDING_COUNT>prevPending && TOKEN){
    toast(t("有新的待确认操作，请点击顶栏「待确认」处理"));
  }
  var fBtn=document.getElementById("freeze-btn");
  var fBan=document.getElementById("freeze-banner");
  if(fBtn){
    fBtn.textContent=FROZEN?("🔒 "+t("已冻结")):("❄ "+t("冻结"));
    fBtn.classList.toggle("danger", FROZEN);
  }
  if(fBan){
    fBan.classList.toggle("hidden", !FROZEN);
  }
}

async function setGlobalFreeze(next){
  var msg=next
    ? t("确认启用全局冻结？启用后将立即阻断所有非只读操作及定时任务自动执行。")
    : t("确认解除全局冻结？解除后工具执行与定时任务将恢复正常。");
  if(!confirm(msg))return false;
  try{
    var r=await api("POST","/api/freeze",{frozen:!!next});
    updateGlobalControls(PENDING_COUNT, r.frozen);
    toast(r.frozen?t("已启用全局冻结"):t("已解除全局冻结"));
    return true;
  }catch(e){
    toast(e.message,true);
    return false;
  }
}

function openConfirmCenter(){
  var existing=document.getElementById("global-confirm-drawer");
  if(existing){existing.remove();return}
  var d=document.createElement("div");
  d.id="global-confirm-drawer";
  d.className="drawer";
  d.innerHTML="<div class=drawer-body style='max-width:720px'>"+
    "<div class=drawer-head><h2>"+t("全局待确认中心")+"</h2>"+
    "<button class='btn' id=gc-refresh>"+t("刷新")+"</button>"+
    "<button class='btn' id=gc-close>"+t("关闭")+"</button></div>"+
    "<p class=meta>"+t("汇总所有入口（工作区、工作流、快捷指令、定时任务、外部通道）等待人工确认的敏感操作。权限引擎 v2 仅对高风险动作逐次确认，不写入永久放行规则。")+"</p>"+
    "<div id=gc-list style='margin-top:10px'>"+t("加载中…")+"</div></div>";
  document.body.appendChild(d);
  d.querySelector("#gc-close").onclick=function(){d.remove()};
  d.querySelector("#gc-refresh").onclick=renderList;

  async function renderList(){
    var box=d.querySelector("#gc-list");
    try{
      var items=await api("GET","/api/confirm");
      updateGlobalControls(items.length, FROZEN);
      if(!items.length){
        box.innerHTML="<div class=empty>"+t("(当前没有待确认操作)")+"</div>";
        return;
      }
      box.innerHTML=items.map(function(a){
        return "<div class=warn-box style='margin-bottom:10px'>"+
          "<div><b>"+t("⏸ 等待确认：")+esc(a.summary||a.tool_name)+"</b></div>"+
          "<div class=meta style='margin:4px 0'>"+
          t("工具 ")+"<code>"+esc(a.tool_name)+"</code>"+
          " · "+t("风险 ")+"<span class='badge destructive'>"+esc(a.risk_level||"critical")+"</span>"+
          " · "+t("会话 ")+"<span class=mono>"+esc(a.session_id||"—")+"</span>"+
          " · "+t("超时时间 ")+esc(fmtTime(a.expires_at).slice(11,16))+"</div>"+
          "<div class=actions style='margin-top:8px'>"+
          "<button class='btn sm primary' data-gc-ok='"+esc(a.action_id)+"'>"+t("批准（仅本次）")+"</button> "+
          "<button class='btn sm danger' data-gc-no='"+esc(a.action_id)+"'>"+t("拒绝")+"</button></div></div>";
      }).join("");
      box.querySelectorAll("[data-gc-ok]").forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/confirm",{action_id:b.dataset.gcOk,decision:"approve"});
            toast(t("已批准"));renderList();pollStatus();}
          catch(e){toast(e.message,true)}
        };
      });
      box.querySelectorAll("[data-gc-no]").forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/confirm",{action_id:b.dataset.gcNo,decision:"reject"});
            toast(t("已拒绝"));renderList();pollStatus();}
          catch(e){toast(e.message,true)}
        };
      });
    }catch(e){
      box.innerHTML="<div class=empty>"+esc(e.message)+"</div>";
    }
  }
  renderList();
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
    if(s.authenticated){updateGlobalControls(s.pending, s.frozen);}
    document.getElementById("ver").textContent="v"+s.version;
    if(CONN_STATE==="offline"){
      setConnStatus(ws && ws.readyState===1 ? "online" : "reconnecting");
    }
  }catch(e){
    document.getElementById("ver").textContent=t("离线");
    setConnStatus("offline");
  }
}

function openOnboardingWizard(){
  if(document.getElementById("onboarding-drawer"))return;
  var d=document.createElement("div");
  d.id="onboarding-drawer";
  d.className="drawer";
  var curTheme=localStorage.getItem("jarvis-theme")||"night";
  var curLang=typeof getLang==="function"?getLang():"zh-CN";
  d.innerHTML="<div class=drawer-body style='max-width:600px'>"+
    "<div class=drawer-head><h2>◈ "+t("欢迎使用 my-jarvis")+"</h2>"+
    "<button class='btn sm' id=ob-skip>"+t("稍后配置")+"</button></div>"+
    "<p class=meta>"+t("检测到尚未配置模型 API Key。完成以下两步即可开始对话并自动化操作电脑：")+"</p>"+
    "<div class=panel style='margin-top:12px'>"+
    "<h3>1. "+t("界面语言与风格")+"</h3>"+
    "<div class=form-row>"+
    "<div><label>"+t("语言")+"</label><select id=ob-lang>"+
    "<option value='zh-CN'>简体中文</option><option value='zh-TW'>繁體中文</option><option value='en'>English</option></select></div>"+
    "<div><label>"+t("主题")+"</label><select id=ob-theme>"+
    "<option value='night'>"+t("夜空")+"</option><option value='paper'>"+t("纸白")+"</option>"+
    "<option value='amber'>"+t("琥珀")+"</option><option value='forest'>"+t("森林")+"</option></select></div></div></div>"+
    "<div class=panel style='margin-top:10px'>"+
    "<h3>2. "+t("配置首个模型（密钥仅存系统钥匙串）")+"</h3>"+
    "<p class=meta>"+t("支持 OpenAI / DeepSeek / Moonshot / 智谱 / 通义 / Ollama / LM Studio 等，填好后点「测试连接」验证即可。")+"</p>"+
    "<div style='display:flex;gap:10px;margin-top:10px'>"+
    "<button class='btn primary' id=ob-go-model>"+t("前往配置模型 →")+"</button>"+
    "<button class='btn' id=ob-dismiss>"+t("不再提示")+"</button></div></div></div>";
  document.body.appendChild(d);
  d.querySelector("#ob-lang").value=curLang;
  d.querySelector("#ob-theme").value=curTheme;
  d.querySelector("#ob-theme").onchange=function(){applyTheme(this.value)};
  d.querySelector("#ob-lang").onchange=async function(){
    var l=this.value;
    try{await api("PUT","/api/config",{system:{lang:l}})}catch(e){}
    if(typeof setLang==="function")setLang(l);
  };
  d.querySelector("#ob-skip").onclick=function(){d.remove()};
  d.querySelector("#ob-dismiss").onclick=function(){
    localStorage.setItem("jarvis-onboarding-dismissed","1");
    d.remove();
  };
  d.querySelector("#ob-go-model").onclick=function(){
    d.remove();
    location.hash="#/config";
  };
}

function checkOnboarding(){
  if(localStorage.getItem("jarvis-onboarding-dismissed")==="1")return;
  api("GET","/api/config").then(function(cfg){
    var ks=(cfg&&cfg.key_status)||{};
    var routes=(cfg&&cfg.model_routes)||[];
    if(!ks.has_key && !routes.some(function(r){return r.has_key})){
      openOnboardingWizard();
    }
  }).catch(function(){});
}

function openCommandPalette(){
  var existing=document.getElementById("cmdk-overlay");
  if(existing){existing.remove();return}
  var ov=document.createElement("div");
  ov.id="cmdk-overlay";
  ov.className="drawer";
  ov.innerHTML="<div class='drawer-body cmdk-box'>"+
    "<div style='display:flex;gap:8px;align-items:center'>"+
    "<input type=text id=cmdk-inp placeholder='"+t("搜索工作区、聊天、记忆、技能、快捷指令、工作流或页面…")+"' autocomplete=off style='flex:1'>"+
    "<button class='btn sm' id=cmdk-close>ESC</button></div>"+
    "<div id=cmdk-results class='cmdk-results'></div></div>";
  document.body.appendChild(ov);
  var inp=ov.querySelector("#cmdk-inp");
  var res=ov.querySelector("#cmdk-results");
  var timer=null;
  var cursor=-1;

  var NAV_ITEMS=[
    {label:t("总览 (Today)"),href:"#/today"},
    {label:t("工作区"),href:"#/workspaces"},
    {label:t("机器人"),href:"#/bots"},
    {label:t("笔记本"),href:"#/notebooks"},
    {label:t("技能"),href:"#/skills"},
    {label:t("快捷指令"),href:"#/shortcuts"},
    {label:t("工作流"),href:"#/workflows"},
    {label:t("定时任务"),href:"#/schedules"},
    {label:t("开发区"),href:"#/devzones"},
    {label:t("连接器"),href:"#/connectors"},
    {label:t("通道"),href:"#/channels"},
    {label:t("记忆"),href:"#/memories"},
    {label:t("审计与用量"),href:"#/audit"},
    {label:t("配置"),href:"#/config"}
  ];

  function close(){ov.remove()}
  ov.querySelector("#cmdk-close").onclick=close;
  ov.onclick=function(e){if(e.target===ov)close()};

  function paletteRows(){return Array.prototype.slice.call(res.querySelectorAll(".cmdk-row"))}
  function setCursor(i){
    var rows=paletteRows();
    if(!rows.length){cursor=-1;return}
    cursor=Math.max(0,Math.min(i,rows.length-1));
    rows.forEach(function(r,idx){r.classList.toggle("active",idx===cursor)});
    rows[cursor].scrollIntoView({block:"nearest"});
  }
  function resetCursor(){cursor=-1;setCursor(0)}

  function renderQuick(q){
    var low=(q||"").trim().toLowerCase();
    var navHits=NAV_ITEMS.filter(function(x){return !low||x.label.toLowerCase().indexOf(low)>=0});
    var html="<div class='cmdk-sec'>"+t("快速跳转")+"</div>"+
      navHits.map(function(x){
        return "<div class='cmdk-row' data-href='"+esc(x.href)+"'><span>→ "+esc(x.label)+"</span><span class=meta>"+esc(x.href)+"</span></div>";
      }).join("")+
      "<div class='cmdk-sec'>"+t("系统操作")+"</div>"+
      "<div class='cmdk-row' data-act='confirm'><span>⏸ "+t("打开全局待确认中心")+"</span><span class=meta>"+PENDING_COUNT+"</span></div>"+
      "<div class='cmdk-row' data-act='freeze'><span>"+(FROZEN?"🔓 "+t("解除全局冻结"):"🔒 "+t("启用全局冻结"))+"</span></div>";
    res.innerHTML=html;
    bindRows();
    resetCursor();
  }

  function bindRows(){
    res.querySelectorAll("[data-href]").forEach(function(r){
      r.onclick=function(){location.hash=r.dataset.href;close()};
    });
    res.querySelectorAll("[data-ws]").forEach(function(r){
      r.onclick=function(){
        localStorage.setItem("jarvis-ws", r.dataset.ws);
        if(typeof WS_STATE!=="undefined")WS_STATE.current=r.dataset.ws;
        location.hash="#/workspaces";close();
      };
    });
    res.querySelectorAll("[data-act]").forEach(function(r){
      r.onclick=function(){
        close();
        if(r.dataset.act==="confirm")openConfirmCenter();
        else if(r.dataset.act==="freeze")setGlobalFreeze(!FROZEN);
      };
    });
  }

  async function doSearch(q){
    if(!q){renderQuick("");return}
    try{
      var d=await api("GET","/api/search?q="+encodeURIComponent(q)+"&limit=6");
      var parts=[];
      if((d.workspaces||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("工作区")+"</div>"+d.workspaces.map(function(w){
          return "<div class='cmdk-row' data-ws='"+esc(w.id)+"'><span>💬 "+esc(w.name)+"</span><span class=meta>"+esc(w.type)+"</span></div>";
        }).join(""));
      }
      if((d.messages||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("聊天记录")+"</div>"+d.messages.map(function(m){
          return "<div class='cmdk-row' data-ws='"+esc(m.workspace_id)+"'><span>"+esc(m.snippet)+"</span><span class=meta>"+esc(m.workspace_name)+"</span></div>";
        }).join(""));
      }
      if((d.memories||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("长期记忆")+"</div>"+d.memories.map(function(m){
          return "<div class='cmdk-row' data-href='#/memories'><span>🧠 "+esc(m.key)+" — "+esc(m.value)+"</span></div>";
        }).join(""));
      }
      if((d.skills||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("技能")+"</div>"+d.skills.map(function(s){
          return "<div class='cmdk-row' data-href='#/skills'><span>📘 "+esc(s.name)+"</span><span class=meta>"+esc(String(s.description||"").slice(0,50))+"</span></div>";
        }).join(""));
      }
      if((d.shortcuts||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("快捷指令")+"</div>"+d.shortcuts.map(function(s){
          return "<div class='cmdk-row' data-href='#/shortcuts'><span>⚡ "+esc(s.name)+"</span><span class=meta>"+esc(s.category||"")+"</span></div>";
        }).join(""));
      }
      if((d.workflows||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("工作流")+"</div>"+d.workflows.map(function(w){
          return "<div class='cmdk-row' data-href='#/workflows'><span>🔀 "+esc(w.id)+"</span><span class=meta>"+esc(String(w.description||"").slice(0,50))+"</span></div>";
        }).join(""));
      }
      if((d.notebooks||[]).length){
        parts.push("<div class='cmdk-sec'>"+t("笔记本")+"</div>"+d.notebooks.map(function(n){
          return "<div class='cmdk-row' data-href='#/notebooks'><span>📓 "+esc(n.title)+"</span></div>";
        }).join(""));
      }
      if(!parts.length){renderQuick(q);return}
      res.innerHTML=parts.join("");
      bindRows();
      resetCursor();
    }catch(e){res.innerHTML="<div class=empty>"+esc(e.message)+"</div>";cursor=-1}
  }

  inp.oninput=function(){
    clearTimeout(timer);
    var v=inp.value.trim();
    timer=setTimeout(function(){doSearch(v)}, 180);
  };
  inp.onkeydown=function(e){
    if(e.key==="Escape"){close();return}
    if(e.key==="ArrowDown"){e.preventDefault();setCursor(cursor+1)}
    else if(e.key==="ArrowUp"){e.preventDefault();setCursor(cursor-1)}
    else if(e.key==="Enter"){
      var rows=paletteRows();
      if(cursor>=0&&cursor<rows.length){e.preventDefault();rows[cursor].click()}
    }
  };
  renderQuick("");
  inp.focus();
}

function boot(){
  applyTheme(localStorage.getItem("jarvis-theme")||"night");
  translateStatic();
  var sb=document.getElementById("sidebar");
  if(sb && localStorage.getItem("jarvis-sidebar-collapsed")==="1")sb.classList.add("collapsed");
  var sbBtn=document.getElementById("sidebar-toggle");
  if(sbBtn && sb){
    sbBtn.onclick=function(){
      sb.classList.toggle("collapsed");
      localStorage.setItem("jarvis-sidebar-collapsed", sb.classList.contains("collapsed")?"1":"0");
    };
  }
  var cmdkBtn=document.getElementById("cmdk-btn");
  if(cmdkBtn)cmdkBtn.onclick=openCommandPalette;
  var themeBtn=document.getElementById("theme-btn");
  if(themeBtn){
    themeBtn.title=t("快速切换主题");
    themeBtn.onclick=function(){
      var cur=localStorage.getItem("jarvis-theme")||"night";
      var i=THEMES.indexOf(cur);
      var next=THEMES[(i+1)%THEMES.length];
      applyTheme(next);
      toast(t("已切换主题：")+t({"night":"夜空","paper":"纸白","amber":"琥珀","forest":"森林"}[next]||next));
    };
  }
  setConnStatus("reconnecting");
  document.addEventListener("keydown",function(e){
    if((e.metaKey||e.ctrlKey) && e.key.toLowerCase()==="k"){
      e.preventDefault();
      if(TOKEN)openCommandPalette();
    }else if(e.key==="Escape"){
      if(document.querySelector(".cmdk-mask"))return;
      var drawers=document.querySelectorAll(".drawer");
      if(drawers.length){drawers[drawers.length-1].remove()}
    }
  });
  var pBtn=document.getElementById("pending-btn");
  if(pBtn)pBtn.onclick=openConfirmCenter;
  var fBtn=document.getElementById("freeze-btn");
  if(fBtn)fBtn.onclick=function(){setGlobalFreeze(!FROZEN)};
  var fOff=document.getElementById("freeze-banner-off");
  if(fOff)fOff.onclick=function(){setGlobalFreeze(false)};
  if(location.hash && location.hash.indexOf("#/login?")===0){
    var usp=new URLSearchParams(location.hash.slice("#/login?".length));
    var hashTok=(usp.get("token")||"").trim();
    if(hashTok){
      TOKEN=hashTok;
      localStorage.setItem("jarvis-token", TOKEN);
      history.replaceState(null, "", location.pathname + "#/workspaces");
    }
  }
  document.getElementById("gate-btn").onclick=async function(){
    var btn=document.getElementById("gate-btn");
    TOKEN=document.getElementById("gate-input").value.trim();
    if(!TOKEN){toast(t("请输入 token"),true);return}
    btn.disabled=true;btn.textContent=t("验证中…");
    try{
      await api("GET","/api/status");
      localStorage.setItem("jarvis-token",TOKEN);
      hideGate();route();pollStatus();checkOnboarding();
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
      .then(function(){hideGate();route();checkOnboarding();})
      .catch(function(){showGate()});
  }else{
    showGate();
  }
  pollStatus();setInterval(pollStatus,8000);
}


var ws=null, wsHandler=null, wsReconnectTimer=null;
function connectWS(onMsg){
  wsHandler=onMsg;
  if(wsReconnectTimer){clearTimeout(wsReconnectTimer);wsReconnectTimer=null}
  if(ws){try{ws.close()}catch(e){}}
  ws=null;
  if(!TOKEN){setConnStatus("offline");return}
  var wsProto=location.protocol==="https:"?"wss://":"ws://";
  var cur=new WebSocket(wsProto+location.host+API_PREFIX+"/api/ws?token="+encodeURIComponent(TOKEN));
  ws=cur;
  cur.onopen=function(){if(ws===cur)setConnStatus("online")};
  cur.onmessage=function(e){try{wsHandler(JSON.parse(e.data))}catch(err){console.error(err)}};
  cur.onerror=function(){if(ws===cur)setConnStatus("offline")};
  cur.onclose=function(){
    if(ws!==cur)return;
    ws=null;
    setConnStatus("reconnecting");
    wsReconnectTimer=setTimeout(function(){
      wsReconnectTimer=null;
      if(wsHandler)connectWS(wsHandler);
    },3000);
  };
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
        "<button class='btn sm primary' data-cok='"+esc(a.action_id)+"'>"+t("批准（仅本次）")+"</button> "+
        "<button class='btn sm danger' data-cno='"+esc(a.action_id)+"'>"+t("拒绝")+"</button></div>"+
        "<div class=meta style='margin:0'>"+t("工具 ")+esc(a.tool_name)+t(" · 风险 ")+esc(a.risk_level||"")+
        t(" · 超时时间 ")+esc(fmtTime(a.expires_at).slice(11,16))+"</div></div>";
    }).join(""):"<div class=meta style='margin-top:12px'>"+t("执行中…（如需确认会出现在这里）")+"</div>";
    [["[data-cok]","cok","approve"],["[data-cno]","cno","reject"]
    ].forEach(function(spec){
      el.querySelectorAll(spec[0]).forEach(function(b){
        b.onclick=async function(){
          try{await api("POST","/api/confirm",{action_id:b.dataset[spec[1]],decision:spec[2]})}
          catch(e){toast(e.message,true)}tick();pollStatus();
        };
      });
    });
  }
  tick();
  timer=setInterval(tick,1500);
  return {stop:function(){stopped=true;if(timer)clearInterval(timer);el.innerHTML="";}};
}
