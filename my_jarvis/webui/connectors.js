
"use strict";

register("connectors", {title: t("连接器"), render: async function (el) {
  el.innerHTML =
   '<div class="page-head"><h1>' + t("连接器") + '</h1>' +
   '<button class="btn primary" id="cn-new">' + t("新建连接器") + '</button>' +
   '<button class="btn" id="cn-reload">' + t("重连全部") + '</button>' +
   '<div class="sub">' + t("连接器 = 一个 <b>MCP Server</b>：外部系统的接入点，凭据存系统钥匙串（不落配置文件）。") +
   t("连上后对方的工具会自动出现在对话里，<b>每次调用都过权限引擎</b>（默认需确认）并留审计。") +
   t("也可作为工作流的连接器节点使用。") + '</div></div>' +
   '<div class=page-body>' +
   '<div id="cn-list">' + t("加载中…") + '</div>' + '</div>';

  el.querySelector("#cn-new").onclick = function () { openEditor(null); };
  el.querySelector("#cn-reload").onclick = async function () {
    try {
      var r = await api("POST", "/api/reload");
      var c = r.connectors || {};
      toast(t("已重连：在线 ") + ((c.online || []).length) + t(" 个") +
            (Object.keys(c.errors || {}).length ? t("，失败 ") + Object.keys(c.errors).length + t(" 个") : ""));
      load();
    } catch (e) { toast(e.message, true); }
  };

  async function load() {
    var items = await api("GET", "/api/connectors").catch(function () { return []; });
    el.querySelector("#cn-list").innerHTML = items.length ? items.map(card).join("") :
      '<div class=empty>' + t("(无连接器——点「新建连接器」接一个 MCP server，") +
      t("例如 npx -y @modelcontextprotocol/server-filesystem ~/Documents)") + '</div>';
    bind();
  }

  function card(c) {
    var miss = (c.credentials || []).filter(function (x) { return !x.has_value; });
    return "<div class=item data-id='" + esc(c.id) + "'>" +
     "<b>" + esc(c.name) + "</b> <span class='badge " + esc(c.status) + "'>" + esc(c.status) + "</span>" +
     " <span class='badge " + (c.online ? "active" : "disabled") + "'>" +
       (c.online ? t("在线") : t("离线")) + "</span>" +
     " <span class='badge info'>" + esc(c.transport) + "</span>" +
     " <span class=meta>" + esc(c.id) + "</span><br>" +
     esc(c.description || "") +
     "<div class=meta>" + (c.transport === "stdio" ?
        esc(((c.stdio || {}).command || "") + " " + ((c.stdio || {}).args || []).join(" ")) :
        esc(c.url || "")) + "</div>" +
     (miss.length ? "<div class=meta style='color:var(--warn)'>" + t("缺凭据: ") +
        esc(miss.map(function (x) { return x.name; }).join(t("、"))) + "</div>" : "") +
     (c.error ? "<div class=meta style='color:var(--bad)'>" + esc(c.error) + "</div>" : "") +
     ((c.tools || []).length ? "<div style='margin-top:6px'>" + c.tools.map(function (t) {
        return "<span class=tool-chip title='" + esc(t.description || "") + "'>" + esc(t.name) + "</span>";
      }).join("") + "</div>" : "") +
     "<div class=actions>" +
     "<button class='btn sm' data-act=edit>" + t("编辑") + "</button>" +
     "<button class='btn sm' data-act=test>" + t("测试连接") + "</button>" +
     ((c.credentials || []).length ? "<button class='btn sm' data-act=cred>" + t("凭据") + "</button>" : "") +
     (c.status !== "active" ? "<button class='btn sm primary' data-act=enable>" + t("启用") + "</button>" :
       "<button class='btn sm danger' data-act=disable>" + t("禁用") + "</button>") +
     "<button class='btn sm danger' data-act=del>" + t("删除") + "</button>" +
     "</div><div data-out></div></div>";
  }

  function bind() {
    el.querySelectorAll("#cn-list [data-act]").forEach(function (b) {
      b.onclick = async function () {
        var item = b.closest(".item"), id = item.dataset.id, act = b.dataset.act;
        var out = item.querySelector("[data-out]");
        try {
          if (act === "edit") { openEditor(await api("GET", "/api/connectors/" + id)); }
          else if (act === "test") {
            out.innerHTML = "<div class=meta style='margin-top:8px'>" + t("连接中…") + "</div>";
            var r = await api("POST", "/api/connectors/" + id + "/test");
            out.innerHTML = r.ok ?
              "<div class=out>" + t("连接成功，发现 ") + r.tools.length + t(" 个工具：\n") +
                r.tools.map(function (t) { return "· " + t.name + (t.description ? " — " + t.description : ""); }).join("\n") +
              "</div>" :
              "<div class=warn-box>" + esc(r.error) + "</div>";
          }
          else if (act === "cred") { openCreds(await api("GET", "/api/connectors/" + id)); }
          else if (act === "enable" || act === "disable") {
            var s = await api("POST", "/api/connectors/" + id + "/status",
                              {status: act === "enable" ? "active" : "disabled"});
            toast(act === "enable" ? (s.online ? t("已启用并连上") : t("已启用但未连上：") + (s.error || t("未知"))) : t("已禁用"));
            load();
          }
          else if (act === "del") {
            if (!confirm(t("删除连接器 ") + id + t("？钥匙串里的凭据一并清除。"))) return;
            await api("DELETE", "/api/connectors/" + id); toast(t("已删除")); load();
          }
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  
  function openEditor(c) {
    var isNew = !c;
    c = c || {transport: "stdio", stdio: {command: "", args: [], cwd: "", env: {}},
              url: "", headers: {}, credentials: [], credential_target: "env",
              tool_filter: {}, timeout: 10, status: "active"};
    var creds = (c.credentials || []).map(function (x) {
      return typeof x === "string" ? x : x.name;
    });
    var w = document.createElement("div"); w.className = "drawer";
    var presetsHtml = isNew ? (
      "<div class=meta style='margin-bottom:4px'>" + t("⚡ 常用 MCP 模板（一键预填）：") + "</div>" +
      "<div class=chip-bar id=cne-presets style='margin-bottom:10px'>" +
      "<button type=button class=chip-btn data-preset=filesystem>📁 Filesystem</button>" +
      "<button type=button class=chip-btn data-preset=fetch>🌐 Fetch</button>" +
      "<button type=button class=chip-btn data-preset=github>🐙 GitHub</button>" +
      "<button type=button class=chip-btn data-preset=sqlite>🗄️ SQLite</button>" +
      "<button type=button class=chip-btn data-preset=playwright>🎭 Playwright</button>" +
      "</div>"
    ) : "";
    w.innerHTML = "<div class=drawer-body style='max-width:760px'>" +
     "<div class=drawer-head><h2>" + (isNew ? t("新建连接器") : t("编辑 ") + esc(c.id)) + "</h2>" +
     "<button class='btn' id=cne-close>" + t("关闭") + "</button>" +
     "<button class='btn primary' id=cne-save>" + t("保存并连接") + "</button></div>" +
     presetsHtml +
     "<div class=form-row>" +
     "<div><label>id" + (isNew ? t("（小写字母/数字/连字符）") : t("（不可改）")) + "</label>" +
     "<input type=text id=cne-id value='" + esc(c.id || "") + "'" + (isNew ? "" : " disabled") + "></div>" +
     "<div><label>" + t("名字") + "</label><input type=text id=cne-name value='" + esc(c.name || "") + "'></div>" +
     "</div>" +
     "<label>" + t("说明（这个系统能查什么/能改什么）") + "</label>" +
     "<input type=text id=cne-desc value='" + esc(c.description || "") + "'>" +
     "<div class=form-row>" +
     "<div><label>" + t("传输方式") + "</label><select id=cne-tr>" +
       ["stdio", "sse", "http"].map(function (x) {
         return "<option" + (c.transport === x ? " selected" : "") + ">" + x + "</option>";
       }).join("") + "</select></div>" +
     "<div><label>" + t("连接超时（秒）") + "</label><input type=number id=cne-to value='" + (c.timeout || 10) + "'></div>" +
     "</div>" +
     "<div id=cne-stdio class='" + (c.transport === "stdio" ? "" : "hidden") + "'>" +
     "<label>" + t("启动命令（可执行程序，或整行命令——保存时自动拆分）") + "</label>" +
     "<input type=text id=cne-cmd placeholder='" + t("npx 或 npx -y server-filesystem ~/Documents") + "' value='" +
       esc((c.stdio || {}).command || "") + "'>" +
     "<label>" + t("参数（每行一个）") + "</label><textarea id=cne-args rows=4>" +
       esc(((c.stdio || {}).args || []).join("\n")) + "</textarea>" +
     "<label>" + t("工作目录（可选）") + "</label><input type=text id=cne-cwd value='" +
       esc((c.stdio || {}).cwd || "") + "'>" +
     "<label>" + t("环境变量 JSON（非敏感；敏感值请用下面的凭据）") + "</label>" +
     "<textarea id=cne-env rows=3>" + esc(JSON.stringify((c.stdio || {}).env || {}, null, 2)) + "</textarea>" +
     "</div>" +
     "<div id=cne-remote class='" + (c.transport === "stdio" ? "hidden" : "") + "'>" +
     "<label>" + t("服务地址") + "</label><input type=text id=cne-url placeholder='https://host/mcp' value='" +
       esc(c.url || "") + "'>" +
     "<label>" + t("请求头 JSON（非敏感）") + "</label><textarea id=cne-headers rows=3>" +
       esc(JSON.stringify(c.headers || {}, null, 2)) + "</textarea>" +
     "</div>" +
     "<label>" + t("凭据名（每行一个，值存系统钥匙串，保存后到「凭据」里填）") + "</label>" +
     "<textarea id=cne-creds rows=3 placeholder='API_TOKEN'>" + esc(creds.join("\n")) + "</textarea>" +
     "<div class=form-row>" +
     "<div><label>" + t("凭据注入位置") + "</label><select id=cne-ct>" +
       ["env", "header"].map(function (x) {
         return "<option" + (c.credential_target === x ? " selected" : "") + ">" + x + "</option>";
       }).join("") + "</select></div></div>" +
     "<label>" + t("只允许这些工具（每行一个，留空=全部）") + "</label>" +
     "<textarea id=cne-allow rows=3>" + esc(((c.tool_filter || {}).allow || []).join("\n")) + "</textarea>" +
     "<label>" + t("禁用这些工具（每行一个）") + "</label>" +
     "<textarea id=cne-block rows=2>" + esc(((c.tool_filter || {}).block || []).join("\n")) + "</textarea>" +
     "<div class=meta style='margin-top:10px;line-height:1.9'>" +
     t("· 「启动命令」填整行也行（如 <code>npx -y server-filesystem ~/Documents</code>）：保存时自动拆成程序+参数，<code>~</code> 会展开<br>") +
     t("· stdio 连接器会以子进程拉起外部 server；子进程<b>不继承</b>网关的完整环境（避免模型 key 外泄）<br>") +
     t("· 保存即断开重连全部连接器（stdio 子进程会重启）<br>") +
     t("· 工具调用的放行策略在「配置 → 权限」里按 <code>type: mcp</code> 规则细调") + "</div>" +
     "</div>";
    document.body.appendChild(w);
    w.querySelector("#cne-close").onclick = function () { w.remove(); };
    var MCP_PRESETS = {
      filesystem: {
        id: "filesystem", name: "Filesystem", description: t("读写指定本地目录文件"),
        transport: "stdio", command: "npx",
        args: ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"],
        creds: [], ct: "env"
      },
      fetch: {
        id: "fetch", name: "Fetch", description: t("抓取网页内容并转为 Markdown"),
        transport: "stdio", command: "uvx",
        args: ["mcp-server-fetch"],
        creds: [], ct: "env"
      },
      github: {
        id: "github", name: "GitHub", description: t("查询仓库、Issue、PR 与代码搜索"),
        transport: "stdio", command: "npx",
        args: ["-y", "@modelcontextprotocol/server-github"],
        creds: ["GITHUB_PERSONAL_ACCESS_TOKEN"], ct: "env"
      },
      sqlite: {
        id: "sqlite", name: "SQLite", description: t("只读/查询本地 SQLite 数据库"),
        transport: "stdio", command: "uvx",
        args: ["mcp-server-sqlite", "--db-path", "~/data.db"],
        creds: [], ct: "env"
      },
      playwright: {
        id: "playwright", name: "Playwright", description: t("自动化浏览器操作、截图与抓取"),
        transport: "stdio", command: "npx",
        args: ["-y", "@playwright/mcp@latest"],
        creds: [], ct: "env"
      }
    };
    w.querySelectorAll("#cne-presets [data-preset]").forEach(function (b) {
      b.onclick = function () {
        var p = MCP_PRESETS[b.dataset.preset];
        if (!p) return;
        w.querySelector("#cne-id").value = p.id;
        w.querySelector("#cne-name").value = p.name;
        w.querySelector("#cne-desc").value = p.description;
        var trSel = w.querySelector("#cne-tr");
        trSel.value = p.transport;
        trSel.onchange();
        w.querySelector("#cne-cmd").value = p.command;
        w.querySelector("#cne-args").value = (p.args || []).join("\n");
        w.querySelector("#cne-creds").value = (p.creds || []).join("\n");
        w.querySelector("#cne-ct").value = p.ct || "env";
        toast(t("已预填模板：") + p.name + (p.creds.length ? t("（保存后请在「凭据」中填入 Token）") : ""));
      };
    });
    w.querySelector("#cne-tr").onchange = function () {
      var isStdio = this.value === "stdio";
      w.querySelector("#cne-stdio").classList.toggle("hidden", !isStdio);
      w.querySelector("#cne-remote").classList.toggle("hidden", isStdio);
    };
    w.querySelector("#cne-save").onclick = async function () {
      function lines(id) {
        return w.querySelector(id).value.split("\n")
          .map(function (x) { return x.trim(); }).filter(Boolean);
      }
      function json(id) {
        try { return JSON.parse(w.querySelector(id).value.trim() || "{}"); }
        catch (e) { throw new Error(id.slice(5) + t(" JSON 不合法")); }
      }
      try {
        var tr = w.querySelector("#cne-tr").value;
        var body = {
          id: w.querySelector("#cne-id").value.trim(),
          name: w.querySelector("#cne-name").value.trim(),
          description: w.querySelector("#cne-desc").value.trim(),
          transport: tr,
          timeout: parseFloat(w.querySelector("#cne-to").value || 10),
          credentials: lines("#cne-creds"),
          credential_target: w.querySelector("#cne-ct").value,
          tool_filter: {allow: lines("#cne-allow"), block: lines("#cne-block")},
          status: c.status || "active"
        };
        if (tr === "stdio") {
          body.stdio = {command: w.querySelector("#cne-cmd").value.trim(),
                        args: lines("#cne-args"),
                        cwd: w.querySelector("#cne-cwd").value.trim(),
                        env: json("#cne-env")};
        } else {
          body.url = w.querySelector("#cne-url").value.trim();
          body.headers = json("#cne-headers");
        }
        var r = isNew ? await api("POST", "/api/connectors", body)
                      : await api("PUT", "/api/connectors/" + c.id, body);
        toast(r.online ? t("已保存并连上") : t("已保存，但未连上：") + (r.error || t("检查命令/地址与凭据")));
        w.remove(); load();
      } catch (e) { toast(e.message, true); }
    };
  }

  
  function openCreds(c) {
    var w = document.createElement("div"); w.className = "drawer";
    w.innerHTML = "<div class=drawer-body style='max-width:560px'>" +
     "<div class=drawer-head><h2>" + t("凭据 · ") + esc(c.name) + "</h2>" +
     "<button class='btn' id=cc-close>" + t("关闭") + "</button></div>" +
     "<div class=meta>" + t("值写入系统钥匙串（服务名 my-jarvis），不落配置文件、不入数据库、") +
     t("保存后无法回读——只能覆盖或清除。") + "</div>" +
     (c.credentials || []).map(function (x) {
       return "<label>" + esc(x.name) + (x.has_value ? t("（已设置）") : t("（未设置）")) + "</label>" +
         "<div class=form-row><div><input type=password data-cred='" + esc(x.name) +
         "' placeholder='" + (x.has_value ? t("留空=保持不变") : t("填入凭据值")) + "'></div>" +
         "<div class=actions><button class='btn sm primary' data-set='" + esc(x.name) + "'>" + t("保存") + "</button>" +
         (x.has_value ? "<button class='btn sm danger' data-clear='" + esc(x.name) + "'>" + t("清除") + "</button>" : "") +
         "</div></div>";
     }).join("") + "</div>";
    document.body.appendChild(w);
    w.querySelector("#cc-close").onclick = function () { w.remove(); load(); };
    w.querySelectorAll("[data-set]").forEach(function (b) {
      b.onclick = async function () {
        var name = b.dataset.set;
        var v = w.querySelector("[data-cred='" + name + "']").value;
        if (!v) { toast(t("值为空，未改动")); return; }
        try {
          await api("PUT", "/api/connectors/" + c.id + "/credentials", {name: name, value: v});
          toast(t("已写入钥匙串并重连")); w.remove(); load();
        } catch (e) { toast(e.message, true); }
      };
    });
    w.querySelectorAll("[data-clear]").forEach(function (b) {
      b.onclick = async function () {
        if (!confirm(t("清除凭据 ") + b.dataset.clear + t("？"))) return;
        try {
          await api("DELETE", "/api/connectors/" + c.id + "/credentials",
                    {name: b.dataset.clear, value: ""});
          toast(t("已清除")); w.remove(); load();
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  await load();
}});
