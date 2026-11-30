/* admin.js — 定时任务 / 审计历史 / 配置 视图 */
"use strict";

/* ── 定时任务 ── */
register("schedules",{title:"定时任务",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>定时任务</h1><div class="sub">cron 到点以 agent 身份跑提示词或直接执行已转正 SOP，结果推送指定入口</div></div>'+
   '<div class="panel"><h3>新增</h3>'+
   '<div class="form-row">'+
   '<div><label>cron 表达式</label><select id=sc-preset>'+
   '<option value="0 8 * * *">每天 08:00</option><option value="0 9 * * 1-5">工作日 09:00</option>'+
   '<option value="*/30 * * * *">每 30 分钟</option><option value="custom">自定义…</option></select>'+
   '<input type=text id=sc-cron placeholder="0 8 * * *" style="margin-top:8px"></div>'+
   '<div style="grid-column:span 2"><label>目标（脚本 id 或 agent:提示词）</label><input type=text id=sc-target placeholder="agent:给我今日简报…" list=sop-list>'+
   '<datalist id=sop-list></datalist></div>'+
   '<div><label>推送入口</label><select id=sc-entrance><option>web</option><option>cli</option><option>wecom</option></select></div></div>'+
   '<div style="margin-top:14px"><button class="btn primary" id=sc-add>添加任务</button></div></div>'+
   '<div id=sc-list></div>';

  el.querySelector("#sc-preset").onchange=function(){
    if(this.value!=="custom")el.querySelector("#sc-cron").value=this.value};

  async function load(){
    var sops=(await api("GET","/api/skills").catch(function(){return[]})).concat(await api("GET","/api/workflows").catch(function(){return[]}));
    el.querySelector("#sop-list").innerHTML=sops.filter(function(s){return s.status==="active"})
      .map(function(s){return "<option value='"+esc(s.id)+"'>"+esc(s.id)+" · "+esc(s.description.slice(0,30))+"</option>"}).join("");
    var d=await api("GET","/api/schedules");
    el.querySelector("#sc-list").innerHTML=d.items.length?
     "<table><tr><th>cron</th><th>目标</th><th>入口</th><th>状态</th><th>下次执行</th><th></th></tr>"+
     d.items.map(function(s){
       return "<tr><td class=mono>"+esc(s.cron)+"</td><td>"+esc((s.target||"").slice(0,60))+"</td>"+
        "<td class=mono>"+esc(s.push_entrance)+"</td>"+
        "<td><span class='badge "+(s.enabled?"active":"disabled")+"'>"+(s.enabled?"启用":"停用")+"</span></td>"+
        "<td class=mono>"+esc(s.next_run_at?s.next_run_at.slice(0,16).replace("T"," "):"—")+"</td>"+
        "<td><button class='btn sm' data-tg='"+esc(s.id)+"'>启/停</button> "+
        "<button class='btn sm danger' data-rm='"+esc(s.id)+"'>删除</button></td></tr>"}).join("")+"</table>"
     :"<div class=empty>(无定时任务)</div>";
    el.querySelectorAll("[data-tg]").forEach(function(b){b.onclick=async function(){
      try{await api("POST","/api/schedules/"+b.dataset.tg+"/toggle");load()}catch(e){toast(e.message,true)}}});
    el.querySelectorAll("[data-rm]").forEach(function(b){b.onclick=async function(){
      if(!confirm("删除该任务？"))return;
      try{await api("DELETE","/api/schedules/"+b.dataset.rm);load()}catch(e){toast(e.message,true)}}});
  }
  el.querySelector("#sc-add").onclick=async function(){
    try{
      await api("POST","/api/schedules",{cron:el.querySelector("#sc-cron").value.trim(),
        target:el.querySelector("#sc-target").value.trim(),
        push_entrance:el.querySelector("#sc-entrance").value});
      toast("已添加");el.querySelector("#sc-target").value="";load();
    }catch(e){toast(e.message,true)}
  };
  load();
}});

