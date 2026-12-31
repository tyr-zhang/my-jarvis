"""Bots（机器人）M1 测试：CRUD/级联删除、能力档工具映射、Bot 记忆隔离、路由分支。"""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod

    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod

    importlib.reload(memory_mod)
    import my_jarvis.gateway.router as router_mod

    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"echo: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


def _h(app_mod) -> dict:
    return {"X-Jarvis-Token": app_mod.TOKEN}


def _create_bot(c, h, **over) -> dict:
    body = {
        "name": "研究员",
        "title": "结论必附来源",
        "description": "你负责调研。每次交付：结论+来源。未经批准绝不改文件。",
        "greeting": "你好，我是研究员。",
        "avatar_emoji": "🔍",
        "avatar_color": "#3aa76d",
    }
    body.update(over)
    r = c.post("/api/bots", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["bot"]


class TestBotsCRUD:
    def test_create_and_workspace(self, client):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h)
        assert bot["id"].startswith("bot-")
        ws = app_mod.store.workspace(bot["id"])
        assert ws is not None and ws["type"] == "bot" and ws["bot_id"] == bot["id"]
        items = c.get("/api/bots", headers=h).json()
        assert any(b["id"] == bot["id"] for b in items)
        # 默认工作区列表不含 Bot 会话（在机器人页查看）
        ids = [w["id"] for w in c.get("/api/workspaces", headers=h).json()]
        assert bot["id"] not in ids
        ids2 = [w["id"] for w in c.get("/api/workspaces?type=bot", headers=h).json()]
        assert bot["id"] in ids2

    def test_validation(self, client):
        c, app_mod = client
        h = _h(app_mod)
        assert (
            c.post(
                "/api/bots", headers=h, json={"name": "", "description": "x"}
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/api/bots", headers=h, json={"name": "a", "description": ""}
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/api/bots",
                headers=h,
                json={"name": "a", "description": "x", "model_id": "no-such-model"},
            ).status_code
            == 400
        )
        assert (
            "模型 id 不存在"
            in c.post(
                "/api/bots",
                headers=h,
                json={"name": "a", "description": "x", "model_id": "no-such-model"},
            ).json()["detail"]
        )
        _create_bot(c, h, name="评审")
        r = c.post("/api/bots", headers=h, json={"name": "评审", "description": "x"})
        assert r.status_code == 400 and "已存在" in r.json()["detail"]

    def test_update_renames_workspace(self, client):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h)
        r = c.put(
            f"/api/bots/{bot['id']}",
            headers=h,
            json={
                "name": "研究员2号",
                "title": bot["title"],
                "description": bot["description"],
                "status": "disabled",
            },
        )
        assert r.status_code == 200, r.text
        ws = app_mod.store.workspace(bot["id"])
        assert ws["name"] == "研究员2号"
        assert app_mod.store.bot(bot["id"])["status"] == "disabled"

    def test_delete_cascades(self, client):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h)
        app_mod.store.log_chat(bot["id"], "user", "hi")
        app_mod.store.upsert_memory(
            "pref/theme", "dark", scope="bot", workspace_id=bot["id"]
        )
        r = c.delete(f"/api/bots/{bot['id']}", headers=h)
        assert r.status_code == 200
        assert app_mod.store.workspace(bot["id"]) is None
        assert app_mod.store.bot(bot["id"]) is None
        assert app_mod.store.chat_history(bot["id"]) == []
        assert app_mod.store.memories_for_bot(bot["id"]) == []

    def test_templates(self, client):
        c, app_mod = client
        data = c.get("/api/bots/templates", headers=_h(app_mod)).json()
        tpls = data["items"]
        assert len(tpls) == 290
        assert all({"name", "description", "id", "group"} <= set(t) for t in tpls)
        assert all("capabilities" not in t for t in tpls)
        assert all(len(t["description"]) <= 180 for t in tpls)  # 列表只给摘要
        assert len(data["divisions"]) == 19  # 18 个上游分组 + 预置岗位
        assert data["source"]["license"] == "MIT"
        detail = c.get(
            "/api/bots/templates/" + tpls[0]["id"], headers=_h(app_mod)
        ).json()
        assert len(detail["description"]) > 200 and detail["greeting"]
        assert c.get("/api/bots/templates/nope", headers=_h(app_mod)).status_code == 404


