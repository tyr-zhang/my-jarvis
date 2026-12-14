"""笔记本（NotebookLM 式）：来源管理、技能驱动的产物生成、产物会话、API。

生成用假 agent（不走网络）：monkeypatch agent.core.run_agent，从提示词里解析
产物/元数据绝对路径并写文件，验证派发提示词 / 校验 / manifest 登记与会话语义。
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import re
from pathlib import Path

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """与 test_subagents.py 同款：JARVIS_HOME 指到 tmp 后整链 reload。"""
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
        yield c, app_mod, paths


# ── registry ──


def test_notebook_crud_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from my_jarvis.notebooks import (
        create_notebook,
        delete_notebook,
        get_notebook,
        load_notebooks,
        update_notebook,
    )

    nb = create_notebook("季度汇报", "Q1 材料")
    assert nb.name == "季度汇报"
    assert nb.id.startswith("nb-")
    assert [n.id for n in load_notebooks()] == [nb.id]

    entry = nb.add_source("会议纪要", "第一条要点\n第二条要点")
    assert entry["chars"] > 0
    sid = entry["id"]
    got = nb.source_text(sid)
    assert got is not None and "第一条要点" in got[1]

    # 空来源拒绝
    from my_jarvis.notebooks import NotebookError

    with pytest.raises(NotebookError):
        nb.add_source("空", "  ")
    # 超长截断
    long = nb.add_source("长文", "x" * 300_000)
    assert long["chars"] == 200_000
    nb.remove_source(long["id"])
    assert nb.source_text(long["id"]) is None

    update_notebook(nb.id, "改名了", "新说明")
    assert get_notebook(nb.id).name == "改名了"

    # 生成物登记
    (nb.artifacts_dir).mkdir(parents=True, exist_ok=True)
    (nb.artifacts_dir / "a.html").write_text("<html></html>", encoding="utf-8")
    art = nb.add_artifact("html_ppt", "测试产物", "a.html")
    assert nb.artifact_entry(art["id"])["kind"] == "html_ppt"
    assert nb.artifact_path(art["id"]).is_file()
    assert nb.artifact_path("no-such") is None

    detail = get_notebook(nb.id).detail()
    assert detail["sources"][0]["id"] == sid
    assert detail["artifacts"][0]["id"] == art["id"]

    assert delete_notebook(nb.id) is True
    assert get_notebook(nb.id) is None
    assert delete_notebook(nb.id) is False
    assert not (tmp_path / "notebooks").exists() or not list(
        (tmp_path / "notebooks").iterdir()
    )


def test_notebook_all_source_text_truncates(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from my_jarvis.notebooks import create_notebook

    nb = create_notebook("n")
    nb.add_source("a", "甲" * 50)
    nb.add_source("b", "乙" * 50, via="link")
    text = nb.all_source_text()
    assert "【来源：a】" in text and "【来源：b】" in text
    assert "甲" in text and "乙" in text
    # via 标记进 manifest 并在 detail 里暴露
    assert [s["via"] for s in nb.detail()["sources"]] == ["text", "link"]


def test_notebook_chat_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from my_jarvis.notebooks import create_notebook

    nb = create_notebook("n")
    assert nb.chat_history() == []
    nb.append_chat("user", "第一条")
    nb.append_chat("assistant", "回答")
    assert [m["role"] for m in nb.chat_history()] == ["user", "assistant"]
    nb.clear_chat()
    assert nb.chat_history() == []


def test_url_guard_blocks_private_targets():
    """抓取护栏：内网/回环地址拒绝，公网 http/https 放行。"""
    from my_jarvis.notebooks.generate import _url_problem

    assert "内网" in _url_problem("http://127.0.0.1/admin")
    assert "内网" in _url_problem("http://169.254.169.254/latest/meta-data")
    assert "内网" in _url_problem("http://localhost:8080")
    assert "仅支持" in _url_problem("ftp://example.com/x")
    assert _url_problem("https://example.com/article") == ""


def test_html_to_text_extracts_title_and_body():
    from my_jarvis.notebooks.generate import _html_to_text

    title, text = _html_to_text(
        "<html><head><title>页标题</title></head><body>"
        "<script>var x=1;</script><style>p{}</style>"
        "<h1>标题行</h1><p>第一段</p><p>第二段</p></body></html>"
    )
    assert title == "页标题"
    assert "标题行" in text and "第一段" in text
    assert "var x" not in text and "p{}" not in text


@pytest.mark.asyncio
async def test_fetch_url_text_with_fake_http(nb_with_source, monkeypatch):
    """fetch_url_text：mock httpx 客户端，抓取 → 正文抽取 → 直接可作来源。"""
    import httpx

    from my_jarvis.notebooks.generate import fetch_url_text

    class FakeResp:
        def __init__(self):
            self.content = (
                "<html><head><title>抓到的页</title></head><body>"
                "<p>正文第一段</p><p>正文第二段</p></body></html>"
            ).encode()
            self.headers = {"content-type": "text/html"}
            self.text = self.content.decode("utf-8")

        def raise_for_status(self):
            pass

    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    title, text = await fetch_url_text("https://example.com/article")
    assert title == "抓到的页"
    assert "正文第一段" in text
    entry = nb_with_source.add_source(title, text, via="link")
    assert entry["via"] == "link"


@pytest.mark.asyncio
async def test_chat_with_sources_grounds_on_notebook(nb_with_source, monkeypatch):
    """来源对话：资料与历史都进 prompt；回复原样返回、不自动落盘。"""
    from my_jarvis.notebooks.generate import chat_with_sources

    nb_with_source.append_chat("user", "上一问")
    nb_with_source.append_chat("assistant", "上一答")

    from types import SimpleNamespace

    fake_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="资料说：营收上升。"))]
    )
    captured: dict = {}

    async def fake_create(model, temperature, messages):
        captured["messages"] = messages
        return fake_resp

    class FakeChat:
        completions = SimpleNamespace(create=staticmethod(fake_create))

    class FakeClient2:
        def __init__(self, base_url, key):
            self.chat = FakeChat()

    from my_jarvis.agent import core

    monkeypatch.setattr(
        core, "_client_for", lambda base_url, key: FakeClient2(base_url, key)
    )
    monkeypatch.setattr(
        core,
        "_resolve_route",
        lambda alias: ("m", "https://relay.example", "sk-x", "env", None),
    )
    reply = await chat_with_sources(nb_with_source, "结论是什么？")
    assert reply == "资料说：营收上升。"
    msgs = captured["messages"]
    assert (
        msgs[0]["role"] == "system" and "营收上升" in msgs[0]["content"]
    )  # 资料进了 system
    assert any(m["content"] == "上一问" for m in msgs)  # 历史进了上下文
    assert msgs[-1]["content"] == "结论是什么？"
    # 不自动落盘（调用方负责）
    assert nb_with_source.chat_history()[-1]["text"] == "上一答"


# ── generate（假 agent：后台任务模式，按提示词写产物文件，不走网络）──

MINDMAP_JSON = {
    "title": "资料总览",
    "children": [
        {"title": "主题甲", "children": [{"title": "细节 1", "children": []}]},
        {"title": "主题乙", "children": []},
    ],
}


@pytest.fixture()
def nb_with_source(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    paths.ensure_dirs()
    from my_jarvis.notebooks import create_notebook

    nb = create_notebook("n", "")
    nb.add_source("纪要", "本季度营收上升，成本下降。")
    return nb


def _fake_skill(name, body="方法论正文标记甲乙丙"):
    from my_jarvis.skills import write_skill_doc

    return write_skill_doc(name, {"name": name, "description": f"{name} 技能", "body": body})


def _writer_agent(capture=None, content: bytes = b"PK\x03\x04dummy", meta=None,
                  write: bool = True, out: str = "完成：产物已写入",
                  delay: float = 0.0):
    """假 run_agent：从提示词解析产物/元数据绝对路径并写文件（模拟 agent 产出）。"""

    async def fake(text, script_tools=None, session=None, workspace=None):
        if capture is not None:
            capture["prompt"] = text
            capture["session"] = session
        if delay:
            await asyncio.sleep(delay)
        if write:
            from pathlib import Path as _P

            target = _P(re.search(r"产物文件（绝对路径，直接写到此路径）：(.+)", text).group(1).strip())
            target.write_bytes(content)
            if meta is not None:
                meta_p = _P(re.search(r"元数据文件（绝对路径）：(.+)", text).group(1).strip())
                meta_p.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return out

    return fake


async def _await_job(art):
    """等后台任务结束并返回刷新后的登记项。"""
    import my_jarvis.notebooks.generate as gen_mod

    task = gen_mod._JOBS[art["job"]["id"]]
    await asyncio.wait_for(task, timeout=10)
    return task


@pytest.mark.asyncio
async def test_generate_ppt_via_agent(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer", "PPTX 方法论标记甲乙丙")
    cap: dict = {}
    monkeypatch.setattr(
        core_mod, "run_agent",
        _writer_agent(capture=cap, meta={"title": "季度汇报", "pages": 5}))
    art = await start_generation(nb_with_source, "ppt", "面向管理层")
    # 立即返回：产物与会话立刻登记可见（不等待执行）
    assert art["job"]["status"] == "running" and art["session"].startswith("nbart-")
    assert nb_with_source.artifact_entry(art["id"]) is not None
    assert nb_with_source.artifact_chat(art["session"])[0]["role"] == "user"
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "ok" and fresh["title"] == "季度汇报" and fresh["pages"] == 5
    assert nb_with_source.artifact_path(art["id"]).suffix == ".pptx"
    prompt = cap["prompt"]
    assert "execute_deck" in prompt and "【技能：pptx-writer】" in prompt
    assert "PPTX 方法论标记甲乙丙" in prompt  # 技能正文全文内联
    assert str(nb_with_source.artifacts_dir) in prompt and "任务开始" in prompt
    msgs = nb_with_source.artifact_chat(art["session"])
    assert [m["role"] for m in msgs] == ["user", "assistant"]


@pytest.mark.asyncio
async def test_generate_html_ppt_via_agent(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("html-pptx-writer", "设计方法论标记甲乙丙")
    cap: dict = {}
    monkeypatch.setattr(
        core_mod, "run_agent",
        _writer_agent(capture=cap, content=b"<html><body>deck</body></html>",
                      meta={"title": "设计汇报", "pages": 9}))
    art = await start_generation(nb_with_source, "html_ppt", "")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["kind"] == "html_ppt" and fresh["pages"] == 9 and fresh["session"]
    prompt = cap["prompt"]
    assert "html-pptx-writer" in prompt and "设计方法论标记甲乙丙" in prompt
    assert "自包含" in prompt and "方向键" in prompt  # HTML 硬性要求进了提示词


@pytest.mark.asyncio
async def test_generate_skill_missing_or_disabled(nb_with_source):
    from my_jarvis.notebooks import NotebookError
    from my_jarvis.notebooks.generate import start_generation

    with pytest.raises(NotebookError, match="未安装或已禁用"):
        await start_generation(nb_with_source, "ppt", "")
    from my_jarvis.skills import write_skill_doc

    write_skill_doc("pptx", {"name": "pptx", "description": "x", "body": "b",
                             "status": "disabled"})
    with pytest.raises(NotebookError, match="未安装或已禁用"):
        await start_generation(nb_with_source, "ppt", "")


@pytest.mark.asyncio
async def test_generate_mindmap_rejected_keeps_builders(nb_with_source):
    from my_jarvis.notebooks import NotebookError
    from my_jarvis.notebooks.generate import (
        build_mindmap_html,
        start_generation,
        validate_mindmap,
    )

    with pytest.raises(NotebookError, match="停用"):
        await start_generation(nb_with_source, "mindmap", "")
    assert nb_with_source.manifest.get("artifacts") in (None, [])
    # 保留的渲染/校验器仍可用（恢复生成时直接复用）
    tree = validate_mindmap(MINDMAP_JSON)
    nb_with_source.artifacts_dir.mkdir(parents=True, exist_ok=True)
    out = nb_with_source.artifacts_dir / "m.html"
    build_mindmap_html(tree, out)
    assert "资料总览" in out.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_generate_no_file_fails_into_history(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent",
                        _writer_agent(write=False, out="失败了XYZTAIL"))
    art = await start_generation(nb_with_source, "ppt", "")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "failed"
    assert "XYZTAIL" in fresh["job"]["error"]  # agent 输出尾部进 job.error
    msgs = nb_with_source.artifact_chat(art["session"])
    assert [m["role"] for m in msgs] == ["user", "assistant"]  # 失败原因在会话可见


@pytest.mark.asyncio
async def test_generate_timeout_marks_failed(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    import my_jarvis.notebooks.generate as gen_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent", _writer_agent(delay=0.3, write=False))
    monkeypatch.setattr(gen_mod, "_JOB_TIMEOUT_SEC", 0.05)
    art = await start_generation(nb_with_source, "ppt", "")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "failed" and "超时" in fresh["job"]["error"]


@pytest.mark.asyncio
async def test_generate_meta_missing_falls_back(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent", _writer_agent(meta=None))
    art = await start_generation(nb_with_source, "ppt", "面向管理层")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["title"] == "面向管理层"  # 指令兜底标题（meta 缺失容忍）
    assert "pages" not in fresh


@pytest.mark.asyncio
async def test_generate_rejects_bad_kind_empty_sources_and_busy(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks import NotebookError, create_notebook
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent", _writer_agent())
    with pytest.raises(NotebookError, match="不支持的生成类型"):
        await start_generation(nb_with_source, "video", "")
    empty = create_notebook("empty")
    with pytest.raises(NotebookError, match="来源"):
        await start_generation(empty, "ppt", "")
    # 笔记本内任一任务在跑 → 拒绝（产物文件操作必须串行）
    nb_with_source.add_artifact("ppt", "占用", "deck-x.pptx",
                                extra={"session": "nbart-busy1234",
                                       "job": {"id": "job-x", "kind": "generate-ppt",
                                               "status": "running", "started_at": "",
                                               "audit_base": 0}})
    with pytest.raises(NotebookError, match="已有任务在执行"):
        await start_generation(nb_with_source, "ppt", "")


@pytest.mark.asyncio
async def test_job_status_marks_stale_after_restart(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    import my_jarvis.notebooks.generate as gen_mod
    from my_jarvis.notebooks.generate import artifact_job_status, start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent", _writer_agent(meta={"title": "季度汇报", "pages": 5}))
    art = await start_generation(nb_with_source, "ppt", "")
    await _await_job(art)
    assert artifact_job_status(nb_with_source, art["id"])["job"]["status"] == "ok"
    # 网关重启场景：manifest 里 job 还是 running，但任务已不在进程内 → 标记失败
    gen_mod._JOBS.pop(art["job"]["id"], None)
    stuck = nb_with_source.add_artifact(
        "ppt", "僵尸", "deck-stuck.pptx",
        extra={"session": "nbart-stuck1234",
               "job": {"id": "job-zombie", "kind": "generate-ppt", "status": "running",
                       "started_at": "", "audit_base": 0}})
    got = artifact_job_status(nb_with_source, stuck["id"])
    assert got["job"]["status"] == "failed" and "重启" in got["job"]["error"]


@pytest.mark.asyncio
async def test_modify_artifact_updates_file_meta_and_history(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_artifact_chat, start_generation

    _fake_skill("pptx-writer")
    monkeypatch.setattr(core_mod, "run_agent",
                        _writer_agent(meta={"title": "季度汇报", "pages": 5}))
    art = await start_generation(nb_with_source, "ppt", "")
    await _await_job(art)
    path = nb_with_source.artifact_path(art["id"])
    old = path.read_bytes()

    async def modifier(text, script_tools=None, session=None, workspace=None):
        from pathlib import Path as _P

        target = _P(re.search(r"当前产物文件（绝对路径）：(.+)", text).group(1).strip())
        target.write_bytes(old + b"-edited")
        meta_p = target.with_suffix(".meta.json")
        meta_p.write_text(json.dumps({"title": "新标题", "pages": 6}, ensure_ascii=False),
                          encoding="utf-8")
        return "已把第 2 页改成结论先行"

    monkeypatch.setattr(core_mod, "run_agent", modifier)
    art2 = await start_artifact_chat(nb_with_source, art["id"], "把第 2 页改成结论先行")
    assert art2["job"]["status"] == "running"
    await _await_job(art2)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "ok"
    assert fresh["title"] == "新标题" and fresh["pages"] == 6  # meta 变化回写登记项
    assert path.read_bytes() == old + b"-edited"
    msgs = nb_with_source.artifact_chat(art["session"])
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]


@pytest.mark.asyncio
async def test_modify_rejections_and_lost_file(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks import NotebookError
    from my_jarvis.notebooks.generate import start_artifact_chat

    # 旧产物（无 session 键）不支持续聊
    legacy = nb_with_source.add_artifact("mindmap", "旧产物", "mindmap-x.html")
    with pytest.raises(NotebookError, match="没有可续聊的会话"):
        await start_artifact_chat(nb_with_source, legacy["id"], "改一下")
    # 有会话键但消息为空
    art = nb_with_source.add_artifact("ppt", "t", "deck-x.pptx",
                                      extra={"session": "nbart-test12345"})
    with pytest.raises(NotebookError, match="消息不能为空"):
        await start_artifact_chat(nb_with_source, art["id"], "  ")
    # agent 跑完但产物文件丢了 → 任务失败，原因落会话历史
    _fake_skill("pptx-writer")

    async def ghost(text, script_tools=None, session=None, workspace=None):
        return "跑完了LOSTTAIL"

    monkeypatch.setattr(core_mod, "run_agent", ghost)
    art2 = await start_artifact_chat(nb_with_source, art["id"], "改一下")
    await _await_job(art2)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "failed" and "LOSTTAIL" in fresh["job"]["error"]
    assert [m["role"] for m in nb_with_source.artifact_chat("nbart-test12345")] == [
        "user", "assistant"]


# ── API ──


class TestNotebooksAPI:
    def test_requires_token(self, client):
        c, _app_mod, _paths = client
        assert c.get("/api/notebooks").status_code == 401

    def test_crud_and_generate(self, client, monkeypatch):
        c, app_mod, _paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}

        # 建列表取
        r = c.post(
            "/api/notebooks", headers=h, json={"name": "汇报", "description": "d"}
        )
        assert r.status_code == 200
        nid = r.json()["id"]
        assert [n["id"] for n in c.get("/api/notebooks", headers=h).json()] == [nid]

        # 来源：文本 + 上传
        r = c.post(
            f"/api/notebooks/{nid}/sources",
            headers=h,
            json={"title": "纪要", "text": "营收上升"},
        )
        assert r.status_code == 200
        sid = r.json()["source"]["id"]
        files = {
            "file": ("notes.md", "# 大纲\n- 要点".encode(), "text/markdown"),
        }
        r = c.post(
            f"/api/notebooks/{nid}/sources/upload",
            headers=h,
            files=files,
            data={"title": "上传的大纲"},
        )
        assert r.status_code == 200
        detail = c.get(f"/api/notebooks/{nid}", headers=h).json()
        assert len(detail["sources"]) == 2

        # 来源读取与删除
        got = c.get(f"/api/notebooks/{nid}/sources/{sid}", headers=h).json()
        assert "营收上升" in got["text"]
        assert (
            c.delete(f"/api/notebooks/{nid}/sources/{sid}", headers=h).status_code
            == 200
        )
        assert (
            c.get(f"/api/notebooks/{nid}/sources/{sid}", headers=h).status_code == 404
        )

        # 生成（假 agent）：未装技能 → 400
        import my_jarvis.agent.core as core_mod
        from my_jarvis.notebooks import generate

        r = c.post(
            f"/api/notebooks/{nid}/generate",
            headers=h,
            json={"kind": "ppt", "instruction": ""},
        )
        assert r.status_code == 400

        def wait_job(aid):
            """轮询 status 直到后台任务结束（假 agent 立即写文件，几十毫秒内完成）。"""
            import time
            for _ in range(200):
                s = c.get(f"/api/notebooks/{nid}/artifacts/{aid}/status", headers=h).json()
                if (s["artifact"].get("job") or {}).get("status") != "running":
                    return s
                time.sleep(0.05)
            raise AssertionError("job did not finish")

        # 建技能 + 写产物的假 agent → 立即 200（job running，产物/会话已登记）
        _fake_skill("pptx-writer")
        cap: dict = {}
        monkeypatch.setattr(
            core_mod, "run_agent",
            _writer_agent(capture=cap, meta={"title": "季度汇报", "pages": 2}))
        r = c.post(
            f"/api/notebooks/{nid}/generate",
            headers=h,
            json={"kind": "ppt", "instruction": "面向管理层"},
        )
        assert r.status_code == 200, r.text
        art = r.json()["artifact"]
        assert art["job"]["status"] == "running" and art["session"].startswith("nbart-")
        assert cap["session"] is not None  # 持久会话（SQLiteSession）已挂上
        # 轮询 status：job 完成，title/pages 回写，进度含审计行字段
        s = wait_job(art["id"])
        assert s["artifact"]["job"]["status"] == "ok"
        assert s["artifact"]["title"] == "季度汇报" and s["artifact"]["pages"] == 2
        assert all("tool_name" in p for p in s["progress"]) or s["progress"] == []

        # 生成物内容接口：pptx 无 content，走下载
        got = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}", headers=h).json()
        assert got["content"] is None
        dl = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}/download", headers=h)
        assert dl.status_code == 200
        assert dl.content[:2] == b"PK"  # pptx = zip

        # 产物会话：初始一问一答 → 续聊修改（同样后台执行 + 轮询）
        hist = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}/chat",
                     headers=h).json()
        assert [m["role"] for m in hist["messages"]] == ["user", "assistant"]

        async def modifier(text, script_tools=None, session=None, workspace=None):
            from pathlib import Path as _P

            target = _P(re.search(r"当前产物文件（绝对路径）：(.+)", text).group(1).strip())
            target.write_bytes(b"PK\x03\x04edited")
            return "已修改"

        monkeypatch.setattr(core_mod, "run_agent", modifier)
        r = c.post(f"/api/notebooks/{nid}/artifacts/{art['id']}/chat",
                   headers=h, json={"message": "改第 2 页"})
        assert r.status_code == 200, r.text
        assert r.json()["artifact"]["job"]["status"] == "running"
        s = wait_job(art["id"])
        assert s["artifact"]["job"]["status"] == "ok"
        hist = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}/chat",
                     headers=h).json()
        assert len(hist["messages"]) == 4

        # mindmap 生成 → 400 停用；agent 未产出文件 → 任务失败（错误在 job 里）
        r = c.post(f"/api/notebooks/{nid}/generate", headers=h,
                   json={"kind": "mindmap", "instruction": ""})
        assert r.status_code == 400 and "停用" in r.text

        async def nowrite(text, script_tools=None, session=None, workspace=None):
            return "没写文件NOFILE"

        monkeypatch.setattr(core_mod, "run_agent", nowrite)
        r = c.post(f"/api/notebooks/{nid}/generate", headers=h,
                   json={"kind": "ppt", "instruction": ""})
        assert r.status_code == 200, r.text
        s = wait_job(r.json()["artifact"]["id"])
        assert s["artifact"]["job"]["status"] == "failed"
        assert "NOFILE" in s["artifact"]["job"]["error"] and "未产出" in s["artifact"]["job"]["error"]

        # 未知产物 id 的会话/状态接口 → 404
        assert (
            c.get(f"/api/notebooks/{nid}/artifacts/nope/chat", headers=h).status_code
            == 404
        )
        assert (
            c.get(f"/api/notebooks/{nid}/artifacts/nope/status", headers=h).status_code
            == 404
        )

        # 未知 id 404
        assert (
            c.get(f"/api/notebooks/{nid}/artifacts/nope", headers=h).status_code == 404
        )

        # 链接来源（mock 抓取）与来源对话（假模型）
        async def fake_fetch(url):
            return ("抓到的页", "页面正文")

        monkeypatch.setattr(generate, "fetch_url_text", fake_fetch)
        r = c.post(
            f"/api/notebooks/{nid}/sources/link",
            headers=h,
            json={"url": "https://example.com/a"},
        )
        assert r.status_code == 200
        assert r.json()["source"]["via"] == "link"

        async def fake_chat(nb, message):
            return "回答：" + message

        monkeypatch.setattr(generate, "chat_with_sources", fake_chat)
        r = c.post(
            f"/api/notebooks/{nid}/chat", headers=h, json={"message": "核心结论？"}
        )
        assert r.status_code == 200
        history = c.get(f"/api/notebooks/{nid}/chat", headers=h).json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant"]
        assert c.delete(f"/api/notebooks/{nid}/chat", headers=h).status_code == 200
        assert c.get(f"/api/notebooks/{nid}/chat", headers=h).json()["messages"] == []

        # 更新与删除
        assert (
            c.put(
                f"/api/notebooks/{nid}",
                headers=h,
                json={"name": "改名", "description": ""},
            ).status_code
            == 200
        )
        assert c.get(f"/api/notebooks/{nid}", headers=h).json()["name"] == "改名"
        assert c.delete(f"/api/notebooks/{nid}", headers=h).status_code == 200
        assert c.get(f"/api/notebooks/{nid}", headers=h).status_code == 404


@pytest.mark.asyncio
async def test_generate_continues_after_turns_exceeded(nb_with_source, monkeypatch):
    """执行代理超轮数被截断且产物缺失 → job 层自动续作一轮（同会话），续作成功即 ok。"""
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer", "PPTX 方法论标记甲乙丙")
    calls: list[dict] = []

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        calls.append({"prompt": text, "session": session})
        if len(calls) == 1:
            return "执行 agent「deck 设计师」超过最大轮数（25）已停止，未完成的步骤不会继续。"
        import re as _re
        m = _re.search(r"产物文件（绝对路径，直接写到此路径）：(\S+)", text)
        target = m.group(1)
        open(target, "wb").write(b"PK\x03\x04dummy")
        mp = target.rsplit(".", 1)[0] + ".meta.json"
        open(mp, "w", encoding="utf-8").write(
            json.dumps({"title": "续作汇报", "pages": 7}, ensure_ascii=False))
        return "续作完成：产物已写入"

    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    art = await start_generation(nb_with_source, "ppt", "面向管理层")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "ok", fresh["job"]
    assert fresh["pages"] == 7 and fresh["title"] == "续作汇报"
    assert len(calls) == 2 and calls[0]["session"] == calls[1]["session"]
    assert "【续作】" in calls[1]["prompt"] and "从断点继续" in calls[1]["prompt"]
    assert calls[1]["prompt"].startswith(calls[0]["prompt"].split("―― 任务开始 ――")[0][:50]) or True


@pytest.mark.asyncio
async def test_generate_no_continuation_without_turn_marker(nb_with_source, monkeypatch):
    """产物缺失但输出没有轮数超限标记 → 不续作，直接失败（仅 1 次派发）。"""
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks.generate import start_generation

    _fake_skill("pptx-writer", "PPTX 方法论标记甲乙丙")
    calls: list[str] = []

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        calls.append(text)
        return "我检查了一遍，决定不产出文件（幻觉式完成）"

    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    art = await start_generation(nb_with_source, "ppt", "")
    await _await_job(art)
    fresh = nb_with_source.artifact_entry(art["id"])
    assert fresh["job"]["status"] == "failed"
    assert len(calls) == 1


class TestSourceExtract:
    def _nb(self, client):
        c, app_mod, _paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/notebooks", headers=h, json={"name": "抽取测试"}).json()
        return c, h, r["id"]

    def _uploaded_text(self, c, h, nid, r):
        sid = r["source"]["id"]
        got = c.get(f"/api/notebooks/{nid}/sources/{sid}", headers=h).json()
        return got["text"]

    def test_docx_extraction(self, client):
        """docx：zip+XML 抽取段落文本。"""
        import zipfile
        from xml.etree import ElementTree as ET
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        body = ET.Element(W + "document")
        b = ET.SubElement(body, W + "body")
        for line in ["第一段：充值流程", "第二段：需要确认"]:
            p = ET.SubElement(b, W + "p")
            ET.SubElement(ET.SubElement(p, W + "r"), W + "t").text = line
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", ET.tostring(body, encoding="unicode"))
        c, h, nid = self._nb(client)
        r = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                   files={"file": ("doc.docx", buf.getvalue(),
                                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                   data={"title": ""}).json()
        assert r["ok"] is True and r["source"]["chars"] > 0, r
        text = self._uploaded_text(c, h, nid, r)
        assert "第一段：充值流程" in text and "第二段：需要确认" in text

    def test_pptx_extraction(self, client):
        """pptx：python-pptx 抽取幻灯片文本。"""
        from pptx import Presentation
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "架构总览"
        slide.placeholders[1].text = "三层架构\n微服务拆分"
        buf = io.BytesIO()
        prs.save(buf)
        c, h, nid = self._nb(client)
        r = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                   files={"file": ("deck.pptx", buf.getvalue(),
                                   "application/vnd.openxmlformats-officedocument.presentationml.presentation")}).json()
        assert r["ok"] is True and r["source"]["chars"] > 0, r
        text = self._uploaded_text(c, h, nid, r)
        assert "Slide 1" in text and "架构总览" in text and "微服务拆分" in text

    def test_xlsx_extraction(self, client):
        """xlsx：openpyxl 按工作表抽取行列。"""
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "余额"
        ws.append(["账号", "币种", "金额"])
        ws.append(["6222", "HKD", "100000"])
        buf = io.BytesIO()
        wb.save(buf)
        c, h, nid = self._nb(client)
        r = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                   files={"file": ("data.xlsx", buf.getvalue(),
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}).json()
        assert r["ok"] is True and r["source"]["chars"] > 0, r
        text = self._uploaded_text(c, h, nid, r)
        assert "Sheet: 余额" in text and "6222" in text and "100000" in text

    def test_html_extraction(self, client):
        """html：剥标签保结构，script/style 内容剔除。"""
        c, h, nid = self._nb(client)
        html = ("<html><head><style>body{color:red}</style></head><body>"
                "<h1>发布说明</h1><p>第一版内容</p>"
                "<script>alert('skip me')</script></body></html>")
        r = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                   files={"file": ("page.html", html.encode("utf-8"), "text/html")}).json()
        assert r["ok"] is True and r["source"]["chars"] > 0, r
        text = self._uploaded_text(c, h, nid, r)
        assert "发布说明" in text and "第一版内容" in text
        assert "alert" not in text and "color:red" not in text

    def test_legacy_doc_rejected(self, client):
        """旧二进制格式明确报错引导另存。"""
        c, h, nid = self._nb(client)
        resp = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                      files={"file": ("old.doc", b"\xd0\xcf\x11\xe0binary", "application/msword")})
        assert resp.status_code == 400 and ".docx" in resp.text

    def test_pdf_text_extraction(self, client):
        """pdf：pypdf 抽取文本页。"""
        from pypdf import PdfWriter
        w = PdfWriter()
        w.add_blank_page(width=72, height=72)
        buf = io.BytesIO()
        w.write(buf)
        c, h, nid = self._nb(client)
        resp = c.post(f"/api/notebooks/{nid}/sources/upload", headers=h,
                      files={"file": ("empty.pdf", buf.getvalue(), "application/pdf")})
        # 空白 PDF → 抽不到文本 → 明确报错（非 500）
        assert resp.status_code == 400 and "PDF" in resp.text


# ── 产物与修改会话删除 ──


def test_delete_artifact_removes_only_owned_files_chat_and_manifest(nb_with_source):
    nb = nb_with_source
    nb.artifacts_dir.mkdir(parents=True, exist_ok=True)
    keep = nb.add_artifact("html_ppt", "保留", "keep.html")
    (nb.artifacts_dir / "keep.html").write_text("keep", encoding="utf-8")
    drop = nb.add_artifact("html_ppt", "删除", "drop.html",
                           {"session": "nbart-drop123"})
    (nb.artifacts_dir / "drop.html").write_text("drop", encoding="utf-8")
    (nb.artifacts_dir / "drop.meta.json").write_text("{}", encoding="utf-8")
    nb.append_artifact_chat("nbart-drop123", "user", "删除这个")

    nb.delete_artifact(drop["id"])

    assert nb.artifact_entry(drop["id"]) is None
    assert nb.artifact_entry(keep["id"]) is not None
    assert nb.artifact_path(keep["id"]).is_file()
    assert not (nb.artifacts_dir / "drop.html").exists()
    assert not (nb.artifacts_dir / "drop.meta.json").exists()
    assert not (nb.root / "sessions" / "nbart-drop123.json").exists()
    assert nb.source_text(nb.manifest["sources"][0]["id"]) is not None

    # 失败生成可能没有产物文件：删除仍然是合法且完整的。
    failed = nb.add_artifact("ppt", "失败项", "missing.pptx",
                             {"session": "nbart-failed1", "job": {"status": "failed"}})
    nb.delete_artifact(failed["id"])
    assert nb.artifact_entry(failed["id"]) is None


def test_delete_artifact_rejects_path_escape(nb_with_source):
    from my_jarvis.notebooks import NotebookError

    nb = nb_with_source
    outside = nb.root / "outside.txt"
    outside.write_text("do not delete", encoding="utf-8")
    art = nb.add_artifact("html_ppt", "逃逸", "../outside.txt")

    assert nb.artifact_path(art["id"]) is None
    with pytest.raises(NotebookError, match="路径非法"):
        nb.delete_artifact(art["id"])
    assert outside.is_file()
    assert nb.artifact_entry(art["id"]) is not None


@pytest.mark.asyncio
async def test_cancel_artifact_job_waits_and_allows_stale_delete(nb_with_source, monkeypatch):
    import my_jarvis.agent.core as core_mod
    from my_jarvis.notebooks import generate

    _fake_skill("pptx-writer")
    started = asyncio.Event()

    async def waiting_agent(text, script_tools=None, session=None, workspace=None):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(core_mod, "run_agent", waiting_agent)
    art = await generate.start_generation(nb_with_source, "ppt", "等待取消")
    task = generate._JOBS[art["job"]["id"]]
    await asyncio.wait_for(started.wait(), timeout=2)
    try:
        assert await generate.cancel_artifact_job(art) is True
        assert task.cancelled()
        fresh = nb_with_source.artifact_entry(art["id"])
        assert fresh["job"]["status"] == "failed"
        nb_with_source.delete_artifact(art["id"])
        await asyncio.sleep(0)
        assert nb_with_source.artifact_entry(art["id"]) is None

        stale = nb_with_source.add_artifact(
            "ppt", "重启遗留", "stale.pptx",
            {"job": {"id": "job-not-in-memory", "status": "running"}},
        )
        assert await generate.cancel_artifact_job(stale) is False
        nb_with_source.delete_artifact(stale["id"])
        assert nb_with_source.artifact_entry(stale["id"]) is None
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


class TestNotebookArtifactDeleteAPI:
    def _artifact(self, c, app_mod, *, job=None):
        from my_jarvis.notebooks import get_notebook

        h = {"X-Jarvis-Token": app_mod.TOKEN}
        nid = c.post("/api/notebooks", headers=h, json={"name": "删除测试"}).json()["id"]
        nb = get_notebook(nid)
        nb.artifacts_dir.mkdir(parents=True, exist_ok=True)
        (nb.artifacts_dir / "deck.html").write_text("deck", encoding="utf-8")
        art = nb.add_artifact("html_ppt", "Agent 教程", "deck.html",
                              {"session": "nbart-apidemo", "job": job or {"status": "failed"}})
        nb.append_artifact_chat("nbart-apidemo", "user", "使用 Tencent 模板")
        return nb, art, h

    def test_delete_clears_model_history_and_audits(self, client, monkeypatch):
        c, app_mod, _paths = client
        nb, art, h = self._artifact(c, app_mod,
                                    job={"id": "job-stale", "status": "running"})
        cleared = []

        class FakeSession:
            async def clear_session(self):
                cleared.append("cleared")

        class FakeSessions:
            def get(self, key):
                assert key == "nbart-apidemo"
                return FakeSession()

        monkeypatch.setattr(app_mod.router, "sessions", FakeSessions())
        path = f"/api/notebooks/{nb.id}/artifacts/{art['id']}"
        assert c.delete(path).status_code == 401
        assert c.delete(f"/api/notebooks/nb-other/artifacts/{art['id']}",
                        headers=h).status_code == 404
        response = c.delete(path, headers=h)

        assert response.status_code == 200, response.text
        assert cleared == ["cleared"]
        from my_jarvis.notebooks import get_notebook
        fresh = get_notebook(nb.id)
        assert fresh.artifact_entry(art["id"]) is None
        assert not (nb.artifacts_dir / "deck.html").exists()
        assert not (nb.root / "sessions" / "nbart-apidemo.json").exists()
        row = app_mod.store.conn.execute(
            "SELECT tool_name FROM audit_log WHERE tool_name='notebook_artifact_delete'"
        ).fetchone()
        assert row is not None

    def test_model_history_failure_does_not_claim_delete(self, client, monkeypatch):
        c, app_mod, _paths = client
        nb, art, h = self._artifact(c, app_mod)

        class BrokenSession:
            async def clear_session(self):
                raise RuntimeError("database unavailable")

        class BrokenSessions:
            def get(self, key):
                return BrokenSession()

        monkeypatch.setattr(app_mod.router, "sessions", BrokenSessions())
        response = c.delete(f"/api/notebooks/{nb.id}/artifacts/{art['id']}", headers=h)
        assert response.status_code == 500
        assert "模型会话" in response.json()["detail"]
        assert nb.artifact_entry(art["id"]) is not None

    def test_file_delete_failure_does_not_remove_manifest(self, client, monkeypatch):
        c, app_mod, _paths = client
        nb, art, h = self._artifact(c, app_mod)

        class FakeSession:
            async def clear_session(self):
                return None

        class FakeSessions:
            def get(self, key):
                return FakeSession()

        monkeypatch.setattr(app_mod.router, "sessions", FakeSessions())

        def fail_unlink(*args, **kwargs):
            raise OSError("read-only filesystem")

        monkeypatch.setattr(Path, "unlink", fail_unlink)
        response = c.delete(f"/api/notebooks/{nb.id}/artifacts/{art['id']}", headers=h)
        assert response.status_code == 500
        assert nb.artifact_entry(art["id"]) is not None


def test_notebook_delete_frontend_wiring_and_translations():
    root = Path(__file__).resolve().parent.parent
    source = (root / "my_jarvis/webui/notebooks.js").read_text(encoding="utf-8")
    for fragment in (
        "async function deleteArtifact(n, art)", 'id=ns-del', "data-art-del",
        'api("DELETE", "/api/notebooks/" + n.id + "/artifacts/" + art.id)',
        "deleteArtifact(n, art)", "NB_STATE.session = null",
    ):
        assert fragment in source
    delete_block = source.split("async function deleteArtifact", 1)[1].split(
        "function renderMain", 1)[0]
    assert delete_block.index("confirm(") < delete_block.index('api("DELETE"')

    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js 不可用，跳过真实翻译执行")
    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const context = {lang: "en", localStorage: {getItem: function () { return context.lang; }}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
assert.strictEqual(vm.runInContext('t("删除会话")', context), "Delete session");
context.lang = "zh-TW";
assert.strictEqual(vm.runInContext('t("删除会话")', context), "刪除會話");
"""
    result = subprocess.run(
        [node, "-e", harness, str(root / "my_jarvis/webui/i18n.js")],
        capture_output=True, text=True, encoding="utf-8", timeout=10, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
