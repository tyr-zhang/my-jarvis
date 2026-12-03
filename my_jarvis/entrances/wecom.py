"""企微智能机器人驱动（长连接 / WebSocket）。

协议（https://developer.work.weixin.qq.com/document/60904）：
- wss://openws.work.weixin.qq.com；建连后发 aibot_subscribe{bot_id, secret} 鉴权
- app 级 ping（cmd=ping）每 ~25 秒保活；断线指数退避重连
- 收 aibot_msg_callback → 发送者白名单 → router
- 回复：3 分钟窗口内 aibot_respond_msg（引用原 req_id，消息串在用户消息下）；
  过窗 / 定时推送 / 主动通知走 aibot_send_msg（markdown）
- 同一机器人只允许一条长连接：新连接自动踢旧连接（网关重启天然自愈）

与旧实现（自建应用 + 公网回调 + AES）相比：凭据只剩 Bot ID + Secret，
无需公网、无需加解密——本地部署零隧道。旧回调代码与
my-jarvis/wecom/{corp_id,secret,callback_token,aes_key} 凭据随之废弃。
"""
from __future__ import annotations
import asyncio
import json
import logging
import time
import uuid

from my_jarvis.gateway.protocol import Entrance, InboundMessage

log = logging.getLogger("jarvis.wecom")

WECOM_WS_URL = "wss://openws.work.weixin.qq.com"
_HEARTBEAT_S = 25
_STALE_S = 75               # 心跳存活看门狗：这么久没收到任何回帧即判死重连
                           # （服务端踢连接是静默的——没有 close 帧，只有停止投递）
_RESPOND_WINDOW_S = 150          # 官方 3 分钟回复窗，留余量
_REPLY_MAX = 4000                # 单条回复截断（防止超长 agent 输出被拒）
_BACKOFF_MAX = 30.0


def _req_id(prefix: str) -> str:
    return f"{prefix}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"


async def _ws_connect(url: str = WECOM_WS_URL):
    """建立 WebSocket 连接（单点，供测试替换）。"""
    import websockets
    return await websockets.connect(url, open_timeout=15,
                                    ping_interval=None, ping_timeout=None)


def _binding():
    from my_jarvis.channels.registry import load_binding
    return load_binding("wecom")


def _bot_creds() -> tuple[str, str]:
    from my_jarvis.channels.registry import read_credential
    return (read_credential("wecom", "bot_id") or "",
            read_credential("wecom", "secret") or "")


def allowed(userid: str) -> bool:
    """发送者白名单：空列表不放行任何人（默认关死）。"""
    b = _binding()
    return bool(b and b.enabled and userid and userid in b.allowed_userids)