class TestRunnerAssembly:
    def test_instructions_composition(self):
        from my_jarvis.bots.runner import bot_instructions

        bot = {"name": "研究员", "title": "调研", "description": "负责调研"}
        s = bot_instructions(
            bot, memory_section="[mem]", extra_instructions="[群聊守则]"
        )
        assert "负责调研" in s and "研究员" in s
        assert "[安全边界]" in s and "[mem]" in s and "[群聊守则]" in s

    def test_tools_memory_only(self):
        from my_jarvis.bots.runner import assemble_tools

        tools = assemble_tools()
        assert [t.name for t in tools] == ["save_memory", "search_memory"]
        tools2 = assemble_tools([FakeTool()])
        assert [t.name for t in tools2] == [
            "save_memory",
            "search_memory",
            "send_to_bot",
        ]

    def test_run_bot_end_to_end(self, client, monkeypatch):
        """真实 run_bot 链路（Runner.run 打桩）：工具集、轮数、回复与记忆上下文注入。"""
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h)
        from types import SimpleNamespace

        import agents as agents_mod

        seen: dict = {}

        async def fake_run(agent, text, session=None, max_turns=None, run_config=None):
            seen["tools"] = [t.name for t in agent.tools]
            seen["turns"] = max_turns
            seen["instructions"] = agent.instructions
            return SimpleNamespace(final_output="ok", usage=None)

        monkeypatch.setattr(agents_mod.Runner, "run", fake_run)
        r = c.post(f"/api/bots/{bot['id']}/chat", headers=h, json={"text": "你好"})
        assert r.status_code == 200, r.text
        assert r.json()["reply"] == "ok"
        assert seen["tools"] == ["save_memory", "search_memory"]
        assert seen["turns"] == 6
        # lang 默认可能为 en——安全附录中英双标记兼容
        assert "研究员" in seen["instructions"]
        assert (
            "[安全边界]" in seen["instructions"]
            or "[Safety boundaries]" in seen["instructions"]
        )


class FakeTool:
    name = "send_to_bot"


class TestRouterBotBranch:
    def test_bot_chat_dispatch(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h, capabilities="chat")
        seen: dict = {}

        async def fake_run_bot(text, bot=None, session=None):
            seen["text"] = text
            seen["bot_id"] = bot["id"]
            return f"[{bot['name']}] 收到: {text}"

        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        r = c.post(f"/api/bots/{bot['id']}/chat", headers=h, json={"text": "你好"})
        assert r.status_code == 200, r.text
        assert r.json()["reply"] == "[研究员] 收到: 你好"
        assert seen["bot_id"] == bot["id"]
        hist = app_mod.store.chat_history(bot["id"])
        assert [m["role"] for m in hist] == ["user", "jarvis"]
        assert app_mod.store.bot(bot["id"])["last_active_at"]

    def test_memory_intent_uses_bot_directive(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h, capabilities="chat")
        seen: dict = {}

        async def fake_run_bot(text, **kw):
            seen["text"] = text
            return "ok"

        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        r = c.post(
            f"/api/bots/{bot['id']}/chat",
            headers=h,
            json={"text": "记住我喜欢深色主题"},
        )
        assert r.status_code == 200
        assert "【用户要求把这条信息写入长期记忆】" in seen["text"]
        assert "本机器人专属记忆" in seen["text"]

    def test_disabled_bot_replies_notice(self, client):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h, status="disabled")
        r = c.post(f"/api/bots/{bot['id']}/chat", headers=h, json={"text": "hi"})
        assert r.status_code == 200
        assert "已停用" in r.json()["reply"]


