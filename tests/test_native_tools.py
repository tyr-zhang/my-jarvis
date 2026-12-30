"""第一批原生工具（files / web_fetch / delete_memory）及子 Agent 装配测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import Entrance
from my_jarvis.gateway.store import Store
from my_jarvis.tools.context import CURRENT_CTX, ToolContext


def _make_ctx(tmp_path: Path, workdir: Path | None = None, workspace_id: str = "ws-1"):
    store = Store(tmp_path / "tools.db")
    cfg = tmp_path / "permissions.yaml"
    cfg.write_text("version: 1\nrules: []\n", encoding="utf-8")
    engine = PermissionEngine(cfg)

    async def _send(_msg):
        return None

    return ToolContext(
        entrance=Entrance.web,
        session_id="sess-tools",
        engine=engine,
        store=store,
        send=_send,
        workspace_id=workspace_id,
        workspace_workdir=str(workdir) if workdir else "",
    )


@pytest.mark.asyncio
async def test_file_tools_crud_glob_grep_and_freeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from my_jarvis.tools.files import (
        _edit_file_impl,
        _glob_files_impl,
        _grep_files_impl,
        _read_file_impl,
        _write_file_impl,
    )

    work = tmp_path / "proj"
    work.mkdir()
    ctx = _make_ctx(tmp_path, workdir=work)
    tok = CURRENT_CTX.set(ctx)
    try:
        # 1. write_file 自动创建父目录 + UTF-8 JSON
        payload = json.dumps({"title": "中文演示文稿", "slides": [1, 2, 3]}, ensure_ascii=False, indent=2)
        res_w = await _write_file_impl("sub/content.json", payload)
        assert "已写入" in res_w
        target = work / "sub" / "content.json"
        assert target.is_file()
        assert json.loads(target.read_text(encoding="utf-8"))["title"] == "中文演示文稿"

        # 2. read_file 分页与行号
        res_r = await _read_file_impl("sub/content.json", offset=1, limit=2)
        assert "行 1-2" in res_r
        assert "中文演示文稿" in res_r
        assert "offset=3" in res_r

        # 二进制文件拒绝按文本读取
        (work / "bin.dat").write_bytes(b"\x89PNG\r\n\x00\x00binary")
        res_bin = await _read_file_impl("bin.dat")
        assert "二进制文件" in res_bin

        # 3. edit_file 唯一替换 / 多处不唯一报错 / replace_all
        await _write_file_impl("notes.txt", "alpha\nbeta\nalpha\n")
        res_dup = await _edit_file_impl("notes.txt", "alpha", "ALPHA")
        assert "不唯一" in res_dup
        res_all = await _edit_file_impl("notes.txt", "alpha", "ALPHA", replace_all=True)
        assert "替换 2 处" in res_all
        assert (work / "notes.txt").read_text(encoding="utf-8") == "ALPHA\nbeta\nALPHA\n"

        res_one = await _edit_file_impl("notes.txt", "beta", "BETA")
        assert "替换 1 处" in res_one

        # 4. glob_files 自动跳过 .git / node_modules
        (work / ".git").mkdir()
        (work / ".git" / "config").write_text("x", encoding="utf-8")
        (work / "node_modules").mkdir()
        (work / "node_modules" / "a.js").write_text("x", encoding="utf-8")
        res_g = await _glob_files_impl("**/*", ".")
        assert "content.json" in res_g
        assert ".git" not in res_g
        assert "node_modules" not in res_g

        # 5. grep_files 跨平台正则搜索 + file_glob 过滤
        res_gr = await _grep_files_impl(r"ALPHA|中文", ".", "*.txt")
        assert "notes.txt:1: ALPHA" in res_gr
        assert "content.json" not in res_gr

        # 6. 全局冻结时只读放行、写入拒绝
        monkeypatch.setattr("my_jarvis.gateway.sysconfig.frozen_enabled", lambda: True)
        assert "行 1-2" in await _read_file_impl("sub/content.json", offset=1, limit=2)
        assert "权限拒绝" in await _write_file_impl("blocked.txt", "nope")
        assert "权限拒绝" in await _edit_file_impl("notes.txt", "BETA", "beta")
    finally:
        CURRENT_CTX.reset(tok)


@pytest.mark.asyncio
async def test_web_fetch_ssrf_html_cleaning_and_taint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from my_jarvis.tools import web as web_mod

    ctx = _make_ctx(tmp_path)
    tok = CURRENT_CTX.set(ctx)
    try:
        # 1. SSRF 与非法协议拦截
        for bad in (
            "http://127.0.0.1:8080/secret",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal",
            "file:///etc/passwd",
        ):
            out = await web_mod._web_fetch_impl(bad)
            assert "拒绝抓取" in out, f"should block {bad}, got: {out}"

        # 2. 公网 HTML 正常抓取 + 脚本清洗 + untrusted 边界 + L2 taint 标记
        monkeypatch.setattr(web_mod, "_validate_public_url", lambda u: "" if "example.com" in u else "blocked")

        class _FakeResp:
            def __init__(self) -> None:
                self.status_code = 200
                self.headers = {"content-type": "text/html; charset=utf-8"}
                self.encoding = "utf-8"
                self.content = (
                    "<!doctype html><html><head><title>测试页面</title>"
                    "<style>body{color:red}</style><script>alert(1)</script></head>"
                    "<body><h1>主标题</h1><p>正文内容</p><ul><li>条目一</li></ul></body></html>"
                ).encode()

        class _FakeClient:
            def __init__(self, **_kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

            async def get(self, _url):
                return _FakeResp()

        monkeypatch.setattr(web_mod.httpx, "AsyncClient", _FakeClient)
        assert ctx.tainted is False
        res = await web_mod._web_fetch_impl("https://example.com/doc")
        assert "测试页面" in res
        assert "主标题" in res
        assert "正文内容" in res
        assert "alert(1)" not in res
        assert "color:red" not in res
        assert "<untrusted_data" in res
        assert ctx.tainted is True

        # 3. 重定向到内网目标必须被拦截
        class _RedirectClient(_FakeClient):
            async def get(self, _url):
                return SimpleNamespace(
                    status_code=302,
                    headers={"location": "http://127.0.0.1/secret"},
                    encoding="utf-8",
                    content=b"",
                )

        monkeypatch.setattr(web_mod.httpx, "AsyncClient", _RedirectClient)
        res_redir = await web_mod._web_fetch_impl("https://example.com/jump")
        assert "重定向目标被拒绝" in res_redir
    finally:
        CURRENT_CTX.reset(tok)


@pytest.mark.asyncio
async def test_delete_memory_and_catalog_wiring(tmp_path: Path):
    from my_jarvis.subagents import load as load_subagents
    from my_jarvis.subagents.catalog import TOOL_CATALOG
    from my_jarvis.tools.memory import _delete_memory_impl, _save_memory_impl

    ctx = _make_ctx(tmp_path, workspace_id="ws-mem")
    tok = CURRENT_CTX.set(ctx)
    try:
        assert "已记住" in await _save_memory_impl("pref/lang", "优先中文", scope="global")
        assert "已删除记忆" in await _delete_memory_impl("pref/lang", scope="global")
        assert "未找到" in await _delete_memory_impl("pref/lang", scope="global")
        assert ctx.store.recall_memories("优先中文") == []
    finally:
        CURRENT_CTX.reset(tok)

    # 验证目录注册与内置 subagent 挂载
    for name in ("read_file", "write_file", "edit_file", "glob_files", "grep_files", "web_fetch", "delete_memory"):
        assert name in TOOL_CATALOG

    agents = load_subagents()
    by_name = {d.name: d for d in agents.defs}
    assert "delete_memory" in by_name["jarvis-core"].tools
    assert "propose_sop" not in by_name["jarvis-core"].tools
    for exec_name in ("task_execute", "skill_execute"):
        tools = by_name[exec_name].tools
        assert "read_file" in tools and "write_file" in tools and "web_fetch" in tools
        assert "read_image" in tools
        assert "propose_sop" not in tools
    assert "write_file" in by_name["deck_execute"].tools
    assert "edit_file" in by_name["deck_execute"].tools
    assert "read_document" in by_name["deck_execute"].tools
    assert "create_schedule" in by_name["jarvis-core"].tools
    assert "save_to_notebook" in by_name["jarvis-core"].tools


@pytest.mark.asyncio
async def test_batch2_read_document_schedule_and_notebook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import zipfile

    import openpyxl

    import my_jarvis.gateway.paths as paths_mod
    from my_jarvis.tools.assistant import _create_schedule_impl, _save_to_notebook_impl
    from my_jarvis.tools.documents import _read_document_impl

    work = tmp_path / "docs"
    work.mkdir()
    nb_dir = tmp_path / "notebooks"
    nb_dir.mkdir()
    monkeypatch.setattr(paths_mod, "NOTEBOOKS_DIR", nb_dir)

    ctx = _make_ctx(tmp_path, workdir=work)
    tok = CURRENT_CTX.set(ctx)
    try:
        # 1. read_document 解析真实 .docx 与 .xlsx 及分页
        docx_path = work / "plan.docx"
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>季度研发规划文档</w:t></w:r></w:p></w:body></w:document>",
            )
        res_docx = await _read_document_impl("plan.docx")
        assert "季度研发规划文档" in res_docx

        xlsx_path = work / "metrics.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Q4"
        ws.append(["指标", "数值"])
        ws.append(["活跃用户", 12800])
        wb.save(xlsx_path)
        res_xlsx = await _read_document_impl("metrics.xlsx")
        assert "活跃用户" in res_xlsx and "12800" in res_xlsx

        assert "文件不存在" in await _read_document_impl("missing.pdf")

        # 2. create_schedule 校验合法/非法 cron 并落库
        bad_sc = await _create_schedule_impl("坏任务", "not a cron", "hello")
        assert "不合法" in bad_sc
        ok_sc = await _create_schedule_impl("每日早报", "0 8 * * *", "汇总今日待办")
        assert "已创建定时任务" in ok_sc and "下次触发" in ok_sc
        row = ctx.store.conn.execute("SELECT name, cron, kind FROM schedules").fetchone()
        assert row is not None and row["name"] == "每日早报" and row["cron"] == "0 8 * * *"

        # 3. save_to_notebook 自动创建并按名称追加
        res_nb1 = await _save_to_notebook_impl("会议纪要", "# 结论\n方案 A 胜出", "架构知识库")
        assert "已存入笔记本「架构知识库」" in res_nb1 and "自动新建" in res_nb1
        res_nb2 = await _save_to_notebook_impl("补充数据", "延迟下降 40%", "架构知识库")
        assert "已存入笔记本「架构知识库」" in res_nb2 and "自动新建" not in res_nb2

        # 4. 全局冻结时只读 read_document 放行，写操作 create_schedule / save_to_notebook 拒绝
        monkeypatch.setattr("my_jarvis.gateway.sysconfig.frozen_enabled", lambda: True)
        assert "季度研发规划文档" in await _read_document_impl("plan.docx")
        assert "权限拒绝" in await _create_schedule_impl("冻结测试", "0 9 * * *", "hi")
        assert "权限拒绝" in await _save_to_notebook_impl("冻结笔记", "内容", "架构知识库")
    finally:
        CURRENT_CTX.reset(tok)

