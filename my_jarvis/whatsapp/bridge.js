/**
 * my-jarvis WhatsApp 桥接（Baileys，非官方协议）。
 *
 * 协议：stdio JSON 行。
 *   入（→ Python 事件）：
 *     {t: "starting"}                       桥接启动
 *     {t: "qr", qr: "<string>"}             等待扫码（二维码内容）
 *     {t: "ready", me: "+86..."}            登录完成
 *     {t: "status", connected, reason}      连接状态变化
 *     {t: "message", from, name, text}      入站文本消息（from 为 jid）
 *     {t: "sent", to, ok, error?}           发送回执
 *     {t: "auth_invalid"}                   会话失效（被登出）→ 需删会话重扫码
 *     {t: "error", message}                 致命错误
 *   出（Python → 命令）：
 *     {"cmd": "send", "to": "<jid>", "text": "..."}
 *
 * 会话目录经 --session 传入（Baileys multi-file auth state）。
 * 退出码：0 正常退出；3 会话失效；4 依赖缺失。
 */
"use strict";
const readline = require("readline");

const args = process.argv.slice(2);
function arg(name) {
  const i = args.indexOf("--" + name);
  return i >= 0 && args[i + 1] ? args[i + 1] : null;
}
const SESSION = arg("session");

let baileys;
try {
  baileys = require("@whiskeysockets/baileys");
} catch (e) {
  process.stdout.write(JSON.stringify({
    t: "error", message: "Baileys 未安装（先在会话目录 npm install）"}) + "\n");
  process.exit(4);
}

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
}

let sock = null;
let stopped = false;

// ── Python → Node 命令 ──
const rl = readline.createInterface({ input: process.stdin });
rl.on("line", (line) => {
  let cmd;
  try { cmd = JSON.parse(line); } catch (e) { return; }
  if (cmd.cmd === "send" && sock) {
    let to = String(cmd.to || "");
    if (to && !to.includes("@")) to = to + "@s.whatsapp.net";
    // 自聊（to = 自己）：优先用 LID JID 回复——跟入站消息同通道，
    // 避免发给 phone JID 出现 WhatsApp「正在等待此消息」的 E2E 加密问题
    if (sock.user) {
      const mePhone = (sock.user.id || "").split("@")[0].split(":")[0];
      const meLid = (sock.user.lid || "").split("@")[0].split(":")[0];
      const toBase = to.split("@")[0].split(":")[0];
      if (mePhone && toBase === mePhone && meLid && sock.user.lid) {
        to = sock.user.lid;   // 'xxx:1@lid' 原始格式（带 device 号）
      }
    }
    sock.sendMessage(to, { text: String(cmd.text || "") })
      .then(() => emit({ t: "sent", to: to, ok: true }))
      .catch((err) => emit({ t: "sent", to: to, ok: false, error: String(err) }));
  }
});
rl.on("close", () => { stopped = true; });   // Python 关 stdin = 停止

// ── 连接与重连 ──
let lastGoodVersion = null;

/**
 * 取 WhatsApp 服务器当前接受的协议版本。
 * 内置版本会过期（WhatsApp 定期淘汰旧 build → 405 Connection Failure），
 * 且 fetch helper 从不 throw——失败时返回内置旧版本 + isLatest:false，
 * 必须检查 isLatest，否则静默用回坏版本。
 */
async function pickVersion() {
  for (const fetchIt of [baileys.fetchLatestWaWebVersion,
                         baileys.fetchLatestBaileysVersion]) {
    try {
      if (typeof fetchIt !== "function") continue;
      const r = await fetchIt();
      if (r && r.isLatest && r.version) {
        lastGoodVersion = r.version;
        emit({ t: "log", message: "WA 版本: " + r.version.join(".") });
        return r.version;
      }
    } catch (e) { /* 继续 fallback */ }
  }
  return lastGoodVersion;             // undefined → Baileys 用内置默认
}