class TestBotMemoryScope:
    def test_scope_isolation(self, client):
        c, app_mod = client
        store = app_mod.store
        bot = _create_bot(c, _h(app_mod))
        other = _create_bot(c, _h(app_mod), name="评审")
        store.upsert_memory("pref/theme", "dark", scope="bot", workspace_id=bot["id"])
        store.upsert_memory("pref/lang", "zh", scope="global")
        mine = store.memories_for_bot(bot["id"])
        assert [m["key"] for m in mine] == ["pref/theme"]
        assert store.search_bot_memories(bot["id"], "theme")
        assert not store.search_bot_memories(other["id"], "theme")
        # 主链路提示词注入不含 Bot 记忆（Bot 记忆只进 bot_memory_prompt）
        rows = store.memories_for_prompt(workspace_id="tmp-default-web")
        assert all(r["scope"] != "bot" for r in rows)


# ── M2：群聊（bot_group + host 调度）──


def _create_group(c, h, bot_ids, name="辩论群", **over):
    body = {"name": name, "bot_ids": bot_ids}
    body.update(over)
    r = c.post("/api/bot-groups", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["group"]


class TestHostPure:
    def test_parse_mentions(self):
        from my_jarvis.bots.host import parse_mentions

        members = [
            {"id": "a", "name": "研究员"},
            {"id": "b", "name": "研究员2号"},
            {"id": "c", "name": "评审"},
        ]
        assert [m["id"] for m in parse_mentions("@评审 @研究员", members)] == ["c", "a"]
        # 长名优先：@研究员2号 不被 @研究员 截胡
        assert [m["id"] for m in parse_mentions("请教 @研究员2号", members)] == ["b"]
        assert parse_mentions("没有点名", members) == []
        assert [m["id"] for m in parse_mentions("@研究员 @研究员", members)] == ["a"]

    def test_extract_json(self):
        from my_jarvis.bots.host import _extract_json

        assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}
        assert _extract_json('前置说明 {"speakers": [], "stop": true} 后缀') == {
            "speakers": [],
            "stop": True,
        }
        assert _extract_json("不是 JSON") == {}
        assert _extract_json('{"bad": [}') == {}

    def test_render_history(self):
        from my_jarvis.bots.host import render_history

        rows = [
            {"role": "user", "text": "开始讨论"},
            {"role": "bot:a", "text": "我的观点"},
            {"role": "jarvis", "text": "系统消息"},
        ]
        out = render_history(rows, {"a": {"name": "研究员"}})
        assert "[用户] 开始讨论" in out
        assert "[Bot 研究员] 我的观点" in out
        assert "[系统] 系统消息" in out


