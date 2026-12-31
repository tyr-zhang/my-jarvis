
"use strict";

var WS_STATE = {
  current: localStorage.getItem("jarvis-ws") || null,
  list: [], filter: "all", assetItems: [], assetDrawer: null, assetDrawerEl: null, assetWorkspace: ""
};

function fmtTok(n){
  if(n>=10000)return Math.round(n/1000)+"k";
  if(n>=1000)return (n/1000).toFixed(1)+"k";
  return String(n);
}

register("workspaces",{title:t("工作区"),full:true,render:async function(el){
  el.innerHTML=
   '<div class="page-head">'+
   '<h1>'+t("工作区")+'</h1>'+
   '<button class="btn primary" id="ws-new">'+t("新建会话")+'</button>'+
   '<button class="btn" id="ws-new-proj">'+t("新建项目")+'</button>'+
   '<div class="spacer"></div>'+
   '<div class="tabs" id="ws-tabs" style="border:none;margin:0">'+
   '<button data-f="all" class="on">'+t("全部")+'</button><button data-f="ephemeral">'+t("临时会话")+'</button>'+
   '<button data-f="project">'+t("项目")+'</button></div></div>'+
   '<div class="page-body fill"><div class="ws-layout">'+
   '<div class="ws-side"><div style="padding:8px 10px;border-bottom:1px solid var(--line)">'+
   '<input type="text" id="ws-search" placeholder="'+t("筛选工作区…")+'" autocomplete="off"></div>'+
   '<div class="ws-list" id="ws-list"></div></div>'+
   '<div class="ws-main"><div class="ws-head" id="ws-head"></div>'+
   '<div id="chat-log"></div>'+
   '<div id="chat-attach-bar" class="chat-attach-bar hidden"></div>'+
   '<form class="chat-form" id="chat-form">'+
   '<input type="file" id="chat-file" class="hidden" multiple>'+
   '<button type="button" class="btn sm chat-attach-btn" id="chat-attach-btn" title="'+t("附加本地文件（图片直接展示；PDF/Word/Excel/PPT/CSV/纯文本自动提取为上下文）")+'">📎</button>'+
   '<textarea id="chat-inp" rows="1" placeholder="'+t("对 jarvis 说点什么…（Enter 发送，Shift+Enter 换行，支持拖拽文件）")+'" autocomplete="off"></textarea>'+
   '<button type="submit" class="btn primary" id="chat-send-btn">SEND</button>'+
   '<button type="button" class="btn danger hidden" id="chat-stop-btn">'+t("停止")+'</button>'+
   '</form></div></div></div>';

  el.querySelectorAll("#ws-tabs button").forEach(function(b){
    b.onclick=function(){WS_STATE.filter=b.dataset.f;
      el.querySelectorAll("#ws-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      loadList();};
  });
  el.querySelector("#ws-new").onclick=function(){openCreate("ephemeral")};
  el.querySelector("#ws-new-proj").onclick=function(){openCreate("project")};

  var log=el.querySelector("#chat-log");
  var inp=el.querySelector("#chat-inp");
  var sendBtn=el.querySelector("#chat-send-btn");
  var stopBtn=el.querySelector("#chat-stop-btn");
  var attachBar=el.querySelector("#chat-attach-bar");
  var fileInput=el.querySelector("#chat-file");
  var attachments=[];
  var attachSeq=0;
  var thinkingEl=null;
  var streamEl=null;
  var streamBuf="";
  var isRunning=false;
  var runStartedAt=0;
  var runTimer=null;

  var closeMoreMenu=function(ev){
    if(!ev.target||!ev.target.closest||!ev.target.closest(".ws-more")){
      el.querySelectorAll(".ws-more[open]").forEach(function(d){d.removeAttribute("open")});
    }
  };
  document.addEventListener("click",closeMoreMenu);
  onViewUnmount(function(){
    document.removeEventListener("click",closeMoreMenu);
    if(runTimer){clearInterval(runTimer);runTimer=null}
    runStartedAt=0;
  });

  function clearStream(){
    if(streamEl){streamEl.remove();streamEl=null;}
    streamBuf="";
  }

  function tickElapsed(){
    if(!thinkingEl)return;
    var node=thinkingEl.querySelector(".thinking-elapsed");
    if(node)node.textContent=Math.floor((Date.now()-runStartedAt)/1000)+"s";
  }

  function setRunning(on, statusText){
    isRunning=!!on;
    sendBtn.classList.toggle("hidden", isRunning);
    stopBtn.classList.toggle("hidden", !isRunning);
    if(isRunning){
      if(!runStartedAt){
        runStartedAt=Date.now();
        tickElapsed();
        runTimer=setInterval(tickElapsed,1000);
      }
      if(!thinkingEl){
        thinkingEl=document.createElement("div");
        thinkingEl.className="msg thinking";
        thinkingEl.innerHTML='<span class="pulse-dot"></span><span class="thinking-txt"></span><span class="thinking-elapsed mono"></span>';
        log.appendChild(thinkingEl);
      }
      thinkingEl.querySelector(".thinking-txt").textContent=statusText||t("正在思考与执行…");
      tickElapsed();
      log.scrollTop=1e9;
    }else{
      if(runTimer){clearInterval(runTimer);runTimer=null}
      runStartedAt=0;
      if(thinkingEl){
        thinkingEl.remove();
        thinkingEl=null;
      }
    }
  }

  function renderAttachments(){
    if(!attachments.length){attachBar.classList.add("hidden");attachBar.innerHTML="";return}
    attachBar.classList.remove("hidden");
    attachBar.innerHTML=attachments.map(function(a,idx){
      var meta=a.status?(a.status==="uploading"?t("上传中…"):t("解析中…")):
        (a.image?t("图片"):(a.chars?(" · "+a.chars+t(" 字符")):""));
      var icon=a.image?'<img class="attach-img" src="'+esc(a.image)+'" alt="'+esc(a.name)+'">':"📄";
      return '<span class="attach-chip">'+icon+' '+esc(a.name)+
        (meta?" <span class=attach-meta>"+esc(meta)+"</span>":"")+
        ' <button type="button" data-rm-att="'+idx+'">×</button></span>';
    }).join("");
    attachBar.querySelectorAll("[data-rm-att]").forEach(function(b){
      b.onclick=function(){attachments.splice(Number(b.dataset.rmAtt),1);renderAttachments()};
    });
  }

  var DOC_EXTS=[".pdf",".docx",".pptx",".xlsx",".xlsm",".doc",".xls",".html",".htm"];
  var IMAGE_EXTS=[".png",".jpg",".jpeg",".gif",".webp"];
  var MAX_IMAGE_BYTES=10*1024*1024;
  var MAX_ATTACH_CHARS=12000;

  function readAttachedFiles(fileList){
    Array.prototype.slice.call(fileList||[]).forEach(function(f){
      var name=f.name||t("未命名文件");
      var lower=name.toLowerCase();
      var token=++attachSeq;
      var isImage=IMAGE_EXTS.some(function(ext){return lower.slice(-ext.length)===ext});
      if(isImage){
        // 图片：本地先直接展示缩略图，同时落盘到网关，让模型可用 read_image 查看、
        // 并在刷新/切换工作区后仍能通过历史里的路径重新展示（base64 不进模型上下文）。
        if(f.size>MAX_IMAGE_BYTES){
          attachments.push({token:token,name:name,content:"[图片过大 ("+Math.round(f.size/1024/1024)+"MB)，仅附文件名]"});
          renderAttachments();return;
        }
        var reader=new FileReader();
        reader.onload=function(){
          var src=String(reader.result||"");
          if(src.slice(0,11)!=="data:image/")return;
          attachments.push({token:token,name:name,image:src,status:"uploading",
            content:"[图片附件: "+name+"（已在工作区直接展示）]"});
          renderAttachments();
          var fd=new FormData();fd.append("file",f);
          var ws=WS_STATE.current;
          if(!ws){var none=attachments.find(function(a){return a.token===token});
            if(none)delete none.status;renderAttachments();return}
          fetch(API_PREFIX+"/api/workspaces/"+encodeURIComponent(ws)+"/images",{
            method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd
          }).then(async function(r){
            var d=await r.json().catch(function(){return{}});
            if(!r.ok)throw new Error(d.detail||("HTTP "+r.status));
            return d;
          }).then(function(d){
            var item=attachments.find(function(a){return a.token===token});
            if(!item)return;
            item.path=d.path;item.url=d.url;delete item.status;
            item.content="[图片附件: "+name+"（本机路径: "+d.path+"；可用 read_image 查看图像内容）]";
            renderAttachments();
          }).catch(function(e){
            var item=attachments.find(function(a){return a.token===token});
            if(!item)return;
            delete item.status;item.content="[图片附件: "+name+"（上传失败: "+e.message+"，仅本地展示）]";
            renderAttachments();
            toast(t("附件解析失败: ")+name+" · "+e.message,true);
          });
        };
        reader.readAsDataURL(f);
        return;
      }
      var isDoc=DOC_EXTS.some(function(ext){return lower.slice(-ext.length)===ext});
      if(isDoc){
        if(f.size>10*1024*1024){
          attachments.push({token:token,name:name,content:"[文件过大 ("+Math.round(f.size/1024/1024)+"MB)，仅附文件名]"});
          renderAttachments();return;
        }
        attachments.push({token:token,name:name,content:"",status:"parsing"});
        renderAttachments();
        var fd=new FormData();fd.append("file",f);
        fetch(API_PREFIX+"/api/extract-text",{
          method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd
        }).then(async function(r){
          var d=await r.json().catch(function(){return{}});
          if(!r.ok)throw new Error(d.detail||("HTTP "+r.status));
          return d;
        }).then(function(d){
          var item=attachments.find(function(a){return a.token===token});
          if(!item)return;
          var text=String(d.text||"");
          item.content=text.slice(0,MAX_ATTACH_CHARS);
          item.chars=d.chars||text.length;
          delete item.status;
          renderAttachments();
        }).catch(function(e){
          var item=attachments.find(function(a){return a.token===token});
          if(!item)return;
          item.content="[无法解析附件内容: "+e.message+"，仅附文件名]";
          delete item.status;
          renderAttachments();
          toast(t("附件解析失败: ")+name+" · "+e.message,true);
        });
        return;
      }
      if(f.size>512*1024){
        attachments.push({token:token,name:name,content:"[文件过大 ("+Math.round(f.size/1024)+"KB)，仅附文件名]"});
        renderAttachments();return;
      }
      var reader=new FileReader();
      reader.onload=function(){
        var text=String(reader.result||"");
        attachments.push({token:token,name:name,content:text.slice(0,MAX_ATTACH_CHARS),chars:text.length});
        renderAttachments();
      };
      reader.readAsText(f);
    });
  }

  el.querySelector("#chat-attach-btn").onclick=function(){fileInput.click()};
  fileInput.onchange=function(){readAttachedFiles(fileInput.files);fileInput.value=""};
  el.querySelector("#chat-form").addEventListener("dragover",function(ev){ev.preventDefault()});
  el.querySelector("#chat-form").addEventListener("drop",function(ev){
    ev.preventDefault();
    if(ev.dataTransfer&&ev.dataTransfer.files&&ev.dataTransfer.files.length){
      readAttachedFiles(ev.dataTransfer.files);
    }
  });

  function autoGrow(){
    inp.style.height="auto";
    inp.style.height=Math.min(inp.scrollHeight, 160)+"px";
    if(WS_STATE.current){
      if(inp.value)localStorage.setItem("jarvis-ws-draft-"+WS_STATE.current, inp.value);
      else localStorage.removeItem("jarvis-ws-draft-"+WS_STATE.current);
    }
  }
  inp.addEventListener("input", autoGrow);
  inp.addEventListener("keydown", function(ev){
    if(ev.key==="Enter"&&!ev.shiftKey&&!ev.isComposing){
      ev.preventDefault();
      if(!isRunning)el.querySelector("#chat-form").requestSubmit();
    }
  });

  stopBtn.onclick=function(){
    if(!WS_STATE.current)return;
    if(!sendWS({type:"cancel",workspace_id:WS_STATE.current})){
      api("POST","/api/workspaces/"+WS_STATE.current+"/cancel").catch(function(e){toast(e.message,true)});
    }
    setRunning(false);
  };

  function scrollIfNearBottom(force){
    var near=(log.scrollHeight - log.scrollTop - log.clientHeight) < 80;
    if(force || near) log.scrollTop=log.scrollHeight;
  }

  async function saveTextToNotebook(title, content){
    try{
      var nbs=await api("GET","/api/notebooks");
      if(!nbs||!nbs.length){toast(t("请先在「笔记本」页面新建一个笔记本"),true);return}
      var list=nbs.map(function(n,i){return (i+1)+". "+n.name+" ("+n.id+")"}).join("\n");
      var pick=prompt(t("输入目标笔记本编号（1-") + nbs.length + t("）：\n") + list, "1");
      if(!pick)return;
      var idx=parseInt(pick,10)-1;
      if(isNaN(idx)||idx<0||idx>=nbs.length){toast(t("编号无效"),true);return}
      await api("POST","/api/notebooks/"+nbs[idx].id+"/sources",{
        title:(title||t("对话摘录")).slice(0,80), text:content
      });
      toast(t("已存入笔记本「")+nbs[idx].name+t("」"));
    }catch(e){toast(e.message,true)}
  }

  function add(cls,text,images){
    var d=document.createElement("div");d.className="msg "+cls;
    var near=(log.scrollHeight - log.scrollTop - log.clientHeight) < 80;
    if(cls==="jarvis"){
      var body=document.createElement("div");
      body.className="md-body";
      body.innerHTML=renderMarkdown(text);
      bindCopyButtons(body);
      d.appendChild(body);
      var foot=document.createElement("div");
      foot.className="msg-tools";
      var cp=document.createElement("button");
      cp.type="button";cp.className="msg-copy-btn";cp.textContent=t("复制");
      cp.onclick=function(){copyText(text)};
      foot.appendChild(cp);
      var nbBtn=document.createElement("button");
      nbBtn.type="button";nbBtn.className="msg-copy-btn";nbBtn.textContent="📒 "+t("存笔记本");
      nbBtn.onclick=function(){
        var w=WS_STATE.list.find(function(x){return x.id===WS_STATE.current});
        saveTextToNotebook((w?w.name:t("工作区"))+" · "+new Date().toISOString().slice(0,10), text);
      };
      foot.appendChild(nbBtn);
      var regen=document.createElement("button");
      regen.type="button";regen.className="msg-copy-btn";regen.textContent="↻ "+t("重新生成");
      regen.onclick=function(){
        var prev=d.previousElementSibling;
        while(prev && !prev.classList.contains("user")) prev=prev.previousElementSibling;
        if(!prev){toast(t("未找到上一条用户消息"),true);return}
        inp.value=prev.textContent||""; autoGrow();
        el.querySelector("#chat-form").dispatchEvent(new Event("submit",{cancelable:true}));
      };
      foot.appendChild(regen);
      d.appendChild(foot);
    }else if(cls==="user"&&(/!\[/.test(text)||/\.(png|jpe?g|gif|webp)/i.test(text))){
      // 历史回放时消息里带图片路径，也要直接显示图片
      d.innerHTML=renderMarkdown(text);
    }else{
      d.textContent=text;
    }
    (images||[]).forEach(function(im){
      var img=document.createElement("img");
      img.className="chat-img";
      img.src=im.src;             // FileReader 生成的 data:image/*，不来自模型输出
      img.alt=im.name||"image";
      img.loading="lazy";
      d.appendChild(img);
    });
    if(thinkingEl&&thinkingEl.parentNode===log){log.insertBefore(d,thinkingEl)}
    else{log.appendChild(d)}
    scrollIfNearBottom(cls==="user" || near);
    return d;
  }

  connectWS(function(o){
    if(o.session_id && WS_STATE.current && o.session_id!==WS_STATE.current)return;
    if(o.session_id){WS_STATE.current=o.session_id;localStorage.setItem("jarvis-ws",o.session_id)}
    if(o.type==="status"||o.type==="tool_event"||o.type==="task_progress"){
      setRunning(true, o.text||t("正在思考与执行…"));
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
      scrollIfNearBottom(false);
      return;
    }
    if(o.type==="cancelled"){
      clearStream();
      setRunning(false);
      add("debug","["+(o.text||t("已停止当前执行"))+"]");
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
            .then(function(){pollStatus()})
            .catch(function(e){toast(e.message,true)});
          d.textContent="["+t("已")+(pair[1]==="reject"?t("拒绝"):t("批准"))+"] "+c.summary};
        d.appendChild(b);
      });
      pollStatus();
    } else if(o.type==="asset_candidate"){
      if(o.candidate){toast(t("识别到候选知识，请在工作区「沉淀」中查看"));loadAssetCandidates()}
    } else if(o.type==="error"){clearStream();setRunning(false);add("confirm",o.text||"")}
    else if(o.type==="debug"){
      if(isRunning&&o.text)setRunning(true, String(o.text).slice(0,80));
      add("debug",o.text||"");
    }
    else if(o.text){clearStream();setRunning(false);add("jarvis",o.text);loadList()}
  });

  el.querySelector("#chat-form").onsubmit=function(e){
    e.preventDefault();
    var txt=inp.value.trim();
    if(!txt&&!attachments.length)return;
    if(!WS_STATE.current){toast(t("先选择或新建一个工作区"),true);return}
    var payloadText=txt;
    if(attachments.length){
      var attBlock=attachments.map(function(a){
        if(a.image)return "\n\n"+a.content;
        return "\n\n[附件: "+a.name+"]\n```\n"+(a.status?"[附件解析中，内容暂不可用]":a.content)+"\n```";
      }).join("");
      payloadText=(txt||t("请查看以下附件内容："))+attBlock;
    }
    var shownImages=attachments.filter(function(a){return a.image})
      .map(function(a){return {name:a.name,src:a.image}});
    add("user",txt+(attachments.length?("  "+attachments.map(function(a){return "📎 "+a.name}).join(" ")):""),shownImages);
    inp.value="";autoGrow();
    if(WS_STATE.current)localStorage.removeItem("jarvis-ws-draft-"+WS_STATE.current);
    attachments=[];renderAttachments();
    setRunning(true, t("正在思考与执行…"));
    if(!sendWS({entrance:"web",text:payloadText,workspace_id:WS_STATE.current})){
      api("POST","/api/chat",{text:payloadText,workspace_id:WS_STATE.current})
        .then(function(d){setRunning(false);add("jarvis",d.reply);loadList()})
        .catch(function(err){setRunning(false);add("confirm",t("发送失败: ")+err.message)});
    }
  };

  async function loadList(){
    var items=await api("GET","/api/workspaces"+
      (WS_STATE.filter==="all"?"":"?type="+WS_STATE.filter)).catch(function(){return[]});
    WS_STATE.list=items;
    var q=((el.querySelector("#ws-search")&&el.querySelector("#ws-search").value)||"").trim().toLowerCase();
    var shown=q?items.filter(function(w){
      return ((w.name||"")+" "+(w.description||"")).toLowerCase().indexOf(q)>=0;
    }):items;
    if(!WS_STATE.current && items.length){WS_STATE.current=items[0].id;
      localStorage.setItem("jarvis-ws",WS_STATE.current)}
    el.querySelector("#ws-list").innerHTML=shown.length?shown.map(function(w){
      var badge=w.type==="project"?
        "<span class='badge info'>"+t("项目")+"</span>":"<span class='badge disabled'>"+t("临时")+"</span>";
      var ctx=(w.context&&w.context.tokens)?t("上下文 ")+"≈"+fmtTok(w.context.tokens)+" tok · ":"";
      return "<div class='ws-item "+(w.id===WS_STATE.current?"on":"")+"' data-id='"+esc(w.id)+"'>"+
        "<div class='nm'>"+esc(w.name)+"</div>"+
        "<div class='mt'>"+badge+" "+w.message_count+t(" 条 · ")+ctx+fmtTime(w.last_active_at).slice(5,16)+"</div></div>";
    }).join(""):"<div class=empty>"+t("(无工作区)")+"</div>";
    el.querySelectorAll(".ws-item").forEach(function(it){
      it.onclick=function(){WS_STATE.current=it.dataset.id;
        localStorage.setItem("jarvis-ws",WS_STATE.current);loadList();renderHead()};
    });
    // 若从首页 Quick Ask 跳转而来，无工作区时自动新建临时对话，再自动填入并发送
    var qa=localStorage.getItem("jarvis-quick-ask");
    if(qa){
      if(!WS_STATE.current){
        try{
          var created=await api("POST","/api/workspaces",{name:qa.slice(0,20),type:"ephemeral"});
          if(created && created.workspace && created.workspace.id){
            WS_STATE.current=created.workspace.id;
            localStorage.setItem("jarvis-ws",WS_STATE.current);
            await loadList();
            renderHead();
            return;
          }
        }catch(e){}
      }
      if(WS_STATE.current){
        localStorage.removeItem("jarvis-quick-ask");
        inp.value=qa; autoGrow();
        el.querySelector("#chat-form").dispatchEvent(new Event("submit",{cancelable:true}));
      }
    }
  }
  var wsSearch=el.querySelector("#ws-search");
  if(wsSearch)wsSearch.oninput=function(){loadList()};

  function renderHead(){
    var w=WS_STATE.list.find(function(x){return x.id===WS_STATE.current});
    var head=el.querySelector("#ws-head");
    if(w && inp && !localStorage.getItem("jarvis-quick-ask")){
      inp.value=localStorage.getItem("jarvis-ws-draft-"+w.id)||"";
      autoGrow();
    }
    if(!w){head.innerHTML='<span class="meta" style="color:var(--dim)">'+t("未选择工作区")+'</span>';
      WS_STATE.assetItems=[];WS_STATE.assetWorkspace="";updateAssetButton();return}
    if(WS_STATE.assetDrawer&&WS_STATE.assetDrawer!==w.id&&WS_STATE.assetDrawerEl){
      WS_STATE.assetDrawerEl.remove();WS_STATE.assetDrawer=null;WS_STATE.assetDrawerEl=null;
    }
    head.innerHTML="<h2>"+esc(w.name)+"</h2>"+
      (w.type==="project"?"<span class='badge info'>"+t("项目")+"</span>":"<span class='badge disabled'>"+t("临时会话")+"</span>")+
      (w.context?"<span class='meta'"+
        (w.context.percent>=80?" style='color:var(--bad);font-weight:600'":"")+
        ">"+t("上下文 ")+"≈"+fmtTok(w.context.tokens)+" tok · "+
        w.context.percent+"%</span>":"")+
      "<div class='spacer'></div>"+
      "<input id='ws-inchat-q' type='text' placeholder='🔍 "+t("搜本会话")+"' style='width:128px;padding:4px 8px;font-size:12px'>"+
      "<button class='btn sm' id='ws-export' title='"+t("导出本会话为 Markdown")+"'>⬇ "+t("导出")+"</button>"+
      "<button class='btn sm' id='ws-distill' title='"+t("打开候选知识侧栏")+"'>✨ "+t("沉淀")+"</button>"+
      "<button class='btn sm' id='ws-edit'>"+t("设置")+"</button>"+
      "<details class='ws-more'><summary class='btn sm' title='"+t("更多操作")+"'>⋯ "+t("更多")+"</summary>"+
      "<div class='ws-more-menu'>"+
      (w.workdir?"<div class='ws-more-info meta'><code>"+esc(w.workdir)+"</code></div>":"")+
      "<button class='btn sm' id='ws-compact'>"+t("压缩上下文")+"</button>"+
      "<button class='btn sm"+(w.auto_compact?" primary":"")+"' id='ws-auto' title='"+t("上下文超阈值时自动压缩（阈值可配 agent.auto_compact_tokens）")+"'>"+t("自动压缩")+(w.auto_compact?" ✓":"")+"</button>"+
      (FEATURES.debug?"<button class='btn sm' id='ws-debug'>"+t("调试")+"</button>":"")+
      "<div class='ws-more-sep'></div>"+
      "<button class='btn sm danger' id='ws-clear'>"+t("清除上下文")+"</button>"+
      "<button class='btn sm danger' id='ws-del'>"+t("删除")+"</button>"+
      "</div></details>";
    if(WS_STATE.assetWorkspace!==w.id){
      WS_STATE.assetWorkspace=w.id;WS_STATE.assetItems=[];
    }
    updateAssetButton();
    var inchatQ=head.querySelector("#ws-inchat-q");
    if(inchatQ){
      inchatQ.oninput=function(){
        var q=this.value.trim().toLowerCase();
        var firstHit=null;
        log.querySelectorAll(".msg").forEach(function(m){
          m.classList.remove("search-hit","search-dim");
          if(!q)return;
          var matched=(m.textContent||"").toLowerCase().indexOf(q)>=0;
          m.classList.add(matched?"search-hit":"search-dim");
          if(matched&&!firstHit)firstHit=m;
        });
        if(firstHit)firstHit.scrollIntoView({behavior:"smooth",block:"center"});
      };
    }
    var expBtn=head.querySelector("#ws-export");
    if(expBtn){
      expBtn.onclick=async function(){
        try{
          var r=await fetch(API_PREFIX+"/api/workspaces/"+encodeURIComponent(w.id)+"/export",
            {headers:{"X-Jarvis-Token":TOKEN}});
          if(!r.ok)throw new Error("HTTP "+r.status);
          var blob=await r.blob();
          var url=URL.createObjectURL(blob);
          var a=document.createElement("a");
          a.href=url;a.download=(w.name||w.id).replace(/[^\w\u4e00-\u9fa5-]+/g,"_")+".md";
          document.body.appendChild(a);a.click();a.remove();
          setTimeout(function(){URL.revokeObjectURL(url)},1000);
          toast(t("已导出 Markdown"));
        }catch(e){toast(e.message,true)}
      };
    }
    head.querySelector("#ws-distill").onclick=function(){openAssets(w)};
    if(FEATURES.debug)head.querySelector("#ws-debug").onclick=function(){
      var more=head.querySelector(".ws-more");if(more)more.removeAttribute("open");
      openSessionDebug(w);
    };
    head.querySelector("#ws-clear").onclick=async function(){
      if(!confirm(t("清除该会话的上下文记忆？agent 将忘记之前的内容（聊天记录保留）。")))return;
      var more=head.querySelector(".ws-more");if(more)more.removeAttribute("open");
      try{
        await api("POST","/api/workspaces/"+w.id+"/context/clear");
        add("debug","["+t("上下文已清除")+"]");
        toast(t("已清除"));await loadList();renderHead();
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#ws-compact").onclick=async function(){
      var more=head.querySelector(".ws-more");if(more)more.removeAttribute("open");
      var b=head.querySelector("#ws-compact");b.disabled=true;
      try{
        var r=await api("POST","/api/workspaces/"+w.id+"/context/compact");
        if(r.ok===false){toast(r.error||t("压缩失败"),true);return}
        if(r.skipped){toast(t("上下文很短，无需压缩"));return}
        var memN=(r.memory_saved||[]).length;
        var memTxt=memN?t("已存记忆 ")+memN+t(" 条")+"（"+
          (r.memory_saved.map(function(m){return m.key}).join("、")).slice(0,60)+"）":"";
        add("debug","["+t("上下文已压缩 ")+fmtTok(r.before.tokens)+" → "+
          fmtTok(r.after.tokens)+" tok]"+(memTxt?" "+esc(memTxt):""));
        toast(t("已压缩 ")+fmtTok(r.before.tokens)+" → "+fmtTok(r.after.tokens)+
          " tok"+(memN?" · "+t("已存记忆 ")+memN+t(" 条"):""));
        await loadList();renderHead();
      }catch(e){toast(e.message,true)}finally{b.disabled=false}
    };
    head.querySelector("#ws-auto").onclick=async function(){
      var more=head.querySelector(".ws-more");if(more)more.removeAttribute("open");
      try{
        await api("PUT","/api/workspaces/"+w.id,{auto_compact:!w.auto_compact});
        toast(w.auto_compact?t("已关闭自动压缩"):t("已开启自动压缩"));
        await loadList();renderHead();
      }catch(e){toast(e.message,true)}
    };
    head.querySelector("#ws-edit").onclick=function(){openEdit(w)};
    head.querySelector("#ws-del").onclick=async function(){
      if(!confirm(t("删除工作区 ")+w.name+t("？（对话记忆一并清除）")))return;
      var more=head.querySelector(".ws-more");if(more)more.removeAttribute("open");
      try{await api("DELETE","/api/workspaces/"+w.id);
        WS_STATE.current=null;localStorage.removeItem("jarvis-ws");
        log.innerHTML="";loadList();renderHead()}catch(e){toast(e.message,true)}
    };
    log.innerHTML="";
    api("GET","/api/workspaces/"+w.id+"/history").then(function(msgs){
      if(WS_STATE.current!==w.id)return;   // 等待期间已切换工作区
      if(!msgs||!msgs.length){readyHint(w);return}
      msgs.forEach(function(m){add(m.role==="user"?"user":"jarvis",m.text)});
    }).catch(function(){readyHint(w)});
    function readyHint(w){
      add("jarvis", t("工作区「")+w.name+t("」已就绪")+
        (w.description?"\n"+w.description:"")+
        (w.type==="project"&&w.workdir?"\n"+t("工作目录: ")+w.workdir:"")+
      "\n"+t("（对话上下文按工作区隔离）"));
    }
    loadAssetCandidates();
  }

  function assetKindLabel(kind){
    return {skill:t("技能"),shortcut:t("快捷指令"),workflow:t("工作流")}[kind]||kind;
  }

  function updateAssetButton(){
    var btn=el.querySelector("#ws-distill");
    if(!btn)return;
    var count=WS_STATE.assetWorkspace===WS_STATE.current?WS_STATE.assetItems.length:0;
    btn.innerHTML="✨ "+t("沉淀")+(count?" <span class='badge info'>"+count+"</span>":"");
  }

  async function loadAssetCandidates(wid){
    wid=wid||WS_STATE.current;
    if(!wid){WS_STATE.assetItems=[];WS_STATE.assetWorkspace="";updateAssetButton();return}
    var items=await api("GET","/api/candidates?status=candidate&session_id="+encodeURIComponent(wid))
      .catch(function(e){toast(e.message,true);return[]});
    if(WS_STATE.assetWorkspace!==wid)return;
    WS_STATE.assetItems=items;
    updateAssetButton();
    if(WS_STATE.assetDrawer===wid)renderAssetCandidates();
  }

  function renderAssetCandidates(){
    var box=document.querySelector("#asset-candidates");
    if(!box)return;
    var items=WS_STATE.assetItems;
    var count=document.querySelector("#ak-count");
    if(count)count.textContent=items.length?t("共 ")+items.length+t(" 条"):"";
    box.innerHTML=items.length?items.map(function(c){
      var p=c.payload_json||{},src=c.source_json||{},v=c.validation_json||{};
      var aid=c.kind==="skill"?p.name:p.id;
      var risk=c.kind==="shortcut"?((p.script||{}).risk||""):(p.risk||"");
      var errors=(v.errors||[]).slice(0,2);
      var dry=v.dry_run?(" · "+(v.dry_run.ok?t("演练通过"):t("演练未通过"))):"";
      return "<div class='asset-card' data-cid='"+esc(c.id)+"'>"+
        "<div class='asset-card-head'><span class='badge info'>"+esc(assetKindLabel(c.kind))+"</span>"+
        (risk?"<span class='badge "+esc(risk)+"'>"+esc(risk)+"</span>":"")+
        "<span class='asset-card-title'>"+esc(c.description)+"</span>"+
        "<span class='asset-card-id'>"+esc(aid||c.id)+"</span></div>"+
        "<div class='asset-card-meta'>"+t("来源 ")+(src.message_ids||[]).length+t(" 条消息 / ")+
        (src.audit_ids||[]).length+t(" 条审计")+(src.model?" · "+esc(src.model):"")+dry+"</div>"+
        (errors.length?"<div class='asset-validation'>"+esc(errors.join("；"))+"</div>":"")+
        "<div class='asset-card-actions'>"+
        "<button class='btn sm' data-action='edit'>"+t("查看/编辑")+"</button>"+
        "<button class='btn sm' data-action='dry'>"+t("演练（只读）")+"</button>"+
        "<button class='btn sm primary' data-action='publish'>"+t("确认发布")+"</button>"+
        "<button class='btn sm danger' data-action='delete'>"+t("忽略")+"</button>"+
        "</div></div>";
    }).join(""):"<div class=empty>"+t("(还没有候选知识)")+"<br><span class=meta>"+
      t("可前往 配置 → 会话沉淀 生成，或等待 agent 在成功任务后提议。")+"<br>"+
      t("稳定偏好、常用路径与项目约定属于长期记忆，请到「记忆」页保存，不生成候选。")+"</span></div>";
    box.querySelectorAll("[data-action]").forEach(function(btn){
      btn.onclick=function(){
        var card=btn.closest(".asset-card"),cid=card.dataset.cid;
        var c=items.find(function(x){return x.id===cid});
        if(!c)return;
        if(btn.dataset.action==="edit")openAssetEditor(c);
        else if(btn.dataset.action==="dry")openAssetDry(c);
        else if(btn.dataset.action==="publish")publishAsset(c,btn);
        else dismissAsset(c);
      };
    });
  }

  function openAssets(w){
    if(WS_STATE.assetWorkspace!==w.id){
      WS_STATE.assetWorkspace=w.id;WS_STATE.assetItems=[];updateAssetButton();
    }
    WS_STATE.assetDrawer=w.id;
    var d=document.createElement("div");d.className="drawer";
    WS_STATE.assetDrawerEl=d;
    d.innerHTML="<div class=drawer-body style='max-width:720px'>"+
      "<div class=drawer-head><h2>"+t("候选知识")+" · "+esc(w.name)+"</h2>"+
      "<span class=meta id=ak-count></span>"+
      "<button class='btn' id=ak-refresh>"+t("刷新")+"</button>"+
      "<button class='btn' id=ak-close>"+t("关闭")+"</button></div>"+
      "<div class='panel' style='margin:8px 0 12px;padding:10px 12px'>"+
      "<div style='display:flex;gap:8px;align-items:center;flex-wrap:wrap'>"+
      "<select id=ak-kind style='width:auto;min-width:120px'>"+
      "<option value='auto'>"+t("自动选择类型")+"</option>"+
      "<option value='skill'>"+t("技能")+"</option>"+
      "<option value='shortcut'>"+t("快捷指令")+"</option>"+
      "<option value='workflow'>"+t("工作流")+"</option></select>"+
      "<button class='btn sm primary' id=ak-distill-now>✨ "+t("从当前会话提炼")+"</button>"+
      "<span class=meta id=ak-distill-status></span></div>"+
      "<p class=meta style='margin:6px 0 0'>"+t("仅生成不可执行候选，审核演练并确认发布后才会生效；偏好与约定请保存到「记忆」页。")+"</p></div>"+
      "<div id=asset-candidates class=asset-candidates></div></div>";
    document.body.appendChild(d);
    d.querySelector("#ak-close").onclick=function(){
      WS_STATE.assetDrawer=null;WS_STATE.assetDrawerEl=null;d.remove()
    };
    d.querySelector("#ak-refresh").onclick=function(){loadAssetCandidates(w.id)};
    d.querySelector("#ak-distill-now").onclick=async function(){
      var btn=d.querySelector("#ak-distill-now");
      var st=d.querySelector("#ak-distill-status");
      btn.disabled=true;
      st.textContent=t("提炼中…（模型只输出草稿，不执行工具）");
      try{
        var r=await api("POST","/api/candidates/from-session",{
          workspace_id:w.id,
          target_kind:d.querySelector("#ak-kind").value,
          message_limit:40
        });
        st.textContent=r.created?t("已生成候选，请在下方审核"):t("相同证据已有候选");
        toast(r.created?t("已生成候选知识"):t("相同证据已有候选"));
        await loadAssetCandidates(w.id);
      }catch(e){
        st.textContent=e.message;
        toast(e.message,true);
      }finally{btn.disabled=false}
    };
    renderAssetCandidates();
    loadAssetCandidates(w.id);
  }

  function openAssetEditor(c){
    var d=document.createElement("div");d.className="drawer";
    var src=c.source_json||{};
    d.innerHTML="<div class=drawer-body style='max-width:960px'>"+
      "<div class=drawer-head><h2>"+esc(assetKindLabel(c.kind))+" · "+t("候选草稿")+"</h2>"+
      "<button class='btn' id=ae-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=ae-save>"+t("校验并保存")+"</button></div>"+
      "<p class=meta>"+t("候选 ID ")+esc(c.id)+" · "+t("来源消息 ")+
      esc((src.message_ids||[]).join(", ")||"—")+" · "+t("审计 ")+esc((src.audit_ids||[]).join(", ")||"—")+"</p>"+
      "<label>"+t("用途描述")+"</label><input type=text id=ae-desc value=\""+esc(c.description)+"\">"+
      "<label>"+t("资产草稿 JSON")+"</label><textarea id=ae-payload rows=22 spellcheck=false></textarea>"+
      "<p class=meta>"+t("保存会重新规整并调用对应资产校验器；status 和定时触发由服务端控制。")+"</p>"+
      "<pre id=ae-result class=test-out></pre></div>";
    d.querySelector("#ae-payload").value=JSON.stringify(c.payload_json||{},null,2);
    d.querySelector("#ae-result").textContent=JSON.stringify(c.validation_json||{},null,2);
    document.body.appendChild(d);
    d.querySelector("#ae-close").onclick=function(){d.remove()};
    d.querySelector("#ae-save").onclick=async function(){
      var payload;
      try{payload=JSON.parse(d.querySelector("#ae-payload").value)}
      catch(e){toast(t("草稿 JSON 不合法"),true);return}
      var btn=d.querySelector("#ae-save");btn.disabled=true;
      try{
        var r=await api("PUT","/api/candidates/"+c.id,{
          description:d.querySelector("#ae-desc").value.trim(),payload:payload});
        c=r.candidate;d.querySelector("#ae-payload").value=JSON.stringify(c.payload_json,null,2);
        d.querySelector("#ae-result").textContent=JSON.stringify(c.validation_json,null,2);
        await loadAssetCandidates(c.created_from_session);toast(t("草稿已保存并通过校验"));
      }catch(e){d.querySelector("#ae-result").textContent=e.message;toast(e.message,true)}
      finally{btn.disabled=false}
    };
  }

  function openAssetDry(c){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:760px'>"+
      "<div class=drawer-head><h2>"+t("候选演练")+" · "+esc(c.description)+"</h2>"+
      "<button class='btn' id=adry-close>"+t("关闭")+"</button>"+
      "<button class='btn primary' id=adry-run>"+t("开始演练")+"</button></div>"+
      "<p class=meta>"+t("只读 shell 可能真实执行；prompt 仅预览，其他生成脚本及写入、LLM、技能、连接器步骤均跳过。")+"</p>"+
      "<label>"+t("参数 JSON")+"</label><textarea id=adry-params rows=5>{}</textarea>"+
      "<pre id=adry-result class=test-out>"+t("尚未运行")+"</pre></div>";
    document.body.appendChild(d);
    d.querySelector("#adry-close").onclick=function(){d.remove()};
    d.querySelector("#adry-run").onclick=async function(){
      var params;
      try{params=JSON.parse(d.querySelector("#adry-params").value)}
      catch(e){toast(t("参数 JSON 不合法"),true);return}
      var btn=d.querySelector("#adry-run");btn.disabled=true;
      d.querySelector("#adry-result").textContent=t("演练中…");
      try{
        var r=await api("POST","/api/candidates/"+c.id+"/dry-run",{params:params});
        d.querySelector("#adry-result").textContent=JSON.stringify(r,null,2);
        await loadAssetCandidates(c.created_from_session);
      }catch(e){d.querySelector("#adry-result").textContent=e.message;toast(e.message,true)}
      finally{btn.disabled=false}
    };
  }

  async function publishAsset(c,btn){
    if(!confirm(t("确认发布并启用「")+c.description+t("」？同名资产不会被覆盖。")))return;
    btn.disabled=true;
    try{
      var r=await api("POST","/api/candidates/"+c.id+"/promote");
      toast(t("已发布 ")+assetKindLabel(r.kind)+" · "+r.id);
      await loadAssetCandidates(c.created_from_session);
    }catch(e){toast(e.message,true);btn.disabled=false}
  }

  async function dismissAsset(c){
    if(!confirm(t("忽略这条候选？此操作只删除草稿，不影响已发布资产。")))return;
    try{await api("DELETE","/api/candidates/"+c.id);await loadAssetCandidates(c.created_from_session);toast(t("已忽略"))}
    catch(e){toast(e.message,true)}
  }


  function openSessionDebug(w){
    var drw=document.createElement("div");drw.className="drawer";
    drw.innerHTML="<div class=drawer-body style='max-width:1200px'>"+
     "<div class=drawer-head><h2>"+t("会话调试")+" · "+esc(w.name)+"</h2>"+
     "<button class='btn' id=sd-close>"+t("关闭")+"</button>"+
     "<button class='btn' id=sd-refresh>"+t("刷新")+"</button></div>"+
     '<div class="tabs" id="sd-tabs">'+
     '<button data-t="timeline" class="on">'+t("上下文时间线")+'</button>'+
     '<button data-t="calls">'+t("原始报文")+'</button>'+
     '<button data-t="react">'+t("推理过程")+'</button></div>'+
     '<div class=meta style="color:var(--dim)">'+
       t("仅显示本会话（工作区）开启调试之后的记录；旧记录随日志轮转消失。")+'</div>'+
     '<div id="sd-body">'+t("加载中…")+'</div></div>';
    document.body.appendChild(drw);
    var tab="timeline";
    drw.querySelectorAll("#sd-tabs button").forEach(function(b){
      b.onclick=function(){tab=b.dataset.t;
        drw.querySelectorAll("#sd-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
        render()};
    });
    function render(){
      var body=drw.querySelector("#sd-body");
      body.onmouseover=null;body.onmouseout=null;body.onclick=null;body.oninput=null;
      if(tab==="timeline")debugRenderTimeline(body,WS_STATE.current);
      else if(tab==="calls")debugRenderCalls(body,WS_STATE.current);
      else debugRenderReact(body,WS_STATE.current);
    }
    drw.querySelector("#sd-close").onclick=function(){drw.remove()};
    drw.querySelector("#sd-refresh").onclick=render;
    render();
  }

  function openCreate(type){
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+(type==="project"?t("新建项目"):t("新建临时会话"))+"</h2>"+
     "<button class='btn' id=cw-close>"+t("关闭")+"</button><button class='btn primary' id=cw-save>"+t("创建")+"</button></div>"+
     "<label>"+t("名称")+"</label><input type=text id=cw-name placeholder='"+(type==="project"?t("项目名（如：网银改造）"):t("会话名"))+"'>"+
     "<label>"+t("说明（可选）")+"</label><input type=text id=cw-desc>"+
     "<label style='display:flex;gap:8px;align-items:center'><input type=checkbox id=cw-auto> "+t("自动压缩上下文")+"</label>"+
     (type==="project"?
      "<label>"+t("工作目录（文件类操作优先在此目录）")+"</label><input type=text id=cw-dir placeholder='~/Documents/project-x'>"+
      "<label>"+t("项目笔记（注入上下文）")+"</label><textarea id=cw-notes rows=5 placeholder='"+t("背景、约定、常用命令…")+"'></textarea>"+
      "<label>"+t("固定技能（逗号分隔技能名）")+"</label><input type=text id=cw-skills placeholder='pdf'>":"")+
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#cw-close").onclick=function(){w.remove()};
    w.querySelector("#cw-save").onclick=async function(){
      var body={name:w.querySelector("#cw-name").value.trim(),type:type,
        description:w.querySelector("#cw-desc").value.trim(),
        auto_compact:w.querySelector("#cw-auto").checked};
      if(type==="project"){
        body.workdir=w.querySelector("#cw-dir").value.trim();
        body.notes=w.querySelector("#cw-notes").value;
        body.pinned_skills=w.querySelector("#cw-skills").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
      }
      try{
        var d=await api("POST","/api/workspaces",body);
        WS_STATE.current=d.workspace.id;localStorage.setItem("jarvis-ws",WS_STATE.current);
        w.remove();await loadList();renderHead();toast(t("已创建"));
      }catch(e){toast(e.message,true)}
    };
  }

  function openEdit(w){
    var d=document.createElement("div");d.className="drawer";
    d.innerHTML="<div class=drawer-body style='max-width:520px'>"+
     "<div class=drawer-head><h2>"+t("工作区设置")+"</h2>"+
     "<button class='btn' id=ew-close>"+t("关闭")+"</button><button class='btn primary' id=ew-save>"+t("保存")+"</button></div>"+
     "<label>"+t("名称")+"</label><input type=text id=ew-name value=\""+esc(w.name)+"\">"+
     "<label>"+t("说明")+"</label><input type=text id=ew-desc value=\""+esc(w.description||"")+"\">"+
     "<label style='display:flex;gap:8px;align-items:center'><input type=checkbox id=ew-auto"+(w.auto_compact?" checked":"")+"> "+t("自动压缩上下文")+"</label>"+
     (w.type==="project"?
      "<label>"+t("工作目录")+"</label><input type=text id=ew-dir value=\""+esc(w.workdir||"")+"\">"+
      "<label>"+t("项目笔记")+"</label><textarea id=ew-notes rows=6>"+esc(w.notes||"")+"</textarea>"+
      "<label>"+t("固定技能（逗号分隔）")+"</label><input type=text id=ew-skills value=\""+esc((w.pinned_skills||[]).join(","))+"\">":"")+
     "</div>";
    document.body.appendChild(d);
    d.querySelector("#ew-close").onclick=function(){d.remove()};
    d.querySelector("#ew-save").onclick=async function(){
      var body={name:d.querySelector("#ew-name").value.trim(),type:w.type,
        description:d.querySelector("#ew-desc").value.trim(),
        auto_compact:d.querySelector("#ew-auto").checked};
      if(w.type==="project"){
        body.workdir=d.querySelector("#ew-dir").value.trim();
        body.notes=d.querySelector("#ew-notes").value;
        body.pinned_skills=d.querySelector("#ew-skills").value.split(",").map(function(x){return x.trim()}).filter(Boolean);
      }
      try{await api("PUT","/api/workspaces/"+w.id,body);d.remove();
        await loadList();renderHead();toast(t("已保存"))}catch(e){toast(e.message,true)}
    };
  }

  await loadList();renderHead();
}});
