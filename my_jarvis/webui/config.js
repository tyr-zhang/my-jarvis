
"use strict";

register("config",{title:t("配置"),render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>'+t("配置")+'</h1>'+
   '<button class="btn primary" id="cf-reload">'+t("热重载（权限/模型/流程）")+'</button>'+
   '<div class="sub">'+t("修改即时生效（端口与心跳需重启）；密钥只进系统钥匙串，不落配置文件。")+'</div></div>'+
   '<div class=page-body>' +
   '<div class="tabs" id="cf-tabs">'+
   '<button data-t="model" class="on">'+t("模型")+'</button>'+
   '<button data-t="main-agent">'+t("主 Agent")+'</button>'+
   '<button data-t="sub-agents">'+t("子 Agent")+'</button>'+
   '<button data-t="policy">'+t("调度与确认")+'</button>'+
   '<button data-t="perm">'+t("权限")+'</button>'+
   '<button data-t="market">'+t("技能市场")+'</button>'+
   '<button data-t="system">'+t("系统")+'</button>'+
   '<button data-t="ui">'+t("界面")+'</button></div>'+
   '<div id="cf-body">'+t("加载中…")+'</div>' + '</div>';

  var cfg=await api("GET","/api/config").catch(function(){return{}});
  var perm=await api("GET","/api/permissions").catch(function(){return{yaml:""}});
  var tab="model";
  el.querySelectorAll("#cf-tabs button").forEach(function(b){
    b.onclick=function(){tab=b.dataset.t;el.querySelectorAll("#cf-tabs button").forEach(function(x){
      x.classList.toggle("on",x===b)});render();};
  });

  function render(){
    var ks=cfg.key_status||{};
    var m=cfg.models||{};
    var curModel=m.model||(typeof m.strong==="string"?m.strong:(m.strong&&m.strong.model))||"";
    var hb=cfg.heartbeat||{};
    var cf=cfg.confirm||{};

    if(tab==="model"){
      var gws=(m.gateways||[]).filter(function(g){return g&&g.name});
      var groutes=cfg.gateway_routes||[];
      var routeOf=function(n){for(var i=0;i<groutes.length;i++)if(groutes[i].name===n)return groutes[i];return{}};
      var html=
       '<div class="panel"><h3>'+t("模型路由")+'</h3>'+
       '<div style="margin-bottom:10px">API Key：<span class="badge '+(ks.has_key?"active":"destructive")+'">'+
       (ks.has_key?t("已配置")+" · "+esc(ks.key_source):t("缺失"))+'</span> '+
       '<button class="btn sm" id=cf-test>'+t("测试连接")+'</button> <span class="meta" id=cf-test-out></span></div>'+
       '<h3>'+t("网关列表（恰有一个启用）")+'</h3><div id=cf-gw-body></div>'+
       '<button class="btn sm" id=cf-gw-add style="margin-top:6px">'+t("＋ 添加网关")+'</button>'+
       (gws.length?'':'<div class="meta" style="margin-top:8px">'+t("未配置网关列表——使用下方单网关配置")+'</div>'+
        '<label>'+t("模型")+'</label><input type=text id=cf-model value="'+esc(curModel)+'" placeholder="hy4">'+
        '<label>'+t("网关 base_url（留空用官方端点）")+'</label>'+
        '<input type=text id=cf-base value="'+esc(m.base_url||"")+'">')+
       '<label style="margin-top:14px">'+t("API Key（存系统钥匙串，留空不改动）")+'</label><input type=password id=cf-apikey placeholder="sk-…">'+
       '<label style="display:flex;align-items:center;gap:6px"><input type=checkbox id=cf-keyclear style="width:auto">'+t("清除钥匙串 Key")+'</label>'+
       '<button class="btn primary" id=cf-models-save style="margin-top:14px">'+t("保存并热重载")+'</button>'+
       '<h3 style="margin-top:20px">'+t("当前生效路由")+'</h3>'+
       '<table style="max-width:560px"><tr><th style="width:110px">'+t("模型")+'</th>'+
       '<td class="mono">'+esc(ks.model||"—")+'</td></tr>'+
       '<tr><th>'+t("网关")+'</th><td class="mono">'+esc(ks.base_url||t("（官方端点）"))+'</td></tr>'+
       '<tr><th>'+t("key 来源")+'</th><td class="mono">'+esc(ks.key_source||"—")+'</td></tr></table>'+
       '</div>';
      el.querySelector("#cf-body").innerHTML=html;

      function gwRow(g,i){
        var rt=routeOf(g.name);
        return '<div class="panel" style="margin:8px 0" data-gw="'+i+'">'+
         '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">'+
         '<label style="display:flex;align-items:center;gap:4px;width:auto">'+
         '<input type=radio name=cf-gw-on data-i="'+i+'" '+(g.enabled?"checked":"")+' style=width:auto>'+t("启用")+'</label>'+
         '<span class="badge '+(rt.has_key?"active":"destructive")+'">'+(rt.has_key?t("已配置")+" · "+esc(rt.key_source||""):t("缺失"))+'</span>'+
         '<button class="btn sm" data-test-gw="'+i+'">'+t("测试")+'</button>'+
         '<button class="btn sm" data-del-gw="'+i+'">'+t("删除")+'</button>'+
         '<span class="meta" data-test-out="'+i+'"></span></div>'+
         '<label>'+t("名称")+'</label><input type=text data-f="name" value="'+esc(g.name||"")+'">'+
         '<label>'+t("模型")+'</label><input type=text data-f="model" value="'+esc(g.model||"")+'" placeholder="hy4">'+
         '<label>'+t("网关 base_url（留空用官方端点）")+'</label><input type=text data-f="base_url" value="'+esc(g.base_url||"")+'">'+
         '<label>api_key_env</label><input type=text data-f="api_key_env" value="'+esc(g.api_key_env||"")+'" placeholder="OPENAI_API_KEY">'+
         '</div>';
      }
      function renderGws(){
        var body=el.querySelector("#cf-gw-body");
        body.innerHTML=gws.map(gwRow).join("")||'<div class="meta">—</div>';
        body.querySelectorAll("[data-del-gw]").forEach(function(b){
          b.onclick=function(){gws.splice(+b.dataset.delGw,1);renderGws();};
        });
        body.querySelectorAll("[data-test-gw]").forEach(function(b){
          b.onclick=async function(){
            var i=+b.dataset.testGw,out=body.querySelector('[data-test-out="'+i+'"]');
            out.textContent=t("测试中…");
            try{var d=await api("POST","/api/config/test-model?gateway="+encodeURIComponent(gws[i].name||""));
              if(d.ok){out.textContent="✔ "+d.latency_ms+"ms（"+d.route.model+"）";out.style.color="var(--ok)"}
              else{out.textContent="✘ "+(d.error||t("失败")).slice(0,120);out.style.color="var(--bad)"}
            }catch(e){out.textContent="✘ "+e.message;out.style.color="var(--bad)"}
          };
        });
      }
      renderGws();
      el.querySelector("#cf-gw-add").onclick=function(){
        gws.push({name:"gw-"+(gws.length+1),model:"",base_url:"",api_key_env:"",enabled:!gws.length});
        renderGws();
      };
      el.querySelector("#cf-test").onclick=async function(){
        var o=el.querySelector("#cf-test-out");o.textContent=t("测试中…");
        try{var d=await api("POST","/api/config/test-model");
          if(d.ok){o.textContent="✔ "+d.latency_ms+"ms（"+d.route.model+"）";o.style.color="var(--ok)"}
          else{o.textContent="✘ "+(d.error||t("失败")).slice(0,120);o.style.color="var(--bad)"}
        }catch(e){o.textContent="✘ "+e.message;o.style.color="var(--bad)"}
      };
      el.querySelector("#cf-models-save").onclick=async function(){
        var models={};
        var body=el.querySelector("#cf-gw-body");
        var newGws=[];
        body.querySelectorAll("[data-gw]").forEach(function(row){
          var name=row.querySelector('[data-f=name]').value.trim();
          if(!name)return;
          var g={name:name};
          ["model","base_url","api_key_env"].forEach(function(f){
            g[f]=row.querySelector('[data-f='+f+']').value.trim();});
          if(row.querySelector('input[name=cf-gw-on]').checked)g.enabled=true;
          newGws.push(g);
        });
        if(newGws.length){
          // 恰有一个启用：勾选的生效；一个都没勾 → 第一个
          if(!newGws.some(function(g){return g.enabled}))newGws[0].enabled=true;
          models.gateways=newGws;
        }else if(el.querySelector("#cf-model")){
          // 本来就没配网关列表（单网关模式）：保存旧版单网关字段
          models.model=el.querySelector("#cf-model").value.trim()||"hy4";
          models.base_url=el.querySelector("#cf-base").value.trim();
        }else{
          // 网关被删光：显式清空列表，回退旧版单网关配置
          models.gateways=[];
        }
        var key=el.querySelector("#cf-apikey").value.trim();
        if(el.querySelector("#cf-keyclear").checked)models.api_key="";
        else if(key)models.api_key=key;
        try{await api("PUT","/api/config",{models:models});await api("POST","/api/reload");
          toast(t("已保存并热重载"));cfg=await api("GET","/api/config");render();}
        catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="main-agent"){
      renderMainAgentTab(el.querySelector("#cf-body"));
    }

    else if(tab==="sub-agents"){
      renderSubAgentTab(el.querySelector("#cf-body"));
    }

    else if(tab==="policy"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="grid2"><div class="panel"><h3>'+t("确认策略")+'</h3>'+
       '<label>'+t("默认确认超时（分钟）")+'</label><input type=number id=cf-timeout value="'+(cf.default_timeout_min||10)+'">'+
       '<button class="btn primary" id=cf-confirm-save style="margin-top:14px">'+t("保存")+'</button></div>'+
       '<div class="panel"><h3>'+t("心跳（定时 LLM 简报）")+'</h3>'+
       '<label style="display:flex;gap:6px;align-items:center"><input type=checkbox id=cf-hb-on '+
       (hb.enabled?"checked":"")+' style=width:auto>'+t("启用")+'</label>'+
       '<label>cron</label><input type=text id=cf-hb-cron value="'+esc(hb.cron||"0 8 * * *")+'">'+
       '<label>'+t("提示词")+'</label><textarea id=cf-hb-prompt rows=3>'+esc(hb.prompt||"")+'</textarea>'+
       '<button class="btn primary" id=cf-hb-save style="margin-top:14px">'+t("保存（重启生效）")+'</button></div></div>';
      el.querySelector("#cf-confirm-save").onclick=async function(){
        try{await api("PUT","/api/config",{confirm:{default_timeout_min:
          parseInt(el.querySelector("#cf-timeout").value||10)}});
          await api("POST","/api/reload");toast(t("已保存"))}catch(e){toast(e.message,true)}
      };
      el.querySelector("#cf-hb-save").onclick=async function(){
        try{await api("PUT","/api/config",{heartbeat:{enabled:el.querySelector("#cf-hb-on").checked,
          cron:el.querySelector("#cf-hb-cron").value.trim(),
          prompt:el.querySelector("#cf-hb-prompt").value.trim()}});
          toast(t("已保存（重启生效）"))}catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="perm"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("权限规则（permissions.yaml 全文）")+'</h3>'+
       '<textarea id=cf-perm rows=20>'+esc(perm.yaml||"")+'</textarea>'+
       '<div style="margin-top:12px"><button class="btn primary" id=cf-perm-save>'+t("校验并保存（热重载）")+'</button></div></div>';
      el.querySelector("#cf-perm-save").onclick=async function(){
        try{await api("PUT","/api/permissions",{yaml_text:el.querySelector("#cf-perm").value});
          toast(t("权限已保存并热重载"));perm=await api("GET","/api/permissions")}
        catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="market"){
      var srcs=(cfg.skill_market||{}).sources||[];
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("市场源")+'</h3><div id=cf-mk-list>'+
       (srcs.map(function(x,i){
         return '<div class=item style="padding:8px 12px"><b>'+esc(x.name)+'</b> '+
           '<span class="badge readonly">'+esc(x.type)+'</span> '+
           '<span class=meta>'+esc(x.url||x.path||"")+'</span> '+
           '<button class="btn sm danger" data-mkdel="'+i+'">'+t("移除")+'</button></div>';
       }).join("")||"<div class=empty>"+t("(仅 builtin)")+"</div>")+'</div>'+
       '<div class="form-row" style="margin-top:12px">'+
       '<div><label>'+t("源名")+'</label><input type=text id=cf-mk-name placeholder=my-market></div>'+
       '<div><label>'+t("类型")+'</label><select id=cf-mk-type><option>git</option><option>local</option></select></div>'+
       '<div style="grid-column:span 2"><label>URL / '+t("本地路径")+'</label><input type=text id=cf-mk-url></div></div>'+
       '<button class="btn primary" id=cf-mk-add style="margin-top:12px">'+t("添加市场源")+'</button>'+
       '<div class="meta" style="margin-top:8px">'+t("内置精选源恒在（anthropic-skills / agent-browser / diagram-design），精选技能随网关启动自动预装；git 源在「技能」页点刷新同步后浏览安装。")+'</div></div>';
      el.querySelectorAll("[data-mkdel]").forEach(function(b){
        b.onclick=async function(){
          var cur=srcs.slice();cur.splice(parseInt(b.dataset.mkdel),1);
          await api("PUT","/api/config",{skill_market:{sources:cur}});
          await api("POST","/api/reload");cfg=await api("GET","/api/config");render();
          toast(t("已移除"));
        };
      });
      el.querySelector("#cf-mk-add").onclick=async function(){
        var name=el.querySelector("#cf-mk-name").value.trim();
        var type=el.querySelector("#cf-mk-type").value;
        var url=el.querySelector("#cf-mk-url").value.trim();
        if(!name||!url){toast(t("源名与地址必填"),true);return}
        if(/[\/\\:]/.test(name)||name==="."||name===".."){
          toast(t("源名不能包含路径分隔符"),true);return}
        var cur=srcs.slice();
        if(cur.some(function(x){return x.name===name})||name==="builtin"){toast(t("源名已存在"),true);return}
        var s={name:name,type:type};
        if(type==="git")s.url=url;else s.path=url;
        cur.push(s);
        await api("PUT","/api/config",{skill_market:{sources:cur}});
        await api("POST","/api/reload");cfg=await api("GET","/api/config");render();
        toast(type==="git"?t("已添加；到「技能」页点该源的「刷新」完成克隆"):t("已添加"));
      };
    }

    else if(tab==="system"){
      var sysc=cfg.system||{};
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("系统")+'</h3>'+
       '<label style="display:flex;gap:6px;align-items:center"><input type=checkbox id=cf-debug '+
       (sysc.debug?"checked":"")+' style=width:auto>'+t("开启调试")+'</label>'+
       '<div class=meta style="margin-top:6px">'+t("开启后，工作区对话会输出每次工具调用的轨迹（工具、摘要、权限判定、执行结果）；工作区页头出现「调试」按钮，按当前会话查看模型调用记录与推理过程。即时生效，无需重启。")+'</div>'+
       '<label style="display:flex;gap:6px;align-items:center;margin-top:14px"><input type=checkbox id=cf-dz '+
       (sysc.devzones!==false?"checked":"")+' style=width:auto>'+t("显示开发区")+'</label>'+
       '<div class=meta style="margin-top:6px">'+t("关闭后控制台隐藏「开发区」菜单，开发区接口一并停用（agent 提示词里也不再注入开发区清单）。")+'</div>'+
       '<button class="btn primary" id=cf-sys-save style="margin-top:14px">'+t("保存")+'</button></div>';
      el.querySelector("#cf-sys-save").onclick=async function(){
        try{await api("PUT","/api/config",{system:{
          debug:el.querySelector("#cf-debug").checked,
          devzones:el.querySelector("#cf-dz").checked,
          lang:sysc.lang||getLang()}});
          cfg=await api("GET","/api/config");pollStatus();toast(t("已保存（即时生效）"));}
        catch(e){toast(e.message,true)}
      };
    }

    else { // ui
      var cur=localStorage.getItem("jarvis-theme")||"night";
      var names={night:t("夜空"),paper:t("纸白"),amber:t("琥珀"),forest:t("森林")};
      var langs={"zh-CN":"简体中文","zh-TW":"繁體中文","en":"English"};
      var curLang=(cfg.system&&cfg.system.lang)||getLang();
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("界面风格")+'</h3>'+
       '<div class="form-row">'+Object.keys(names).map(function(k){
         return '<div class="item" data-theme-pick="'+k+'" style="cursor:pointer;'+
           (cur===k?"border-color:var(--accent)":"")+'"><b>'+names[k]+'</b>'+
           '<div class=meta>'+(cur===k?t("当前使用"):t("点击切换"))+'</div></div>';
       }).join("")+'</div>'+
       '<div class="meta" style="margin-top:10px">'+t("选择后立即生效并记住（顶栏也可快速切换）。")+'</div></div>'+
       '<div class="panel"><h3>'+t("语言")+'</h3>'+
       '<div class="form-row">'+Object.keys(langs).map(function(k){
         return '<div class="item" data-lang-pick="'+k+'" style="cursor:pointer;'+
           (curLang===k?"border-color:var(--accent)":"")+'"><b>'+langs[k]+'</b>'+
           '<div class=meta>'+(curLang===k?t("当前使用"):t("点击切换"))+'</div></div>';
       }).join("")+'</div>'+
       '<div class="meta" style="margin-top:10px">'+t("界面语言即时生效；同时写入 system.lang 作为 agent 系统提示词语言。")+'</div></div>';
      el.querySelectorAll("[data-lang-pick]").forEach(function(d){
        d.onclick=async function(){
          var l=d.dataset.langPick;
          try{await api("PUT","/api/config",{system:Object.assign({},cfg.system||{},{lang:l})});
            cfg=await api("GET","/api/config");pollStatus();}
          catch(e){toast(e.message,true)}
          setLang(l);render();
        };
      });
      el.querySelectorAll("[data-theme-pick]").forEach(function(d){
        d.onclick=function(){applyTheme(d.dataset.themePick);toast(t("已切换风格"));render();};
      });
    }
  }

  el.querySelector("#cf-reload").onclick=async function(){
    try{var d=await api("POST","/api/reload");toast(t("已热重载")+": "+d.reloaded.join(", "));
      cfg=await api("GET","/api/config");render()}catch(e){toast(e.message,true)}
  };
  render();
}});