class TestGroupAPI:
    def test_group_crud_and_validation(self, client):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        b3 = _create_bot(c, h, name="幕僚长")
        g = _create_group(c, h, [b1["id"], b2["id"], b3["id"]], name="产品辩论")
        assert g["id"].startswith("bgrp-")
        assert [m["id"] for m in g["members"]] == [b1["id"], b2["id"], b3["id"]]
        assert g["auto_relay"] and g["max_rounds"] == 6
        # 默认工作区列表不含群聊；bot_group 类型可查
        ids = [w["id"] for w in c.get("/api/workspaces", headers=h).json()]
        assert g["id"] not in ids
        ids2 = [
            w["id"] for w in c.get("/api/workspaces?type=bot_group", headers=h).json()
        ]
        assert g["id"] in ids2
        # 校验：成员不足/不存在/重复去重
        assert (
            c.post(
                "/api/bot-groups", headers=h, json={"name": "x", "bot_ids": [b1["id"]]}
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/api/bot-groups",
                headers=h,
                json={"name": "x", "bot_ids": [b1["id"], "bot-nope"]},
            ).status_code
            == 400
        )
        r = c.post(
            "/api/bot-groups",
            headers=h,
            json={"name": "x", "bot_ids": [b1["id"], b1["id"], b2["id"]]},
        )
        assert r.status_code == 200 and len(r.json()["group"]["members"]) == 2
        # PUT：改名/接力/轮次（>10 收敛到 10）
        r = c.put(
            f"/api/bot-groups/{g['id']}",
            headers=h,
            json={"name": "新群名", "auto_relay": False, "max_rounds": 99},
        )
        assert r.status_code == 200
        g2 = r.json()["group"]
        assert (
            g2["name"] == "新群名" and not g2["auto_relay"] and g2["max_rounds"] == 10
        )
        # DELETE
        assert c.delete(f"/api/bot-groups/{g['id']}", headers=h).status_code == 200
        assert app_mod.store.workspace(g["id"]) is None

    def test_group_chat_http(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])

        calls: list = []

        async def fake_run_bot(
            text,
            bot=None,
            session=None,
            lang_code=None,
            extra_instructions="",
            extra_tools=None,
        ):
            calls.append(
                {
                    "bot": bot["name"],
                    "text": text,
                    "extra": extra_instructions,
                    "session": session,
                    "tools": extra_tools,
                }
            )
            return f"[{bot['name']}] 回复"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return {"speakers": [], "stop": True, "reason": ""}
            return {"speakers": [b1["id"]], "stop": False, "reason": ""}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        r = c.post(
            f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "开始讨论"}
        )
        assert r.status_code == 200, r.text
        assert r.json()["reply"] == "[研究员] 回复"
        assert [m["role"] for m in app_mod.store.chat_history(g["id"])] == [
            "user",
            f"bot:{b1['id']}",
        ]
        # 注入格式：群聊上下文 + 守则 + 非持久会话 + send_to_bot 工具（lang 默认可能为 en，双标记兼容）
        assert "【群聊】" in calls[0]["text"] and "开始讨论" in calls[0]["text"]
        assert (
            "[群聊守则]" in calls[0]["extra"]
            or "[Group-chat rules]" in calls[0]["extra"]
        )
        assert calls[0]["session"] is None
        assert calls[0]["tools"] and calls[0]["tools"][0].name == "send_to_bot"


