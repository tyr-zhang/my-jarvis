/* audit.js — 审计历史：过滤 / 分页 */
"use strict";

register("audit",{title:t("审计"),render:function(el){
  var page=1,size=25,timer=null;
  el.innerHTML=
   '<div class="page-head"><h1>'+t("审计")+'</h1><div class="sub">'+t("全量工具调用：权限判定、命中规则、执行退出码与耗时、所属工作区。")+'</div></div>'+
   '<div class=page-body>' +
   '<div class="panel"><div class="form-row">'+
   '<div><label>'+t("判定")+'</label><select id=au-decision><option value="">'+t("全部")+'</option>'+
   '<option>allow</option><option>confirm</option><option>deny</option></select></div>'+
   '<div><label>'+t("工具")+'</label><input type=text id=au-tool placeholder=run_command></div>'+
   '<div><label>'+t("入口")+'</label><select id=au-entrance><option value="">'+t("全部")+'</option>'+
   '<option>cli</option><option>web</option><option>wecom</option><option>whatsapp</option><option>system</option>'+
   '</select></div><div><label>'+t("工作区")+'</label><input type=text id=au-ws placeholder=proj-xxxx></div></div>'+
   '<div style="margin-top:12px"><button class="btn primary" id=au-query>'+t("查询")+'</button> '+
   '<label style="display:inline-flex;align-items:center;gap:6px;margin:0 0 0 10px">'+
   '<input type=checkbox id=au-auto style="width:auto">'+t("自动刷新")+'</label> '+
   '<span class=meta id=au-total></span></div></div>'+
   '<div id=au-list></div>'+
   '<div style="margin:14px 0"><button class="btn" id=au-prev>‹ '+t("上一页")+'</button> '+
   '<span class="mono" id=au-page></span> <button class="btn" id=au-next>'+t("下一页")+' ›</button></div>' + '</div>';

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
    var tool=el.querySelector("#au-tool").value.trim();if(tool)q+="&tool_name="+encodeURIComponent(tool);
    var en=el.querySelector("#au-entrance").value;if(en)q+="&entrance="+en;
    var ws=el.querySelector("#au-ws").value.trim();if(ws)q+="&workspace_id="+encodeURIComponent(ws);
    try{
      var data=await api("GET",q);
      el.querySelector("#au-total").textContent=t("共 ")+data.total+t(" 条");
      el.querySelector("#au-page").textContent=page+" / "+Math.max(1,Math.ceil(data.total/size));
      el.querySelector("#au-list").innerHTML=data.items.length?
       "<table><tr><th>"+t("时间")+"</th><th>"+t("入口")+"</th><th>"+t("工作区")+"</th><th>"+t("工具")+"</th><th>"+t("判定")+"</th><th>"+t("规则")+"</th>"+
       "<th>exit</th><th>"+t("参数")+"</th></tr>"+
       data.items.map(function(a){
         var cls=a.decision==="allow"?"active":(a.decision==="confirm"?"candidate":"destructive");
         var params="";
         try{params=JSON.stringify(JSON.parse(a.params_json||"{}"))}catch(e){params=a.params_json||""}
         return "<tr><td class=mono>"+esc(fmtTime(a.ts))+"</td><td class=mono>"+esc(a.entrance)+"</td>"+
          "<td class=mono>"+esc(a.workspace_id||"")+"</td><td class=mono><b>"+esc(a.tool_name)+"</b></td>"+
          "<td><span class='badge "+cls+"'>"+esc(a.decision)+"</span></td>"+
          "<td class=mono>"+esc(a.matched_rule||"")+"</td>"+
          "<td class=mono>"+(a.exit_code==null?"—":esc(a.exit_code))+"</td>"+
          "<td class=mono>"+esc(params.slice(0,140))+"</td></tr>";
       }).join("")+"</table>":"<div class=empty>"+t("(无记录)")+"</div>";
    }catch(e){el.querySelector("#au-list").innerHTML="<div class=empty>"+esc(e.message)+"</div>"}
  }
  load();
}});
