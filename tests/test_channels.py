"""通道测试：注册器 / 机器人客户端（长连接）/ 白名单 / API / 出站路由。"""
from __future__ import annotations
import asyncio
import importlib
import json
import time
from pathlib import Path

import pytest

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    import my_jarvis.gateway.paths as paths
    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod
    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod
    importlib.reload(memory_mod)
    import my_jarvis.channels.registry as ch_registry
    importlib.reload(ch_registry)
    import my_jarvis.entrances.wecom as wecom_mod
    importlib.reload(wecom_mod)
    import my_jarvis.gateway.router as router_mod
    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod
    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod
    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


@pytest.fixture()
def fake_keyring(monkeypatch):
    store: dict[tuple[str, str], str] = {}

    class _KR:
        @staticmethod
        def get_password(service, key):
            return store.get((service, key))

        @staticmethod
        def set_password(service, key, value):
            store[(service, key)] = value

        @staticmethod
        def delete_password(service, key):
            store.pop((service, key), None)

    import sys
    monkeypatch.setitem(sys.modules, "keyring", _KR)
    return store


def _bind(ctype="wecom", enabled=True, users=("zhangsan",), default_chatid=""):
    from my_jarvis.channels import ChannelBinding, save_binding
    return save_binding(ctype, ChannelBinding(ctype=ctype, enabled=enabled,
                                              allowed_userids=list(users),
                                              default_chatid=default_chatid))


def _fill_creds(fake_keyring):
    from my_jarvis.channels.registry import WECOM_CREDS, KEYRING_SERVICE
    for name, key in WECOM_CREDS.items():
        fake_keyring[(KEYRING_SERVICE, key)] = f"value-{name}"


class _FakeWS:
    """伪 WebSocket：记录 send，recv 按队列吐 JSON 字符串帧
    （真实 websockets 库的 recv 返回 str，dict 会被 str() 成单引号炸掉 loads）。"""

    def __init__(self, frames=None):
        self.sent: list[dict] = []
        self.frames: list = list(frames or [])
        self.closed = False

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        if not self.frames:
            await asyncio.sleep(3600)        # 无帧可读：挂起（测试只跑有限步）
        return json.dumps(self.frames.pop(0), ensure_ascii=False)

    async def close(self):
        self.closed = True


def _msg_frame(text="你好", userid="zhangsan", chatid="zhangsan", req_id="cb-1"):
    return {"cmd": "aibot_msg_callback",
            "headers": {"req_id": req_id},
            "body": {"chattype": "single", "chatid": chatid,
                     "from": {"userid": userid}, "msgtype": "text",
                     "text": {"content": text}}}


# ── 注册器 ──

