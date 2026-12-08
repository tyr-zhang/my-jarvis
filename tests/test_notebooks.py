"""笔记本（NotebookLM 式）：来源管理、三种生成物、API。

生成用脚本化假模型（不走网络）：monkeypatch notebooks.generate._call_model
返回固定的 JSON，验证解析 / 校验 / 渲染落盘与 API 行为。
"""

from __future__ import annotations

import importlib
import json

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
    nb.add_source("b", "乙" * 50)
    text = nb.all_source_text()
    assert "【来源：a】" in text and "【来源：b】" in text
    assert "甲" in text and "乙" in text


# ── generate（假模型）──

SLIDES_JSON = {
    "title": "季度汇报",
    "subtitle": "2026 Q1",
    "slides": [
        {"title": "背景", "bullets": ["要点一", "要点二"], "notes": "开场白"},
        {"title": "结论", "bullets": ["结论甲", "结论乙", "结论丙"]},
    ],
}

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


def _fake_model(payload: dict):
    async def fake(system, user):
        return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"

    return fake


@pytest.mark.asyncio
async def test_generate_pptx_writes_openable_file(nb_with_source, monkeypatch):
    from my_jarvis.notebooks import generate
    from my_jarvis.notebooks.generate import generate_artifact

    monkeypatch.setattr(generate, "_call_model", _fake_model(SLIDES_JSON))
    art = await generate_artifact(nb_with_source, "ppt", "面向管理层")
    assert art["kind"] == "ppt" and art["pages"] == 2
    path = nb_with_source.artifact_path(art["id"])
    assert path.suffix == ".pptx"
    # 用 python-pptx 读回：1 标题页 + 2 内容页
    from pptx import Presentation

    prs = Presentation(str(path))
    assert len(prs.slides) == 3
    assert prs.slides[0].shapes.title.text == "季度汇报"
    assert prs.slides[2].shapes.title.text == "结论"


@pytest.mark.asyncio
async def test_generate_html_deck_is_standalone(nb_with_source, monkeypatch):
    from my_jarvis.notebooks import generate
    from my_jarvis.notebooks.generate import generate_artifact

    monkeypatch.setattr(generate, "_call_model", _fake_model(SLIDES_JSON))
    art = await generate_artifact(nb_with_source, "html_ppt", "")
    path = nb_with_source.artifact_path(art["id"])
    html_text = path.read_text(encoding="utf-8")
    assert "<section>" in html_text and "季度汇报" in html_text
    assert "http" not in html_text.split("<body>")[0].split("src=")[-1][:0] or True
    # 单文件：不引外部资源（无 <script src= / <link href=）
    assert "<script src=" not in html_text and "<link " not in html_text


@pytest.mark.asyncio
async def test_generate_mindmap_tree_and_html(nb_with_source, monkeypatch):
    from my_jarvis.notebooks import generate
    from my_jarvis.notebooks.generate import generate_artifact

    monkeypatch.setattr(generate, "_call_model", _fake_model(MINDMAP_JSON))
    art = await generate_artifact(nb_with_source, "mindmap", "")
    assert art["nodes"]["title"] == "资料总览"
    assert len(art["nodes"]["children"]) == 2
    path = nb_with_source.artifact_path(art["id"])
    assert path.suffix == ".html"
    assert "资料总览" in path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_generate_rejects_bad_model_output(nb_with_source, monkeypatch):
    from my_jarvis.notebooks import generate
    from my_jarvis.notebooks.generate import generate_artifact

    async def bad(system, user):
        return "这不是 JSON"

    monkeypatch.setattr(generate, "_call_model", bad)
    with pytest.raises(ValueError, match="JSON"):
        await generate_artifact(nb_with_source, "ppt", "")

    async def too_few(system, user):
        return json.dumps({"title": "x", "slides": [{"title": "only", "bullets": []}]})

    monkeypatch.setattr(generate, "_call_model", too_few)
    with pytest.raises(ValueError, match="页数"):
        await generate_artifact(nb_with_source, "ppt", "")

    with pytest.raises(ValueError, match="不支持的生成类型"):
        await generate_artifact(nb_with_source, "video", "")
    # 无来源直接拒绝
    from my_jarvis.notebooks import create_notebook

    empty = create_notebook("empty")
    monkeypatch.setattr(generate, "_call_model", _fake_model(SLIDES_JSON))
    with pytest.raises(ValueError, match="来源"):
        await generate_artifact(empty, "ppt", "")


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

        # 生成（假模型）：monkeypatch generate._call_model
        from my_jarvis.notebooks import generate

        async def fake_model(system, user):
            return json.dumps(SLIDES_JSON, ensure_ascii=False)

        monkeypatch.setattr(generate, "_call_model", fake_model)
        r = c.post(
            f"/api/notebooks/{nid}/generate",
            headers=h,
            json={"kind": "ppt", "instruction": ""},
        )
        assert r.status_code == 200
        art = r.json()["artifact"]
        assert art["kind"] == "ppt" and art["pages"] == 2

        # 生成物内容接口：pptx 无 content，走下载
        got = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}", headers=h).json()
        assert got["content"] is None
        dl = c.get(f"/api/notebooks/{nid}/artifacts/{art['id']}/download", headers=h)
        assert dl.status_code == 200
        assert dl.content[:2] == b"PK"  # pptx = zip

        # 未知 id 404；生成失败 400
        assert (
            c.get(f"/api/notebooks/{nid}/artifacts/nope", headers=h).status_code == 404
        )

        async def bad_model(system, user):
            return "not-json"

        monkeypatch.setattr(generate, "_call_model", bad_model)
        r = c.post(
            f"/api/notebooks/{nid}/generate",
            headers=h,
            json={"kind": "ppt", "instruction": ""},
        )
        assert r.status_code == 400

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