class TestDispatch:
    def test_mention_and_relay_rounds(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        b3 = _create_bot(c, h, name="幕僚长")
        g = _create_group(c, h, [b1["id"], b2["id"], b3["id"]])

        async def fake_run_bot(text, bot=None, **kw):
            return f"[{bot['name']}] 说完了"

        nexts = [{"speakers": [b3["id"]], "stop": False, "reason": ""}]

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return nexts.pop(0) if nexts else {"speakers": [], "stop": True}
            return {"speakers": [b1["id"], b2["id"]], "stop": False, "reason": ""}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        r = c.post(
            f"/api/bot-groups/{g['id']}/chat",
            headers=h,
            json={"text": "辩论：AI 会让人变懒吗"},
        )
        assert r.status_code == 200
        roles = [m["role"] for m in app_mod.store.chat_history(g["id"])]
        assert roles == [
            "user",
            f"bot:{b1['id']}",
            f"bot:{b2['id']}",
            f"bot:{b3['id']}",
        ]

    def test_round_cap(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])
        c.put(f"/api/bot-groups/{g['id']}", headers=h, json={"max_rounds": 3})

        async def fake_run_bot(text, bot=None, **kw):
            return "reply"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return {"speakers": [b2["id"]], "stop": False, "reason": ""}
            return {"speakers": [b1["id"]], "stop": False, "reason": ""}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        r = c.post(f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "go"})
        assert r.status_code == 200
        roles = [m["role"] for m in app_mod.store.chat_history(g["id"])]
        assert len(roles) == 4  # user + 3（封顶）

    def test_muted_and_relay_off(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        # 关自动接力：未点名 → 不发言、decider 不被调用
        g = _create_group(c, h, [b1["id"], b2["id"]], auto_relay=False)

        called = {"decider": 0, "runner": 0}

        async def fake_run_bot(text, bot=None, **kw):
            called["runner"] += 1
            return "reply"

        async def fake_decide(*a, **kw):
            called["decider"] += 1
            return {"speakers": [], "stop": False}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        r = c.post(f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "hi"})
        assert r.status_code == 200 and r.json()["reply"] == ""
        assert called == {"decider": 0, "runner": 0}
        # 禁言：点名被禁言的 Bot → 不发言
        c.put(
            f"/api/bot-groups/{g['id']}",
            headers=h,
            json={"auto_relay": True, "muted": [b1["id"]]},
        )
        r = c.post(
            f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "@研究员 说说"}
        )
        assert r.status_code == 200 and r.json()["reply"] == ""
        assert called["runner"] == 0

    def test_broadcast_sender_identity(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])

        async def fake_run_bot(text, bot=None, **kw):
            return "ok"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return {"speakers": [], "stop": True, "reason": ""}
            return {"speakers": [b1["id"]], "stop": False, "reason": ""}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod
        from my_jarvis.gateway.protocol import Entrance

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)

        sent: list = []

        async def fake_send(o):
            sent.append(o)

        ws = app_mod.store.workspace(g["id"])

        async def run():
            from my_jarvis.bots.host import dispatch_group

            await dispatch_group(
                "@研究员 开始",
                ws,
                store=app_mod.store,
                send=fake_send,
                entrance=Entrance.web,
                lang_code="zh-CN",
            )

        import asyncio

        asyncio.get_event_loop_policy().new_event_loop().run_until_complete(run())
        assert sent and sent[0].sender == {
            "kind": "bot",
            "id": b1["id"],
            "name": "研究员",
        }
        assert sent[0].session_id == g["id"]

    def test_avatar_upload(self, client):
        c, app_mod = client
        h = _h(app_mod)
        bot = _create_bot(c, h)
        from my_jarvis.gateway.paths import DATA_DIR

        # 非法扩展名
        r = c.post(
            f"/api/bots/{bot['id']}/avatar",
            headers=h,
            files={"file": ("x.exe", b"MZ", "application/x-msdownload")},
        )
        assert r.status_code == 400
        # 合法上传 → GET 带查询 token 可读
        r = c.post(
            f"/api/bots/{bot['id']}/avatar",
            headers=h,
            files={"file": ("a.png", b"\x89PNG fake", "image/png")},
        )
        assert r.status_code == 200, r.text
        rel = r.json()["avatar_image"]
        assert rel.startswith("bots/avatars/")
        assert (DATA_DIR / rel).read_bytes() == b"\x89PNG fake"
        assert app_mod.store.bot(bot["id"])["avatar_image"] == rel
        r = c.get(f"/api/bots/{bot['id']}/avatar", params={"token": app_mod.TOKEN})
        assert r.status_code == 200 and r.content == b"\x89PNG fake"
        # 无 token → 401
        assert c.get(f"/api/bots/{bot['id']}/avatar").status_code == 401
        # 删除 Bot → 头像文件级联清理
        r = c.delete(f"/api/bots/{bot['id']}", headers=h)
        assert r.status_code == 200
        assert not (DATA_DIR / rel).exists()
        assert app_mod.store.bot(bot["id"]) is None


# ── M3：send_to_bot / 幕僚长 / 预算 / 导出导入 ──


