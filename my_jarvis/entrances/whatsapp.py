"""WhatsApp 通道驱动（Baileys 桥接，非官方协议）。

⚠ 用户已知情选择：非官方协议、违反 WhatsApp ToS、有封号风险（建议专用
小号）。官方 Cloud API 无长连接模式（仅 webhook，需公网），与本地优先
冲突——这是本通道走 Baileys 的原因。

架构（与 wecom 通道同生命周期，桥接与 ui_recorder 同子进程模式）：
- Python 驱动 WhatsappBridge：管 Node 子进程（bridge.js），stdin 命令 /
  stdout 事件（JSON 行）
- 首次启动把随包 bridge.js + package.json 复制到 ~/.my-jarvis/whatsapp/，
  node_modules 缺失时自动 npm install（状态 installing）
- 认证：扫码（QR 经状态接口给控制台渲染）；会话存 session/，重启免扫码
- 白名单：allowed_userids 填手机号（含国家码，如 8613800138000）；
  群消息按参与者手机号匹配
"""
from __future__ import annotations
import asyncio
import json
import logging
import shutil
import time
from pathlib import Path

from my_jarvis.gateway.protocol import Entrance, InboundMessage

log = logging.getLogger("jarvis.whatsapp")

_REPLY_MAX = 4000
_SRC_DIR = Path(__file__).parent.parent / "whatsapp"   # 随包的 bridge.js / package.json


def _binding():
    from my_jarvis.channels.registry import load_binding
    return load_binding("whatsapp")


def _runtime_dir() -> Path:
    import my_jarvis.gateway.paths as paths
    d = paths.DATA_DIR / "whatsapp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def allowed(sender: str, participant: str = "", me_phone: str = "") -> bool:
    """白名单：手机号匹配（单聊取 from，群聊取参与者）。

    WhatsApp 的双格式 ID：手机号 JID 和 LID（Linked Device ID）。
    自聊消息可能带 LID——归一化后跟账号自己的手机号匹配也算过。
    空列表不放行任何人——与 wecom 同语义。
    """
    b = _binding()
    if not (b and b.enabled):
        return False
    wl = [str(u).replace("+", "").split("@")[0] for u in b.allowed_userids]

    def _norm(v: str) -> str:
        return v.replace("+", "").split("@")[0].split(":")[0]

    me = _norm(me_phone) if me_phone else ""
    return (bool(sender and (_norm(sender) in wl or (me and _norm(sender) == me)))
            or bool(participant and _norm(participant) in wl))