class WecomBot:
    """长连接客户端（进程内单例，生命周期挂网关 lifespan / 绑定变更）。"""

    def __init__(self) -> None:
        self._last_rx = 0.0          # 最近一次收到任何帧（含 pong/不可解析帧）的时刻
        self._task: asyncio.Task | None = None
        self._hb_task: asyncio.Task | None = None
        self._ws = None
        self._router = None
        # workspace_id → {req_id, chatid, expires}：可 respond 的最近一条入站消息
        self._pending: dict[str, dict] = {}
        self._last_chatid = ""      # 任何会话最近一次入站 chatid（推送兜底）
        self.connected = False
        self.last_error = ""

    # ── 生命周期 ──
    def maybe_start(self, router) -> bool:
        """已绑定 → 拉起连接任务；返回是否启动。"""
        from my_jarvis.channels.registry import bound
        self._router = router
        if not bound("wecom"):
            return False
        if self._task is not None and not self._task.done():
            return True
        self._task = asyncio.get_event_loop().create_task(self._run())
        return True

    async def restart(self, router) -> None:
        """绑定/凭据变更后：断开旧连接，按新配置重连。"""
        await self.stop()
        self.maybe_start(router)

    async def stop(self) -> None:
        # 真正等旧任务退出再返回（否则热重连时新旧两个 _run 并存，
        # 企微"新连接踢旧连接"会互踢丢消息）
        task, self._task = self._task, None
        hb, self._hb_task = self._hb_task, None
        if hb is not None and not hb.done():
            hb.cancel()
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=3)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        self._ws = None
        self.connected = False

    def status(self) -> dict:
        bot_id, _ = _bot_creds()
        return {"connected": self.connected,
                "bot_id": (bot_id[:4] + "…") if bot_id else "",   # 脱敏（凭据值不出 API）
                "last_error": self.last_error}

    # ── 主循环 ──
    async def _run(self) -> None:
        backoff = 2.0
        while True:
            bot_id, secret = _bot_creds()
            if not bot_id or not secret:
                self.last_error = "凭据缺失（bot_id / secret）"
                return
            try:
                ws = await _ws_connect()
                sub = _req_id("aibot_subscribe")
                await ws.send(json.dumps(
                    {"cmd": "aibot_subscribe", "headers": {"req_id": sub},
                     "body": {"bot_id": bot_id, "secret": secret}},
                    ensure_ascii=False))
                ack = await self._recv_json(ws)
                if ack is None or int(ack.get("errcode", -1)) != 0:
                    self.last_error = f"订阅失败: {ack}"
                    log.warning("wecom subscribe failed: %s", ack)
                    await ws.close()
                else:
                    self._ws = ws
                    self.connected = True
                    self.last_error = ""
                    self._last_rx = time.monotonic()
                    self._pending.clear()          # 旧连接的 req_id 已不可 respond
                    log.info("wecom bot connected (bot_id=%s…)", bot_id[:8])
                    hb = asyncio.get_event_loop().create_task(self._heartbeat(ws))
                    self._hb_task = hb            # stop() 可见；finally 只 cancel 局部引用
                    backoff = 2.0
                    try:
                        while True:
                            frame = await self._recv_json(ws)
                            if frame is not None:
                                await self._handle_frame(frame)
                    finally:
                        hb.cancel()               # 局部引用：stop() 置 None 也不炸
                        # CancelledError 必须穿透（旧写法在此抛 AttributeError
                        # 会吞掉取消信号 → 任务变僵尸 → 双连接互踢）
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)[:300]
                log.warning("wecom bot connection dropped: %s", e)
            finally:
                self.connected = False
                self._ws = None
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(backoff)
            backoff = min(_BACKOFF_MAX, backoff * 1.8)

    async def _recv_json(self, ws):
        try:
            raw = await ws.recv()
        except Exception:  # noqa: BLE001  # 断线 → 主循环重连
            raise
        self._last_rx = time.monotonic()   # 任何字节都算活（含 pong/非 JSON）
        if isinstance(raw, bytes):
            raw = raw.decode(errors="replace")
        if not str(raw).strip():
            return None
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001  # 非 JSON 帧（如 pong 裸串）
            return None

    async def _heartbeat(self, ws) -> None:
        while True:
            await asyncio.sleep(_HEARTBEAT_S)
            # 存活看门狗：静默踢掉的连接没有 close 帧，唯一症状是收不到任何
            # 回帧。判死 → 主动关 ws → recv 侧感知 → 重连（重连的订阅会接管）
            if self._last_rx and time.monotonic() - self._last_rx > _STALE_S:
                log.warning("wecom 心跳看门狗：%.0fs 无回帧，判定连接已死，重连",
                            time.monotonic() - self._last_rx)
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    pass
                return
            try:
                await ws.send(json.dumps(
                    {"cmd": "ping", "headers": {"req_id": _req_id("ping")}}))
            except Exception:  # noqa: BLE001  # 发不出去 → recv 侧感知断线并重连
                return

    # ── 入站 ──
    async def _handle_frame(self, frame: dict) -> None:
        cmd = str(frame.get("cmd") or "")
        if cmd != "aibot_msg_callback":
            log.info("wecom 帧: %s", json.dumps(frame, ensure_ascii=False)[:300])
            return
        body = frame.get("body") or {}
        userid = str((body.get("from") or {}).get("userid") or "")
        text = str((body.get("text") or {}).get("content") or "").strip()
        ok = allowed(userid)
        if not text:
            # 非文本消息（图片/语音/文件等）也要留痕——否则用户发了图、机器人没回，
            # 排查时连「消息到底到没到」都无从确认
            mtype = str(body.get("msgtype") or "?")
            try:
                if self._router is not None:
                    self._router.store.log_channel_msg(
                        "wecom", userid, str(body.get("chatid") or userid),
                        f"[非文本消息 msgtype={mtype}]", ok)
            except Exception:  # noqa: BLE001
                pass
            log.info("wecom 非文本消息: user=%s msgtype=%s accepted=%s", userid, mtype, ok)
            return
        # 落库（含被拒）：通道页「会话」查看谁发了什么、一键加白
        try:
            if self._router is not None:
                self._router.store.log_channel_msg(
                    "wecom", userid, str(body.get("chatid") or userid), text, ok)
        except Exception:  # noqa: BLE001
            pass
        if not ok:
            log.info("wecom msg rejected: userid=%r 不在白名单（当前白名单: %s）",
                     userid, _binding().allowed_userids if _binding() else None)
            return
        req_id = str((frame.get("headers") or {}).get("req_id") or "")
        chatid = str(body.get("chatid") or userid)
        self._last_chatid = chatid
        ws_id = self._default_ws_id()
        self._pending[ws_id] = {"req_id": req_id, "chatid": chatid,
                                "expires": time.time() + _RESPOND_WINDOW_S}
        log.info("wecom msg in: user=%s chat=%s text=%r", userid, chatid, text[:80])
        if self._router is None:
            return
        asyncio.get_event_loop().create_task(
            self._router.handle(InboundMessage(entrance=Entrance.wecom, text=text)))

    def _default_ws_id(self) -> str:
        """企微入口的默认工作区（无显式 workspace 的入站消息都路由到这）。"""
        try:
            return self._router.store.default_workspace("wecom")["id"]
        except Exception:  # noqa: BLE001
            return "tmp-default-wecom"

    # ── 出站（broadcast 调用）──
    async def deliver(self, text: str, session_id: str = "") -> None:
        """回复或推送。窗口内的会话用 respond_msg（串在用户消息下），
        否则 send_msg 推 markdown（定时任务/超窗/进度都走这条路）。"""
        ws = self._ws
        if ws is None or not self.connected:
            raise RuntimeError(f"wecom bot 未连接（{self.last_error or '未启用'}）")
        p = self._pending.get(session_id or "")
        if p and time.time() < p["expires"] and p.get("req_id"):
            self._pending.pop(session_id or "", None)
            await ws.send(json.dumps(
                {"cmd": "aibot_respond_msg", "headers": {"req_id": p["req_id"]},
                 "body": {"msgtype": "stream",
                          "stream": {"id": _req_id("st"), "finish": True,
                                     "content": text[:_REPLY_MAX]}}},
                ensure_ascii=False))
            return
        chatid = (p or {}).get("chatid") or self._last_chatid or ""
        if not chatid:
            b = _binding()
            chatid = b.default_chatid if b else ""
        if not chatid:
            raise RuntimeError("无可送达的会话（无近期消息且未配置默认 chatid）")
        rid = _req_id("aibot_send_msg")
        await ws.send(json.dumps(
            {"cmd": "aibot_send_msg", "headers": {"req_id": rid},
             "body": {"chatid": chatid, "msgtype": "markdown",
                      "markdown": {"content": text[:_REPLY_MAX]}}},
            ensure_ascii=False))

    def connected_ws(self):
        return self._ws


async def test_connection() -> dict:
    """一次性连接 + 订阅（真实校验 bot_id + secret），供绑定页测试按钮。"""
    bot_id, secret = _bot_creds()
    if not bot_id or not secret:
        return {"ok": False, "error": "bot_id / secret 未配置"}
    try:
        ws = await _ws_connect()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"WebSocket 连接失败: {e}"}
    try:
        sub = _req_id("aibot_subscribe")
        await ws.send(json.dumps(
            {"cmd": "aibot_subscribe", "headers": {"req_id": sub},
             "body": {"bot_id": bot_id, "secret": secret}}))
        # 等订阅回执（最多 3 帧 / 8 秒）
        import asyncio as _aio
        for _ in range(3):
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=8)
            except Exception:  # noqa: BLE001
                return {"ok": False, "error": "等待订阅回执超时"}
            try:
                ack = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            if int(ack.get("errcode", -1)) == 0:
                return {"ok": True, "hint": "鉴权成功（订阅回执 errcode=0）"}
            return {"ok": False,
                    "error": f"订阅被拒 errcode={ack.get('errcode')} {ack.get('errmsg', '')}"}
        return {"ok": False, "error": "未收到订阅回执"}
    finally:
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


WECOM_BOT = WecomBot()
