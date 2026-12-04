/* channels.js — 通道：IM 平台接入绑定（企微自建应用，微信扫码即可对话） */
"use strict";

register("channels", {title: t("通道"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("通道") + '</h1>' +
   '<div class="sub">' + t("一个通道 = 一个 IM 平台的绑定：机器人凭据（走钥匙串，只写不读）+ 回调 + ") +
   t("发送白名单。绑定后它成为消息入口——<b>微信扫企微应用二维码关注后，即可从微信跟 jarvis 说话</b>。") +
   t("与连接器对称：连接器管数据从哪个外部系统来，通道管你从哪儿说话。") + '</div></div>' +
   '<div class="page-body"><div id="ch-list">' + t("加载中…") + '</div></div>';

  var channels = [];
  await load();

  async function load() {
    channels = await api("GET", "/api/channels").catch(function () { return []; });
    el.querySelector("#ch-list").innerHTML = channels.map(card).join("");
    el.querySelectorAll("[data-act=bind]").forEach(function (b) {
      b.onclick = function () {
        openBinder(channels.find(function (c) { return c.type === b.dataset.type; }));
      };
    });
    el.querySelectorAll("[data-act=msgs]").forEach(function (b) {
      b.onclick = function () {
        openMessages(channels.find(function (c) { return c.type === b.dataset.type; }));
      };
    });
  }

  /* ── 会话查看：谁发了什么（含被拒）+ 一键加白 ── */
  function openMessages(c) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>" + esc(c.name) + t(" · 会话") + "</h2>" +
     "<button class='btn' id=cm-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=cm-refresh>" + t("刷新") + "</button></div>" +
     "<div class=meta>" + t("最近 100 条入站消息（含被白名单拒绝的）。点「加白」把发送者并入白名单。") + "</div>" +
     "<div id=cm-list style='margin-top:10px'>" + t("加载中…") + "</div></div>";
    document.body.appendChild(w);
    w.querySelector("#cm-close").onclick = function () { w.remove(); load(); };
    w.querySelector("#cm-refresh").onclick = render;
    async function render() {
      var d = await api("GET", "/api/channels/" + c.type + "/messages")
        .catch(function () { return {messages: [], whitelist: []}; });
      var wl = d.whitelist || [];
      var box = w.querySelector("#cm-list");
      if (!d.messages.length) {
        box.innerHTML = "<div class=empty>" + t("(暂无入站消息——白名单外的消息也会记在这里)") + "</div>";
        return;
      }
      box.innerHTML = "<table><tr><th>" + t("时间") + "</th><th>" + t("发送者") + "</th><th>" + t("内容") + "</th><th>" + t("受理") + "</th><th></th></tr>" +
        d.messages.map(function (m) {
          var uid = m.userid || "";
          var inWl = wl.indexOf(uid) >= 0;
          return "<tr><td class=mono>" + esc(fmtTime(m.created_at).slice(5, 16)) + "</td>" +
           "<td class=mono>" + esc(uid || "—") + "</td>" +
           "<td style='max-width:340px;word-break:break-all'>" + esc((m.text || "").slice(0, 120)) + "</td>" +
           "<td>" + (m.accepted
             ? "<span class='badge active'>" + t("已受理") + "</span>"
             : "<span class='badge destructive'>" + t("已拒绝") + "</span>") + "</td>" +
           "<td>" + (uid && !inWl
             ? "<button class='btn sm' data-wl='" + esc(uid) + "'>" + t("加白") + "</button>" : "") + "</td></tr>";
        }).join("") + "</table>";
      box.querySelectorAll("[data-wl]").forEach(function (b) {
        b.onclick = async function () {
          try {
            await api("POST", "/api/channels/" + c.type + "/whitelist",
                      {userid: b.dataset.wl});
            toast(t("已加入白名单：") + b.dataset.wl); render();
          } catch (e) { toast(e.message, true); }
        };
      });
    }
    render();
  }

  function card(c) {
    var planned = c.planned;
    var emptyWl = c.bound && c.binding && !(c.binding.allowed_userids || []).length;
    var wa = c.whatsapp || {};
    var waBadge = c.type === "whatsapp"
      ? (wa.state === "ready" ? " <span class='badge active'>" + t("已登录 ") + esc(wa.me || "") + "</span>"
        : wa.state === "qr" ? " <span class='badge candidate'>" + t("等待扫码") + "</span>"
        : wa.state === "installing" ? " <span class='badge candidate'>" + t("安装依赖…") + "</span>"
        : wa.state === "auth_invalid" ? " <span class='badge destructive'>" + t("会话失效") + "</span>"
        : wa.state === "error" ? " <span class='badge destructive'>" + t("异常") + "</span>" : "")
      : "";
    return "<div class=item " + (planned ? "style='opacity:.55'" : "") + ">" +
     "<b>" + esc(c.name) + "</b>" +
     (planned ? " <span class='badge disabled'>" + t("规划中") + "</span>"
       : (c.bound ? " <span class='badge active'>" + t("已绑定") + "</span>"
                  : (c.binding && c.binding.enabled
                       ? " <span class='badge candidate'>" + t("已启用·凭据不全") + "</span>"
                       : " <span class='badge disabled'>" + t("未绑定") + "</span>"))) +
     (c.wecom && c.wecom.connected ? " <span class='badge info'>" + t("长连接在线") + "</span>" : "")
     + waBadge +
     " <span class=meta>" + esc(c.type) + t(" · 入口 ") + esc(c.entrance) + "</span><br>" +
     (emptyWl ? '<div class=meta style="color:var(--bad)">' + t("⚠ 白名单为空——消息会被静默忽略，去「配置绑定」填 allowed_userids") + '</div><br>' : "") +
     esc(c.description) +
     (planned ? "" :
       "<div class=actions><button class='btn sm primary' data-act=bind data-type='" +
       esc(c.type) + "'>" + t("配置绑定") + "</button> " +
       "<button class='btn sm' data-act=msgs data-type='" + esc(c.type) + "'>" + t("会话") + "</button></div>") +
     "</div>";
  }

  /* ── WhatsApp 绑定抽屉（扫码 + 白名单 + 状态轮询）── */
  function openWaBinder(c) {
    var b = c.binding || {enabled: false, allowed_userids: [], default_chatid: "", notes: ""};
    var wa = c.whatsapp || {};
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:640px'>" +
     "<div class=drawer-head><h2>" + t("通道 · WhatsApp") + "</h2>" +
     "<button class='btn' id=wa-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=wa-save>" + t("保存") + "</button></div>" +
     '<div class="warn-box" style="line-height:2">' + t("⚠ <b>非官方协议</b>（Baileys）：违反 WhatsApp ToS、") +
     t("有封号风险——<b>建议用专用小号</b>。绑定流程：<br>") +
     t("1. 启用并保存 → 桥接启动（首次自动 npm install，约 30-60 秒）<br>") +
     t("2. 用 WhatsApp 扫下方二维码 → 登录后会话存盘，重启免扫码<br>") +
     t("3. 填发送白名单（<b>手机号含国家码</b>，如 8613800138000，每行一个；空列表不放行任何人）") +
     t("→ 从 WhatsApp 直接给绑定的号码发消息") + '</div>' +
     '<label>' + t("状态") + '</label><div id=wa-state class=meta></div>' +
     '<div id=wa-qrbox style="background:#fff;padding:12px;border-radius:6px;' +
     'display:inline-block;margin-top:8px"></div>' +
     '<div class=actions style="margin-top:8px">' +
     '<button class="btn sm danger" id=wa-reset>' + t("删除会话重新扫码") + '</button></div>' +
     '<div class=form-row style="margin-top:10px">' +
     '<div><label>' + t("启用") + '</label><select id=wa-on>' +
       '<option value="0"' + (!b.enabled ? " selected" : "") + '>' + t("停用") + '</option>' +
       '<option value="1"' + (b.enabled ? " selected" : "") + '>' + t("启用") + '</option></select></div>' +
     '<div><label>' + t("默认会话（可选：无近期消息时推送目标，单聊手机号）") + '</label>' +
     '<input type=text id=wa-chat value="' + esc(b.default_chatid || "") + '"></div></div>' +
     '<label>' + t("发送白名单（手机号含国家码，每行一个）") + '</label>' +
     '<textarea id=wa-users rows=3>' + esc((b.allowed_userids || []).join("\n")) + '</textarea>' +
     '<label>' + t("备注") + '</label><input type=text id=wa-notes value="' + esc(b.notes || "") + '">' +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#wa-close").onclick = function () { w.remove(); stopPoll(); load(); };
    w.querySelector("#wa-reset").onclick = async function () {
      if (!confirm(t("删除本地会话并重新扫码？"))) return;
      try {
        await api("POST", "/api/channels/whatsapp/reset");
        toast(t("已重置，等待新二维码")); refresh();
      } catch (e) { toast(e.message, true); }
    };
    w.querySelector("#wa-save").onclick = async function () {
      var users = w.querySelector("#wa-users").value.split("\n")
        .map(function (x) { return x.trim(); }).filter(Boolean);
      try {
        var r = await api("PUT", "/api/channels/whatsapp", {
          enabled: w.querySelector("#wa-on").value === "1",
          default_chatid: w.querySelector("#wa-chat").value.trim(),
          allowed_userids: users,
          notes: w.querySelector("#wa-notes").value.trim()});
        toast(t("已保存") + (r.binding.bound ? t("，通道已绑定") : ""));
        refresh();
      } catch (e) { toast(e.message, true); }
    };
    var poller = null;
    function stopPoll() { if (poller) clearInterval(poller); poller = null; }
    function renderQr(data) {
      var box = w.querySelector("#wa-qrbox");
      if (!data) { box.innerHTML = ""; box.style.display = "none"; return; }
      try {
        var qr = qrcode(0, "M");
        qr.addData(data);
        qr.make();
        box.innerHTML = qr.createSvgTag(4, 8);
        box.style.display = "inline-block";
      } catch (e) { box.innerHTML = t("(二维码渲染失败)"); }
    }
    async function refresh() {
      try {
        var items = await api("GET", "/api/channels");
        var cc = items.find(function (x) { return x.type === "whatsapp"; }) || {};
        var st = cc.whatsapp || {};
        var label = {off: t("未启动"), installing: t("安装依赖中（npm install，约 30-60s）…"),
                     starting: t("桥接启动中…"), qr: t("等待扫码（二维码已更新）"),
                     ready: t("已登录：") + (st.me || ""), auth_invalid: t("会话失效（已在新设备登出？）→ 重新扫码"),
                     error: t("异常：") + (st.last_error || "")}[st.state] || st.state;
        w.querySelector("#wa-state").textContent = label;
        renderQr(st.state === "qr" ? st.qr : "");
      } catch (e) {}
    }
    refresh();
    poller = setInterval(refresh, 2000);   // 扫码状态轮询
  }

  /* ── 绑定抽屉（按通道类型分派）── */
  function openBinder(c) {
    if (c.type === "whatsapp") { openWaBinder(c); return; }
    var b = c.binding || {enabled: false, allowed_userids: [], default_chatid: "", notes: ""};
    var creds = c.credentials || [];
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:680px'>" +
     "<div class=drawer-head><h2>" + t("通道 · ") + esc(c.name) + "</h2>" +
     "<button class='btn' id=cb-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=cb-save>" + t("保存") + "</button></div>" +
     '<div class="warn-box" style="line-height:2">' + t("绑定步骤（长连接，<b>无需公网、无需回调</b>）：<br>") +
     t("1. 企业微信客户端 → 工作台 → 智能机器人 → 创建机器人 → 手动创建<br>") +
     t("2. 选择 <b>API 模式</b>创建，连接方式选「<b>使用长连接</b>」<br>") +
     t("3. 页面生成 <b>Bot ID</b> 与 <b>Secret</b>，填到下方（配置可见范围后保存）<br>") +
     t("4. 填发送白名单 → 启用 → 测试 → 在企微里直接跟机器人对话") + '</div>' +
     '<label>' + t("凭据（写入系统钥匙串，只写不读）") + '</label>' +
     creds.map(function (k) {
       return '<div class=form-row><div><label>' + esc(k.name) +
         (k.has_value ? t("（已设置）") : '') + '</label>' +
         '<input type=password data-cred="' + esc(k.name) + '" placeholder="' +
         (k.has_value ? t("留空=保持不变") : t("填入值")) + '"></div>' +
         '<div class=actions>' +
         (k.has_value ? "<button class='btn sm danger' data-clear='" + esc(k.name) + "'>" + t("清除") + "</button>" : "") +
         '</div></div>';
     }).join("") +
     '<div class=form-row style="margin-top:10px">' +
     '<div><label>' + t("启用") + '</label><select id=cb-on>' +
       '<option value="0"' + (!b.enabled ? " selected" : "") + '>' + t("停用") + '</option>' +
       '<option value="1"' + (b.enabled ? " selected" : "") + '>' + t("启用") + '</option></select></div>' +
     '<div><label>' + t("默认会话 id（可选：无近期消息时推送的目标，单聊=用户id）") + '</label>' +
     '<input type=text id=cb-chat value="' + esc(b.default_chatid || "") + '"></div></div>' +
     '<label>' + t("发送白名单（企微通讯录账号，每行一个；<b>空列表不放行任何人</b>）") + '</label>' +
     '<textarea id=cb-users rows=3>' + esc((b.allowed_userids || []).join("\n")) + '</textarea>' +
     '<label>' + t("备注") + '</label><input type=text id=cb-notes value="' + esc(b.notes || "") + '">' +
     '<div class=actions style="margin-top:12px">' +
     '<button class="btn" id=cb-test>' + t("测试连通性（真实建连鉴权）") + '</button></div>' +
     '<div id=cb-out></div></div>';
    document.body.appendChild(w);
    w.querySelector("#cb-close").onclick = function () { w.remove(); load(); };
    w.querySelector("#cb-test").onclick = async function () {
      var out = w.querySelector("#cb-out");
      out.innerHTML = "<div class=meta style='margin-top:10px'>" + t("测试中…（先保存填写的凭据再测）") + "</div>";
      try {
        var r = await api("POST", "/api/channels/wecom/test");
        out.innerHTML = r.ok ? "<div class=meta style='color:var(--ok);margin-top:10px'>✓ " + esc(r.hint) + "</div>"
          : "<div class=warn-box style='margin-top:10px'>" + esc(r.error) + "</div>";
      } catch (e) { out.innerHTML = "<div class=warn-box>" + esc(e.message) + "</div>"; }
    };
    w.querySelectorAll("[data-clear]").forEach(function (btn) {
      btn.onclick = async function () {
        if (!confirm(t("清除凭据 ") + btn.dataset.clear + t("？"))) return;
        try {
          await api("DELETE", "/api/channels/" + c.type + "/credentials",
                    {name: btn.dataset.clear, value: ""});
          toast(t("已清除")); w.remove(); load();
        } catch (e) { toast(e.message, true); }
      };
    });
    w.querySelector("#cb-save").onclick = async function () {
      try {
        // 先写凭据（只填了值的），再存绑定
        var pend = [];
        w.querySelectorAll("[data-cred]").forEach(function (i) {
          if (i.value) pend.push(api("PUT", "/api/channels/" + c.type + "/credentials",
                                     {name: i.dataset.cred, value: i.value}));
        });
        await Promise.all(pend);
        var users = w.querySelector("#cb-users").value.split("\n")
          .map(function (x) { return x.trim(); }).filter(Boolean);
        var r = await api("PUT", "/api/channels/" + c.type, {
          enabled: w.querySelector("#cb-on").value === "1",
          default_chatid: w.querySelector("#cb-chat").value.trim(),
          allowed_userids: users,
          notes: w.querySelector("#cb-notes").value.trim()});
        toast(t("已保存") + (r.binding.bound ? t("，通道已绑定生效") : ""));
        w.remove(); load();
      } catch (e) { toast(e.message, true); }
    };
  }
}});