class WhatsappBridge:
    """进程内单例：Node 子进程 + 事件循环 + 出站命令。"""

    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._router = None
        self._last_chat: dict[str, str] = {}     # workspace_id → jid
        self.state = "off"     # off|installing|starting|qr|ready|auth_invalid|error
        self.qr = ""
        self.me = ""
        self.last_error = ""

    # ── 生命周期 ──
    def maybe_start(self, router) -> bool:
        from my_jarvis.channels.registry import load_binding
        self._router = router
        b = load_binding("whatsapp")
        if b is None or not b.enabled:
            return False
        if self._proc is not None and self._proc.returncode is None:
            return True
        asyncio.get_event_loop().create_task(self._start())
        return True

    async def _start(self) -> None:
        try:
            await self._ensure_runtime()
            if self.state in ("installing", "error"):
                return
            await self._spawn()
        except Exception as e:  # noqa: BLE001
            self.state, self.last_error = "error", str(e)[:300]
            log.warning("whatsapp bridge start failed: %s", e)

    async def _ensure_runtime(self) -> None:
        """同步 bridge.js 到运行目录；依赖缺失则 npm install（完成后由下次
        绑定变更/重启拉起，本次不再继续）。"""
        rt = _runtime_dir()
        for f in ("bridge.js", "package.json"):
            shutil.copy2(_SRC_DIR / f, rt / f)
        if (rt / "node_modules" / "@whiskeysockets").exists():
            return
        node, npm = shutil.which("node"), shutil.which("npm")
        if not node or not npm:
            self.state, self.last_error = "error", "需要 Node.js / npm（未找到可执行）"
            return
        self.state = "installing"
        log.info("whatsapp 桥接首次安装依赖（npm install，约 30-60s）…")
        proc = await asyncio.create_subprocess_exec(
            npm, "install", "--no-audit", "--no-fund", "--loglevel=error",
            cwd=str(rt), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            self.state, self.last_error = "error", (
                "npm install 失败: " + out.decode(errors="replace")[-300:])
            log.warning("whatsapp npm install failed: %s", self.last_error)
            return
        log.info("whatsapp 桥接依赖安装完成，拉起进程")
        self.state = "off"
        await self._spawn()

    async def _spawn(self) -> None:
        rt = _runtime_dir()
        self.state, self.qr, self.last_error = "starting", "", ""
        self._proc = await asyncio.create_subprocess_exec(
            "node", str(rt / "bridge.js"), "--session", str(rt / "session"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)   # Baileys 的 pino 日志走 stderr，
        # ⚠ 不能 PIPE：读循环只读 stdout，Baileys 每条事件都写日志，64KB 管道
        # 缓冲填满后子进程写阻塞 → 整个桥接冻结（消息进不来也发不出）。
        # DEVNULL 丢弃；需要的诊断信息 bridge.js 已转发到 stdout 事件里。
        self._reader = asyncio.get_event_loop().create_task(self._read_loop())
        log.info("whatsapp bridge spawned (pid %d)", self._proc.pid)

    async def restart(self, router) -> None:
        await self.stop()
        self.maybe_start(router)

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.stdin.close()             # bridge.js 监听 stdin close 退出
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        if self._reader is not None and not self._reader.done():
            self._reader.cancel()
        self._reader = None
        self.state = "off"

    async def reset_session(self) -> None:
        """删除会话（重新扫码）。"""
        await self.stop()
        shutil.rmtree(_runtime_dir() / "session", ignore_errors=True)
        self.state, self.qr = "off", ""

    def status(self) -> dict:
        b = _binding()
        return {"state": self.state, "qr": self.qr if self.state == "qr" else "",
                "me": self.me, "last_error": self.last_error,
                "allowed": (b.allowed_userids if b else [])}

    # ── 事件循环 ──
    async def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        while True:
            try:
                line = await proc.stdout.readline()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                break
            if not line:
                break                      # 桥接退出
            text = line.decode(errors="replace").strip()
            if not text:
                continue
            try:
                ev = json.loads(text)
            except Exception:  # noqa: BLE001
                continue
            await self._handle_event(ev)
        # 桥接进程退出：记录状态（stop() 主动关闭时 _proc 已置 None）
        if self._proc is not None:
            rc = self._proc.returncode
            if self.state != "auth_invalid":
                self.state = "error"
                self.last_error = f"桥接进程退出 (code={rc})"
            log.warning("whatsapp bridge exited rc=%s state=%s", rc, self.state)
            self._proc = None

    async def _handle_event(self, ev: dict) -> None:
        t = ev.get("t")
        if t == "starting":
            log.info("whatsapp bridge: starting")
        elif t == "qr":
            self.state, self.qr = "qr", str(ev.get("qr") or "")
            log.info("whatsapp 等待扫码（QR 已更新）")
        elif t == "ready":
            self.state, self.me = "ready", str(ev.get("me") or "")
            self.qr = ""
            log.info("whatsapp 已登录: %s", self.me)
        elif t == "status":
            log.info("whatsapp 连接状态: %s", ev.get("reason") or ev)
        elif t == "auth_invalid":
            self.state = "auth_invalid"
            log.warning("whatsapp 会话失效（已在新设备登出？）——需重新扫码")
        elif t == "log":
            log.info("whatsapp bridge: %s", ev.get("message") or "")
        elif t == "error":
            self.state, self.last_error = "error", str(ev.get("message") or "")
            log.warning("whatsapp bridge error: %s", self.last_error)
        elif t == "message":
            await self._on_message(ev)
        elif t == "sent":
            if not ev.get("ok"):
                log.warning("whatsapp send failed: %s", ev.get("error"))

    async def _on_message(self, ev: dict) -> None:
        sender = str(ev.get("from") or "")
        participant = str(ev.get("participant") or "")
        text = str(ev.get("text") or "").strip()
        if not text:
            return
        ok = allowed(sender, participant)
        # 落库（含被拒）：通道页「会话」查看谁发了什么、一键加白
        try:
            if self._router is not None:
                self._router.store.log_channel_msg(
                    "whatsapp", participant or sender, sender, text, ok)
        except Exception:  # noqa: BLE001
            pass
        if not ok:
            log.info("whatsapp msg rejected: from=%s participant=%s 不在白名单",
                     sender, participant)
            return
        ws_id = self._default_ws_id()
        self._last_chat[ws_id] = sender     # 回复直接发回该会话
        log.info("whatsapp msg in: from=%s text=%r", sender, text[:80])
        if self._router is None:
            return
        asyncio.get_event_loop().create_task(
            self._router.handle(InboundMessage(entrance=Entrance.whatsapp,
                                               text=text)))

    def _default_ws_id(self) -> str:
        try:
            return self._router.store.default_workspace("whatsapp")["id"]
        except Exception:  # noqa: BLE001
            return "tmp-default-whatsapp"

    # ── 出站（broadcast 调用）──
    async def deliver(self, text: str, session_id: str = "") -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or self.state != "ready":
            raise RuntimeError(f"whatsapp 未就绪（{self.state}）")
        b = _binding()
        to = (self._last_chat.get(session_id or "") or
              self._last_chat.get(self._default_ws_id()) or
              (b.default_chatid if b else "") or "")
        if not to:
            raise RuntimeError("无可送达的会话（无近期消息且未配置默认会话）")
        cmd = json.dumps({"cmd": "send", "to": to, "text": text[:_REPLY_MAX]},
                         ensure_ascii=False)
        proc.stdin.write((cmd + "\n").encode())
        await proc.stdin.drain()
        log.info("whatsapp send → %s (%d chars)", to, len(text))


WA_BRIDGE = WhatsappBridge()