async function connect() {
  const { state, saveCreds } = await baileys.useMultiFileAuthState(SESSION);
  const version = await pickVersion();
  sock = baileys.makeWASocket({
    auth: state,
    version,                          // live WA Web 版本（405 修复）
    printQRInTerminal: false,        // QR 经 stdout 交给 Python/控制台
    browser: ["my-jarvis", "Chrome", "1.0"],
  });
  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", (u) => {
    if (u.qr) emit({ t: "qr", qr: u.qr });
    if (u.connection === "open") {
      const me = (sock.user && sock.user.id) || "";
      const phone = String(me).split(":")[0];
      emit({ t: "ready", me: phone });
    }
    if (u.connection === "close") {
      const code = (u.lastDisconnect && u.lastDisconnect.error &&
                    u.lastDisconnect.error.output &&
                    u.lastDisconnect.error.output.statusCode) || 0;
      const reason = (u.lastDisconnect && u.lastDisconnect.error &&
                      String(u.lastDisconnect.error)) || "unknown";
      emit({ t: "status", connected: false, reason: reason.slice(0, 200) });
      if (stopped) return;
      if (code === 401) {              // Logged out：会话失效，需重扫码
        emit({ t: "auth_invalid" });
        process.exit(3);
      }
      // 515/428 等重连类错误：退避后重连（Baileys 常规行为）
      setTimeout(() => { if (!stopped) connect(); }, Math.min(5000, 1000 * (1 + Math.random() * 2)));
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    // debug：先全量报告到达的 upsert（排查期间保留，稳定后降频/移除）
    emit({ t: "log", message: `upsert type=${type} count=${messages.length} ` +
      messages.map(m => `jid=${m.key.remoteJid} fromMe=${m.key.fromMe} ` +
        `msg=${Object.keys(m.message || {}).slice(0, 3).join("/")}`).join("; ").slice(0, 500) });
    if (type !== "notify") return;    // 只处理实时投递
    for (const m of messages) {
      try {
        if (!m.message) continue;
        const jid = m.key.remoteJid || "";
        // WhatsApp 的身份有双格式：手机号 JID (86xxx@s.whatsapp.net) 和
        // LID (Linked Device ID, xxx@lid)。自聊消息的 remoteJid 可能是
        // 任一格式，必须两侧都比对——只对手机号会漏掉 LID 格式的自聊。
        const mePhone = ((sock.user && sock.user.id) || "")
          .split("@")[0].split(":")[0];
        const meLid = ((sock.user && sock.user.lid) || "")
          .split("@")[0].split(":")[0];
        const jidBase = jid.split("@")[0].split(":")[0];
        const selfChat = !!jidBase && (!!mePhone || !!meLid)
          && (jidBase === mePhone || jidBase === meLid);
        if (m.key.fromMe && !selfChat) {
          emit({ t: "log", message: `skip outgoing: jid=${jid} selfChat=${selfChat}` });
          continue;
        }
        const text = m.message.conversation
          || (m.message.extendedTextMessage && m.message.extendedTextMessage.text)
          || (m.message.imageMessage && m.message.imageMessage.caption)
          || (m.message.videoMessage && m.message.videoMessage.caption)
          || "";
        if (!text.trim()) continue;   // 纯媒体/语音暂不桥接
        // 群消息：参与者手机号（白名单匹配用）；单聊 jid 即对方
        const participant = (m.key.participant || "").split(":")[0].replace("@s.whatsapp.net", "");
        // 自聊消息的 from 统一用手机号（白名单填的是手机号，LID 是内部 ID 匹配不上）
        const fromId = selfChat ? (mePhone || jid) : jid;
        emit({ t: "message", from: fromId, participant: participant,
               name: m.pushName || "", text: String(text).slice(0, 4000) });
      } catch (e) { /* 单条消息解析失败不影响整体 */ }
    }
  });
}

emit({ t: "starting" });
connect().catch((e) => {
  emit({ t: "error", message: String(e).slice(0, 300) });
  process.exit(1);
});