class TestRegistry:
    def test_binding_crud(self, tmp_path, monkeypatch, fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        from my_jarvis.channels.registry import (load_binding, save_binding,
                                                 update_binding)
        assert load_binding("wecom") is None
        _bind(default_chatid="zhangsan")
        b = load_binding("wecom")
        assert b.enabled and b.allowed_userids == ["zhangsan"]
        assert b.default_chatid == "zhangsan"
        update_binding("wecom", enabled=False, default_chatid="group-1")
        b = load_binding("wecom")
        assert not b.enabled and b.default_chatid == "group-1"

    def test_bound_states(self, tmp_path, monkeypatch, fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        from my_jarvis.channels.registry import bound
        assert not bound("wecom")                       # 无绑定
        _bind(enabled=True)
        assert not bound("wecom")                       # 启用但缺凭据
        _fill_creds(fake_keyring)
        assert bound("wecom")                           # 齐全
        _bind(enabled=False)
        assert not bound("wecom")                       # 停用
        assert not bound("whatsapp")                    # 占位类型

    def test_credential_status_never_exposes_values(self, fake_keyring):
        from my_jarvis.channels.registry import cred_status, write_credential
        write_credential("wecom", "bot_id", "BOT-SECRET-VALUE")
        st = cred_status("wecom")
        bot = [c for c in st if c["name"] == "bot_id"][0]
        assert bot["has_value"] is True and "BOT-SECRET-VALUE" not in str(st)


# ── 机器人客户端（长连接）──

class TestWecomBot:
    def _bot(self, wecom_mod, router, ws):
        bot = wecom_mod.WecomBot()
        bot._router = router
        bot._ws = ws
        bot.connected = True
        return bot

    def _router(self):
        handled = []

        class _Router:
            async def handle(self, msg):
                handled.append(msg)

            @property
            def store(self):
                class _Store:
                    @staticmethod
                    def default_workspace(ent):
                        return {"id": "tmp-default-wecom"}
                return _Store()

        return _Router(), handled

    def test_inbound_routes_and_whitelist(self, tmp_path, monkeypatch,
                                          fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        from my_jarvis.gateway.protocol import Entrance
        _bind()
        router, handled = self._router()
        ws = _FakeWS()
        bot = self._bot(wecom_mod, router, ws)
        # 白名单内 → 路由
        asyncio.run(bot._handle_frame(_msg_frame("你好 jarvis")))
        # 白名单外 → 静默忽略
        asyncio.run(bot._handle_frame(_msg_frame("骚扰", userid="stranger")))
        # 空消息 → 忽略
        asyncio.run(bot._handle_frame(_msg_frame("", userid="zhangsan")))
        assert len(handled) == 1
        assert handled[0].entrance == Entrance.wecom
        assert handled[0].text == "你好 jarvis"
        assert bot._last_chatid == "zhangsan"

    def test_deliver_responds_within_window(self, tmp_path, monkeypatch,
                                            fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        _bind()
        router, handled = self._router()
        ws = _FakeWS()
        bot = self._bot(wecom_mod, router, ws)
        asyncio.run(bot._handle_frame(_msg_frame("问题", req_id="cb-42")))
        asyncio.run(bot.deliver("答案是 42", "tmp-default-wecom"))
        # 出站为 respond_msg，引用原 req_id，finish=true
        r = [m for m in ws.sent if m["cmd"] == "aibot_respond_msg"]
        assert len(r) == 1
        assert r[0]["headers"]["req_id"] == "cb-42"
        assert r[0]["body"]["stream"]["finish"] is True
        assert r[0]["body"]["stream"]["content"] == "答案是 42"
        # 窗口内只可 respond 一次：第二条走 send_msg 推送
        asyncio.run(bot.deliver("补充说明", "tmp-default-wecom"))
        assert [m for m in ws.sent if m["cmd"] == "aibot_send_msg"]

    def test_deliver_expired_falls_back_to_send_msg(self, tmp_path, monkeypatch,
                                                    fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        _bind()
        router, _ = self._router()
        ws = _FakeWS()
        bot = self._bot(wecom_mod, router, ws)
        asyncio.run(bot._handle_frame(_msg_frame("问题", req_id="cb-43")))
        # 过窗：模拟超时（直接把过期时间拉到过去）
        for p in bot._pending.values():
            p["expires"] = time.time() - 1
        asyncio.run(bot.deliver("晚了三分钟", "tmp-default-wecom"))
        r = [m for m in ws.sent if m["cmd"] == "aibot_send_msg"]
        assert len(r) == 1 and r[0]["body"]["chatid"] == "zhangsan"
        assert r[0]["body"]["msgtype"] == "markdown"

    def test_deliver_scheduler_push_uses_default_chatid(self, tmp_path,
                                                        monkeypatch, fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        _bind(default_chatid="zhangsan")
        router, _ = self._router()
        ws = _FakeWS()
        bot = self._bot(wecom_mod, router, ws)
        # 无近期消息：推送走绑定里的 default_chatid
        asyncio.run(bot.deliver("[定时任务] 巡检完成", "scheduler"))
        r = [m for m in ws.sent if m["cmd"] == "aibot_send_msg"]
        assert len(r) == 1 and r[0]["body"]["chatid"] == "zhangsan"
        # 无 default 也无近期消息 → 明确报错
        _bind(default_chatid="")
        bot2 = self._bot(wecom_mod, router, _FakeWS())
        with pytest.raises(RuntimeError, match="无可送达"):
            asyncio.run(bot2.deliver("无处可去", "scheduler"))

    def test_stop_actually_kills_task_no_zombie(self, tmp_path, monkeypatch,
                                                 fake_keyring, caplog):
        """僵尸任务回归：热重连时旧 _run 必须真死（旧写法 NoneType.cancel
        吞掉 CancelledError → 双连接互踢丢消息）；被拒消息要留日志。"""
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        import logging
        _bind(users=())
        _fill_creds(fake_keyring)
        router, handled = self._router()
        # 帧：订阅回执 → 一条被拒消息（空名单）→ 之后挂起
        ws = _FakeWS(frames=[{"errcode": 0}, _msg_frame("谁在", userid="zhangsan")])
        monkeypatch.setattr(wecom_mod, "_ws_connect",
                            lambda url=None: _async_ret(ws))

        async def scenario():
            bot = wecom_mod.WecomBot()
            bot._router = router
            assert bot.maybe_start(router)     # 正规入口（生产路径必经，_task 由此赋值）
            task = bot._task
            for _ in range(60):
                await asyncio.sleep(0.05)
                if any("rejected" in r.getMessage() for r in caplog.records):
                    break
            await bot.stop()          # 热重连路径上的 stop
            await asyncio.sleep(0.2)   # 给退避循环一线生机（若未死会重连）
            assert task.done(), "stop 后 _run 任务必须退出（僵尸回归）"
            return bot, task

        with caplog.at_level(logging.INFO, logger="jarvis.wecom"):
            bot, task = asyncio.run(scenario())
        assert not bot.connected
        assert handled == []           # 白名单空：消息被拒
        assert any("rejected" in r.getMessage() for r in caplog.records)
        assert any("zhangsan" in r.getMessage() for r in caplog.records)

    def test_allowed_gates_on_binding(self, tmp_path, monkeypatch, fake_keyring):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        from my_jarvis.entrances.wecom import allowed
        _bind(users=("zhangsan",))
        assert allowed("zhangsan")
        assert not allowed("lisi")
        _bind(enabled=False, users=("zhangsan",))
        assert not allowed("zhangsan")
        _bind(users=())
        assert not allowed("zhangsan")

    def test_run_loop_connect_subscribe_and_recv(self, tmp_path, monkeypatch,
                                                  fake_keyring):
        """主循环：建连 → 订阅 → 心跳注册 → 收帧处理 → 断线退出。"""
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        _bind()
        _fill_creds(fake_keyring)
        router, handled = self._router()
        ws = _FakeWS(frames=[
            {"errcode": 0},                                   # 订阅回执
            _msg_frame("主循环消息", req_id="cb-run"),          # 入站消息
        ])
        monkeypatch.setattr(wecom_mod, "_ws_connect",
                            lambda url=None: _async_ret(ws))

        async def scenario():
            bot = wecom_mod.WecomBot()
            bot._router = router
            task = asyncio.create_task(bot._run())
            for _ in range(100):
                await asyncio.sleep(0.05)
                if handled:
                    break
            # 订阅帧已发出（带假凭据）
            sub = [m for m in ws.sent if m["cmd"] == "aibot_subscribe"]
            assert len(sub) == 1
            assert sub[0]["body"]["bot_id"] == "value-bot_id"
            assert bot.connected and bot.status()["connected"]
            task.cancel()
            await asyncio.wait([task], timeout=2)
            return bot
        asyncio.run(scenario())

    def test_run_loop_subscribe_rejected(self, tmp_path, monkeypatch,
                                          fake_keyring):
        """订阅被拒（假凭据）→ 记录错误并退出（不无限重试假凭据）。"""
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CHANNELS_DIR", tmp_path / "channels")
        import my_jarvis.entrances.wecom as wecom_mod
        _bind()
        _fill_creds(fake_keyring)
        ws = _FakeWS(frames=[{"errcode": 40001, "errmsg": "invalid secret"}])
        monkeypatch.setattr(wecom_mod, "_ws_connect",
                            lambda url=None: _async_ret(ws))

        async def scenario():
            bot = wecom_mod.WecomBot()
            task = asyncio.create_task(bot._run())
            for _ in range(40):
                await asyncio.sleep(0.05)
                if "订阅失败" in bot.last_error:
                    break
            task.cancel()
            await asyncio.wait([task], timeout=2)
            return bot
        bot = asyncio.run(scenario())
        assert "订阅失败" in bot.last_error
        assert not bot.connected


def WecomBotUrl():
    return "wss://openws.work.weixin.qq.com"


async def _async_ret(v):
    return v


# ── API ──

class TestApi:
    def test_overview_includes_placeholders_and_wecom_status(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        items = c.get("/api/channels", headers=h).json()
        types = {i["type"]: i for i in items}
        assert set(["wecom", "wechat_mp", "whatsapp", "telegram"]) <= set(types)
        assert not types["whatsapp"]["planned"]          # 已转正（Baileys 桥接）
        assert types["whatsapp"]["whatsapp"]["state"]     # 概览附桥接状态
        assert types["telegram"]["planned"] and not types["telegram"]["callback_url"]
        assert types["wecom"]["credentials"][0]["name"] == "bot_id"
        assert "wecom" in types["wecom"]                       # 连接状态
        assert types["wecom"]["wecom"]["connected"] is False

    def test_binding_and_credentials_flow(self, client, fake_keyring, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        async def _no_restart():
            return None
        monkeypatch.setattr(app_mod, "_restart_wecom_bot", _no_restart)
        # 未声明的凭据名拒绝
        r = c.put("/api/channels/wecom/credentials", headers=h,
                  json={"name": "nope", "value": "x"})
        assert r.status_code == 400
        # 写 bot_id + secret（只写）
        for name in ("bot_id", "secret"):
            r = c.put("/api/channels/wecom/credentials", headers=h,
                      json={"name": name, "value": f"v-{name}"})
            assert r.status_code == 200
        r = c.put("/api/channels/wecom", headers=h, json={
            "enabled": True, "allowed_userids": ["zhangsan"],
            "default_chatid": "zhangsan"}).json()
        assert r["binding"]["enabled"] and r["binding"]["default_chatid"] == "zhangsan"
        items = c.get("/api/channels", headers=h).json()
        wecom = [i for i in items if i["type"] == "wecom"][0]
        assert wecom["bound"] is True
        assert "v-bot_id" not in str(items)         # 值不出现在任何响应里
        # 清除一项 → 不再 bound
        c.request("DELETE", "/api/channels/wecom/credentials", headers=h,
                  json={"name": "secret", "value": ""})
        items = c.get("/api/channels", headers=h).json()
        assert not [i for i in items if i["type"] == "wecom"][0]["bound"]

    def test_unknown_type_404(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.put("/api/channels/ghost", headers=h,
                     json={"enabled": True}).status_code == 400

    def test_wecom_test_endpoint_with_fake_ws(self, client, monkeypatch,
                                              fake_keyring):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 未配置 → 明确错误
        r = c.post("/api/channels/wecom/test", headers=h).json()
        assert not r["ok"] and "未配置" in r["error"]
        # 配置后：假 WS 回 errcode=0 → ok（且拉起主连接接管）
        _fill_creds(fake_keyring)
        import my_jarvis.entrances.wecom as wecom_mod
        ws = _FakeWS(frames=[{"errcode": 0}])
        monkeypatch.setattr(wecom_mod, "_ws_connect", lambda url=None: _async_ret(ws))
        r = c.post("/api/channels/wecom/test", headers=h).json()
        assert r["ok"] and "鉴权成功" in r["hint"]
        # 订阅被拒 → 错误透传
        ws2 = _FakeWS(frames=[{"errcode": 40001, "errmsg": "bad secret"}])
        monkeypatch.setattr(wecom_mod, "_ws_connect", lambda url=None: _async_ret(ws2))
        r = c.post("/api/channels/wecom/test", headers=h).json()
        assert not r["ok"] and "40001" in r["error"]

    def test_wecom_test_online_reports_without_new_connection(self, client,
                                                              monkeypatch):
        """在线时测试不再另开连接——新订阅会踢掉在线连接（企微规则），
        而测试连接随即关闭 = 通道静默死亡（用户实际撞上）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.entrances.wecom as wecom_mod
        monkeypatch.setattr(wecom_mod.WECOM_BOT, "connected", True)
        opened = []

        async def _spy_test():
            opened.append("should-not-run")
            return {"ok": False, "error": "不应走到一次性测试"}
        monkeypatch.setattr(wecom_mod, "test_connection", _spy_test)
        r = c.post("/api/channels/wecom/test", headers=h).json()
        assert r["ok"] and "在线" in r["hint"]
        assert opened == []


# ── 出站绑定路由 ──

class TestOutbound:
    def test_broadcast_gates_on_bound_and_uses_deliver(self, client,
                                                       fake_keyring, monkeypatch):
        c, app_mod = client
        from my_jarvis.gateway.protocol import Entrance, OutboundMessage
        import my_jarvis.entrances.wecom as wecom_mod
        calls = []

        async def deliver_spy(text, session_id=""):
            calls.append((text, session_id))

        monkeypatch.setattr(wecom_mod.WECOM_BOT, "deliver", deliver_spy)
        # 未绑定：不调用
        asyncio.run(app_mod.broadcast(OutboundMessage(
            session_id="t", text="hi", entrance=Entrance.wecom)))
        assert calls == []
        # 完整绑定后：出站走 deliver（带 session_id）
        _bind()
        _fill_creds(fake_keyring)
        asyncio.run(app_mod.broadcast(OutboundMessage(
            session_id="tmp-default-wecom", text="hi2",
            entrance=Entrance.wecom)))
        assert calls == [("hi2", "tmp-default-wecom")]


# ── 对话内确认（聊天回复 → 确认队列）──

class TestInlineConfirm:
    def test_approve_word_resolves_pending(self, client):
        """聊天里回「确认」→ 批准该工作区最旧的挂起项，不再路由给 agent。"""
        c, app_mod = client
        from my_jarvis.gateway.protocol import InboundMessage, Entrance
        import my_jarvis.tools.confirmbus as confirmbus
        notified = []
        orig_notify = confirmbus.notify

        def spy(action_id, approved):
            notified.append((action_id, approved))
            orig_notify(action_id, approved)

        import my_jarvis.tools.confirmbus as cb
        cb.notify = spy
        try:
            router = app_mod.router
            # 放一条挂起的待确认项（模拟 guard() 挂起）
            from my_jarvis.gateway.protocol import RiskLevel
            aid = app_mod.store.add_pending(
                "tmp-default-wecom", Entrance.wecom, "run_shortcut",
                {"shortcut_id": "x"}, RiskLevel.write, "执行快捷指令《测试》", 10)
            # 回「确认」
            out = asyncio.run(router.handle(InboundMessage(
                entrance=Entrance.wecom, text="确认")))
            assert "已批准" in out.text, out.text
            assert "执行快捷指令《测试》" in out.text
            assert notified and notified[0][1] is True
            # 队列清空
            assert not [a for a in app_mod.store.pending_list()
                        if a["session_id"] == "tmp-default-wecom"]
        finally:
            cb.notify = orig_notify

    def test_reject_word_rejects(self, client):
        c, app_mod = client
        from my_jarvis.gateway.protocol import Entrance, InboundMessage
        router = app_mod.router
        from my_jarvis.gateway.protocol import RiskLevel
        aid = app_mod.store.add_pending(
            "tmp-default-wecom", Entrance.wecom, "run_shortcut",
            {"shortcut_id": "x"}, RiskLevel.write, "执行快捷指令", 10)
        out = asyncio.run(router.handle(InboundMessage(
            entrance=Entrance.wecom, text="取消")))
        assert "已拒绝" in out.text

    def test_no_pending_routes_to_agent(self, client):
        """无挂起项时，确认词正常路由给 agent（不当确认拦截）。"""
        c, app_mod = client
        from my_jarvis.gateway.protocol import Entrance, InboundMessage
        router = app_mod.router
        out = asyncio.run(router.handle(InboundMessage(
            entrance=Entrance.wecom, text="确认")))
        assert "agent: 确认" in out.text        # 走了 fake_run_agent

    def test_other_workspace_pending_not_matched(self, client):
        """别的 session 的挂起项不会被本工作区的确认词误触。"""
        c, app_mod = client
        from my_jarvis.gateway.protocol import Entrance, InboundMessage
        router = app_mod.router
        from my_jarvis.gateway.protocol import RiskLevel
        app_mod.store.add_pending(
            "shortcut-other", Entrance.web, "run_shortcut",
            {"shortcut_id": "x"}, RiskLevel.write, "控制台发起的", 10)
        out = asyncio.run(router.handle(InboundMessage(
            entrance=Entrance.wecom, text="确认")))
        assert "agent: 确认" in out.text        # 无本工作区挂起 → 正常路由
        assert len(app_mod.store.pending_list()) == 1  # 别人的还在

    def test_non_keyword_always_routes(self, client):
        c, app_mod = client
        from my_jarvis.gateway.protocol import Entrance, InboundMessage
        router = app_mod.router
        out = asyncio.run(router.handle(InboundMessage(
            entrance=Entrance.wecom, text="确认一下今天天气")))
        assert "agent:" in out.text            # 长句不拦截
