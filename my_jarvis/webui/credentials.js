
"use strict";

var CR_TYPES = ["web", "ssh", "db", "redis", "envvar"];
var CR_FIELDS = {
  web: [
    {key:"username", label:"用户名"},
    {key:"password", label:"密码", secret:true}
  ],
  ssh: [
    {key:"host", label:"主机"},
    {key:"port", label:"端口（可选）", optional:true},
    {key:"server_user", label:"用户名"},
    {key:"password", label:"密码（使用密钥时留空）", secret:true, optional:true},
    {key:"private_key", label:"私钥（可选）", secret:true, optional:true},
    {key:"key_path", label:"私钥路径（可选）", optional:true},
    {key:"passphrase", label:"口令（可选）", secret:true, optional:true}
  ],
  db: [
    {key:"protocol", label:"协议（mysql/postgres）", options:["mysql","postgres"]},
    {key:"host", label:"主机"},
    {key:"port", label:"端口（可选）", optional:true},
    {key:"server_user", label:"用户名"},
    {key:"password", label:"密码", secret:true},
    {key:"database", label:"数据库（可选）", optional:true}
  ],
  redis: [
    {key:"host", label:"主机"},
    {key:"port", label:"端口（可选）", optional:true},
    {key:"password", label:"密码（可选）", secret:true, optional:true}
  ],
  envvar: []
};
var CR_VERIFY_FIELDS = {
  web:["username","password"],
  ssh:["host","port","server_user","password","key_path","passphrase"],
  db:["protocol","host","port","server_user","password","database"],
  redis:["host","port","password"],
  envvar:[]
};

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
  el.querySelector("#cr-add").onclick=function(){openCredentialForm(null,"add")};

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

  function verificationBadge(v){
    if(v.status==="valid")return "<span class='badge active'>"+t("验证通过")+"</span>";
    if(v.status==="invalid"||v.status==="failed")return "<span class='badge destructive'>"+t("验证失败")+"</span>";
    if(v.status==="unsupported")return "<span class='badge disabled'>"+t("不支持验证")+"</span>";
    return "";
  }

  function renderList(){
    var q=(el.querySelector("#cr-q").value||"").toLowerCase();
    var shown=credentials.filter(function(c){
      return !q||[c.label,c.type,(c.tags||[]).join(" ")].join(" ").toLowerCase().indexOf(q)>=0;
    });
    el.querySelector("#cr-list").innerHTML=shown.length?shown.map(function(c){
      var v=c.verification||{};
      return "<div class='pick-card cr-row' data-label='"+esc(c.label)+"'>"+
        "<div class=pick-head><b>"+esc(c.label)+"</b>"+
        "<span class='badge info'>"+esc(crTypeLabel(c.type))+"</span>"+
        (c.tags||[]).map(function(tag){return "<span class='badge readonly'>"+esc(tag)+"</span>"}).join(" ")+
        "<span class=spacer></span>"+verificationBadge(v)+
        "<button class='btn sm' data-act=edit>"+t("修改")+"</button>"+
        "<button class='btn sm' data-act=rename>"+t("重命名")+"</button>"+
        "<button class='btn sm' data-act=verify>"+t("验证")+"</button></div>"+
        (v.checked_at?"<div class=meta>"+t("上次验证 ")+esc(v.checked_at)+"</div>":"")+
        "</div>";
    }).join(""):"<div class=empty>"+t("(无凭据)")+"</div>";
    el.querySelectorAll(".cr-row[data-label]").forEach(function(row){
      var c=credentials.find(function(x){return x.label===row.dataset.label});
      row.querySelector("[data-act=edit]").onclick=function(){openCredentialForm(c,"edit")};
      row.querySelector("[data-act=rename]").onclick=function(){renameCredential(c)};
      row.querySelector("[data-act=verify]").onclick=function(){openCredentialForm(c,"verify")};
    });
  }

  function renameCredential(c){
    var name=prompt(t("重命名凭据"),c.label);
    if(name==null)return;
    name=String(name).trim();
    if(!name){toast(t("凭据标签必填"),true);return}
    if(name===c.label){toast(t("标签未变化"),true);return}
    if(!confirm(t("引用旧标签的脚本需要同步更新；确定重命名？")))return;
    api("POST","/api/credentials/agent-pwd/"+encodeURIComponent(c.label)+"/rename",
      {new_label:name})
      .then(function(){toast(t("已重命名"));load()})
      .catch(function(e){toast(e.message,true)});
  }

  function credentialFields(type, verify){
    if(type==="envvar"){
      return '<div id=ce-envrows></div>'+
        '<button type=button class="btn sm" id=ce-addenv>＋ '+t("添加环境变量")+'</button>';
    }
    // 验证与修改共用同一套类型表单：每种类型展示全部字段，与修改页保持一致。
    // 参与验证的字段可填；不参与的禁用并标注，避免"填了但被忽略"的误导。
    return (CR_FIELDS[type]||[]).map(function(f){
      var id="crf-"+f.key;
      var editable=!verify||(CR_VERIFY_FIELDS[type]||[]).indexOf(f.key)>=0;
      var label='<label for="'+id+'">'+esc(t(f.label))+'</label>';
      if(f.options){
        return label+'<select id="'+id+'" data-cr-field="'+esc(f.key)+'"'+(editable?"":" disabled")+'>'+
          f.options.map(function(x){return '<option>'+esc(x)+'</option>'}).join("")+'</select>';
      }
      var placeholder=editable&&f.optional?t("可选"):editable?"":t("不参与验证");
      return label+'<input id="'+id+'" type="'+(f.secret?"password":"text")+
        '" data-cr-field="'+esc(f.key)+'" autocomplete="off"'+(editable?"":" disabled")+
        (placeholder?" placeholder="+esc(placeholder):"")+'>';
    }).join("");
  }

  function addEnvRow(root){
    var box=(root||document).querySelector("#ce-envrows");
    if(!box)return;
    var row=document.createElement("div");
    row.className="form-row cr-envrow";
    row.innerHTML='<input type=text data-cr-key placeholder="KEY">'+
      '<input type=password data-cr-value placeholder="VALUE" autocomplete="off">';
    box.appendChild(row);
  }

  function crSendFields(lines){
    (lines||[]).forEach(function(line,index){
      setTimeout(function(){
        // 字段值只经已鉴权的隐藏 PTY WebSocket 发送，不进入 REST JSON/日志/数据库。
        var msg={t:"i",d:crB64encode(String(line==null?"":line)+"\n")};
        if(crActiveSocket&&crActiveSocket.readyState===1)crActiveSocket.send(JSON.stringify(msg));
      },index*40);
    });
  }

  var crActiveSocket=null;

  function collectFields(d, type){
    var values={};
    if(type==="envvar"){
      values.envvarPairs=[];
      d.querySelectorAll(".cr-envrow").forEach(function(row){
        var key=(row.querySelector("[data-cr-key]")||{}).value||"";
        var value=(row.querySelector("[data-cr-value]")||{}).value||"";
        if(key.trim())values.envvarPairs.push({key:key.trim(),value:value});
      });
      return values;
    }
    (CR_FIELDS[type]||[]).forEach(function(f){
      var node=d.querySelector('[data-cr-field="'+f.key+'"]');
      values[f.key]=node?node.value:"";
    });
    return values;
  }

  function crVerifySelection(type, values){
    // daemon 接受 --field 逗号列表：填了什么就按该类型的固定顺序验证什么。
    // envvar 按排序后的变量名序提示，值也要按这个顺序送入。
    if(type==="envvar"){
      var pairs=(values.envvarPairs||[]).filter(function(p){return p.key.trim()&&p.value})
        .sort(function(a,b){return a.key.trim()<b.key.trim()?-1:1});
      return {names:pairs.map(function(p){return p.key.trim()}),
              lines:pairs.map(function(p){return p.value})};
    }
    var names=[],lines=[];
    (CR_VERIFY_FIELDS[type]||[]).forEach(function(key){
      var value=values[key]||"";
      if(value){names.push(key);lines.push(value)}
    });
    return {names:names,lines:lines};
  }

  function crAddLines(type, values){
    // cred add 的提示顺序即表单字段顺序；envvar 以 KEY/VALUE 成对输入、空 key 结束。
    // 值为空的 envvar 对会被 CLI 重新提示而使后续输入错位，直接跳过。
    if(type==="envvar"){
      var lines=[];
      (values.envvarPairs||[]).forEach(function(p){
        if(p.key.trim()&&p.value)lines.push(p.key.trim(),p.value);
      });
      lines.push("");
      return lines;
    }
    return (CR_FIELDS[type]||[]).map(function(f){return values[f.key]||""});
  }

  function crSilentVerify(session, lines, done){
    // 无界面验证：不渲染终端，自动送入字段值后按退出码提示结论；
    // 会话结束即断开，网关会随 WebSocket 关闭终止隐藏 PTY。
    var ws=new WebSocket("ws://"+location.host+API_PREFIX+
      "/api/credentials/agent-pwd/pty/"+encodeURIComponent(session.sid)+"/ws?token="+encodeURIComponent(TOKEN));
    var finished=false;
    function finish(ok){
      if(finished)return;finished=true;
      if(crActiveSocket===ws)crActiveSocket=null;
      try{ws.close()}catch(e){}
      done(ok);
    }
    crActiveSocket=ws;
    ws.onopen=function(){crSendFields(lines)};
    ws.onmessage=function(e){
      try{
        var m=JSON.parse(e.data);
        if(m.t==="e")finish(m.code===0);
      }catch(err){}
    };
    ws.onerror=function(){finish(false)};
    ws.onclose=function(){finish(false)};
  }

  function openCredentialForm(c, mode){
    var edit=mode==="edit", verify=mode==="verify";
    var type=c?c.type:CR_TYPES[0];
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:560px'>"+
      "<div class=drawer-head><h2>"+(verify?t("验证凭据"):edit?t("修改凭据"):t("添加凭据"))+"</h2>"+
      "<button class='btn' id=ce-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=ce-next>"+(verify?t("验证"):t("保存并安全输入"))+"</button></div>"+
      "<label>"+t("凭据类型")+"</label><select id=ce-type "+(!verify&&!edit?"":"disabled")+">"+
      CR_TYPES.map(function(x){return "<option value='"+x+"'"+(type===x?" selected":"")+">"+esc(crTypeLabel(x))+"</option>"}).join("")+
      "</select>"+
      "<label>"+t("凭据标签")+"</label><input type=text id=ce-label "+(!verify&&!edit?"":"disabled")+" value=\""+esc(c?c.label:"")+"\" placeholder='example.com'>"+
      (verify?"":"<label>"+t("标签（逗号分隔）")+"</label><input type=text id=ce-tags value=\""+esc(c?(c.tags||[]).join(", "):"")+"\">")+
      "<div id=ce-fields>"+credentialFields(type, verify)+"</div>"+
      "<p class=meta id=ce-meta>"+(verify?t("填写对应字段后验证；值只用于本次验证，不写入凭据库。"):t("密码输入直接发送到 agent-pwd，不写入日志或数据库。"))+"</p></div>";
    document.body.appendChild(d);
    d.querySelector("#ce-close").onclick=function(){d.remove()};
    // #ce-addenv 随 #ce-fields 的 innerHTML 一起重建，每次渲染后都要重新绑定。
    function bindEnvAdd(){
      var btn=d.querySelector("#ce-addenv");
      if(btn)btn.onclick=function(){addEnvRow(d)};
    }
    d.querySelector("#ce-type").onchange=function(){
      type=this.value;
      d.querySelector("#ce-fields").innerHTML=credentialFields(type, verify);
      if(type==="envvar")addEnvRow(d);
      bindEnvAdd();
    };
    if(type==="envvar")addEnvRow(d);
    bindEnvAdd();

    d.querySelector("#ce-next").onclick=async function(){
      var label=d.querySelector("#ce-label").value.trim();
      var button=this;
      if(!label){toast(t("凭据标签必填"),true);return}
      var values=collectFields(d,type);
      button.disabled=true;
      try{
        if(verify){
          var sel=crVerifySelection(type,values);
          if(sel.error){toast(sel.error,true);button.disabled=false;return}
          if(!sel.names.length){toast(t("未选择验证字段"),true);button.disabled=false;return}
          button.textContent=t("验证中…");
          function finishVerify(ok,message){
            // 验证完成后保留弹层：恢复按钮、在弹层内展示结论，便于改值重试。
            button.disabled=false;button.textContent=t("验证");
            var text=message||(ok?t("验证通过"):t("验证失败"));
            var meta=d.querySelector("#ce-meta");
            if(meta)meta.textContent=text;
            toast(text,!ok);
            load();
          }
          var vr=await api("POST","/api/credentials/agent-pwd/"+encodeURIComponent(label)+"/verify/pty",
            {type:type,fields:sel.names,confirmed:true});
          if(vr.result){
            finishVerify(vr.result.status==="valid",
              vr.result.status==="valid"?null:(vr.result.message||t("验证失败")));
            return;
          }
          // 不打开终端：值仍只经已鉴权的隐藏 PTY WebSocket 发送，直接提示结论。
          crSilentVerify(vr.session,sel.lines,function(ok){
            finishVerify(ok,null);
          });
          return;
        }
        if(edit&&!confirm(t("将覆盖标签为「")+label+t("」的凭据，继续？"))){button.disabled=false;return}
        var tags=d.querySelector("#ce-tags").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
        var r=await api("POST","/api/credentials/agent-pwd/pty",
          {action:edit?"update":"add",type:type,label:label,tags:tags});
        d.remove();
        startCredentialPty({session:r.session,lines:crAddLines(type,values),
          success:t("凭据已保存")});
      }catch(e){toast(e.message,true);button.disabled=false;
        if(verify)button.textContent=t("验证")}
    };
  }

  function startCredentialPty(options){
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
      crActiveSocket=ws;
      ws.onopen=function(){
        term.focus();status.textContent="";
        crSendFields(options.lines||[]);
      };
      ws.onmessage=function(e){
        try{
          var m=JSON.parse(e.data);
          if(m.t==="o")term.write(crB64decode(m.d));
          else if(m.t==="e"){
            status.textContent=t("进程退出代码 ")+m.code;
            term.write("\r\n["+t("进程退出代码 ")+m.code+"]\r\n");
            if(m.code===0){toast(options.success||t("凭据已保存"));load()}
          }
        }catch(err){console.error(err)}
      };
      ws.onerror=function(){status.textContent=t("安全输入连接失败")};
      ws.onclose=function(){if(crActiveSocket===ws)crActiveSocket=null};
      term.onData(function(data){
        if(ws&&ws.readyState===1)ws.send(JSON.stringify({t:"i",d:crB64encode(data)}));
      });
    }

    d.querySelector("#cp-close").onclick=function(){
      if(ws)try{ws.close()}catch(e){}
      crActiveSocket=null;d.remove();
    };
    if(!options.session){status.textContent=t("缺少安全输入会话");return}
    open(options.session);
  }

  load();
}