/* ── 审计历史 ── */
register("audit",{title:"审计历史",render:async function(el){
  var page=1,size=25;
  el.innerHTML=
   '<div class="page-head"><h1>审计历史</h1><div class="sub">全量工具调用：权限判定、命中规则、执行退出码与耗时</div></div>'+
   '<div class="panel"><div class="form-row">'+
   '<div><label>判定</label><select id=au-decision><option value="">全部</option><option>allow</option><option>confirm</option><option>deny</option></select></div>'+
   '<div><label>工具</label><input type=text id=au-tool placeholder=run_command></div>'+
   '<div><label>入口</label><select id=au-entrance><option value="">全部</option><option>cli</option><option>web</option><option>wecom</option><option>system</option></select></div>'+
   '<div><label>会话</label><input type=text id=au-session placeholder=web-ab12cd34></div></div>'+
   '<div style="margin-top:12px"><button class="btn primary" id=au-query>查询</button> '+
   '<label style="display:inline-flex;align-items:center;gap:6px;margin:0 0 0 12px"><input type=checkbox id=au-auto style="width:auto">自动刷新</label>'+
   ' <span class=meta id=au-total></span></div></div>'+
   '<div id=au-list></div><div style="margin:14px 0"><button class="btn" id=au-prev>‹ 上一页</button> <span class=mono id=au-page></span> <button class="btn" id=au-next>下一页 ›</button></div>';

  var timer=null;
  el.querySelector("#au-auto").onchange=function(){
    if(timer){clearInterval(timer);timer=null}
    if(this.checked)timer=setInterval(load,6000);
  };
  el.querySelector("#au-query").onclick=function(){page=1;load()};
  el.querySelector("#au-prev").onclick=function(){if(page>1){page--;load()}};
  el.querySelector("#au-next").onclick=function(){page++;load()};

  async function load(){
    var q="/api/audit?page="+page+"&size="+size;
    var d=el.querySelector("#au-decision").value;if(d)q+="&decision="+d;
    var t=el.querySelector("#au-tool").value.trim();if(t)q+="&tool_name="+encodeURIComponent(t);
    var en=el.querySelector("#au-entrance").value;if(en)q+="&entrance="+en;
    var s=el.querySelector("#au-session").value.trim();if(s)q+="&session_id="+encodeURIComponent(s);
    try{
      var data=await api("GET",q);
      el.querySelector("#au-total").textContent="共 "+data.total+" 条";
      el.querySelector("#au-page").textContent=page+" / "+Math.max(1,Math.ceil(data.total/size));
      el.querySelector("#au-list").innerHTML=data.items.length?
       "<table><tr><th>时间</th><th>入口</th><th>会话</th><th>工具</th><th>判定</th><th>规则</th><th>exit</th><th>参数</th></tr>"+
       data.items.map(function(a){
         var cls=a.decision==="allow"?"active":(a.decision==="confirm"?"candidate":"destructive");
         var params="";
         try{params=JSON.stringify(JSON.parse(a.params_json||"{}")).slice(0,140)}catch(e){params=(a.params_json||"").slice(0,140)}
         return "<tr><td class=mono>"+esc((a.ts||"").slice(5,19))+"</td><td class=mono>"+esc(a.entrance)+"</td>"+
          "<td class=mono>"+esc(a.session_id||"")+"</td><td class=mono><b>"+esc(a.tool_name)+"</b></td>"+
          "<td><span class='badge "+cls+"'>"+esc(a.decision)+"</span></td><td class=mono>"+esc(a.matched_rule||"")+"</td>"+
          "<td class=mono>"+(a.exit_code==null?"—":esc(a.exit_code))+"</td><td class=mono>"+esc(params)+"</td></tr>"}).join("")+"</table>"
       :"<div class=empty>(无记录)</div>";
    }catch(e){el.querySelector("#au-list").innerHTML="<div class=empty>"+esc(e.message)+"</div>"}
  }
  load();
}});