def _put_bot(c, h, bot, **over) -> dict:
    body = {
        "name": bot["name"],
        "title": bot.get("title", ""),
        "description": bot["description"],
        "capabilities": bot.get("capabilities", "chat"),
    }
    body.update(over)
    r = c.put(f"/api/bots/{bot['id']}", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["bot"]


class TestSendToBot:
    def test_queue_validate_and_drain(self, client):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])

        import asyncio

        from my_jarvis.bots.host import (
            _QUEUE,
            CURRENT_GROUP,
            _drain_inbox,
            _send_to_bot_impl,
        )
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id=g["id"],
            engine=None,
            store=app_mod.store,
            send=None,
        )
        ctoken = CURRENT_CTX.set(ctx)
        gtoken = CURRENT_GROUP.set(
            {
                "group_id": g["id"],
                "sender_bot_id": b1["id"],
                "sender_name": "研究员",
                "member_ids": [b1["id"], b2["id"]],
            }
        )
        loop = asyncio.new_event_loop()
        try:
            res = loop.run_until_complete(_send_to_bot_impl(b2["id"], "私下同步一下"))
            assert "已投递" in res and "评审" in res
            assert "自己" in loop.run_until_complete(_send_to_bot_impl(b1["id"], "x"))
            assert "不在本群" in loop.run_until_complete(
                _send_to_bot_impl("bot-nope", "x")
            )
            inbox = _drain_inbox(g["id"], b2["id"])
            assert inbox.startswith("【成员私信") and "研究员" in inbox
            assert "私下同步一下" in inbox
            assert _drain_inbox(g["id"], b2["id"]) == ""
        finally:
            loop.close()
            CURRENT_CTX.reset(ctoken)
            CURRENT_GROUP.reset(gtoken)
            _QUEUE.clear()

    def test_injects_on_next_speak(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        host_mod._QUEUE[(g["id"], b2["id"])] = [
            {"from": b1["id"], "from_name": "研究员", "text": "私下说：材料齐了"}
        ]
        captured: dict = {}

        async def fake_run_bot(text, bot=None, **kw):
            captured["text"] = text
            captured["bot"] = bot["id"]
            return "ok"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return {"speakers": [], "stop": True, "reason": ""}
            return {"speakers": [b2["id"]], "stop": False, "reason": ""}

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        r = c.post(f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "继续"})
        assert r.status_code == 200, r.text
        assert captured["bot"] == b2["id"]
        assert (
            "【成员私信" in captured["text"] and "私下说：材料齐了" in captured["text"]
        )
        assert "【群聊】" in captured["text"]
        # 已消费，不重复注入
        assert (g["id"], b2["id"]) not in host_mod._QUEUE
        host_mod._QUEUE.clear()


class TestPrimary:
    def test_unique_primary_api(self, client):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        got = _put_bot(c, h, b1, is_primary=True)
        assert got["is_primary"] == 1
        got2 = _put_bot(c, h, b2, is_primary=True)
        assert got2["is_primary"] == 1
        assert app_mod.store.bot(b1["id"])["is_primary"] == 0  # 唯一性：前者被清
        assert app_mod.store.bot(b2["id"])["is_primary"] == 1
        got3 = _put_bot(c, h, b2, is_primary=False)
        assert got3["is_primary"] == 0

    def test_fallback_and_explicit_stop(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        _put_bot(c, h, b1, is_primary=True)
        g = _create_group(c, h, [b1["id"], b2["id"]])

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        state: dict = {"decision": None, "calls": []}

        async def fake_run_bot(text, bot=None, **kw):
            state["calls"].append(bot["id"])
            return "ok"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            return state["decision"]

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)
        # 决策失败（ok=False）→ 幕僚长兜底发言
        state["decision"] = {"ok": False, "speakers": [], "stop": False}
        r = c.post(f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "hi"})
        assert r.status_code == 200
        assert state["calls"] == [b1["id"]]
        # 决策明确 stop → 保持静默，不唤醒幕僚长
        state["calls"].clear()
        state["decision"] = {"ok": True, "speakers": [], "stop": True}
        r = c.post(f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "hi"})
        assert r.status_code == 200 and r.json()["reply"] == ""
        assert state["calls"] == []


