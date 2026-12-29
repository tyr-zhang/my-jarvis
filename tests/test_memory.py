"""记忆管理测试：存储 / 迁移 / upsert / 注入预算 / 工具 / API / 级联。"""

from __future__ import annotations

import asyncio
import importlib
import json
import time
from contextlib import contextmanager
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
    import my_jarvis.gateway.router as router_mod

    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod

    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    import my_jarvis.tools.confirmbus as confirmbus

    async def fake_wait(action_id, timeout_min):
        return False

    monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


@contextmanager
def mem_ctx(store, workspace_id=""):
    """给工具实现装一个真实 ToolContext（权限引擎不需要——记忆工具不过 guard）。"""
    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    async def send(_msg):
        return None

    ctx = ToolContext(
        entrance=Entrance.web,
        session_id="t",
        engine=PermissionEngine(PERM_YAML),
        store=store,
        send=send,
        workspace_id=workspace_id,
    )
    token = CURRENT_CTX.set(ctx)
    try:
        yield ctx
    finally:
        CURRENT_CTX.reset(token)


# ── 存储层 ──


class TestStore:
    def test_upsert_creates_then_updates(self, tmp_path):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        mid1, created = store.upsert_memory("k", "v1", created_from="agent:t")
        assert created and mid1 > 0
        mid2, created = store.upsert_memory("k", "v2", created_from="agent:t2")
        assert not created and mid2 == mid1
        row = store.get_memory(mid1)
        assert row["value"] == "v2"
        assert row["created_from"] == "agent:t"  # 首次来源保留
        assert row["updated_at"] >= row["created_at"]

    def test_scope_isolation_and_archive_replace(self, tmp_path):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        g, _ = store.upsert_memory("k", "global")
        w, _ = store.upsert_memory("k", "ws", scope="workspace", workspace_id="ws1")
        assert g != w  # 同键不同作用域共存
        store.update_memory(w, status="archived")
        w2, created = store.upsert_memory(
            "k", "new", scope="workspace", workspace_id="ws1"
        )
        assert created  # 归档的不挡路，可顶替
        assert store.list_memories(scope="workspace", workspace_id="ws1")[0]["id"] == w2

    def test_workspace_cascade_delete(self, tmp_path):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        store.create_workspace("项目", "project")
        wid = store.list_workspaces(ws_type="project")[0]["id"]
        store.upsert_memory("约定", "x", scope="workspace", workspace_id=wid)
        store.upsert_memory("全局偏好", "y")
        assert store.delete_workspace(wid)
        assert store.list_memories(scope="workspace") == []
        assert store.list_memories()[0]["key"] == "全局偏好"  # 全局不受影响

    def test_expiry_sweep_archives(self, tmp_path):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        mid, _ = store.upsert_memory("短期", "x")
        store.update_memory(mid, expires_at="2000-01-01T00:00:00")
        assert store.expire_memories() == 1
        assert store.list_memories() == []  # active 清空
        assert store.list_memories(status="archived")[0]["key"] == "短期"
        assert store.expire_memories() == 0  # 幂等

    def test_search_scopes_and_counts_hits(self, tmp_path):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        store.upsert_memory("下载目录", "~/Downloads", category="路径")
        store.upsert_memory(
            "项目约定", "先跑测试", scope="workspace", workspace_id="wsX"
        )
        rows = store.search_memories("下载", workspace_id="wsX")
        assert [r["key"] for r in rows] == ["下载目录"]
        store.memory_hits([r["id"] for r in rows])
        assert store.get_memory(rows[0]["id"])["hits"] == 1
        # 别的工作区的记忆搜不到
        assert store.search_memories("约定", workspace_id="wsY") == []


# ── 旧 memory.json 迁移 ──


