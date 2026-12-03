/* config.js — 配置：多 Tab（模型 / 调度与确认 / 权限 / 技能市场 / 界面） */
"use strict";

register("config",{title:"配置",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>配置</h1>'+
   '<button class="btn primary" id="cf-reload">热重载（权限/模型/流程）</button>'+
   '<div class="sub">修改即时生效（端口与心跳需重启）；密钥只进系统钥匙串，不落配置文件。</div></div>'+
   '<div class=page-body>' +
   '<div class="tabs" id="cf-tabs">'+
   '<button data-t="model" class="on">模型</button>'+
   '<button data-t="policy">调度与确认</button>'+
   '<button data-t="perm">权限</button>'+
   '<button data-t="market">技能市场</button>'+
   '<button data-t="system">系统</button>'+
   '<button data-t="ui">界面</button></div>'+
   '<div id="cf-body">加载中…</div>' + '</div>';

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
    // 单模型：models.model 优先；旧版 strong/light 配置回退显示 strong 值
    var curModel=m.model||(typeof m.strong==="string"?m.strong:(m.strong&&m.strong.model))||"";
    var hb=cfg.heartbeat||{};
    var cf=cfg.confirm||{};

    if(tab==="model"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>模型路由</h3>'+
       '<div style="margin-bottom:10px">API Key：<span class="badge '+(ks.has_key?"active":"destructive")+'">'+
       (ks.has_key?"已配置 · "+esc(ks.key_source):"缺失")+'</span> '+
       '<button class="btn sm" id=cf-test>测试连接</button> <span class="meta" id=cf-test-out></span></div>'+
       '<label>模型</label><input type=text id=cf-model value="'+esc(curModel)+'" placeholder="hy4">'+
       '<label>网关 base_url（留空用官方端点）</label>'+
       '<input type=text id=cf-base value="'+esc(m.base_url||"")+'">'+
       '<label>API Key（存系统钥匙串，留空不改动）</label><input type=password id=cf-apikey placeholder="sk-…">'+
       '<label style="display:flex;align-items:center;gap:6px"><input type=checkbox id=cf-keyclear style="width:auto">清除钥匙串 Key</label>'+
       '<button class="btn primary" id=cf-models-save style="margin-top:14px">保存并热重载</button>'+
       '<h3 style="margin-top:20px">当前生效路由</h3>'+
       '<table style="max-width:560px"><tr><th style="width:110px">模型</th>'+
       '<td class="mono">'+esc(ks.model||"—")+'</td></tr>'+
       '<tr><th>网关</th><td class="mono">'+esc(ks.base_url||"（官方端点）")+'</td></tr>'+
       '<tr><th>key 来源</th><td class="mono">'+esc(ks.key_source||"—")+'</td></tr></table>'+
       '</div>';
      el.querySelector("#cf-test").onclick=async function(){
        var o=el.querySelector("#cf-test-out");o.textContent="测试中…";
        try{var d=await api("POST","/api/config/test-model");
          if(d.ok){o.textContent="✔ "+d.latency_ms+"ms（"+d.route.model+"）";o.style.color="var(--ok)"}
          else{o.textContent="✘ "+(d.error||"失败").slice(0,120);o.style.color="var(--bad)"}
        }catch(e){o.textContent="✘ "+e.message;o.style.color="var(--bad)"}
      };
      el.querySelector("#cf-models-save").onclick=async function(){
        var models={base_url:el.querySelector("#cf-base").value.trim(),
          model:el.querySelector("#cf-model").value.trim()||"hy4"};
        var key=el.querySelector("#cf-apikey").value.trim();
        if(el.querySelector("#cf-keyclear").checked)models.api_key="";
        else if(key)models.api_key=key;
        try{await api("PUT","/api/config",{models:models});await api("POST","/api/reload");
          toast("已保存并热重载");cfg=await api("GET","/api/config");render();}
        catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="policy"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="grid2"><div class="panel"><h3>确认策略</h3>'+
       '<label>默认确认超时（分钟）</label><input type=number id=cf-timeout value="'+(cf.default_timeout_min||10)+'">'+
       '<button class="btn primary" id=cf-confirm-save style="margin-top:14px">保存</button></div>'+
       '<div class="panel"><h3>心跳（定时 LLM 简报）</h3>'+
       '<label style="display:flex;gap:6px;align-items:center"><input type=checkbox id=cf-hb-on '+
       (hb.enabled?"checked":"")+' style=width:auto>启用</label>'+
       '<label>cron</label><input type=text id=cf-hb-cron value="'+esc(hb.cron||"0 8 * * *")+'">'+
       '<label>提示词</label><textarea id=cf-hb-prompt rows=3>'+esc(hb.prompt||"")+'</textarea>'+
       '<button class="btn primary" id=cf-hb-save style="margin-top:14px">保存（重启生效）</button></div></div>';
      el.querySelector("#cf-confirm-save").onclick=async function(){
        try{await api("PUT","/api/config",{confirm:{default_timeout_min:
          parseInt(el.querySelector("#cf-timeout").value||10)}});
          await api("POST","/api/reload");toast("已保存")}catch(e){toast(e.message,true)}
      };
      el.querySelector("#cf-hb-save").onclick=async function(){
        try{await api("PUT","/api/config",{heartbeat:{enabled:el.querySelector("#cf-hb-on").checked,
          cron:el.querySelector("#cf-hb-cron").value.trim(),
          prompt:el.querySelector("#cf-hb-prompt").value.trim()}});
          toast("已保存（重启生效）")}catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="perm"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>权限规则（permissions.yaml 全文）</h3>'+
       '<textarea id=cf-perm rows=20>'+esc(perm.yaml||"")+'</textarea>'+
       '<div style="margin-top:12px"><button class="btn primary" id=cf-perm-save>校验并保存（热重载）</button></div></div>';
      el.querySelector("#cf-perm-save").onclick=async function(){
        try{await api("PUT","/api/permissions",{yaml_text:el.querySelector("#cf-perm").value});
          toast("权限已保存并热重载");perm=await api("GET","/api/permissions")}
        catch(e){toast(e.message,true)}
      };
    }

    else if(tab==="market"){
      var srcs=(cfg.skill_market||{}).sources||[];
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>市场源</h3><div id=cf-mk-list>'+
       (srcs.map(function(x,i){
         return '<div class=item style="padding:8px 12px"><b>'+esc(x.name)+'</b> '+
           '<span class="badge readonly">'+esc(x.type)+'</span> '+
           '<span class=meta>'+esc(x.url||x.path||"")+'</span> '+
           '<button class="btn sm danger" data-mkdel="'+i+'">移除</button></div>';
       }).join("")||"<div class=empty>(仅 builtin)</div>")+'</div>'+
       '<div class="form-row" style="margin-top:12px">'+
       '<div><label>源名</label><input type=text id=cf-mk-name placeholder=my-market></div>'+
       '<div><label>类型</label><select id=cf-mk-type><option>git</option><option>local</option></select></div>'+
       '<div style="grid-column:span 2"><label>URL / 本地路径</label><input type=text id=cf-mk-url></div></div>'+
       '<button class="btn primary" id=cf-mk-add style="margin-top:12px">添加市场源</button>'+
       '<div class="meta" style="margin-top:8px">builtin 恒存在（随包示例）；git 源在「技能」页点刷新同步后浏览安装。</div></div>';
      el.querySelectorAll("[data-mkdel]").forEach(function(b){
        b.onclick=async function(){
          var cur=srcs.slice();cur.splice(parseInt(b.dataset.mkdel),1);
          await api("PUT","/api/config",{skill_market:{sources:cur}});
          await api("POST","/api/reload");cfg=await api("GET","/api/config");render();
          toast("已移除");
        };
      });
      el.querySelector("#cf-mk-add").onclick=async function(){
        var name=el.querySelector("#cf-mk-name").value.trim();
        var type=el.querySelector("#cf-mk-type").value;
        var url=el.querySelector("#cf-mk-url").value.trim();
        if(!name||!url){toast("源名与地址必填",true);return}
        var cur=srcs.slice();
        if(cur.some(function(x){return x.name===name})||name==="builtin"){toast("源名已存在",true);return}
        var s={name:name,type:type};
        if(type==="git")s.url=url;else s.path=url;
        cur.push(s);
        await api("PUT","/api/config",{skill_market:{sources:cur}});
        await api("POST","/api/reload");cfg=await api("GET","/api/config");render();
        toast("已添加");
      };
    }

    else if(tab==="system"){
      var sysc=cfg.system||{};
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>系统</h3>'+
       '<label style="display:flex;gap:6px;align-items:center"><input type=checkbox id=cf-debug '+
       (sysc.debug?"checked":"")+' style=width:auto>开启调试</label>'+
       '<div class=meta style="margin-top:6px">开启后，工作区对话会输出每次工具调用的轨迹'+
       '（工具、摘要、权限判定、执行结果），便于排查问题；关闭即恢复安静输出。即时生效，无需重启。</div>'+
       '<button class="btn primary" id=cf-sys-save style="margin-top:14px">保存</button></div>';
      el.querySelector("#cf-sys-save").onclick=async function(){
        try{await api("PUT","/api/config",{system:{debug:el.querySelector("#cf-debug").checked}});
          cfg=await api("GET","/api/config");toast("已保存（即时生效）");}
        catch(e){toast(e.message,true)}
      };
    }

    else { // ui
      var cur=localStorage.getItem("jarvis-theme")||"night";
      var names={night:"夜空",paper:"纸白",amber:"琥珀",forest:"森林"};
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>界面风格</h3>'+
       '<div class="form-row">'+Object.keys(names).map(function(k){
         return '<div class="item" data-theme-pick="'+k+'" style="cursor:pointer;'+
           (cur===k?"border-color:var(--accent)":"")+'"><b>'+names[k]+'</b>'+
           '<div class=meta>'+(cur===k?"当前使用":"点击切换")+'</div></div>';
       }).join("")+'</div>'+
       '<div class="meta" style="margin-top:10px">选择后立即生效并记住（顶栏也可快速切换）。</div></div>';
      el.querySelectorAll("[data-theme-pick]").forEach(function(d){
        d.onclick=function(){applyTheme(d.dataset.themePick);toast("已切换风格");render();};
      });
    }
  }

  el.querySelector("#cf-reload").onclick=async function(){
    try{var d=await api("POST","/api/reload");toast("已热重载: "+d.reloaded.join(", "));
      cfg=await api("GET","/api/config");render()}catch(e){toast(e.message,true)}
  };
  render();
}});