class TestExportImport:
    def test_roundtrip(self, client):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        _create_bot(c, h, name="评审")
        _put_bot(c, h, b1, is_primary=True)
        r = c.get("/api/bots/export", headers=h)
        assert r.status_code == 200
        data = r.json()
        assert data["format"] == "jarvis-bots-export" and data["version"] == 1
        assert len(data["bots"]) == 2
        exported = {b["name"]: b for b in data["bots"]}
        assert exported["研究员"]["is_primary"] == 1
        assert "id" not in exported["研究员"] and "created_at" not in exported["研究员"]
        # 同名 skip：全部跳过
        r2 = c.post(
            "/api/bots/import", headers=h, json={"bots": data["bots"], "mode": "skip"}
        )
        assert r2.json()["skipped"] == 2 and r2.json()["created"] == 0
        # overwrite：同名覆盖
        changed = [
            dict(b, description="改过的人设") if b["name"] == "研究员" else b
            for b in data["bots"]
        ]
        r3 = c.post(
            "/api/bots/import", headers=h, json={"bots": changed, "mode": "overwrite"}
        )
        assert r3.json()["updated"] == 2
        assert app_mod.store.bot(b1["id"])["description"] == "改过的人设"
        # 新名 → 新建；非法条目进 errors；非法 mode 400
        r4 = c.post(
            "/api/bots/import",
            headers=h,
            json={
                "bots": [
                    {"name": "新人", "description": "d"},
                    {"name": "", "description": ""},
                ],
                "mode": "skip",
            },
        )
        assert r4.json()["created"] == 1 and len(r4.json()["errors"]) == 1
        assert (
            c.post(
                "/api/bots/import", headers=h, json={"bots": [], "mode": "bad"}
            ).status_code
            == 400
        )


class TestScheduleKind:
    def test_bot_group_schedule_dispatch(self, client, monkeypatch):
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        spoke: list = []

        async def fake_run_bot(text, bot=None, **kw):
            spoke.append(bot["id"])
            return f"[{bot['name']}] 早报已读"

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            if next_turn:
                return {"speakers": [], "stop": True, "reason": ""}
            return {"speakers": [b1["id"]], "stop": False, "reason": ""}

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)

        sched = app_mod.scheduler
        sid = sched.add(
            "0 8 * * *",
            "bot_group",
            {"group_id": g["id"], "message": "早报时间"},
            "web",
            name="群聊早报",
        )
        # 不存在的群 → failed
        sid2 = sched.add(
            "0 9 * * *", "bot_group", {"group_id": "bgrp-nope", "message": "x"}, "web"
        )
        import asyncio

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(sched._fire(sid2))
            loop.run_until_complete(sched._fire(sid))
        finally:
            loop.close()
        assert spoke == [b1["id"]]
        roles = [m["role"] for m in app_mod.store.chat_history(g["id"])]
        assert roles[0] == "user" and roles[1] == f"bot:{b1['id']}"
        runs = sched.router.store.list_schedule_runs(sid)
        assert runs and runs[0]["status"] == "ok"
        runs2 = sched.router.store.list_schedule_runs(sid2)
        assert runs2 and runs2[0]["status"] == "failed"


class TestEmptyGroupFeedback:
    def test_no_active_members_replies_hint(self, client):
        """群成员全部停用：发消息能得到可见提示，而不是静默无回复。"""
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h)
        b2 = _create_bot(c, h, name="评审")
        g = _create_group(c, h, [b1["id"], b2["id"]])
        c.put(
            f"/api/bots/{b1['id']}",
            headers=h,
            json={
                "name": b1["name"],
                "title": b1["title"],
                "description": b1["description"],
                "status": "disabled",
            },
        )
        c.put(
            f"/api/bots/{b2['id']}",
            headers=h,
            json={
                "name": b2["name"],
                "title": b2["title"],
                "description": b2["description"],
                "status": "disabled",
            },
        )
        r = c.post(
            f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "有人在吗"}
        )
        assert r.status_code == 200
        reply = r.json()["reply"]
        assert ("可发言的成员" in reply) or ("No active members" in reply)
        # 提示已落群聊记录
        roles = [m["role"] for m in app_mod.store.chat_history(g["id"])]
        assert roles == ["user", "jarvis"]