class TestMigration:
    def test_json_imported_and_renamed(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths

        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        (tmp_path / "memory.json").write_text(
            json.dumps(
                {"常用下载目录": "~/Downloads", "称呼": "叫我老板"}, ensure_ascii=False
            )
        )
        import my_jarvis.gateway.store as store_mod

        importlib.reload(store_mod)
        store = store_mod.Store(tmp_path / "t.db")
        rows = store.list_memories()
        assert {r["key"] for r in rows} == {"常用下载目录", "称呼"}
        assert all(
            r["scope"] == "global" and r["created_from"] == "migrated" for r in rows
        )
        assert not (tmp_path / "memory.json").exists()
        assert (tmp_path / "memory.json.bak").exists()
        # 幂等：再来一次不会再导入（表非空 → 不改名也没得改，文件已是 .bak）
        store2 = store_mod.Store(tmp_path / "t.db")
        assert len(store2.list_memories()) == 2

    def test_empty_json_just_renamed(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths

        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        (tmp_path / "memory.json").write_text("{}")
        import my_jarvis.gateway.store as store_mod

        importlib.reload(store_mod)
        store_mod.Store(tmp_path / "t.db")
        assert (tmp_path / "memory.json.bak").exists()

    def test_broken_json_left_alone(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths

        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        (tmp_path / "memory.json").write_text("{not json")
        import my_jarvis.gateway.store as store_mod

        importlib.reload(store_mod)
        store_mod.Store(tmp_path / "t.db")
        assert (tmp_path / "memory.json").exists()  # 解析失败：原样保留


# ── 注入预算 ──


class TestPrompt:
    def _store_with(self, tmp_path, n):
        from my_jarvis.gateway.store import Store

        store = Store(tmp_path / "t.db")
        for i in range(n):
            store.upsert_memory(f"键{i}", f"值{i}")
        return store

    def test_budget_caps_and_notes_omitted(self, tmp_path):
        from my_jarvis.tools.memory import memory_prompt

        store = self._store_with(tmp_path, 105)
        prompt = memory_prompt(store=store)
        assert prompt.count("- 键") == 100  # 预算 100 条
        assert "另有 5 条记忆未注入" in prompt

    def test_pinned_first_over_budget(self, tmp_path):
        from my_jarvis.tools.memory import memory_prompt

        store = self._store_with(tmp_path, 105)
        rows = store.list_memories()
        store.update_memory(rows[104]["id"], pinned=1)  # 最老的一条置顶
        prompt = memory_prompt(store=store)
        assert "键104" in prompt  # 置顶的进了，被挤掉的是别的

    def test_workspace_scoping(self, tmp_path):
        from my_jarvis.tools.memory import memory_prompt

        store = self._store_with(tmp_path, 0)
        store.upsert_memory("全局", "g")
        store.upsert_memory("项目", "p", scope="workspace", workspace_id="ws1")
        p1 = memory_prompt(store=store, workspace_id="ws1")
        assert "全局" in p1 and "项目" in p1
        p2 = memory_prompt(store=store, workspace_id="ws2")
        assert "全局" in p2 and "项目" not in p2
        assert "[本工作区记忆]" not in p2

    def test_no_store_returns_empty(self):
        from my_jarvis.tools import memory as memory_mod

        old = memory_mod._store
        memory_mod._store = lambda: None
        try:
            assert memory_mod.memory_prompt() == ""
        finally:
            memory_mod._store = old

    def test_empty_store_placeholder(self, tmp_path):
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.memory import memory_prompt

        prompt = memory_prompt(store=Store(tmp_path / "m.db"))
        assert "长期记忆暂空" in prompt and "save_memory" in prompt


# ── 会话记忆沉淀（后台提炼）──


class TestMemoryExtraction:
    def test_sweep_extracts_saves_and_tracks_state(self, client, monkeypatch):
        import my_jarvis.tools.memory as memory_mod
        from my_jarvis.gateway import paths as _paths
        from my_jarvis.tools.memory import extract_memory_sweep

        c, app_mod = client
        store = app_mod.store
        ws = "tmp-default-web"
        old_id, _ = store.upsert_memory(
            "pref/old-theme", "亮色主题", scope="workspace", workspace_id=ws
        )
        for i in range(5):  # 新增消息数 ≥ min_new
            store.log_chat(
                ws, "user" if i % 2 == 0 else "jarvis", f"msg{i} 我喜欢简洁的输出，不要亮色主题"
            )

        captured: dict = {}

        async def fake_llm(prompt: str) -> str:
            captured["prompt"] = prompt
            return json.dumps(
                {
                    "actions": [
                        {
                            "op": "ADD",
                            "scope": "workspace",
                            "mem_type": "profile",
                            "key": "pref/output-style",
                            "value": "简洁输出",
                            "category": "偏好",
                        },
                        {"op": "DELETE", "id": old_id},
                    ]
                },
                ensure_ascii=False,
            )

        monkeypatch.setattr(memory_mod, "_consolidate_llm", fake_llm)
        import asyncio

        assert asyncio.run(extract_memory_sweep(min_new=4)) == 1
        assert "【记忆沉淀与巩固】" in captured["prompt"] and "msg0" in captured["prompt"]
        assert "pref/old-theme" in captured["prompt"]  # 已有记忆已传入用于冲突消解
        rows = store.memories_for_prompt(workspace_id=ws, limit=100)
        assert any(r["key"] == "pref/output-style" and r["mem_type"] == "profile" for r in rows)
        assert store.get_memory(old_id)["status"] == "archived"  # 冲突旧记忆已归档

        # 状态推进：无新增 → 不再处理（extractor 换成必炸版本）
        async def boom(*a, **k):
            raise AssertionError("should not run")

        monkeypatch.setattr(memory_mod, "_consolidate_llm", boom)
        import asyncio as _a

        assert _a.run(extract_memory_sweep(min_new=4)) == 0
        state = json.loads(
            (_paths.DATA_DIR / "memory_extract_state.json").read_text(encoding="utf-8")
        )
        assert ws in state

    def test_fts5_hybrid_recall_and_stratified_prompt(self, tmp_path):
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.memory import memory_prompt

        store = Store(tmp_path / "fts.db")
        store.upsert_memory("pref/lang", "回复请尽量使用简洁中文", scope="global", mem_type="profile")
        long_val = "测试环境网关部署在 8080 端口，数据库在 10.0.0.5:3306，发布前必须先执行迁移脚本。" * 5
        store.upsert_memory(
            "deploy/test-env", long_val, scope="workspace", workspace_id="ws1", mem_type="semantic"
        )
        store.upsert_memory(
            "unrelated/lunch", "周五中午吃拉面", scope="workspace", workspace_id="ws1", mem_type="episodic"
        )

        # 多词中文模糊检索：LIKE 搜不到的复合问句，FTS5 能准确召回
        hits = store.recall_memories("上次部署测试环境用的端口是多少", workspace_id="ws1")
        assert hits and hits[0]["key"] == "deploy/test-env"

        # 分层按需注入：常驻 profile + 命中 semantic（超过 200 字也不被硬截断），无关记忆不注入
        prompt = memory_prompt(workspace_id="ws1", store=store, query="查一下测试环境端口")
        assert "[用户画像与置顶记忆]" in prompt and "pref/lang" in prompt
        assert "[与当前任务相关的召回记忆]" in prompt and "deploy/test-env" in prompt
        assert "unrelated/lunch" not in prompt
        assert len(prompt) > 300 and "10.0.0.5:3306" in prompt

    def test_sliding_window_compaction_keeps_recent_items(self, tmp_path, monkeypatch):
        from my_jarvis.agent import context as ctx_mod

        class _FakeSession:
            def __init__(self, items):
                self._items = list(items)

            async def get_items(self):
                return list(self._items)

            async def clear_session(self):
                self._items.clear()

            async def add_items(self, new_items):
                self._items.extend(new_items)

        items = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"turn-{i}"}
            for i in range(10)
        ]
        sess = _FakeSession(items)

        async def fake_sum(_prompt):
            return json.dumps({"memory": [], "carry": "前序摘要内容"}, ensure_ascii=False)

        monkeypatch.setattr(ctx_mod, "_summarize_llm", fake_sum)
        res = asyncio.run(ctx_mod.compact_session(sess, keep_recent=4))
        assert res["ok"] and res["kept_recent"] == 4
        after_items = asyncio.run(sess.get_items())
        # 1 条摘要 + 最近 4 条完整保留
        assert len(after_items) == 5
        assert "前序摘要内容" in str(after_items[0])
        assert [it["content"] for it in after_items[1:]] == ["turn-6", "turn-7", "turn-8", "turn-9"]

    def test_extraction_loop_inert_under_pytest(self, client):
        import asyncio
        from my_jarvis.tools.memory import memory_extraction_loop

        assert asyncio.run(memory_extraction_loop()) is None  # gate 短路

    def test_memory_intent_regex(self):
        from my_jarvis.gateway.router import MessageRouter

        rx = MessageRouter._MEMORY_INTENT_RE
        assert rx.match("记住：我的编辑器是 VSCode")
        assert rx.match("记住我的名字叫张三")
        assert rx.match("帮我记一下下载目录在 D 盘")
        assert rx.match("remember that my editor is VSCode")
        assert not rx.match("我记住了")  # 用户确认，不是保存意图
        assert not rx.match("记住了")
        assert not rx.match("今天天气不错")


# ── agent 工具 ──


class TestTools:
    def test_save_upsert_and_scope(self, tmp_path):
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.memory import _save_memory_impl

        store = Store(tmp_path / "t.db")
        with mem_ctx(store, workspace_id="ws1"):
            assert "已记住" in asyncio.run(_save_memory_impl("k", "v"))
            assert "已更新" in asyncio.run(_save_memory_impl("k", "v2"))
            assert "已记住" in asyncio.run(
                _save_memory_impl("k", "ws 值", scope="workspace")
            )
            assert "scope 须为" in asyncio.run(_save_memory_impl("k", "x", scope="bad"))
        rows = store.list_memories()
        g = [r for r in rows if r["scope"] == "global"][0]
        assert g["value"] == "v2"
        ws = store.list_memories(scope="workspace", workspace_id="ws1")
        assert ws[0]["workspace_id"] == "ws1" and ws[0]["value"] == "ws 值"

    def test_search_reports_and_counts(self, tmp_path):
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.memory import _search_memory_impl

        store = Store(tmp_path / "t.db")
        store.upsert_memory("下载目录", "~/Downloads")
        with mem_ctx(store):
            out = asyncio.run(_search_memory_impl("下载"))
        assert "~/Downloads" in out and "1 条" in out
        assert store.list_memories()[0]["hits"] == 1
        with mem_ctx(store):
            out2 = asyncio.run(_search_memory_impl("不存在的词"))
        assert "没有相关记忆" in out2

    def test_no_ctx_rejected(self):
        from my_jarvis.tools.memory import _save_memory_impl, _search_memory_impl

        assert asyncio.run(_save_memory_impl("k", "v")) == "no gateway context"
        assert asyncio.run(_search_memory_impl("k")) == "no gateway context"


# ── API ──


class TestApi:
    def _create(self, c, h, **kw):
        body = {
            "key": "k",
            "value": "v",
            "scope": "global",
            "workspace_id": "",
            "category": "",
            "pinned": False,
            "expires_at": None,
        }
        body.update(kw)
        return c.post("/api/memories", headers=h, json=body)

    def test_crud_and_conflict(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = self._create(c, h, key="偏好", value="喜欢简洁", category="偏好")
        assert r.status_code == 200, r.text
        mid = r.json()["id"]
        # 同键冲突 → 409
        assert self._create(c, h, key="偏好", value="x").status_code == 409
        # 列表 + 过滤
        items = c.get("/api/memories?q=喜欢", headers=h).json()
        assert len(items) == 1 and items[0]["id"] == mid
        # 更新（置顶 + 改值）
        r = c.put(
            f"/api/memories/{mid}",
            headers=h,
            json={"value": "喜欢极简", "pinned": True},
        ).json()
        assert r["memory"]["pinned"] and r["memory"]["value"] == "喜欢极简"
        # 归档后同键可再建
        c.put(f"/api/memories/{mid}", headers=h, json={"status": "archived"})
        r2 = self._create(c, h, key="偏好", value="新版")
        assert r2.status_code == 200
        assert len(c.get("/api/memories", headers=h).json()) == 1
        assert len(c.get("/api/memories?status=archived", headers=h).json()) == 1
        # 硬删
        assert (
            c.delete(f"/api/memories/{r2.json()['id']}", headers=h).status_code == 200
        )
        assert c.get("/api/memories", headers=h).json() == []
        assert c.delete("/api/memories/999", headers=h).status_code == 404

    def test_workspace_scope_validation(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # scope=workspace 但没给 workspace_id
        assert self._create(c, h, scope="workspace").status_code == 400
        # 工作区不存在
        assert (
            self._create(c, h, scope="workspace", workspace_id="nope").status_code
            == 400
        )
        wid = c.post(
            "/api/workspaces", headers=h, json={"name": "记忆项目", "type": "project"}
        ).json()["workspace"]["id"]
        assert (
            self._create(
                c, h, scope="workspace", workspace_id=wid, key="约定", value="先跑测试"
            ).status_code
            == 200
        )

    def test_preview_endpoint(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        self._create(c, h, key="偏好", value="喜欢简洁")
        p = c.get("/api/memories/preview", headers=h).json()
        assert p["injected"] == 1 and p["active_total"] == 1
        assert "喜欢简洁" in p["text"] and "用户长期记忆" in p["text"]
        # 工作区维度预览：空工作区无 [本工作区记忆] 段
        p2 = c.get("/api/memories/preview?workspace_id=ws-none", headers=h).json()
        assert "[本工作区记忆]" not in p2["text"]
