
"use strict";

register("skills",{title:t("技能"),render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>'+t("技能")+'</h1>'+
   '<button class="btn primary" id="sk-new">'+t("新建技能")+'</button>'+
   '<button class="btn" id="sk-git">'+t("从 Git 仓库创建")+'</button>'+
   '<button class="btn" id="sk-upload">'+t("上传技能包 (zip)")+'</button>'+
   '<button class="btn" id="sk-market-toggle">'+t("技能市场")+'</button>'+
   '<input type="file" id="sk-zip" accept=".zip" class="hidden">'+
   '<div class="sub">'+t("技能 = 方法论包（SKILL.md + 附件）。只做管理：新建/启停/删除/上传/从仓库安装。<b>可执行编排请用工作流</b>。")+'</div></div>'+
   '<div class=page-body>' +
   '<div id="sk-market" class="panel hidden"><h3>'+t("技能市场")+'</h3>'+
   '<div style="display:flex;gap:10px;align-items:center;margin:8px 0;flex-wrap:wrap">'+
   '<input type="text" id="sk-market-search" placeholder="'+t("搜索市场技能…")+'" style="flex:1;min-width:200px">'+
   '<select id="sk-market-src"><option value="all">'+t("全部来源")+'</option></select>'+
   '<span class="meta" id="sk-market-count"></span></div>'+
   '<div id="sk-market-sources">'+t("加载中…")+'</div>'+
   '<div id="sk-market-list" style="margin-top:10px"></div></div>'+
   '<div class="tabs" id="sk-tabs">'+
   '<button data-f="all" class="on">'+t("全部")+'</button><button data-f="active">'+t("启用")+'</button>'+
   '<button data-f="disabled">'+t("禁用")+'</button></div>'+
   '<div style="display:flex;gap:10px;align-items:center;margin:10px 0;flex-wrap:wrap">'+
   '<input type="text" id="sk-search" placeholder="'+t("搜索（名称/描述/触发词）")+'" style="flex:1;min-width:200px">'+
   '<select id="sk-src">'+
   '<option value="all">'+t("全部来源")+'</option>'+
   '<option value="user">'+t("用户自建")+'</option>'+
   '<option value="market">'+t("市场来源")+'</option>'+
   '<option value="builtin">'+t("内置")+'</option>'+
   '</select>'+
   '<span class="meta" id="sk-count"></span></div>'+
   '<div id="sk-list"></div>' + '</div>';

  el.querySelector("#sk-new").onclick=function(){openEditor(null)};
  el.querySelector("#sk-git").onclick=openGitInstall;
  el.querySelector("#sk-upload").onclick=function(){el.querySelector("#sk-zip").click()};
  el.querySelector("#sk-zip").onchange=async function(){
    var f=this.files[0];this.value="";if(!f)return;
    var fd=new FormData();fd.append("file",f);
    try{
      var r=await fetch("/api/skills/upload",{method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd});
      var d=await r.json();
      if(!r.ok)throw new Error(d.detail||r.status);
      toast(t("已安装技能包: ")+d.name);load();
    }catch(e){toast(t("上传失败: ")+e.message,true)}
  };
  el.querySelector("#sk-market-toggle").onclick=function(){
    var m=el.querySelector("#sk-market");m.classList.toggle("hidden");
    if(!m.classList.contains("hidden"))loadMarket();};
  var filter="all", kw="", srcf="all";
  el.querySelectorAll("#sk-tabs button").forEach(function(b){
    b.onclick=function(){filter=b.dataset.f;
      el.querySelectorAll("#sk-tabs button").forEach(function(x){x.classList.toggle("on",x===b)});
      load();};
  });
  el.querySelector("#sk-search").oninput=function(){kw=this.value;load()};
  el.querySelector("#sk-src").onchange=function(){srcf=this.value;load()};

  
  async function load(){
    var skills=await api("GET","/api/skills").catch(function(){return[]});
    var needle=kw.trim().toLowerCase();
    var rows=skills.filter(function(s){
      if(filter!=="all"&&s.status!==filter)return false;
      var fromMkt=!!(s.market_source||s.git_url);
      if(srcf==="builtin"&&s.source!=="builtin")return false;
      if(srcf==="market"&&!fromMkt)return false;
      if(srcf==="user"&&!(s.source==="user"&&!fromMkt))return false;
      if(needle){
        var hay=(s.name+" "+(s.description||"")+" "+(s.triggers||[]).join(" ")).toLowerCase();
        if(hay.indexOf(needle)<0)return false;
      }
      return true;
    });
    el.querySelector("#sk-count").textContent=
      rows.length===skills.length?skills.length+t(" 个"):rows.length+" / "+skills.length+t(" 个");
    el.querySelector("#sk-list").innerHTML=rows.length?rows.map(card).join(""):
      (skills.length?"<div class=empty>"+t("(无匹配技能——调整搜索或过滤条件)")+"</div>":
       "<div class=empty>"+t("(无技能——新建、从 Git 创建或上传技能包)")+"</div>");
    bind();
    skills.filter(function(s){return s.git_url}).forEach(async function(s){
      try{
        var u=await api("GET","/api/skills/"+s.name+"/update-check");
        if(u.has_update){
          var n=el.querySelector("[data-name='"+s.name+"'] .upd");
          if(n)n.classList.remove("hidden");
        }
      }catch(e){}
    });
    if(skills.some(function(s){return s.market_source})){
      api("GET","/api/market").then(function(m){
        (m.skills||[]).forEach(function(k){
          if(!k.updatable)return;
          var b=el.querySelector("[data-name='"+k.name+"'] .upd");
          if(b)b.classList.remove("hidden");
        });
      }).catch(function(){});
    }
  }

  function card(s){
    return "<div class=item data-name='"+esc(s.name)+"'>"+
     "<b>"+esc(s.name)+"</b> <span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     (s.git_url?" <span class='badge info'>"+t("git 来源")+"</span>":"")+
     (s.market_source?" <span class='badge info'>"+t("市场 · ")+esc(s.market_source)+"</span>":"")+
     " <span class='badge disabled upd hidden' style='color:var(--warn);border-color:var(--warn)'>"+t("有更新")+"</span>"+
     " <span class=meta>"+esc(s.source)+t(" · 正文 ")+s.body_len+t(" 字")+(s.files.length?t(" · 附件 ")+s.files.length:"")+"</span><br>"+
     esc(s.description)+
     (s.triggers&&s.triggers.length?"<div class=meta>"+t("触发: ")+esc(s.triggers.join("、"))+"</div>":"")+
     (s.git_url?"<div class=meta>"+t("仓库: ")+esc(s.git_url)+(s.git_commit?" @"+esc(s.git_commit.slice(0,8)):"")+"</div>":"")+
     "<div class=actions>"+
     "<button class='btn sm' data-act=edit>"+t("编辑")+"</button>"+
     (s.git_url?"<button class='btn sm' data-act=gitupdate>"+t("检查更新")+"</button>"+
       "<button class='btn sm' data-act=gitreinstall>"+t("从仓库重装")+"</button>":"")+
     (s.market_source?"<button class='btn sm' data-act=mktupdate>"+t("更新")+"</button>":"")+
     (s.status!=="active"?"<button class='btn sm primary' data-act=enable>"+t("启用")+"</button>":
       "<button class='btn sm danger' data-act=disable>"+t("禁用")+"</button>")+
     (s.source==="user"?"<button class='btn sm danger' data-act=del>"+t("删除")+"</button>":"")+
     "</div></div>";
  }

  function bind(){
    el.querySelectorAll("[data-act]").forEach(function(b){
      b.onclick=async function(){
        var name=b.closest(".item").dataset.name,act=b.dataset.act;
        try{
          if(act==="edit"){var s=await api("GET","/api/skills/"+name);openEditor(s)}
          else if(act==="enable"||act==="disable"){
            await api("POST","/api/skills/"+name+"/status",{status:act==="enable"?"active":"disabled"});
            toast(t("已")+(act==="enable"?t("启用"):t("禁用")));load()}
          else if(act==="del"){if(!confirm(t("删除技能 ")+name+t("？")))return;
            await api("DELETE","/api/skills/"+name);toast(t("已删除"));load()}
          else if(act==="mktupdate"){
            if(!confirm(t("从市场来源刷新并重装，覆盖本地所有修改？")))return;
            await api("POST","/api/market/update",{name:name});
            toast(t("已更新 ")+name);load()}
          else if(act==="gitreinstall"){
            if(!confirm(t("从仓库重新拉取，覆盖本地所有修改？")))return;
            var r2=await api("POST","/api/skills/"+name+"/update");
            toast(t("已重装（commit ")+String(r2.commit||"").slice(0,8)+t("）"));load()}
          else if(act==="gitupdate"){
            var u=await api("GET","/api/skills/"+name+"/update-check");
            if(!u.tracked){toast(t("非 git 来源"));return}
            if(u.error){toast(t("检查失败: ")+u.error,true);return}
            if(!u.has_update){toast(t("已是最新（")+u.current+t("）"));return}
            if(!confirm(t("发现更新 ")+u.current+" → "+u.latest+t("，覆盖本地修改？")))return;
            await api("POST","/api/skills/"+name+"/update");
            toast(t("已更新到 ")+u.latest);load()}
        }catch(e){toast(e.message,true)}
      };
    });
  }

  
  function openGitInstall(){
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body style='max-width:560px'>"+
     "<div class=drawer-head><h2>"+t("从 Git 仓库创建技能")+"</h2>"+
     "<button class='btn' id=gw-close>"+t("关闭")+"</button><button class='btn primary' id=gw-save>"+t("克隆并安装")+"</button></div>"+
     "<label>"+t("仓库地址")+"</label><input type=text id=gw-url placeholder='"+t("https://github.com/user/my-skills 或 git@…")+"'>"+
     "<div class=form-row><div><label>"+t("分支/标签（可选）")+"</label><input type=text id=gw-ref placeholder=main></div>"+
     "<div><label>"+t("仓库内路径（可选）")+"</label><input type=text id=gw-path placeholder='skills/my-skill'></div></div>"+
     "<div class=meta style='margin-top:10px;line-height:1.9'>"+t("· 浅克隆后自动定位 SKILL.md（根目录或唯一子目录）；多技能仓库请填路径")+"<br>"+
     t("· 安装后记录 url/ref/commit，可随时「检查/更新」拉取上游变化")+"<br>"+
     t("· 附件（scripts/references 等）随包安装")+"</div>"+
     "<div class=test-out id=gw-out style='display:none'></div></div>";
    document.body.appendChild(w);
    w.querySelector("#gw-close").onclick=function(){w.remove()};
    w.querySelector("#gw-save").onclick=async function(){
      var out=w.querySelector("#gw-out");out.style.display="block";out.textContent=t("克隆中…");
      try{
        var d=await api("POST","/api/skills/from-git",{
          url:w.querySelector("#gw-url").value.trim(),
          ref:w.querySelector("#gw-ref").value.trim(),
          path:w.querySelector("#gw-path").value.trim()});
        out.textContent=t("✔ 已安装 ")+d.name+t("（commit ")+String(d.commit).slice(0,8)+
          (d.files.length?t("，附件 ")+d.files.length+t(" 个"):"")+t("）");
        toast(t("技能已安装"));w.remove();load();
      }catch(e){out.textContent="✘ "+e.message}
    };
  }

  
  function openEditor(s){
    var isNew=!s;
    s=s||{name:"",description:"",triggers:[],status:"active",body:"",files:[]};
    var w=document.createElement("div");w.className="drawer";
    w.innerHTML="<div class=drawer-body>"+
     "<div class=drawer-head><h2>"+(isNew?t("新建技能"):t("编辑 · ")+esc(s.name))+"</h2>"+
     "<span class='badge "+esc(s.status)+"'>"+esc(s.status)+"</span>"+
     "<button class='btn' id=dk-close>"+t("关闭")+"</button><button class='btn primary' id=dk-save>"+t("保存")+"</button></div>"+
     "<label>"+t("技能名（小写字母/数字/连字符）")+"</label>"+
     "<input type=text id=dk-name value=\""+esc(s.name)+"\" "+(isNew?"":"disabled")+">"+
     "<label>"+t("一句话描述（agent 命中依据）")+"</label>"+
     "<input type=text id=dk-desc value=\""+esc(s.description)+"\">"+
     "<label>"+t("触发说法（每行一条，可选）")+"</label><textarea id=dk-trig rows=2>"+esc((s.triggers||[]).join("\n"))+"</textarea>"+
     "<label>"+t("正文（markdown 方法论）")+"</label>"+
     "<textarea id=dk-body rows=16>"+esc(s.body||"")+"</textarea>"+
     "<h3 style='font:600 12.5px var(--mono);color:var(--accent);letter-spacing:.16em;margin:18px 0 8px'>"+t("技能包文件")+"</h3>"+
     "<div id=dk-files></div>"+
     "<div style='margin-top:8px;display:flex;gap:8px;flex-wrap:wrap'>"+
     "<button class='btn sm' id=dk-newfile>"+t("+ 新建文件")+"</button>"+
     "<label class='btn sm' style='margin:0;cursor:pointer'>"+t("上传文件")+
     "<input type=file id=dk-file multiple style='display:none'></label>"+
     (s.git_url?"<button class='btn sm' id=dk-reinstall>"+t("从仓库重装（覆盖本地）")+"</button>":"")+
     "</div>"+
     "<div class=meta style='margin-top:6px'>"+t("文本文件（md/txt/sh/py/json/yaml…）可在线查看与修改；SKILL.md 需保留合法 frontmatter。")+"</div>"+
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#dk-close").onclick=function(){w.remove()};

    function curName(){return s.name||w.querySelector("#dk-name").value.trim()}
    function renderFiles(files){
      var box=w.querySelector("#dk-files");
      var rows=["SKILL.md"].concat(files||[]);
      box.innerHTML=rows.map(function(f){
        return "<div class='item' style='padding:6px 12px;display:flex;align-items:center;gap:8px'>"+
          "<span class=mono style='flex:1'>"+esc(f)+"</span>"+
          "<button class='btn sm' data-vedit='"+esc(f)+"'>"+(f==="SKILL.md"?t("编辑正文"):t("编辑"))+"</button>"+
          (f!=="SKILL.md"?"<button class='btn sm danger' data-fdel='"+esc(f)+"'>"+t("删除")+"</button>":"")+
        "</div>";
      }).join("");
      box.querySelectorAll("[data-vedit]").forEach(function(b){
        b.onclick=function(){openFileEditor(b.dataset.vedit)};
      });
      box.querySelectorAll("[data-fdel]").forEach(function(b){
        b.onclick=async function(){
          if(!confirm(t("删除文件 ")+b.dataset.fdel+t("？")))return;
          try{await api("DELETE","/api/skills/"+curName()+"/files",{path:b.dataset.fdel});
            s.files=(s.files||[]).filter(function(x){return x!==b.dataset.fdel});
            renderFiles(s.files);toast(t("已删除"))}
          catch(e){toast(e.message,true)}
        };
      });
    }
    renderFiles(s.files);

    function openFileEditor(rel){
      var fd=document.createElement("div");fd.className="drawer";
      fd.innerHTML="<div class=drawer-body style='max-width:900px'>"+
       "<div class=drawer-head><h2>"+esc(rel)+"</h2><span class=meta id=fe-size></span>"+
       "<button class='btn' id=fe-close>"+t("关闭")+"</button><button class='btn primary' id=fe-save>"+t("保存")+"</button></div>"+
       "<textarea id=fe-content rows=24 style='font-family:var(--mono);font-size:12.5px' readonly>"+t("加载中…")+"</textarea>"+
       "</div>";
      document.body.appendChild(fd);
      fd.querySelector("#fe-close").onclick=function(){fd.remove()};
      (async function(){
        try{
          var d=await api("GET","/api/skills/"+curName()+"/file?path="+encodeURIComponent(rel));
          var ta=fd.querySelector("#fe-content");
          if(!d.editable){
            ta.value=t("（二进制或过大文件，不支持在线编辑）");
            fd.querySelector("#fe-save").disabled=true;
          }else{ta.readOnly=false;ta.value=d.content}
          fd.querySelector("#fe-size").textContent=d.size+t(" 字节");
        }catch(e){fd.querySelector("#fe-content").value=t("读取失败: ")+e.message}
      })();
      fd.querySelector("#fe-save").onclick=async function(){
        try{
          await api("PUT","/api/skills/"+curName()+"/file",
            {path:rel, content:fd.querySelector("#fe-content").value});
          toast(t("已保存 ")+rel);fd.remove();load();
        }catch(e){toast(e.message,true)}
      };
    }

    w.querySelector("#dk-newfile").onclick=function(){
      var name=prompt(t("新文件名（含扩展名，如 scripts/run.sh）："));
      if(!name)return;
      var fd=document.createElement("div");fd.className="drawer";
      fd.innerHTML="<div class=drawer-body style='max-width:900px'>"+
       "<div class=drawer-head><h2>"+t("新建 ")+esc(name)+"</h2>"+
       "<button class='btn' id=nf-close>"+t("关闭")+"</button><button class='btn primary' id=nf-save>"+t("创建")+"</button></div>"+
       "<textarea id=nf-content rows=20 style='font-family:var(--mono);font-size:12.5px'></textarea></div>";
      document.body.appendChild(fd);
      fd.querySelector("#nf-close").onclick=function(){fd.remove()};
      fd.querySelector("#nf-save").onclick=async function(){
        try{
          await api("PUT","/api/skills/"+curName()+"/file",
            {path:name, content:fd.querySelector("#nf-content").value});
          toast(t("已创建 ")+name);fd.remove();w.remove();load();
        }catch(e){toast(e.message,true)}
      };
    };
    var ri=w.querySelector("#dk-reinstall");
    if(ri)ri.onclick=async function(){
      if(!confirm(t("从仓库重新拉取，覆盖本地所有修改？")))return;
      try{var r=await api("POST","/api/skills/"+curName()+"/update");
        toast(t("已重装（commit ")+String(r.commit||"").slice(0,8)+t("）"));w.remove();load()}
      catch(e){toast(e.message,true)}
    };
    w.querySelector("#dk-file").onchange=async function(){
      var name=s.name||w.querySelector("#dk-name").value.trim();
      if(!name){toast(t("先填技能名"),true);return}
      for(var i=0;i<this.files.length;i++){
        var fd=new FormData();fd.append("file",this.files[i]);
        try{
          var r=await fetch("/api/skills/"+name+"/files",
            {method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd});
          if(!r.ok){var d=await r.json();throw new Error(d.detail||r.status)}
        }catch(e){toast(t("附件上传失败: ")+e.message,true)}
      }
      this.value="";toast(t("文件已上传"));
      try{var sc=await api("GET","/api/skills/"+curName());
        s.files=sc.files||[];renderFiles(s.files)}catch(e){}
      load();
    };
    w.querySelector("#dk-save").onclick=async function(){
      var body={name:w.querySelector("#dk-name").value.trim(),
        description:w.querySelector("#dk-desc").value.trim(),
        triggers:w.querySelector("#dk-trig").value.split("\n").map(function(x){return x.trim()}).filter(Boolean),
        status:s.status||"active",
        body:w.querySelector("#dk-body").value};
      try{
        if(isNew){await api("POST","/api/skills",body);toast(t("技能已创建"))}
        else{body.name=s.name;await api("PUT","/api/skills/"+s.name,body);toast(t("已保存"))}
        w.remove();load();
      }catch(e){toast(e.message,true)}
    };
  }

  
  var marketData=null;
  function renderMarket(){
    var d=marketData;if(!d)return;
    var sel=el.querySelector("#sk-market-src");
    if(sel.options.length<=1){
      d.sources.forEach(function(x){
        var o=document.createElement("option");o.value=x.name;o.textContent=x.name;sel.appendChild(o);
      });
    }
    var needle=(el.querySelector("#sk-market-search").value||"").trim().toLowerCase();
    var srcSel=sel.value;
    var rows=d.skills.filter(function(k){
      if(srcSel!=="all"&&k.source!==srcSel)return false;
      if(needle){
        var hay=(k.name+" "+(k.description||"")).toLowerCase();
        if(hay.indexOf(needle)<0)return false;
      }
      return true;
    });
    el.querySelector("#sk-market-count").textContent=rows.length+" / "+d.skills.length+t(" 个");
    el.querySelector("#sk-market-list").innerHTML=rows.length?rows.map(function(k){
      return "<div class=item><b>"+esc(k.name)+"</b>"+
        (k.installed?" <span class='badge active'>"+t("已安装")+"</span>":"")+
        (k.updatable?" <span class='badge disabled' style='color:var(--warn);border-color:var(--warn)'>"+t("有更新")+"</span>":"")+
        " <span class=meta>"+esc(k.source)+(k.files.length?" · "+k.files.length+t(" 附件"):"")+"</span><br>"+
        esc(k.description)+
        "<div class=actions>"+
        (k.installed?
          "<button class='btn sm' data-mup='"+esc(k.name)+"'>"+t("更新")+"</button>"+
          "<button class='btn sm danger' data-mun='"+esc(k.name)+"'>"+t("卸载")+"</button>":
          "<button class='btn sm primary' data-minst='"+esc(k.name)+"' data-msrc='"+esc(k.source)+"'>"+t("安装")+"</button>")+
        "</div></div>";
    }).join(""):(d.skills.length?"<div class=empty>"+t("(无匹配市场技能——调整搜索或来源)")+"</div>":
      "<div class=empty>"+t("(市场源为空——git 源需先刷新，或在配置-技能市场添加源)")+"</div>");
    el.querySelectorAll("[data-minst]").forEach(function(b){
      b.onclick=async function(){
        try{await api("POST","/api/market/install",{name:b.dataset.minst,source:b.dataset.msrc});
          toast(t("已安装 ")+b.dataset.minst);loadMarket();load()}
        catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-mup]").forEach(function(b){
      b.onclick=async function(){
        try{await api("POST","/api/market/update",{name:b.dataset.mup});
          toast(t("已更新 ")+b.dataset.mup);loadMarket()}
        catch(e){toast(e.message,true)}
      };
    });
    el.querySelectorAll("[data-mun]").forEach(function(b){
      b.onclick=async function(){
        if(!confirm(t("卸载技能 ")+b.dataset.mun+t("？")))return;
        try{await api("DELETE","/api/skills/"+b.dataset.mun);toast(t("已卸载"));loadMarket();load()}
        catch(e){toast(e.message,true)}
      };
    });
  }

  async function loadMarket(){
    try{
      var d=await api("GET","/api/market");
      marketData=d;
      el.querySelector("#sk-market-sources").innerHTML=d.sources.map(function(x){
        return "<span class='badge "+(x.enabled?"active":"disabled")+"'>"+esc(x.name)+"</span> "+
          (x.curated?"<span class='badge info'>"+t("内置源")+"</span> ":"")+
          "<span class=meta>"+esc(x.type)+(x.url?" · "+esc(x.url.slice(0,50)):"")+"</span> "+
          (x.type==="git"?"<button class='btn sm' data-refresh='"+esc(x.name)+"'>"+t("刷新")+"</button>":"")+"<br>";
      }).join("");
      el.querySelectorAll("[data-refresh]").forEach(function(b){
        b.onclick=async function(){
          b.textContent=t("同步中…");b.disabled=true;
          try{var r=await api("POST","/api/market/refresh",{source:b.dataset.refresh});
            toast(r.detail||(r.ok?t("已同步"):t("失败")),!r.ok)}
          catch(e){toast(e.message,true)}
          b.textContent=t("刷新");b.disabled=false;loadMarket();
        };
      });
      renderMarket();
    }catch(e){el.querySelector("#sk-market-sources").textContent=t("市场加载失败: ")+e.message}
  }

  el.querySelector("#sk-market-search").oninput=renderMarket;
  el.querySelector("#sk-market-src").onchange=renderMarket;

  load();
}});