class TestGroupRelayOptimizations:
    def test_bot_to_bot_mention_relay_and_name_resolution(self, client, monkeypatch):
        """Bot 发言中 @另一位成员 自动接力；decider 返回成员名也能容错解析为 bot_id。"""
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h, name="架构师")
        b2 = _create_bot(c, h, name="测试专家")
        b3 = _create_bot(c, h, name="产品经理")
        g = _create_group(c, h, [b1["id"], b2["id"], b3["id"]], name="技术评审")

        spoken: list[str] = []

        async def fake_run_bot(text, bot=None, **kw):
            spoken.append(bot["id"])
            if bot["id"] == b1["id"]:
                return "方案已出，@测试专家 请补充风险点。"
            if bot["id"] == b2["id"]:
                return "已确认 3 个边界风险。"
            return "产品侧已对齐。"

        decider_calls: list[dict] = []

        async def fake_decide(
            user_text,
            briefs,
            history,
            known_ids,
            lang_code="zh-CN",
            last_speaker="",
            next_turn=False,
        ):
            decider_calls.append({"next_turn": next_turn, "history": history})
            if not next_turn:
                # 模拟轻量模型返回带 @ 的成员名而非 bot_id
                return {
                    "ok": True,
                    "speakers": ["@架构师"],
                    "stop": False,
                    "reason": "",
                }
            # b1 -> @测试专家 后，再由 decider 用成员名接力给 产品经理
            if len(decider_calls) == 2:
                return {
                    "ok": True,
                    "speakers": ["产品经理"],
                    "stop": False,
                    "reason": "",
                }
            return {"ok": True, "speakers": [], "stop": True, "reason": "converged"}

        import my_jarvis.bots.host as host_mod
        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)
        monkeypatch.setattr(host_mod, "decide_speakers", fake_decide)

        r = c.post(
            f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "评审上线方案"}
        )
        assert r.status_code == 200, r.text
        assert spoken == [b1["id"], b2["id"], b3["id"]]
        # 验证 next_turn 注入了本轮进度
        assert any(
            "本轮讨论进度" in call["history"]
            for call in decider_calls
            if call["next_turn"]
        )

    def test_roundtable_and_mention_only_modes(self, client, monkeypatch):
        """圆桌模式：全员依次表态 + 幕僚长总结；仅点名模式：不主动接力。"""
        c, app_mod = client
        h = _h(app_mod)
        b1 = _create_bot(c, h, name="幕僚长")
        app_mod.store.update_bot(b1["id"], is_primary=1)
        b2 = _create_bot(c, h, name="研发")
        b3 = _create_bot(c, h, name="设计")
        g = _create_group(c, h, [b1["id"], b2["id"], b3["id"]], name="圆桌群")

        r_put = c.put(
            f"/api/bot-groups/{g['id']}",
            headers=h,
            json={"discussion_mode": "roundtable", "max_rounds": 6},
        )
        assert r_put.status_code == 200
        assert r_put.json()["group"]["discussion_mode"] == "roundtable"

        spoken: list[str] = []

        async def fake_run_bot(text, bot=None, **kw):
            spoken.append(bot["id"])
            return f"[{bot['name']}] 观点"

        import my_jarvis.bots.runner as runner_mod

        monkeypatch.setattr(runner_mod, "run_bot", fake_run_bot)

        r = c.post(
            f"/api/bot-groups/{g['id']}/chat",
            headers=h,
            json={"text": "讨论 Q3 路线图"},
        )
        assert r.status_code == 200, r.text
        # 幕僚长 -> 研发 -> 设计 -> 幕僚长总结
        assert spoken == [b1["id"], b2["id"], b3["id"], b1["id"]]

        # 切换到 mention_only 模式：无点名不发言
        spoken.clear()
        r_m = c.put(
            f"/api/bot-groups/{g['id']}",
            headers=h,
            json={"discussion_mode": "mention_only"},
        )
        assert r_m.status_code == 200
        r2 = c.post(
            f"/api/bot-groups/{g['id']}/chat", headers=h, json={"text": "随便聊聊"}
        )
        assert r2.status_code == 200 and r2.json()["reply"] == ""
        assert spoken == []
