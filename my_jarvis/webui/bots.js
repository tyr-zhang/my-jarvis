
"use strict";

var BOT_STATE={current:localStorage.getItem("jarvis-bot")||null,
  mode:localStorage.getItem("jarvis-bot-mode")||"bots",
  list:[],groups:[]};
var BOT_EMOJIS=["🤖","🧭","🔍","✍️","⚖️","🤝","💰","🎯","🧠","🐱","🦊","☕"];
function currentGroup(){
  return BOT_STATE.groups.find(function(g){return g.id===BOT_STATE.current});
}
function currentBot(){
  return BOT_STATE.list.find(function(b){return b.id===BOT_STATE.current});
}

register("bots",{title:t("机器人"),full:true,render:async function(el){
  el.innerHTML=
   '<div class="page-head">'+
   '<h1>'+t("机器人")+'</h1>'+
   '<button class="btn primary" id="bot-new">'+t("新建机器人")+'</button>'+
   '<button class="btn" id="bot-group">'+t("新建群聊")+'</button>'+
   '<button class="btn" id="bot-tpl">'+t("人设模板")+'</button>'+
   '<button class="btn" id="bot-export">'+t("导出")+'</button>'+
   '<button class="btn" id="bot-import">'+t("导入")+'</button>'+
   '<span class="meta">'+t("自定义角色助手：独立会话与专属记忆；群聊里 @ 点名或由调度器自动接力")+'</span></div>'+
   '<div class="page-body fill"><div class="ws-layout">'+
   '<div class="ws-side"><div class="ws-side-head" style="padding:8px 10px">'+
   '<div class="tabs" id="bot-mode-tabs" style="border:none;margin:0">'+
   '<button data-m="bots" class="on">'+t("机器人")+'</button>'+
   '<button data-m="groups">'+t("群聊")+'</button></div></div>'+
   '<div class="ws-list" id="bot-list"></div></div>'+
   '<div class="ws-main"><div class="ws-head" id="bot-head"></div>'+
   '<div id="bot-memberbar"></div>'+
   '<div id="bot-log"></div>'+
   '<div id="mention-list"></div>'+
   '<form class="chat-form" id="bot-form">'+
   '<textarea id="bot-inp" rows="1" placeholder="'+t("说点什么…（Enter 发送，Shift+Enter 换行，群聊可 @机器人 点名）")+'" autocomplete="off"></textarea>'+
   '<button type="button" class="btn danger sm hidden" id="bot-stop" title="'+t("停止当前发言/接力")+'">■ '+t("停止")+'</button>'+
   '<button class="btn primary" id="bot-send">'+t("发送")+'</button></form></div></div></div>';

  el.querySelector("#bot-new").onclick=function(){openForm(null,null)};
  el.querySelector("#bot-group").onclick=openGroupCreate;
  el.querySelector("#bot-tpl").onclick=openTemplates;
  el.querySelector("#bot-export").onclick=async function(){
    try{
      var data=await api("GET","/api/bots/export");
      var blob=new Blob([JSON.stringify(data,null,2)],{type:"application/json"});
      var a=document.createElement("a");
      a.href=URL.createObjectURL(blob);
      a.download="jarvis-bots-"+new Date().toISOString().slice(0,10)+".json";
      a.click();URL.revokeObjectURL(a.href);
      toast(t("已导出 ")+(data.bots||[]).length+t(" 个机器人"));
    }catch(e){toast(e.message,true)}
  };
  el.querySelector("#bot-import").onclick=openImport;
  el.querySelectorAll("#bot-mode-tabs button").forEach(function(b){
    b.onclick=function(){
      BOT_STATE.mode=b.dataset.m;BOT_STATE.current=null;
      localStorage.setItem("jarvis-bot-mode",BOT_STATE.mode);
      el.querySelectorAll("#bot-mode-tabs button").forEach(function(x){
        x.classList.toggle("on",x===b)});
      loadSide();renderHead();
    };
  });
  if(BOT_STATE.mode==="groups"){
    el.querySelectorAll("#bot-mode-tabs button").forEach(function(x){
      x.classList.toggle("on",x.dataset.m==="groups")});
  }

  var log=el.querySelector("#bot-log");
  var mentionBox=el.querySelector("#mention-list");
  var inp=el.querySelector("#bot-inp");
  var stopBtn=el.querySelector("#bot-stop");
  var sendBtn=el.querySelector("#bot-send");
  var thinkingEl=null, streamEl=null, streamBuf="", isRunning=false;
  var runStartedAt=0, runTimer=null;
  onViewUnmount(function(){if(runTimer){clearInterval(runTimer);runTimer=null}runStartedAt=0});

  function autoGrow(){
    inp.style.height="auto";
    inp.style.height=Math.min(inp.scrollHeight, 160)+"px";
  }
  function draftKey(){ return BOT_STATE.current ? ("jarvis-bot-draft-"+BOT_STATE.current) : ""; }
  function restoreDraft(){
    var k=draftKey();
    inp.value=k ? (localStorage.getItem(k)||"") : "";
    autoGrow();
  }
  inp.addEventListener("input", function(){
    autoGrow();
    var k=draftKey();
    if(k){
      if(inp.value) localStorage.setItem(k, inp.value);
      else localStorage.removeItem(k);
    }
  });
  inp.addEventListener("keydown", function(e){
    if(e.key==="Enter" && !e.shiftKey && !e.isComposing){
      e.preventDefault();
      el.querySelector("#bot-form").dispatchEvent(new Event("submit",{cancelable:true}));
    }
  });

  function clearStream(){
    if(streamEl&&streamEl.parentNode)streamEl.parentNode.removeChild(streamEl);
    streamEl=null; streamBuf="";
  }
  function tickElapsed(){
    if(!thinkingEl)return;
    var node=thinkingEl.querySelector(".thinking-elapsed");
    if(node)node.textContent=Math.floor((Date.now()-runStartedAt)/1000)+"s";
  }
  function setRunning(on, statusText){
    isRunning=!!on;
    if(stopBtn)stopBtn.classList.toggle("hidden", !on);
    if(sendBtn)sendBtn.disabled=!!on;
    if(on){
      if(!runStartedAt){
        runStartedAt=Date.now();
        tickElapsed();
        runTimer=setInterval(tickElapsed,1000);
      }
      if(!thinkingEl){
        thinkingEl=document.createElement("div");
        thinkingEl.className="msg thinking";
        thinkingEl.innerHTML='<span class="thinking-dots"><span></span><span></span><span></span></span><span class="thinking-txt"></span><span class="thinking-elapsed mono"></span>';
        log.appendChild(thinkingEl);
      }
      var txtNode=thinkingEl.querySelector(".thinking-txt");
      if(txtNode)txtNode.textContent=statusText||t("正在思考与发言…");
      tickElapsed();
      log.scrollTop=1e9;
    }else{
      if(runTimer){clearInterval(runTimer);runTimer=null}
      runStartedAt=0;
      if(thinkingEl){
        if(thinkingEl.parentNode)thinkingEl.parentNode.removeChild(thinkingEl);
        thinkingEl=null;
      }
    }
  }
  if(stopBtn){
    stopBtn.onclick=function(){
      if(!BOT_STATE.current)return;
      sendWS({type:"cancel", workspace_id:BOT_STATE.current});
      setRunning(false);
    };
  }

  function scrollIfNearBottom(force){
    var near=(log.scrollHeight - log.scrollTop - log.clientHeight) < 80;
    if(force || near) log.scrollTop=log.scrollHeight;
  }

  function add(cls,text,sender){
    var near=(log.scrollHeight - log.scrollTop - log.clientHeight) < 80;
    var d=document.createElement("div");d.className="msg "+cls;
    if(sender&&sender.kind==="bot"){
      var s=document.createElement("span");s.className="g-sender";
      s.textContent="◈ "+sender.name;d.appendChild(s);
    }
    if(cls==="jarvis"){
      var body=document.createElement("div");body.className="md-body";
      body.innerHTML=(typeof renderMarkdown==="function")?renderMarkdown(text):esc(text);
      d.appendChild(body);
      if(typeof bindCopyButtons==="function")bindCopyButtons(body);
      var bar=document.createElement("div");bar.className="msg-actions";
      var cp=document.createElement("button");
      cp.type="button";cp.className="msg-copy-btn";cp.textContent=t("复制");
      cp.onclick=function(){if(typeof copyText==="function")copyText(text)};
      bar.appendChild(cp);d.appendChild(bar);
    }else{
      d.appendChild(document.createTextNode(text));
    }
    if(thinkingEl&&thinkingEl.parentNode===log){log.insertBefore(d,thinkingEl)}
    else{log.appendChild(d)}
    scrollIfNearBottom(cls==="user" || near);return d;
  }

  connectWS(function(o){
    if(!BOT_STATE.current||o.session_id!==BOT_STATE.current)return;
    if(o.type==="status"||o.type==="tool_event"||o.type==="task_progress"){
      setRunning(true, o.text||t("正在思考与发言…"));
      return;
    }
    if(o.type==="stream_delta"){
      if(!streamEl){
        streamEl=document.createElement("div");
        streamEl.className="msg jarvis streaming";
        if(thinkingEl&&thinkingEl.parentNode===log){log.insertBefore(streamEl,thinkingEl)}
        else{log.appendChild(streamEl)}
      }
      streamBuf+=(o.text||"");
      streamEl.textContent=streamBuf;
      log.scrollTop=1e9;
      return;
    }
    if(o.type==="cancelled"){
      clearStream();setRunning(false);
      add("debug","["+(o.text||t("已停止当前发言"))+"]");
      return;
    }
    if(o.type==="confirm_request"){
      var c=o.confirm;
      var d=add("confirm","["+t("需要确认 ")+c.risk_level+"] "+c.summary);
      var opts=[[t("批准（仅本次）"),"approve"],[t("拒绝"),"reject"]];
      opts.forEach(function(pair){
        var b=document.createElement("button");
        b.textContent=pair[0];
        if(pair[1]==="reject")b.className="no";
        b.onclick=function(){
          api("POST","/api/confirm",{action_id:c.action_id,decision:pair[1]})
            .catch(function(e){toast(e.message,true)});
          d.textContent="["+t("已")+(pair[1]==="reject"?t("拒绝"):t("批准"))+"] "+c.summary};
        d.appendChild(b);
      });
    } else if(o.type==="error"){clearStream();setRunning(false);add("confirm",o.text||"")}
    else if(o.type==="debug"){add("debug",o.text||"")}
    else if(o.text){
      clearStream();
      add("jarvis",o.text,o.sender);
      // 单聊收到回复立即收起思考态；群聊若后续无接力会在短延时后自然收起（新 status 到来会续期）
      if(BOT_STATE.mode!=="groups"){
        setRunning(false);
      }else{
        var curBuf=log.childNodes.length;
        setTimeout(function(){
          if(isRunning && log.childNodes.length===curBuf) setRunning(false);
        }, 1200);
      }
    }
  });

  el.querySelector("#bot-form").onsubmit=function(e){
    e.preventDefault();
    var txt=inp.value.trim();if(!txt)return;
    var ent=selectedEntity();
    if(!ent){
      toast(BOT_STATE.mode==="groups"?t("先选择或新建一个群聊"):t("先选择或新建一个机器人"),true);
      return}
    var isGroup=BOT_STATE.mode==="groups";
    add("user",txt);
    inp.value="";autoGrow();
    var k=draftKey();if(k)localStorage.removeItem(k);
    hideMention();
    setRunning(true, isGroup ? t("群聊调度中…") : t("正在思考…"));
    if(!sendWS({entrance:"web",text:txt,workspace_id:ent.id})){
      var url=isGroup?"/api/bot-groups/"+ent.id+"/chat"
                     :"/api/bots/"+ent.id+"/chat";
      api("POST",url,{text:txt})
        .then(function(d){setRunning(false);if(d.reply)add("jarvis",d.reply)})
        .catch(function(e){setRunning(false);add("confirm",t("发送失败: ")+e.message)});
    }
  };

  // 未选中机器人/群聊时禁用输入框与发送按钮（占位文案给引导）
  var sendBtn=el.querySelector("#bot-form button");
  function selectedEntity(){
    return BOT_STATE.mode==="groups"?currentGroup():currentBot();
  }
  function setComposerEnabled(on){
    inp.disabled=!on;
    sendBtn.disabled=!on;
    inp.placeholder=on
      ?t("说点什么…（群聊可 @机器人 点名）")
      :(BOT_STATE.mode==="groups"?t("先选择一个群聊再开始对话"):t("先选择一个机器人再开始对话"));
  }

  function hideMention(){mentionBox.innerHTML=""}
  inp.addEventListener("input",function(){
    if(BOT_STATE.mode!=="groups"){hideMention();return}
    var m=inp.value.match(/@([^\s@]*)$/);
    if(!m){hideMention();return}
    var g=currentGroup();if(!g){hideMention();return}
    var frag=(m[1]||"").toLowerCase();
    var hits=(g.members||[]).filter(function(x){
      return x.status==="active"&&(!frag||x.name.toLowerCase().indexOf(frag)>=0)});
    if(!hits.length){hideMention();return}
    mentionBox.innerHTML=hits.map(function(x,i){
      return "<button class='btn sm' data-nm='"+esc(x.name)+"'>"+
        esc(x.avatar_emoji||"🤖")+" "+esc(x.name)+"</button>"}).join(" ");
    mentionBox.querySelectorAll("[data-nm]").forEach(function(b){
      b.onclick=function(){
        inp.value=inp.value.replace(/@([^\s@]*)$/,"@"+b.dataset.nm+" ");
        inp.dispatchEvent(new Event("input"));
        inp.focus();hideMention();
      };
    });
  });

  function avatar(b,size){
    var inner=esc(b.avatar_emoji||"🤖");
    if(b.avatar_image){
      inner="<img class='bot-avatar-img' alt='"+esc(b.avatar_emoji||"")+
        "' src='"+API_PREFIX+"/api/bots/"+esc(b.id)+"/avatar?token="+encodeURIComponent(TOKEN)+"'>";
    }
    return "<span class='bot-avatar' style='background:"+(esc(b.avatar_color)||"var(--panel2)")+
      (size?";width:"+size+"px;height:"+size+"px;font-size:"+Math.round(size*0.55)+"px":"")+
      "'>"+inner+"</span>";
  }

  async function loadSide(){
    if(BOT_STATE.mode==="groups")await loadGroups();else await loadBots();
  }

  async function loadBots(){
    var items=await api("GET","/api/bots").catch(function(){return[]});
    BOT_STATE.list=items;
    if(BOT_STATE.current&&!items.find(function(b){return b.id===BOT_STATE.current})){
      BOT_STATE.current=null;localStorage.removeItem("jarvis-bot");
    }
    if(!BOT_STATE.current&&items.length){BOT_STATE.current=items[0].id;
      localStorage.setItem("jarvis-bot",BOT_STATE.current)}
    el.querySelector("#bot-list").innerHTML=items.length?items.map(function(b){
      var off=b.status!=="active";
      return "<div class='ws-item "+(b.id===BOT_STATE.current?"on":"")+"' data-id='"+esc(b.id)+"'>"+
        "<div class='bot-head'>"+avatar(b)+
        "<div><div class='nm'>"+esc(b.name)+(off?" <span class='dot-off'>●</span>":"")+"</div>"+
        "<div class='mt'>"+esc(b.title||"")+"</div></div></div>"+
        "<div class='mt'>"+fmtTime(b.last_active_at).slice(5,16)+"</div></div>";
    }).join(""):"<div class=empty>"+t("(还没有机器人——点「新建机器人」创建)")+"</div>";
    el.querySelectorAll("#bot-list .ws-item").forEach(function(it){
      it.onclick=function(){BOT_STATE.current=it.dataset.id;
        localStorage.setItem("jarvis-bot",BOT_STATE.current);
        loadBots();renderHead()};
    });
  }

  async function loadGroups(){
    var items=await api("GET","/api/bot-groups").catch(function(){return[]});
    BOT_STATE.groups=items;
    if(BOT_STATE.current&&!items.find(function(g){return g.id===BOT_STATE.current})){
      BOT_STATE.current=null;
    }
    if(!BOT_STATE.current&&items.length){BOT_STATE.current=items[0].id}
    el.querySelector("#bot-list").innerHTML=items.length?items.map(function(g){
      var on=(g.members||[]).filter(function(m){return m.status==="active"}).length;
      return "<div class='ws-item "+(g.id===BOT_STATE.current?"on":"")+"' data-id='"+esc(g.id)+"'>"+
        "<div class='nm'>👥 "+esc(g.name)+"</div>"+
        "<div class='mt'>"+on+"/"+(g.members||[]).length+t(" 个成员")+
        (g.auto_relay?" · "+t("接力"):" · "+t("仅点名"))+"</div>"+
        "<div class='mt'>"+fmtTime(g.last_active_at).slice(5,16)+"</div></div>";
    }).join(""):"<div class=empty>"+t("(还没有群聊——点「新建群聊」创建)")+"</div>";
    el.querySelectorAll("#bot-list .ws-item").forEach(function(it){
      it.onclick=function(){BOT_STATE.current=it.dataset.id;
        loadGroups();renderHead()};
    });
  }

  function renderHead(){
    var head=el.querySelector("#bot-head");
    var bar=el.querySelector("#bot-memberbar");
    bar.innerHTML="";
    setRunning(false);
    restoreDraft();
    log.innerHTML="";hideMention();
    setComposerEnabled(false);   // 各分支按选中状态再开启
    if(BOT_STATE.mode==="groups"){renderGroupHead(head);return}
    var b=currentBot();
    if(!b){head.innerHTML='<span class="meta" style="color:var(--dim)">'+
      t("未选择机器人")+'</span>';renderBotEmpty();return}
    setComposerEnabled(true);
    head.innerHTML=avatar(b,30)+
      "<h2>"+esc(b.name)+"</h2>"+
      (b.title?"<span class='meta'>"+esc(b.title)+"</span>":"")+
      (b.status!=="active"?"<span class='badge disabled'>"+t("已停用")+"</span>":"")+
      "<div class='spacer'></div>"+
      "<button class='btn sm' id='bh-edit'>"+t("设置")+"</button>"+
      "<button class='btn sm danger' id='bh-clear'>"+t("清除上下文")+"</button>"+
      "<button class='btn sm' id='bh-compact'>"+t("压缩上下文")+"</button>"+
      "<button class='btn sm danger' id='bh-del'>"+t("删除")+"</button>";
    head.querySelector("#bh-edit").onclick=function(){openForm(b,null)};
    head.querySelector("#bh-clear").onclick=async function(){
      if(!confirm(t("清除该机器人的上下文记忆？它将忘记之前的内容（聊天记录保留）。")))return;
      try{await api("POST","/api/workspaces/"+b.id+"/context/clear");
        add("debug","["+t("上下文已清除")+"]");toast(t("已清除"))}catch(e){toast(e.message,true)}
    };
    head.querySelector("#bh-compact").onclick=async function(){
      var btn=head.querySelector("#bh-compact");btn.disabled=true;
      try{
        var r=await api("POST","/api/workspaces/"+b.id+"/context/compact");
        if(r.ok===false){toast(r.error||t("压缩失败"),true);return}
        if(r.skipped){toast(t("上下文很短，无需压缩"));return}
        add("debug","["+t("上下文已压缩 ")+fmtTok(r.before.tokens)+" → "+fmtTok(r.after.tokens)+" tok]");
      }catch(e){toast(e.message,true)}finally{btn.disabled=false}
    };
    head.querySelector("#bh-del").onclick=async function(){
      if(!confirm(t("删除机器人 ")+b.name+t("？（它的会话与专属记忆一并删除）")))return;
      try{await api("DELETE","/api/bots/"+b.id);
        BOT_STATE.current=null;localStorage.removeItem("jarvis-bot");
        log.innerHTML="";await loadBots();renderHead();toast(t("已删除"))}catch(e){toast(e.message,true)}
    };
    log.innerHTML="";
    api("GET","/api/workspaces/"+b.id+"/history").then(function(msgs){
      if(BOT_STATE.current!==b.id)return;
      if(!msgs||!msgs.length){readyHint(b);return}
      msgs.forEach(function(m){add(m.role==="user"?"user":"jarvis",m.text)});
    }).catch(function(){readyHint(b)});
    function readyHint(bb){
      if(bb.greeting){var g=add("jarvis",bb.greeting);g.style.opacity=".75"}
      else add("jarvis",t("机器人「")+bb.name+t("」已就绪")+"\n"+t("（对话上下文与记忆按机器人隔离）"));
    }
  }

  function renderGroupHead(head){
    var g=currentGroup();
    if(!g){head.innerHTML='<span class="meta" style="color:var(--dim)">'+
      t("未选择群聊")+'</span>';renderGroupEmpty();return}
    setComposerEnabled(true);
    head.innerHTML="<h2>👥 "+esc(g.name)+"</h2>"+
      "<span class='badge info'>"+t("群聊")+"</span>"+
      "<span class='meta'>"+(g.members||[]).length+"/6 · "+
      (g.auto_relay?t("自动接力"):t("仅点名"))+
      (g.max_rounds?" · "+t("上限 ")+g.max_rounds+t(" 轮"):"")+"</span>"+
      "<div class='spacer'></div>"+
      "<button class='btn sm' id='gh-export' title='"+t("导出群聊纪要为 Markdown")+"'>📝 "+t("导出纪要")+"</button>"+
      "<button class='btn sm' id='gh-save-nb' title='"+t("将群聊记录存入指定笔记本作为资料来源")+"'>📒 "+t("存笔记本")+"</button>"+
      "<button class='btn sm' id='gh-set'>"+t("设置")+"</button>"+
      "<button class='btn sm danger' id='gh-clear'>"+t("清除上下文")+"</button>"+
      "<button class='btn sm danger' id='gh-del'>"+t("解散")+"</button>";
    head.querySelector("#gh-export").onclick=async function(){
      try{
        var r=await fetch(API_PREFIX+"/api/workspaces/"+g.id+"/export",{headers:{"X-Jarvis-Token":TOKEN}});
        if(!r.ok)throw new Error("HTTP "+r.status);
        var blob=await r.blob();
        var a=document.createElement("a");
        a.href=URL.createObjectURL(blob);
        a.download=(g.name||g.id)+"-minutes.md";
        a.click();
        setTimeout(function(){URL.revokeObjectURL(a.href)},5000);
        toast(t("已导出群聊纪要"));
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#gh-save-nb").onclick=async function(){
      try{
        var exp=await api("GET","/api/workspaces/"+g.id+"/export?inline=1");
        var nbs=await api("GET","/api/notebooks");
        if(!nbs||!nbs.length){toast(t("请先在「笔记本」页面新建一个笔记本"),true);return}
        var list=nbs.map(function(n,i){return (i+1)+". "+n.name+" ("+n.id+")"}).join("\n");
        var pick=prompt(t("输入目标笔记本编号（1-")+nbs.length+t("）：\n")+list,"1");
        if(!pick)return;
        var idx=parseInt(pick,10)-1;
        if(isNaN(idx)||idx<0||idx>=nbs.length){toast(t("编号无效"),true);return}
        await api("POST","/api/notebooks/"+nbs[idx].id+"/sources",{
          title:t("群聊纪要 · ")+(g.name||g.id)+" ("+new Date().toISOString().slice(0,10)+")",
          text:exp.markdown||""
        });
        toast(t("已存入笔记本「")+nbs[idx].name+t("」"));
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#gh-set").onclick=function(){openGroupSettings(g)};
    head.querySelector("#gh-clear").onclick=async function(){
      if(!confirm(t("清除该群聊的上下文记忆？（聊天记录保留）")))return;
      try{await api("POST","/api/workspaces/"+g.id+"/context/clear");
        add("debug","["+t("上下文已清除")+"]");toast(t("已清除"))}catch(e){toast(e.message,true)}
    };
    head.querySelector("#gh-del").onclick=async function(){
      if(!confirm(t("解散群聊 ")+g.name+t("？（群聊记录一并删除）")))return;
      try{await api("DELETE","/api/bot-groups/"+g.id);
        BOT_STATE.current=null;log.innerHTML="";
        await loadGroups();renderHead();toast(t("已删除"))}catch(e){toast(e.message,true)}
    };
    var bar=el.querySelector("#bot-memberbar");
    bar.innerHTML="<div class='bot-members'>"+(g.members||[]).map(function(m){
      var muted=((g.muted||[]).indexOf(m.id)>=0);
      return "<span class='chip "+(muted?"off":"")+"'>"+avatar(m,22)+
        " <span>"+esc(m.name)+"</span>"+
        (m.status!=="active"?"<span class='dot-off'>●</span>":"")+
        " <button class='btn sm' data-mute='"+esc(m.id)+"' title='"+(muted?t("取消禁言"):t("禁言"))+"'>"+
        (muted?"🔇":"🔊")+"</button>"+
        " <button class='btn sm danger' data-kick='"+esc(m.id)+"' title='"+t("移出")+"'>✕</button></span>";
    }).join("")+"</div>";
    bar.querySelectorAll("[data-mute]").forEach(function(b){
      b.onclick=async function(){
        var mid=b.dataset.mute;
        var muted=(g.muted||[]).slice();
        var i=muted.indexOf(mid);
        if(i>=0)muted.splice(i,1);else muted.push(mid);
        try{var r=await api("PUT","/api/bot-groups/"+g.id,{muted:muted});
          BOT_STATE.groups=BOT_STATE.groups.map(function(x){
            return x.id===g.id?r.group:x});
          renderHead();toast(i>=0?t("已取消禁言"):t("已禁言"));
        }catch(e){toast(e.message,true)}
      };
    });
    bar.querySelectorAll("[data-kick]").forEach(function(b){
      b.onclick=async function(){
        var ids=(g.members||[]).map(function(m){return m.id})
          .filter(function(id){return id!==b.dataset.kick});
        try{var r=await api("PUT","/api/bot-groups/"+g.id,{bot_ids:ids});
          BOT_STATE.groups=BOT_STATE.groups.map(function(x){
            return x.id===g.id?r.group:x});
          renderHead();toast(t("已移出"));
        }catch(e){toast(e.message,true)}
      };
    });
    log.innerHTML="";
    api("GET","/api/workspaces/"+g.id+"/history").then(function(msgs){
      if(BOT_STATE.current!==g.id)return;
      if(!msgs||!msgs.length){readyHintGroup(g);return}
      msgs.forEach(function(m){
        var role=String(m.role||"");
        if(role==="user")add("user",m.text);
        else if(role.indexOf("bot:")===0){
          var id=role.slice(4);
          var mem=(g.members||[]).find(function(x){return x.id===id});
          add("jarvis",m.text,mem?{kind:"bot",id:id,name:mem.name}:null);
        }
        else add("confirm",m.text);
      });
    }).catch(function(){readyHintGroup(g)});
    function readyHintGroup(gg){
      add("jarvis",t("群聊「")+gg.name+t("」已就绪")+"\n"+
        t("@名称 点名发言；未点名时由调度器自动接力（上限见群设置）"));
    }
  }

  function renderBotEmpty(){
    log.innerHTML="<div class='bot-empty'>"+
      "<div class='bot-empty-icon'>🤖</div>"+
      "<div class='bot-empty-title'>"+t("选择左侧的机器人开始对话")+"</div>"+
      "<div class='bot-empty-sub'>"+t("从左侧列表选择，或直接新建一个")+"</div>"+
      "<div class='actions'><button class='btn primary' id='be-new'>"+t("新建机器人")+"</button>"+
      "<button class='btn' id='be-tpl'>"+t("人设模板")+"</button></div></div>";
    log.querySelector("#be-new").onclick=function(){openForm(null,null)};
    log.querySelector("#be-tpl").onclick=openTemplates;
  }

  function renderGroupEmpty(){
    log.innerHTML="<div class='bot-empty'>"+
      "<div class='bot-empty-icon'>👥</div>"+
      "<div class='bot-empty-title'>"+t("选择左侧的群聊开始对话")+"</div>"+
      "<div class='bot-empty-sub'>"+t("从左侧列表选择，或直接新建一个")+"</div>"+
      "<div class='actions'><button class='btn primary' id='be-new'>"+t("新建群聊")+"</button></div></div>";
    log.querySelector("#be-new").onclick=openGroupCreate;
  }

  async function openForm(b,prefill){
    var routes=await api("GET","/api/config")
      .then(function(c){return c.model_routes||[]}).catch(function(){return[]});
    var modelOptions="<option value=''>"+t("默认模型（跟随配置页）")+"</option>"+
      routes.map(function(m){
        return "<option value='"+esc(m.id)+"'>"+esc(m.id)+
          (m.is_default?" · "+t("默认"):"")+"</option>";
      }).join("");
    var src=prefill||b||{};
    var editing=!!b;
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:560px'>"+
     "<div class=drawer-head><h2>"+(editing?t("机器人设置"):t("新建机器人"))+"</h2>"+
     "<button class='btn' id=bm-close>"+t("关闭")+"</button>"+
     "<button class='btn primary' id=bm-save>"+(editing?t("保存"):t("创建"))+"</button></div>"+
     "<label>"+t("名称（群聊 @ 提及用它）")+"</label><input type=text id=bm-name value=\""+esc(src.name||"")+"\" placeholder='"+t("如：研究员")+"'>"+
     "<label>"+t("标签（一句话岗位）")+"</label><input type=text id=bm-title value=\""+esc(src.title||"")+"\" placeholder='"+t("如：结论必附来源")+"'>"+
     "<label>"+t("人设描述（负责什么 / 每次交付什么格式 / 未经批准绝不做什么）")+"</label>"+
     "<textarea id=bm-desc rows=5 placeholder='"+t("你负责…。每次交付：…。未经我批准，绝不…。")+"'>"+esc(src.description||"")+"</textarea>"+
     "<label>"+t("开场白（可选，仅展示不入会话）")+"</label><input type=text id=bm-greet value=\""+esc(src.greeting||"")+"\">"+
     "<label>"+t("头像")+"</label>"+
     "<div id=bm-emoji style='display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px'>"+
     BOT_EMOJIS.map(function(e){return "<button type=button class='btn sm' data-e='"+e+"'>"+e+"</button>"}).join("")+"</div>"+
     "<input type=text id=bm-emoji-in value=\""+esc(src.avatar_emoji||"🤖")+"\" style='width:70px' maxlength='4'> "+
     "<input type=color id=bm-color value=\""+esc(src.avatar_color||"#4f7cff")+"\">"+
     (editing?"<label style='margin-top:8px'>"+t("头像图片（png/jpg/webp，≤5MB；留空不改动）")+"</label><input type=file id=bm-file accept='.png,.jpg,.jpeg,.webp'>":"")+
     "<label>"+t("模型（配置 → 模型中选择，留空用默认模型）")+"</label><select id=bm-model>"+
     modelOptions+"</select>"+
     "<label style='display:flex;gap:8px;align-items:center;margin-top:8px'><input type=checkbox id=bm-primary"+(src.is_primary?" checked":"")+"> "+t("幕僚长（群聊无点名且调度器无法决策时的兜底发言人；全局唯一）")+"</label>"+
     (editing?"<label style='display:flex;gap:8px;align-items:center;margin-top:8px'><input type=checkbox id=bm-active"+(src.status==="active"?" checked":"")+"> "+t("启用（取消即停用：不可对话、群聊中视同禁言）")+"</label>":"")+
     "</div>";
    document.body.appendChild(d);
    var emojiIn=d.querySelector("#bm-emoji-in");
    d.querySelectorAll("#bm-emoji button").forEach(function(x){
      x.onclick=function(){emojiIn.value=x.dataset.e}});
    d.querySelector("#bm-model").value=src.model_id||"";
    d.querySelector("#bm-close").onclick=function(){d.remove()};
    d.querySelector("#bm-save").onclick=async function(){
      var body={name:d.querySelector("#bm-name").value.trim(),
        title:d.querySelector("#bm-title").value.trim(),
        description:d.querySelector("#bm-desc").value,
        greeting:d.querySelector("#bm-greet").value.trim(),
        avatar_emoji:emojiIn.value||"🤖",
        avatar_color:d.querySelector("#bm-color").value,
        model_id:d.querySelector("#bm-model").value,
        is_primary:d.querySelector("#bm-primary").checked};
      if(editing)body.status=d.querySelector("#bm-active").checked?"active":"disabled";
      try{
        if(editing){
          await api("PUT","/api/bots/"+b.id,body);d.remove();
          await loadBots();renderHead();toast(t("已保存"));
        }else{
          var r=await api("POST","/api/bots",body);d.remove();
          BOT_STATE.current=r.bot.id;BOT_STATE.mode="bots";
          localStorage.setItem("jarvis-bot-mode","bots");
          localStorage.setItem("jarvis-bot",BOT_STATE.current);
          await loadBots();renderHead();toast(t("已创建"));
        }
      }catch(e){toast(e.message,true)}
    };
    if(editing){
      d.querySelector("#bm-file").onchange=async function(){
        var f=d.querySelector("#bm-file").files[0];
        if(!f)return;
        var fd=new FormData();fd.append("file",f);
        try{
          var r=await fetch(API_PREFIX+"/api/bots/"+b.id+"/avatar",{
            method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd});
          var data=await r.json().catch(function(){return{}});
          if(!r.ok)throw new Error(data.detail||("HTTP "+r.status));
          toast(t("头像已上传"));
        }catch(e){toast(e.message,true)}
      };
    }
  }

  async function openTemplates(){
    var data=await api("GET","/api/bots/templates").catch(function(){return{items:[],divisions:[]}});
    var tpls=data.items||[], divisions=data.divisions||[];
    var group="all", kw="";
    var zh=(typeof getLang==="function"&&(getLang()==="zh-CN"||getLang()==="zh-TW"));
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:960px'>"+
     "<div class=drawer-head><h2>"+t("人设模板")+"</h2>"+
     "<span class=meta id=bt-count></span>"+
     "<div class=spacer></div>"+
     "<button class='btn' id=bt-close>"+t("关闭")+"</button></div>"+
     "<div class=meta>"+t("内置 agency-agents 人设目录与预置岗位：按分组挑选或搜索，一键复制为机器人，字段可改。")+"</div>"+
     "<div class=form-row style='margin:10px 0'>"+
     "<div><input type=text id=bt-q placeholder='"+t("搜索名称 / 描述 / 分组…")+"' autocomplete=off></div></div>"+
     "<div class='chip-bar' id=bt-groups style='margin-bottom:10px'>"+
     "<button type=button class='chip-btn on' data-g='all'>"+t("全部")+" ("+tpls.length+")</button>"+
     divisions.map(function(g){
       return "<button type=button class=chip-btn data-g='"+esc(g.id)+"'>"+
         esc(zh?(g.label_zh||g.label):g.label)+" ("+esc(g.count||0)+")</button>";
     }).join("")+"</div>"+
     "<div id=bt-list class=grid2></div></div>";
    document.body.appendChild(d);
    var listBox=d.querySelector("#bt-list"),countBox=d.querySelector("#bt-count");

    function render(){
      var needle=kw.trim().toLowerCase();
      var rows=tpls.filter(function(x){
        if(group!=="all"&&x.group!==group)return false;
        if(!needle)return true;
        var hay=[x.name,x.title,x.summary,x.description,x.group_label,x.group_label_zh,x.group]
          .join(" ").toLowerCase();
        return hay.indexOf(needle)>=0;
      });
      countBox.textContent=t("共 ")+rows.length+" / "+tpls.length+t(" 个模板");
      listBox.innerHTML=rows.length?rows.map(function(x){
        return "<div class=panel style='margin:0'>"+
         "<div class='bot-head'><span class='bot-avatar' style='background:"+
         (esc(x.avatar_color)||"var(--panel2)")+"'>"+esc(x.avatar_emoji)+"</span>"+
         "<div style='min-width:0'><b>"+esc(x.name)+"</b> "+
         "<span class='badge info'>"+esc(zh?(x.group_label_zh||x.group_label):x.group_label)+"</span>"+
         "<div class=meta>"+esc(x.title||"")+"</div></div></div>"+
         "<div class=meta style='margin-top:6px;white-space:pre-wrap'>"+esc(x.description||"")+"</div>"+
         "<div style='margin-top:8px;text-align:right'>"+
         "<button class='btn sm primary' data-i='"+esc(x.id)+"'>"+t("以此创建")+"</button></div></div>";
      }).join(""):"<div class=empty style='grid-column:1/-1'>"+
        (tpls.length?t("(无匹配模板——调整搜索或分组)"):t("(无模板)"))+"</div>";
      listBox.querySelectorAll("[data-i]").forEach(function(btn){
        btn.onclick=async function(){
          btn.disabled=true;
          try{
            var full=await api("GET","/api/bots/templates/"+encodeURIComponent(btn.dataset.i));
            d.remove();openForm(null,full);
          }catch(e){toast(e.message,true);btn.disabled=false}
        };
      });
    }
    d.querySelector("#bt-close").onclick=function(){d.remove()};
    d.querySelector("#bt-q").oninput=function(){kw=this.value;render()};
    d.querySelectorAll("#bt-groups button").forEach(function(b){
      b.onclick=function(){
        group=b.dataset.g;
        d.querySelectorAll("#bt-groups button").forEach(function(x){x.classList.toggle("on",x===b)});
        render();
      };
    });
    render();
  }

  function botPickerDrawer(title, checkedIds, onSave){
    var actives=BOT_STATE.list.filter(function(b){return b.status==="active"});
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+title+"</h2>"+
     "<button class='btn' id=bg-close>"+t("关闭")+"</button>"+
     "<button class='btn primary' id=bg-save>"+t("保存")+"</button></div>"+
     "<label>"+t("成员（2–6 个机器人）")+"</label>"+
     (actives.length?actives.map(function(b){
      var on=checkedIds.indexOf(b.id)>=0;
      return "<label style='display:flex;gap:8px;align-items:center;margin:4px 0'>"+
        "<input type=checkbox data-bid='"+esc(b.id)+"'"+(on?" checked":"")+"> "+
        esc(b.avatar_emoji||"🤖")+" "+esc(b.name)+
        "<span class='meta'>"+esc(b.title||"")+"</span></label>";
     }).join(""):"<div class=empty>"+t("（无可用机器人——先创建至少 2 个）")+"</div>")+
     "<div id=bg-extra></div></div>";
    document.body.appendChild(d);
    d.querySelector("#bg-close").onclick=function(){d.remove()};
    d.querySelector("#bg-save").onclick=async function(){
      var ids=[];
      d.querySelectorAll("[data-bid]").forEach(function(c){
        if(c.checked)ids.push(c.dataset.bid)});
      await onSave(d,ids);
    };
    return d;
  }

  function openGroupCreate(){
    if(BOT_STATE.list.filter(function(b){return b.status==="active"}).length<2){
      toast(t("（无可用机器人——先创建至少 2 个）"),true);return}
    var d=botPickerDrawer(t("新建群聊"),[],async function(d,ids){
      if(ids.length<2){toast(t("至少选择 2 个机器人"),true);return false}
      var name=d.querySelector("#bg-name").value.trim()||"新群聊";
      try{
        var r=await api("POST","/api/bot-groups",{name:name,bot_ids:ids});
        d.remove();
        BOT_STATE.mode="groups";localStorage.setItem("jarvis-bot-mode","groups");
        BOT_STATE.current=r.group.id;
        await loadGroups();renderHead();toast(t("已创建"));
        return true;
      }catch(e){toast(e.message,true);return false}
    });
    d.querySelector("#bg-extra").innerHTML=
      "<label>"+t("群名")+"</label><input type=text id=bg-name placeholder='"+t("如：产品辩论群")+"'>";
  }

  function openGroupSettings(g){
    var d=botPickerDrawer(t("群聊设置"),(g.members||[]).map(function(m){return m.id}),
      async function(d,ids){
        if(ids.length<2){toast(t("至少选择 2 个机器人"),true);return false}
        var mode=d.querySelector("#bg-mode").value||"smart";
        var relay=mode==="mention_only"?false:d.querySelector("#bg-relay").checked;
        var rounds=parseInt(d.querySelector("#bg-rounds").value,10)||6;
        try{
          var r=await api("PUT","/api/bot-groups/"+g.id,{
            name:d.querySelector("#bg-name").value.trim(),bot_ids:ids,
            auto_relay:relay,max_rounds:rounds,discussion_mode:mode});
          d.remove();
          BOT_STATE.groups=BOT_STATE.groups.map(function(x){
            return x.id===g.id?r.group:x});
          renderHead();toast(t("已保存"));
          return true;
        }catch(e){toast(e.message,true);return false}
      });
    var curMode=g.discussion_mode||(g.auto_relay?"smart":"mention_only");
    d.querySelector("#bg-extra").innerHTML=
      "<label>"+t("群名")+"</label><input type=text id=bg-name value=\""+esc(g.name)+"\">"+
      "<label>"+t("讨论模式")+"</label>"+
      "<select id=bg-mode>"+
        "<option value='smart'"+(curMode==="smart"?" selected":"")+">"+t("智能接力（互补视角自动接话 + @接力）")+"</option>"+
        "<option value='roundtable'"+(curMode==="roundtable"?" selected":"")+">"+t("圆桌讨论（全员依次表态 + 幕僚长总结）")+"</option>"+
        "<option value='mention_only'"+(curMode==="mention_only"?" selected":"")+">"+t("仅点名（仅响应 @成员）")+"</option>"+
      "</select>"+
      "<label style='display:flex;gap:8px;align-items:center;margin-top:8px'>"+
      "<input type=checkbox id=bg-relay"+(g.auto_relay?" checked":"")+"> "+
      t("自动接力（无人点名时由调度器决定发言者）")+"</label>"+
      "<label>"+t("单条消息触发的总发言上限（1–10）")+"</label>"+
      "<input type=number id=bg-rounds min=1 max=10 value='"+(g.max_rounds||6)+"'>";
  }

  async function openImport(){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+t("导入机器人")+"</h2>"+
     "<button class='btn' id=bi-close>"+t("关闭")+"</button></div>"+
     "<label>"+t("选择导出包（JSON）")+"</label><input type=file id=bi-file accept='.json,application/json'>"+
     "<label>"+t("同名处理")+"</label><div class=tabs id=bi-mode>"+
     "<button data-m='skip' class='on'>"+t("跳过已存在")+"</button>"+
     "<button data-m='overwrite'>"+t("覆盖已存在")+"</button></div>"+
     "<div id=bi-result></div></div>";
    document.body.appendChild(d);
    var mode="skip";
    d.querySelectorAll("#bi-mode button").forEach(function(x){
      x.onclick=function(){mode=x.dataset.m;
        d.querySelectorAll("#bi-mode button").forEach(function(y){
          y.classList.toggle("on",y===x)})};
    });
    d.querySelector("#bi-close").onclick=function(){d.remove()};
    d.querySelector("#bi-file").onchange=async function(){
      var f=d.querySelector("#bi-file").files[0];
      if(!f)return;
      var text=await f.text();
      var data;
      try{data=JSON.parse(text)}catch(e){toast(t("文件不是合法 JSON"),true);return}
      if(data.format!=="jarvis-bots-export"||!Array.isArray(data.bots)){
        toast(t("文件不是机器人导出包（format 不符）"),true);return}
      try{
        var r=await api("POST","/api/bots/import",{bots:data.bots,mode:mode});
        d.querySelector("#bi-result").innerHTML="<div class=meta style='margin-top:8px'>"+
          t("导入完成：")+(r.created||0)+" "+t("新建 · ")+(r.updated||0)+" "+t("覆盖 · ")+(r.skipped||0)+" "+t("跳过 · ")+(r.errors||[]).length+" "+t("失败")+"</div>";
        await loadBots();renderHead();
      }catch(e){toast(e.message,true)}
    };
  }

  await loadSide();renderHead();
}});