/* ── 配置 ── */
register("config",{title:"配置",render:async function(el){
  el.innerHTML=
   '<div class="page-head"><h1>配置</h1>'+
   '<button class="btn primary" id=cf-reload>热重载（权限/模型/SOP）</button>'+
   '<div class="sub">模型与权限保存后点热重载即时生效；端口与心跳修改需重启 Gateway（jarvis install 后为 launchctl kickstart）</div></div>'+
   '<div id=cf-body>加载中…</div>';
  var cfg=await api("GET","/api/config").catch(function(){return{}});
  var perm=await api("GET","/api/permissions").catch(function(){return{yaml:""}});

  function num(path,val){return val==null?"":esc(val)}
  var ks=cfg.key_status||{};
  function aliasModel(name){
    var m=cfg.models&&cfg.models[name];
    return typeof m==="string"?m:(m&&m.model)||""}
  el.querySelector("#cf-body").innerHTML=
   '<div class="grid2">'+
   '<div class="panel"><h3>模型路由</h3>'+
     '<div style="margin-bottom:10px">API Key：<span id=cf-keystate class="badge '+(ks.has_key?"active":"destructive")+'">'+
     (ks.has_key?("已配置 · "+esc(ks.key_source)):"缺失")+'</span> '+
     '<button class="btn sm" id=cf-test>测试连接</button> <span class=meta id=cf-test-out></span></div>'+
     '<label>网关 base_url（留空用官方端点/OPENAI_BASE_URL）</label><input type=text id=cf-base value="'+esc((cfg.models&&cfg.models.base_url)||"")+'">'+
     '<label>API key 环境变量名</label><input type=text id=cf-keyenv value="'+esc((cfg.models&&cfg.models.api_key_env)||"OPENAI_API_KEY")+'">'+
     '<label>API Key（存入系统钥匙串，不落配置文件；留空=不改动）</label>'+
     '<div style="display:flex;gap:10px"><input type=password id=cf-apikey placeholder="sk-…" style="flex:1">'+
     '<label style="margin:0;display:flex;align-items:center;gap:5px;font-size:11.5px"><input type=checkbox id=cf-keyclear style="width:auto">清除钥匙串 Key</label></div>'+
     '<div class=form-row><div><label>strong（跑 agent）</label><input type=text id=cf-strong value="'+esc(aliasModel("strong"))+'"></div>'+
     '<div><label>light（轻量任务）</label><input type=text id=cf-light value="'+esc(aliasModel("light"))+'"></div></div>'+
     '<button class="btn primary" id=cf-models-save style="margin-top:14px">保存模型配置</button>'+
     '<div class=meta style="margin-top:8px">Key 解析顺序：上面的环境变量 → OPENAI_API_KEY → 钥匙串。保存后自动测试连通。</div></div>'+
   '<div class="panel"><h3>确认与心跳</h3>'+
     '<div class=form-row><div><label>默认确认超时（分钟）</label><input type=number id=cf-timeout value="'+((cfg.confirm&&cfg.confirm.default_timeout_min)||10)+'"></div></div>'+
     '<label style="margin-top:10px">心跳（到点自动跑提示词并推送）</label>'+
     '<label style="display:flex;gap:6px;align-items:center;margin:6px 0"><input type=checkbox id=cf-hb-on '+((cfg.heartbeat&&cfg.heartbeat.enabled)?"checked":"")+' style=width:auto> 启用</label>'+
     '<label>cron</label><input type=text id=cf-hb-cron value="'+esc((cfg.heartbeat&&cfg.heartbeat.cron)||"0 8 * * *")+'">'+
     '<label>提示词</label><textarea id=cf-hb-prompt rows=2>'+esc((cfg.heartbeat&&cfg.heartbeat.prompt)||"")+'</textarea>'+
     '<button class="btn primary" id=cf-confirm-save style="margin-top:14px">保存（心跳需重启生效）</button></div>'+
   '</div>'+
   '<div class="panel"><h3>权限规则（permissions.yaml 全文）</h3>'+
     '<textarea id=cf-perm rows=16>'+esc(perm.yaml||"")+'</textarea>'+
     '<div style="margin-top:12px"><button class="btn primary" id=cf-perm-save>校验并保存（即时热重载）</button></div></div>'+
   '<div class="panel"><h3>技能市场</h3>'+
     '<div id=cf-market>加载中…</div>'+
     '<div class=form-row style="margin-top:10px">'+
     '<div><label>源名</label><input type=text id=cf-mk-name placeholder=my-market></div>'+
     '<div><label>类型</label><select id=cf-mk-type><option>git</option><option>local</option></select></div>'+
     '<div style="grid-column:span 2"><label>URL / 本地路径</label><input type=text id=cf-mk-url placeholder="https://github.com/user/skills 或 ~/market-src"></div></div>'+
     '<button class="btn primary" id=cf-mk-add style="margin-top:12px">添加市场源</button>'+
     '<div class=meta style="margin-top:8px">git 源在「技能」页刷新同步后即可浏览安装；builtin 源不可删。</div></div>'+
   '<div class="panel"><h3>本地凭据</h3>'+
     '<label>API token（REST/WS 鉴权，0600 文件）</label><code id=cf-token>•••••</code> '+
     '<button class="btn sm" id=cf-token-show>显示</button>'+
     '<div class=meta style="margin-top:8px">完整值在 ~/.my-jarvis/token；轮换：删除该文件后重启 Gateway。</div></div>';

  el.querySelector("#cf-test").onclick=async function(){
    var out=el.querySelector("#cf-test-out");out.textContent="测试中…";out.style.color="var(--dim)";
    try{
      var d=await api("POST","/api/config/test-model");
      if(d.ok){out.textContent="✔ 连通 "+d.latency_ms+"ms（"+d.route.model+"）";out.style.color="var(--green)"}
      else{out.textContent="✘ "+(d.error||"失败");out.style.color="var(--red)"}
    }catch(e){out.textContent="✘ "+e.message;out.style.color="var(--red)"}
  };

  el.querySelector("#cf-models-save").onclick=async function(){
    var strong=el.querySelector("#cf-strong").value.trim()||"gpt-4.1";
    var light=el.querySelector("#cf-light").value.trim()||strong;
    var models={base_url:el.querySelector("#cf-base").value.trim(),
      api_key_env:el.querySelector("#cf-keyenv").value.trim()||"OPENAI_API_KEY",
      strong:{model:strong},light:{model:light}};
    var keyEl=el.querySelector("#cf-apikey");
    if(el.querySelector("#cf-keyclear").checked){models.api_key=""}
    else if(keyEl.value.trim()){models.api_key=keyEl.value.trim()}
    try{
      await api("PUT","/api/config",{models:models});
      await api("POST","/api/reload");
      keyEl.value="";
      toast("模型配置已保存并热重载");
      el.querySelector("#cf-test").click();  // 顺手验证连通
    }catch(e){toast(e.message,true)}
  };
  el.querySelector("#cf-confirm-save").onclick=async function(){
    try{await api("PUT","/api/config",{
      confirm:{default_timeout_min:parseInt(el.querySelector("#cf-timeout").value||10)},
      heartbeat:{enabled:el.querySelector("#cf-hb-on").checked,
        cron:el.querySelector("#cf-hb-cron").value.trim(),
        prompt:el.querySelector("#cf-hb-prompt").value.trim()}});
    await api("POST","/api/reload");toast("已保存（心跳变更重启后生效）");
    }catch(e){toast(e.message,true)}
  };
  el.querySelector("#cf-perm-save").onclick=async function(){
    try{await api("PUT","/api/permissions",{yaml_text:el.querySelector("#cf-perm").value});
      toast("权限已保存并热重载")}catch(e){toast(e.message,true)}
  };
  // 技能市场源管理
  async function renderMarket(){
    var m=(cfg.skill_market||{}).sources||[];
    var rows=m.map(function(x,i){
      return "<div class=item style='padding:8px 14px'><b>"+esc(x.name)+"</b> <span class=badge readonly>"+esc(x.type)+"</span>"+
        (x.url?" <span class=meta>"+esc(String(x.url).slice(0,60))+"</span>":"")+
        (x.path?" <span class=meta>"+esc(x.path)+"</span>":"")+
        " <button class='btn sm danger' data-mdel='"+i+"'>移除</button></div>";
    }).join("")||"<div class=empty>(仅 builtin)</div>";
    el.querySelector("#cf-market").innerHTML=rows;
    el.querySelectorAll("[data-mdel]").forEach(function(b){
      b.onclick=async function(){
        var cur=((await api("GET","/api/config")).skill_market||{}).sources||[];
        cur.splice(parseInt(b.dataset.mdel),1);
        await api("PUT","/api/config",{skill_market:{sources:cur}});
        await api("POST","/api/reload");
        cfg.skill_market={sources:cur};renderMarket();toast("已移除市场源");
      };
    });
  }
  renderMarket();
  el.querySelector("#cf-mk-add").onclick=async function(){
    var name=el.querySelector("#cf-mk-name").value.trim();
    var type=el.querySelector("#cf-mk-type").value;
    var url=el.querySelector("#cf-mk-url").value.trim();
    if(!name||!url){toast("源名与 URL/路径必填",true);return}
    var cur=((await api("GET","/api/config")).skill_market||{}).sources||[];
    if(cur.some(function(x){return x.name===name})){toast("源名已存在",true);return}
    var src={name:name,type:type};
    if(type==="git")src.url=url;else src.path=url;
    cur.push(src);
    await api("PUT","/api/config",{skill_market:{sources:cur}});
    await api("POST","/api/reload");
    cfg.skill_market={sources:cur};renderMarket();
    el.querySelector("#cf-mk-name").value="";el.querySelector("#cf-mk-url").value="";
    toast("已添加市场源（git 源请到技能页刷新同步）");
  };

  el.querySelector("#cf-reload").onclick=async function(){
    try{var d=await api("POST","/api/reload");toast("已热重载: "+d.reloaded.join(", "))}catch(e){toast(e.message,true)}
  };
  el.querySelector("#cf-token-show").onclick=async function(){
    var d=await api("GET","/api/status");
    el.querySelector("#cf-token").textContent="见 ~/.my-jarvis/token（状态页仅显示前缀 "+d.token_hint+"）";
  };
}});
