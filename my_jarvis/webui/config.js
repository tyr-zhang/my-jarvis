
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
   '<button data-t="distill">'+t("会话沉淀")+'</button>'+
   '<button data-t="credentials">'+t("密码管理")+'</button>'+
   '<button data-t="perm">'+t("权限")+'</button>'+
   '<button data-t="market">'+t("技能市场")+'</button>'+
   '<button data-t="system">'+t("系统")+'</button>'+
   '<button data-t="ui">'+t("界面")+'</button></div>'+
   '<div id="cf-body">'+t("加载中…")+'</div>' + '</div>';

  var cfg=await api("GET","/api/config").catch(function(){return{}});
  var perm=await api("GET","/api/permissions").catch(function(){return{yaml:""}});
  var _providers=await api("GET","/api/config/providers").catch(function(){return[]});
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
      var items=(cfg.model_routes||[]).map(function(r){return {
        id:r.id||"",provider:r.provider||"custom",base_url:r.base_url||"",
        model:r.model||"",is_default:!!r.is_default,
        has_key:!!r.has_key,key_source:r.key_source||""};});
      if(!items.length){
        items=[{id:"",provider:"openai",base_url:"https://api.openai.com/v1",
          model:"",is_default:true,has_key:false,key_source:""}];
      }
      var sel=0;
      for(var gi=0;gi<items.length;gi++)if(items[gi].is_default)sel=gi;

      var provOptions=_providers.map(function(p){
        return '<option value="'+esc(p.key)+'">'+esc(p.label)+'</option>';}).join("");
      var html=
       '<div class="panel"><h3>'+t("模型路由")+'</h3>'+
       '<div class=route-strip>'+
       '<span class="badge '+(ks.has_key?"active":"destructive")+'">'+
       (ks.has_key?t("已配置")+" · "+esc(ks.key_source):t("缺失"))+'</span>'+
       '<span class=rt-name>'+esc(ks.model||"—")+'</span>'+
       '<span class=rt-url>'+esc(ks.base_url||t("（官方端点）"))+'</span>'+
       '<span class=spacer></span>'+
       '<button class="btn sm" id=cf-test>'+t("测试连接")+'</button>'+
       '<span class="meta" id=cf-test-out></span>'+
       '</div>'+
       '<h3>'+t("模型（点击卡片设为默认）")+'</h3>'+
       '<div id=cf-gw-body></div>'+
       '<div class=pick-foot>'+
       '<button class="btn sm" id=cf-gw-add>＋ '+t("添加模型")+'</button>'+
       '<span class=grow></span>'+
       '<button class="btn primary" id=cf-models-save>'+t("保存并热重载")+'</button>'+
       '</div>'+
       '</div>';
      el.querySelector("#cf-body").innerHTML=html;

      function providerLabel(key){
        for(var i=0;i<_providers.length;i++)if(_providers[i].key===key)return _providers[i].label;
        return key||"custom";
      }
      function modelRow(g,i){
        var on=sel===i;
        return '<div class="pick-card'+(on?" on":"")+'" data-gw="'+i+'">'+
         '<div class=pick-head>'+
         '<span class="pick-radio'+(on?" on":"")+'"></span>'+
         (g.id?'<span class="mono meta">'+esc(g.id)+'</span>':'')+
         '<span class="badge info">'+esc(providerLabel(g.provider))+'</span>'+
         '<span class="badge '+(g.has_key?"active":"destructive")+'">'+
         (g.has_key?t("有 Key")+" · "+esc(g.key_source||""):t("缺 Key"))+'</span>'+
         '<span class=spacer></span>'+
         '<button class="btn sm" data-test-gw="'+i+'">'+t("测试")+'</button>'+
         '<button class="btn sm danger" data-del-gw="'+i+'">'+t("删除")+'</button>'+
         '</div>'+
         '<div class=pick-grid>'+
         '<label>'+t("服务商")+'<select data-f="provider">'+provOptions+'</select></label>'+
         '<label>'+t("Base URL")+'<input type=text data-f="base_url" value="'+esc(g.base_url||"")+'" placeholder="https://…/v1"></label>'+
         '<label class=wide>'+t("模型（填好 URL/Key 后点「获取模型列表」下拉选择）")+
         '<input type=text data-f="model" list="dl-models-'+i+'" value="'+esc(g.model||"")+'" placeholder="deepseek-chat"></label>'+
         '<datalist id="dl-models-'+i+'"></datalist>'+
         '<label class=inline style="align-self:end;padding-bottom:5px">'+
         '<button class="btn sm" data-fetch-models="'+i+'">'+t("获取模型列表")+'</button></label>'+
         '<label>'+t("API Key（存入该模型专属钥匙串，留空不改动）")+
         '<input type=password data-f="api_key" placeholder="sk-…"></label>'+
         '<label class=inline style="align-self:end;padding-bottom:5px">'+
         '<input type=checkbox data-clear style=width:auto>'+t("清除钥匙串 Key")+'</label>'+
         '</div>'+
         '<div class="meta pick-test" data-test-out="'+i+'"></div>'+
        '</div>';
      }
      function renderModels(){
        var body=el.querySelector("#cf-gw-body");
        body.innerHTML=items.map(modelRow).join("");
        body.querySelectorAll(".pick-card").forEach(function(card){
          // 点卡片（非输入/按钮）即设为默认——is_default 的模型才是生效路由
          card.onclick=function(e){
            if(e.target.closest("input,button,label,select"))return;
            sel=+card.dataset.gw;renderModels();
          };
        });
        body.querySelectorAll("[data-f=provider]").forEach(function(selEl,i){
          selEl.value=items[i].provider||"custom";
          selEl.onchange=function(){
            items[i].provider=selEl.value;
            var p=null;
            for(var k=0;k<_providers.length;k++)if(_providers[k].key===selEl.value)p=_providers[k];
            var row=body.querySelector('.pick-card[data-gw="'+i+'"]');
            if(p&&p.base_url)row.querySelector('[data-f=base_url]').value=p.base_url;
          };
        });
        body.querySelectorAll("[data-del-gw]").forEach(function(b){
          b.onclick=function(){
            var i=+b.dataset.delGw;
            items.splice(i,1);
            if(sel>=items.length)sel=items.length-1;
            if(sel<0)sel=0;
            renderModels();
          };
        });
        body.querySelectorAll("[data-fetch-models]").forEach(function(b){
          b.onclick=async function(ev){
            ev.stopPropagation();
            var i=+b.dataset.fetchModels;
            var row=body.querySelector('.pick-card[data-gw="'+i+'"]');
            var base=row.querySelector('[data-f=base_url]').value.trim();
            var key=row.querySelector('[data-f=api_key]').value.trim();
            var out=row.querySelector('[data-test-out="'+i+'"]');
            out.textContent=t("获取中…");out.style.color="";
            try{
              var d=await api("POST","/api/config/list-models",
                {base_url:base,api_key:key||null,id:items[i].id||null});
              if(!d.ok){out.textContent="✘ "+(d.error||t("失败")).slice(0,140);out.style.color="var(--bad)";return}
              var dl=row.querySelector('#dl-models-'+i);
              dl.innerHTML=d.models.map(function(m){return '<option value="'+esc(m)+'">';}).join("");
              out.textContent="✔ "+d.models.length+" "+t("个模型");
              out.style.color="var(--ok)";
            }catch(e){out.textContent="✘ "+e.message;out.style.color="var(--bad)"}
          };
        });
        body.querySelectorAll("[data-test-gw]").forEach(function(b){
          b.onclick=async function(){
            var i=+b.dataset.testGw,out=body.querySelector('[data-test-out="'+i+'"]');
            out.textContent=t("测试中…");out.style.color="";
            try{
              var d=await api("POST","/api/config/test-model?id="+encodeURIComponent(items[i].id||""));
              if(d.ok){out.textContent="✔ "+d.latency_ms+"ms（"+d.route.model+"）";out.style.color="var(--ok)"}
              else{out.textContent="✘ "+(d.error||t("失败")).slice(0,120);out.style.color="var(--bad)"}
            }catch(e){out.textContent="✘ "+e.message;out.style.color="var(--bad)"}
          };
        });
      }
      renderModels();
      el.querySelector("#cf-gw-add").onclick=function(){
        items.push({id:"",provider:"openai",
          base_url:"https://api.openai.com/v1",model:"",is_default:false,
          has_key:false,key_source:""});
        sel=items.length-1;
        renderModels();
        var row=el.querySelector('#cf-gw-body .pick-card[data-gw="'+sel+'"]');
        if(row)row.querySelector('[data-f=base_url]').focus();
      };
      el.querySelector("#cf-test").onclick=async function(){
        var o=el.querySelector("#cf-test-out");o.textContent=t("测试中…");o.style.color="";
        try{var d=await api("POST","/api/config/test-model");
          if(d.ok){o.textContent="✔ "+d.latency_ms+"ms（"+d.route.model+"）";o.style.color="var(--ok)"}
          else{o.textContent="✘ "+(d.error||t("失败")).slice(0,120);o.style.color="var(--bad)"}
        }catch(e){o.textContent="✘ "+e.message;o.style.color="var(--bad)"}
      };
      el.querySelector("#cf-models-save").onclick=async function(){
        var models={};
        var body=el.querySelector("#cf-gw-body");
        var newItems=[];
        body.querySelectorAll("[data-gw]").forEach(function(row,i){
          var g=items[i]||{};
          var it={};
          if(g.id)it.id=g.id;
          it.provider=row.querySelector('[data-f=provider]').value;
          it.base_url=row.querySelector('[data-f=base_url]').value.trim();
          it.model=row.querySelector('[data-f=model]').value.trim();
          var kIn=row.querySelector('[data-f=api_key]');
          var clIn=row.querySelector('[data-clear]');
          if(kIn&&kIn.value.trim())it.api_key=kIn.value.trim();
          if(clIn&&clIn.checked)it.clear_key=true;
          it.is_default=(i===sel);          // 选中的卡即默认模型
          if(it.model)newItems.push(it);
        });
        if(newItems.length){
          // 恰有一个 is_default：选中的生效；它被删/无 model → 第一个
          if(!newItems.some(function(it){return it.is_default}))newItems[0].is_default=true;
          models.items=newItems;
        }else{
          models.items=[];   // 模型被删光：显式清空（后端回退旧扁平配置/环境变量）
        }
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
       '<div class=pick-grid><label class=wide>'+t("默认确认超时（分钟）")+
       '<input type=number id=cf-timeout value="'+(cf.default_timeout_min||10)+'"></label></div>'+
       '<div class=pick-foot><span class=grow></span>'+
       '<button class="btn primary" id=cf-confirm-save>'+t("保存")+'</button></div></div>'+
       '<div class="panel"><h3>'+t("心跳（定时 LLM 简报）")+'</h3>'+
       '<label class=inline><span class=switch><input type=checkbox id=cf-hb-on '+
       (hb.enabled?"checked":"")+'><span class=tr></span></span>'+t("启用")+'</label>'+
       '<div class=pick-grid><label>cron<input type=text id=cf-hb-cron value="'+esc(hb.cron||"0 8 * * *")+'"></label>'+
       '<label class=wide>'+t("提示词")+'<textarea id=cf-hb-prompt rows=3>'+esc(hb.prompt||"")+'</textarea></label></div>'+
       '<div class=pick-foot><span class=grow></span>'+
       '<button class="btn primary" id=cf-hb-save>'+t("保存（重启生效）")+'</button></div></div></div>';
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

    else if(tab==="distill"){
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("会话沉淀")+'</h3>'+
       '<p class=meta>'+t("从指定工作区的聊天与执行审计生成候选知识；生成后到该工作区的「沉淀」侧栏审核。")+'<br>'+
       t("这里只生成技能、快捷指令或工作流候选；偏好与约定请到「记忆」页。")+'</p>'+
       '<div class=pick-grid>'+
       '<label class=wide>'+t("工作区")+'<select id=cf-distill-ws><option value="">'+t("加载中…")+'</option></select></label>'+
       '<label>'+t("资产类型")+'<select id=cf-distill-kind>'+
       '<option value="auto">'+t("自动选择")+'</option>'+
       '<option value="skill">'+t("技能")+'</option>'+
       '<option value="shortcut">'+t("快捷指令")+'</option>'+
       '<option value="workflow">'+t("工作流")+'</option></select></label>'+
       '<label>'+t("最多读取消息数")+'<input type=number id=cf-distill-limit value=40 min=2 max=100></label>'+
       '</div>'+
       '<p class=meta>'+t("只生成不可执行候选；确认发布前不会写入或启用资产。聊天和参数中的常见凭据会先脱敏。")+'</p>'+
       '<div class=pick-foot><span class="meta" id=cf-distill-status></span><span class=grow></span>'+
       '<button class="btn" id=cf-distill-open>'+t("到工作区查看")+'</button>'+
       '<button class="btn primary" id=cf-distill-run>'+t("生成候选知识")+'</button></div></div>';
      var wsSelect=el.querySelector("#cf-distill-ws");
      var currentWs=localStorage.getItem("jarvis-ws")||"";
      api("GET","/api/workspaces").then(function(items){
        if(tab!=="distill")return;
        wsSelect.innerHTML=items.map(function(w){
          return '<option value="'+esc(w.id)+'">'+esc(w.name)+' · '+esc(w.id)+'</option>';
        }).join("")||'<option value="">'+t("(无工作区)")+'</option>';
        if(items.length)wsSelect.value=items.some(function(w){return w.id===currentWs})?currentWs:items[0].id;
        el.querySelector("#cf-distill-run").disabled=!items.length;
        el.querySelector("#cf-distill-open").disabled=!items.length;
      }).catch(function(e){wsSelect.innerHTML='<option value="">'+esc(e.message)+'</option>'});
      el.querySelector("#cf-distill-open").onclick=function(){
        var wid=wsSelect.value;if(!wid)return;
        localStorage.setItem("jarvis-ws",wid);
        if(typeof WS_STATE!=="undefined")WS_STATE.current=wid;
        location.hash="#/workspaces";
      };
      el.querySelector("#cf-distill-run").onclick=async function(){
        var wid=wsSelect.value;if(!wid){toast(t("请选择工作区"),true);return}
        var btn=el.querySelector("#cf-distill-run"),out=el.querySelector("#cf-distill-status");
        btn.disabled=true;out.textContent=t("提炼中…（模型只输出结构化草稿，不执行工具）");
        try{
          var r=await api("POST","/api/candidates/from-session",{
            workspace_id:wid,target_kind:el.querySelector("#cf-distill-kind").value,
            message_limit:parseInt(el.querySelector("#cf-distill-limit").value,10)||40});
          out.textContent=r.created?t("已生成候选，请到工作区「沉淀」审核"):
            t("相同证据已有候选，请到工作区「沉淀」查看");
          toast(r.created?t("已生成候选，请审核"):t("相同证据已有候选"));
        }catch(e){out.textContent=e.message;toast(e.message,true)}
        finally{btn.disabled=false}
      };
    }

    else if(tab==="credentials"){
      renderCredentialsTab(el.querySelector("#cf-body"));
    }

    else if(tab==="perm"){
      var isFrozen=!!(perm.frozen||(typeof FROZEN!=="undefined"&&FROZEN));
      var policies=perm.policy_summary||[
        {title:t("凭据与密钥保护"),detail:t("禁止静默读取 token、agent-pwd 凭据库、SSH 私钥、云凭据与系统钥匙串。")},
        {title:t("权限与审计自改防护"),detail:t("拦截任何试图修改权限配置、IM 白名单、监听地址或审计记录的操作。")},
        {title:t("不可逆删除与破坏性操作"),detail:t("sudo、强制删除、git reset --hard / clean / 强制覆盖等操作必须当场人工确认。")},
        {title:t("安装代码 / 生产部署 / 资金动作"),detail:t("全局包安装、管道执行远程脚本、生产部署或资金类操作必须人工确认。")}
      ];
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("安全边界（零配置权限引擎 v2）")+'</h3>'+
       '<p class=meta>'+t("常规读写与日常开发动作默认放行，无需手工维护权限规则；只有命中下方内置安全底线的极度危险动作才需要当场人工确认（无人值守自动拒绝并报告），且不存在可绕过的永久放行规则。")+'</p>'+
       '<div class="policy-grid" style="margin-top:12px">'+
       policies.map(function(p){
         return '<div class="policy-card"><b>'+esc(p.title)+'</b><div class="meta">'+esc(p.detail)+'</div></div>';
       }).join("")+
       '</div>'+
       '<div class="meta" style="margin-top:12px">'+t("此外：L2 输入污染保护会在本轮读入外部不可信网页/内容后，自动将后续写与出站动作降级为需人工确认。")+'</div>'+
       '</div>'+
       '<div class="panel"><h3>'+t("全局冻结（Kill Switch）与审计")+'</h3>'+
       '<p class=meta>'+t("紧急情况下可一键冻结：立即阻断所有非只读工具调用与定时任务自动执行，仅保留只读排障能力。")+'</p>'+
       '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px">'+
       '<button class="btn '+(isFrozen?"primary":"danger")+'" id="cf-freeze-toggle">'+
       (isFrozen?("🔓 "+t("解除全局冻结")):("🔒 "+t("启用全局冻结")))+'</button>'+
       '<button class="btn" id="cf-audit-confirm">'+t("查看需确认审计记录")+'</button>'+
       '<button class="btn" id="cf-audit-deny">'+t("查看已拒绝审计记录")+'</button>'+
       '</div></div>';
      el.querySelector("#cf-freeze-toggle").onclick=async function(){
        if(await setGlobalFreeze(!isFrozen)){
          perm=await api("GET","/api/permissions").catch(function(){return perm});
          render();
        }
      };
      el.querySelector("#cf-audit-confirm").onclick=function(){location.hash="#/audit?decision=confirm"};
      el.querySelector("#cf-audit-deny").onclick=function(){location.hash="#/audit?decision=deny"};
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
       '<div class=pick-foot><span class=grow></span>'+
       '<button class="btn primary" id=cf-mk-add>'+t("添加市场源")+'</button></div>'+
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
       '<label class=inline><span class=switch><input type=checkbox id=cf-debug '+
       (sysc.debug?"checked":"")+'><span class=tr></span></span>'+t("开启调试")+'</label>'+
       '<div class=meta style="margin-top:6px">'+t("开启后，工作区对话会输出每次工具调用的轨迹（工具、摘要、权限判定、执行结果）；工作区页头出现「调试」按钮，按当前会话查看模型调用记录与推理过程。即时生效，无需重启。")+'</div>'+
       '<label class=inline style="margin-top:14px"><span class=switch><input type=checkbox id=cf-dz '+
       (sysc.devzones!==false?"checked":"")+'><span class=tr></span></span>'+t("显示开发区")+'</label>'+
       '<div class=meta style="margin-top:6px">'+t("关闭后控制台隐藏「开发区」菜单，开发区接口一并停用（agent 提示词里也不再注入开发区清单）。")+'</div>'+
       '<div class=pick-foot><span class=grow></span>'+
       '<button class="btn primary" id=cf-sys-save>'+t("保存")+'</button></div></div>'+
       '<div class="panel"><h3>'+t("数据备份与换机迁移")+'</h3>'+
       '<p class=meta>'+t("一键导出全量脱敏快照（.zip）：包含配置（自动剔除密钥）、SQLite 数据库热备份、技能、快捷指令、工作流与笔记本。不包含 API Key 与本地 Token。")+'</p>'+
       '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px">'+
       '<button class="btn primary" id="cf-backup-export">⬇ '+t("导出全量快照 (.zip)")+'</button>'+
       '<button class="btn" id="cf-backup-inspect-btn">🔍 '+t("校验备份包")+'</button>'+
       '<button class="btn danger" id="cf-backup-restore-btn">♻ '+t("从快照恢复")+'</button>'+
       '<input type="file" id="cf-backup-file" accept=".zip,application/zip" class="hidden">'+
       '<input type="file" id="cf-restore-file" accept=".zip,application/zip" class="hidden">'+
       '</div><pre id="cf-backup-out" class="out hidden" style="margin-top:10px"></pre></div>';
      el.querySelector("#cf-sys-save").onclick=async function(){
        try{await api("PUT","/api/config",{system:{
          debug:el.querySelector("#cf-debug").checked,
          devzones:el.querySelector("#cf-dz").checked,
          lang:sysc.lang||getLang()}});
          cfg=await api("GET","/api/config");pollStatus();toast(t("已保存（即时生效）"));}
        catch(e){toast(e.message,true)}
      };
      el.querySelector("#cf-backup-export").onclick=async function(){
        var btn=el.querySelector("#cf-backup-export");btn.disabled=true;
        try{
          var r=await fetch(API_PREFIX+"/api/backup/export",{headers:{"X-Jarvis-Token":TOKEN}});
          if(!r.ok)throw new Error("HTTP "+r.status);
          var blob=await r.blob();
          var a=document.createElement("a");
          a.href=URL.createObjectURL(blob);
          a.download="my-jarvis-backup-"+new Date().toISOString().slice(0,10)+".zip";
          a.click();
          setTimeout(function(){URL.revokeObjectURL(a.href)},5000);
          toast(t("快照已开始下载"));
        }catch(e){toast(e.message,true)}
        finally{btn.disabled=false}
      };
      el.querySelector("#cf-backup-inspect-btn").onclick=function(){
        el.querySelector("#cf-backup-file").click();
      };
      el.querySelector("#cf-backup-file").onchange=async function(){
        var f=this.files&&this.files[0];if(!f)return;
        var out=el.querySelector("#cf-backup-out");
        out.classList.remove("hidden");out.textContent=t("校验中…");
        try{
          var fd=new FormData();fd.append("file",f);
          var r=await fetch(API_PREFIX+"/api/backup/inspect",{
            method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd});
          var data=await r.json().catch(function(){return{}});
          if(!r.ok)throw new Error(data.detail||("HTTP "+r.status));
          out.textContent=JSON.stringify(data,null,2);
          toast(t("备份包校验通过"));
        }catch(e){out.textContent="✘ "+e.message;toast(e.message,true)}
        this.value="";
      };
      el.querySelector("#cf-backup-restore-btn").onclick=function(){
        el.querySelector("#cf-restore-file").click();
      };
      el.querySelector("#cf-restore-file").onchange=async function(){
        var f=this.files&&this.files[0];if(!f)return;
        if(!confirm(t("确认从备份包恢复？恢复前会自动将当前数据备份至本地 backups 目录。"))) {
          this.value=""; return;
        }
        var out=el.querySelector("#cf-backup-out");
        out.classList.remove("hidden");out.textContent=t("恢复中…");
        try{
          var fd=new FormData();fd.append("file",f);
          var r=await fetch(API_PREFIX+"/api/backup/restore",{
            method:"POST",headers:{"X-Jarvis-Token":TOKEN},body:fd});
          var data=await r.json().catch(function(){return{}});
          if(!r.ok)throw new Error(data.detail||("HTTP "+r.status));
          out.textContent=JSON.stringify(data,null,2);
          toast(t("快照恢复完成（已自动备份当前状态）"));
        }catch(e){out.textContent="✘ "+e.message;toast(e.message,true)}
        this.value="";
      };
    }

    else { // ui
      var cur=localStorage.getItem("jarvis-theme")||"night";
      var names={night:t("夜空"),paper:t("纸白"),amber:t("琥珀"),forest:t("森林")};
      var langs={"zh-CN":"简体中文","zh-TW":"繁體中文","en":"English"};
      var curLang=(cfg.system&&cfg.system.lang)||getLang();
      function pickCard(attr,val,label,meta,on){
        return '<div class="pick-card clickable'+(on?" on":"")+'" '+attr+'="'+val+'">'+
         '<div class=pick-head><span class=pick-radio></span><div><b>'+label+'</b>'+
         '<div class=meta>'+meta+'</div></div><span class=spacer></span></div></div>';
      }
      el.querySelector("#cf-body").innerHTML=
       '<div class="panel"><h3>'+t("界面风格")+'</h3>'+
       '<div class="form-row">'+Object.keys(names).map(function(k){
         return pickCard("data-theme-pick",k,names[k],
           cur===k?t("当前使用"):t("点击切换"),cur===k);
       }).join("")+'</div>'+
       '<div class="meta" style="margin-top:10px">'+t("选择后立即生效并记住（顶栏也可快速切换）。")+'</div></div>'+
       '<div class="panel"><h3>'+t("语言")+'</h3>'+
       '<div class="form-row">'+Object.keys(langs).map(function(k){
         return pickCard("data-lang-pick",k,langs[k],
           curLang===k?t("当前使用"):t("点击切换"),curLang===k);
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
