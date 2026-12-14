
"use strict";

var CR_TYPES = ["web", "ssh", "db", "redis", "envvar"];

function crTypeLabel(type){
  return {web:"Web", ssh:"SSH", db:"Database", redis:"Redis", envvar:"Env"}[type] || type;
}

function crB64encode(text){
  var bytes=new TextEncoder().encode(text),bin="";
  bytes.forEach(function(b){bin+=String.fromCharCode(b)});
  return btoa(bin);
}

function crB64decode(text){
  var bin=atob(text),bytes=new Uint8Array(bin.length);
  for(var i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
  return bytes;
}

function renderCredentialsTab(el){
  el.innerHTML=
   '<div class="panel"><h3>'+t("密码管理")+' · agent-pwd / jarvis</h3>'+
   '<p class=meta>'+t("固定使用 jarvis 保险库；只管理凭据元数据，不显示或保存密码明文。")+'</p>'+
   '<div id=cr-status>'+t("加载中…")+'</div>'+
   '<div class=pick-foot><span class="meta" id=cr-hint></span><span class=grow></span>'+
   '<button class="btn sm" id=cr-refresh>'+t("刷新")+'</button></div></div>'+
   '<div class="panel"><div class=pick-foot><h3>'+t("凭据")+'</h3><span class=grow></span>'+
   '<input type=text id=cr-q placeholder="'+t("搜索凭据")+'" style="max-width:220px;margin:0 8px">'+
   '<button class="btn sm primary" id=cr-add>＋ '+t("添加凭据")+'</button></div>'+
   '<div id=cr-list>'+t("加载中…")+'</div></div>';

  var credentials=[];
  el.querySelector("#cr-q").oninput=function(){renderList()};
  el.querySelector("#cr-refresh").onclick=function(){load()};
  el.querySelector("#cr-add").onclick=function(){openCredentialEditor(null)};

  async function load(){
    try{
      var r=await api("GET","/api/credentials/agent-pwd/status");
      renderStatus(r.status);
    }catch(e){
      el.querySelector("#cr-status").innerHTML="<span class='badge destructive'>"+t("无法读取状态")+"</span>"+
        "<div class=meta>"+esc(e.message)+"</div>";
      el.querySelector("#cr-add").disabled=true;
    }
    try{
      var c=await api("GET","/api/credentials/agent-pwd/credentials");
      credentials=c.credentials||[];
      renderList();
    }catch(e){
      credentials=[];
      el.querySelector("#cr-list").innerHTML="<div class=empty>"+esc(e.message)+"</div>";
    }
  }

  function renderStatus(s){
    el.querySelector("#cr-status").innerHTML=
      "<span class='badge info'>"+t("自动解锁已启用")+"</span>"+
      (s.audit_ok?"<span class='badge readonly'>"+t("审计链正常")+"</span>":
        "<span class='badge destructive'>"+t("审计链异常")+"</span>")+
      "<span class=meta>"+t("保险库 ")+esc(s.vault)+(s.version?" · "+esc(s.version):"")+"</span>";
    el.querySelector("#cr-hint").textContent=t("查询、添加、修改和验证时会自动解锁；密码使用网关 token。");
    el.querySelector("#cr-add").disabled=false;
  }

  function renderList(){
    var q=(el.querySelector("#cr-q").value||"").toLowerCase();
    var shown=credentials.filter(function(c){
      return !q||[c.label,c.type,(c.tags||[]).join(" ")].join(" ").toLowerCase().indexOf(q)>=0;
    });
    el.querySelector("#cr-list").innerHTML=shown.length?shown.map(function(c){
      var v=c.verification||{};
      var vtext=v.status==="valid"?t("验证通过"):v.status==="invalid"?t("验证失败"):
        v.status==="unsupported"?t("不支持验证"):v.status==="failed"?t("验证失败"):t("未验证");
      var vclass=v.status==="valid"?"active":v.status==="invalid"||v.status==="failed"?"destructive":"disabled";
      return "<div class='pick-card cr-row' data-label='"+esc(c.label)+"'>"+
        "<div class=pick-head><b>"+esc(c.label)+"</b>"+
        "<span class='badge info'>"+esc(crTypeLabel(c.type))+"</span>"+
        (c.tags||[]).map(function(tag){return "<span class='badge readonly'>"+esc(tag)+"</span>"}).join(" ")+
        "<span class=spacer></span>"+
        "<span class='badge "+vclass+"'>"+esc(vtext)+"</span>"+
        "<button class='btn sm' data-act=edit>"+t("修改")+"</button>"+
        "<button class='btn sm' data-act=verify>"+t("验证")+"</button></div>"+
        (v.checked_at?"<div class=meta>"+t("上次验证 ")+esc(v.checked_at)+"</div>":"")+
        "</div>";
    }).join(""):"<div class=empty>"+t("(无凭据)")+"</div>";
    el.querySelectorAll(".cr-row[data-label]").forEach(function(row){
      var c=credentials.find(function(x){return x.label===row.dataset.label});
      row.querySelector("[data-act=edit]").onclick=function(){openCredentialEditor(c)};
      row.querySelector("[data-act=verify]").onclick=function(){verifyCredential(c)};
    });
  }

  function openCredentialEditor(c){
    var edit=!!c;
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:560px'>"+
      "<div class=drawer-head><h2>"+(edit?t("修改凭据"):t("添加凭据"))+"</h2>"+
      "<button class='btn' id=ce-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=ce-next>"+t("保存并安全输入")+"</button></div>"+
      "<label>"+t("凭据类型")+"</label><select id=ce-type "+(edit?"disabled":"")+">"+
      CR_TYPES.map(function(x){return "<option value='"+x+"'"+(c&&c.type===x?" selected":"")+">"+esc(crTypeLabel(x))+"</option>"}).join("")+
      "</select>"+
      "<label>"+t("凭据标签")+"</label><input type=text id=ce-label "+(edit?"disabled":"")+" value=\""+esc(c?c.label:"")+"\" placeholder='example.com'>"+
      "<label>"+t("标签（逗号分隔）")+"</label><input type=text id=ce-tags value=\""+esc(c?(c.tags||[]).join(", "):"")+"\">"+
      "<p class=meta>"+t("密码输入直接发送到 agent-pwd，不写入日志或数据库。")+"</p></div>";
    document.body.appendChild(d);
    d.querySelector("#ce-close").onclick=function(){d.remove()};
    d.querySelector("#ce-next").onclick=async function(){
      var label=d.querySelector("#ce-label").value.trim();
      var type=d.querySelector("#ce-type").value;
      var tags=d.querySelector("#ce-tags").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
      if(!label){toast(t("凭据标签必填"),true);return}
      if(edit&&!confirm(t("将覆盖标签为「")+label+t("」的凭据，继续？")))return;
      try{
        var r=await api("POST","/api/credentials/agent-pwd/pty",{action:edit?"update":"add",type:type,label:label,tags:tags});
        d.remove();startPty({action:edit?"update":"add",session:r.session});
      }catch(e){toast(e.message,true)}
    };
  }

  function verifyCredential(c){
    if(!confirm(t("验证将连接外部系统，继续？")))return;
    api("POST","/api/credentials/agent-pwd/"+encodeURIComponent(c.label)+"/verify",
      {type:c.type,confirmed:true})
      .then(function(r){
        if(r.result.status==="valid")toast(t("验证通过"));
        else if(r.result.status==="unsupported")toast(r.result.message||t("不支持验证"),true);
        else toast(r.result.message||t("验证失败"),true);
        load();
      }).catch(function(e){toast(e.message,true);load()});
  }

  function startPty(options){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:760px'>"+
      "<div class=drawer-head><h2>"+t("安全输入")+"</h2>"+
      "<button class='btn' id=cp-close>"+t("关闭")+"</button></div>"+
      "<p class=meta>"+t("密码输入直接发送到 agent-pwd，不写入日志或数据库。")+"</p>"+
      "<div id=cp-term class=cr-term></div><div class=meta id=cp-status></div></div>";
    document.body.appendChild(d);
    var term=new Terminal({cursorBlink:true,fontSize:12,theme:{
      background:"#03060b",foreground:"#d7e5f0",cursor:"#36c5f0"}});
    var termEl=d.querySelector("#cp-term");term.open(termEl);
    var status=d.querySelector("#cp-status");
    var ws=null;

    async function open(session){
      if(!window.Terminal){status.textContent=t("终端组件未加载");return}
      term.reset();status.textContent=t("正在启动安全输入…");
      ws=new WebSocket("ws://"+location.host+API_PREFIX+
        "/api/credentials/agent-pwd/pty/"+encodeURIComponent(session.sid)+"/ws?token="+encodeURIComponent(TOKEN));
      ws.onopen=function(){term.focus();status.textContent=""};
      ws.onmessage=function(e){
        try{
          var m=JSON.parse(e.data);
          if(m.t==="o")term.write(crB64decode(m.d));
          else if(m.t==="e"){
            status.textContent=t("进程退出代码 ")+m.code;
            term.write("\r\n["+t("进程退出代码 ")+m.code+"]\r\n");
            if(m.code===0){
              toast(t("凭据已保存"));
              load();
            }
          }
        }catch(err){console.error(err)}
      };
      ws.onerror=function(){status.textContent=t("安全输入连接失败")};
      term.onData(function(data){
        if(ws&&ws.readyState===1)ws.send(JSON.stringify({t:"i",d:crB64encode(data)}));
      });
    }

    d.querySelector("#cp-close").onclick=function(){
      if(ws)try{ws.close()}catch(e){}
      d.remove();
    };
    if(options.session)open(options.session);
    else api("POST","/api/credentials/agent-pwd/pty",options)
      .then(function(r){open(r.session)})
      .catch(function(e){status.textContent=e.message;toast(e.message,true)});
  }

  load();
}
