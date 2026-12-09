"""技能市场 / zip 上传 / 技能包附件 测试。"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from tests.test_flows import client  # noqa: F401  复用 fixture


def _mk_market_skill(base: Path, name: str, body: str = "how to x") -> Path:
    d = base / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} 方法论\n---\n\n# {name}\n{body}\n",
        encoding="utf-8")
    return d


class TestMarket:
    def test_sources_and_scan(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "m-skill-a")
        import my_jarvis.skills.market as market
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(market_dir)},
            # 旧模板遗留的同名条目（错误 URL）：被同名精选源去重跳过
            {"name": "anthropic-skills", "type": "git",
             "url": "https://github.com/anthropic/skills"}]})
        srcs = market.market_sources()
        assert [x["name"] for x in srcs] == [
            "anthropic-skills", "agent-browser", "diagram-design", "local-mkt"]
        assert all(x["curated"] is True and x["type"] == "git" for x in srcs[:3])
        assert srcs[0]["url"] == "https://github.com/anthropics/skills"  # 精选 URL 胜出
        entries = market.scan_market()
        names = {e.skill.name for e in entries}
        assert "m-skill-a" in names                  # local 源
        assert not names & set(sum(market.CURATED_SKILLS.values(), ()))  # 缓存未克隆
        inst = {e.skill.name: e.installed for e in entries}
        assert inst["m-skill-a"] is False

    def test_install_update_uninstall(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "m-skill-b")
        (market_dir / "m-skill-b" / "helper.sh").write_text("echo helper\n",
                                                            encoding="utf-8")
        # 上游 frontmatter 带非标准键：安装后必须原样保留
        (market_dir / "m-skill-b" / "SKILL.md").write_text(
            "---\nname: m-skill-b\ndescription: m-skill-b 方法论\n"
            "license: Apache-2.0\nallowed-tools:\n  - Bash\nmetadata:\n"
            "  version: '1.0'\n---\n\n# m-skill-b\nhow to x\n", encoding="utf-8")
        import my_jarvis.skills.market as market
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(market_dir)}]})
        # 安装（含附件）
        s = market.install_from_market("m-skill-b", "local-mkt")
        assert s.description == "m-skill-b 方法论"
        assert (s.root / "helper.sh").exists()
        assert s.market_source == "local-mkt"
        # frontmatter：溯源 + 上游键共存
        fm = (s.root / "SKILL.md").read_text(encoding="utf-8")
        assert "market_source: local-mkt" in fm
        assert "license: Apache-2.0" in fm and "allowed-tools" in fm
        assert "version:" in fm
        # 已装 → 拒绝重复
        with pytest.raises(ValueError):
            market.install_from_market("m-skill-b", "local-mkt")
        # 溯源更新（force）：上游删掉的文件不残留
        (market_dir / "m-skill-b" / "helper.sh").unlink()
        s2 = market.update_installed("m-skill-b")
        assert s2.name == "m-skill-b"
        assert not (s2.root / "helper.sh").exists()
        assert "license: Apache-2.0" in (s2.root / "SKILL.md").read_text(encoding="utf-8")
        # 卸载
        assert market.uninstall("m-skill-b") is True

    def test_refresh_non_git(self, tmp_path, monkeypatch):
        import asyncio

        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        import my_jarvis.skills.market as market
        monkeypatch.setattr(market, "MARKET_CACHE", None)
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(tmp_path)}]})
        r = asyncio.run(market.refresh_source("local-mkt"))
        assert r["ok"] is False and "无需刷新" in r["detail"]


def _seed_env(monkeypatch, tmp_path):
    """种子测试公共桩：隔离 SKILLS_DIR/DATA_DIR，不碰真实 git。"""
    import my_jarvis.gateway.paths as paths
    import my_jarvis.skills.market as market
    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(market, "MARKET_CACHE", None)
    monkeypatch.setattr(market, "_cfg", lambda: {"seed_on_start": True})
    monkeypatch.setattr(market, "_seed_disabled", lambda: False)
    return market


def _curated_names() -> set:
    import my_jarvis.skills.market as market
    return {n for skills in market.CURATED_SKILLS.values() for n in skills}


def _fake_refresh(monkeypatch, tmp_path, market, fail_sources=()):
    """假 refresh_source：直接在缓存目录放置含全部精选技能的假仓库（绝无网络）。"""
    async def fake(source_name):
        if source_name in fail_sources:
            return {"ok": False, "detail": "network down"}
        cache = tmp_path / "market" / source_name
        (cache / ".git").mkdir(parents=True, exist_ok=True)
        for skill in market.CURATED_SKILLS[source_name]:
            d = cache / "skills" / skill
            d.mkdir(parents=True, exist_ok=True)
            (d / "SKILL.md").write_text(
                f"---\nname: {skill}\ndescription: {skill} curated\n"
                f"license: Apache-2.0\n---\n\n# {skill}\nhow to\n", encoding="utf-8")
        return {"ok": True, "detail": "已同步"}
    monkeypatch.setattr(market, "refresh_source", fake)


class TestCuratedSeed:
    ALL = _curated_names()

    def test_seed_happy_path(self, tmp_path, monkeypatch):
        import asyncio
        market = _seed_env(monkeypatch, tmp_path)
        _fake_refresh(monkeypatch, tmp_path, market)
        asyncio.run(market.seed_curated_skills())
        installed = {s.name for s in market.load_skills()}
        assert self.ALL <= installed
        marker = json.loads((tmp_path / "market" / "seeded.json").read_text(
            encoding="utf-8"))
        assert set(marker["seeded"]) == self.ALL
        # 溯源 + 上游键保留
        pdf_fm = (tmp_path / "skills" / "pdf" / "SKILL.md").read_text(encoding="utf-8")
        assert "market_source: anthropic-skills" in pdf_fm
        assert "license: Apache-2.0" in pdf_fm

    def test_seed_respects_uninstall(self, tmp_path, monkeypatch):
        import asyncio
        market = _seed_env(monkeypatch, tmp_path)
        _fake_refresh(monkeypatch, tmp_path, market)
        asyncio.run(market.seed_curated_skills())
        assert market.uninstall("pdf") is True
        asyncio.run(market.seed_curated_skills())
        from my_jarvis.skills.registry import get_skill
        assert get_skill("pdf") is None  # 用户卸载优先：不装回
        rest = {s.name for s in market.load_skills()}
        assert self.ALL - {"pdf"} <= rest

    def test_seed_refresh_failure_retries_next_start(self, tmp_path, monkeypatch):
        import asyncio
        market = _seed_env(monkeypatch, tmp_path)
        _fake_refresh(monkeypatch, tmp_path, market, fail_sources={"anthropic-skills"})
        asyncio.run(market.seed_curated_skills())
        got = {s.name for s in market.load_skills()}
        assert {"agent-browser", "diagram-design"} <= got
        assert not ({"pptx", "pdf", "xlsx", "docx", "frontend-design"} & got)
        marker = json.loads((tmp_path / "market" / "seeded.json").read_text(
            encoding="utf-8"))
        assert not ({"pptx", "pdf"} & set(marker["seeded"]))  # 未标记 → 下次重试
        # 下次启动网络恢复 → 补装
        _fake_refresh(monkeypatch, tmp_path, market)
        asyncio.run(market.seed_curated_skills())
        assert self.ALL <= {s.name for s in market.load_skills()}

    def test_seed_partial_install_failure_continues(self, tmp_path, monkeypatch):
        import asyncio
        market = _seed_env(monkeypatch, tmp_path)
        _fake_refresh(monkeypatch, tmp_path, market)
        original = market.install_from_market

        def flaky(name, source, force=False):
            if name == "pdf":
                raise ValueError("boom")
            return original(name, source, force=force)
        monkeypatch.setattr(market, "install_from_market", flaky)
        asyncio.run(market.seed_curated_skills())
        marker = json.loads((tmp_path / "market" / "seeded.json").read_text(
            encoding="utf-8"))
        assert "pptx" in marker["seeded"] and "pdf" not in marker["seeded"]

    def test_seed_gate_inert_in_pytest(self, tmp_path, monkeypatch):
        """真实 gate（pytest 进程内恒关）：零网络、零落盘。"""
        import asyncio
        import subprocess as _sp

        import my_jarvis.gateway.paths as paths
        import my_jarvis.skills.market as market
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        monkeypatch.setattr(market, "MARKET_CACHE", None)
        calls = []
        monkeypatch.setattr(market.subprocess, "run",
                            lambda *a, **k: calls.append(a) or _sp.CompletedProcess(a[0], 0))
        asyncio.run(market.seed_curated_skills())
        assert calls == []
        assert not (tmp_path / "market" / "seeded.json").exists()


class TestUpdatable:
    def test_updatable_lifecycle(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "u-skill")
        (market_dir / "u-skill" / "ref.md").write_text("ref\n", encoding="utf-8")
        import my_jarvis.skills.market as market
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(market_dir)}]})

        def upd():
            e = next(x for x in market.scan_market() if x.skill.name == "u-skill")
            return e.updatable

        market.install_from_market("u-skill", "local-mkt")
        assert upd() is False
        # 市场副本正文变化 → 有更新
        (market_dir / "u-skill" / "SKILL.md").write_text(
            "---\nname: u-skill\ndescription: u\n---\n\n# u\nchanged\n",
            encoding="utf-8")
        assert upd() is True
        # 更新 → 恢复一致
        market.update_installed("u-skill")
        assert upd() is False
        # 已装副本改动附件 → 有更新（远端与本地有差异）
        market.add_bundle_file("u-skill", "extra.md", b"x")
        assert upd() is True
        market.update_installed("u-skill")
        assert upd() is False
        # 仅 market_source 值不同 → 仍一致（指纹剥离溯源键）
        md = tmp_path / "skills" / "u-skill" / "SKILL.md"
        md.write_text(md.read_text(encoding="utf-8").replace(
            "market_source: local-mkt", "market_source: other"), encoding="utf-8")
        assert upd() is False
        md.write_text(md.read_text(encoding="utf-8").replace(
            "market_source: other", "market_source: local-mkt"), encoding="utf-8")
        # CRLF 化附件 → 仍一致（换行归一）
        ref = tmp_path / "skills" / "u-skill" / "ref.md"
        ref.write_bytes(ref.read_bytes().replace(b"\n", b"\r\n"))
        assert upd() is False


class TestZipUpload:
    def _zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, content in files.items():
                z.writestr(name, content)
        return buf.getvalue()

    def test_install_from_zip(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills.market import install_from_zip
        zp = tmp_path / "p.zip"
        zp.write_bytes(self._zip({
            "SKILL.md": "---\nname: zip-skill\ndescription: zip 技能\n---\n\n# zip\n做某事\n",
            "scripts/run.sh": "echo run",
            "references/notes.md": "注意",
        }))
        s = install_from_zip(zp)
        assert s.name == "zip-skill"
        assert (s.root / "scripts/run.sh").exists()
        assert (s.root / "references/notes.md").exists()
        assert "做某事" in s.body and "name:" not in s.body[:80]  # 正文不含 frontmatter

    def test_zip_with_top_dir(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills.market import install_from_zip
        zp = tmp_path / "p2.zip"
        zp.write_bytes(self._zip({
            "bundle/SKILL.md": "---\nname: wrapped\ndescription: wrapped 技能\n---\n\n# w\n正文",
            "bundle/extra.txt": "x",
        }))
        s = install_from_zip(zp)
        assert s.name == "wrapped" and (s.root / "extra.txt").exists()

    def test_zip_rejects(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills.market import install_from_zip
        # 缺 SKILL.md
        zp = tmp_path / "bad1.zip"
        zp.write_bytes(self._zip({"a.txt": "x"}))
        with pytest.raises(ValueError):
            install_from_zip(zp)
        # 路径穿越
        zp2 = tmp_path / "bad2.zip"
        zp2.write_bytes(self._zip({"../evil.txt": "x"}))
        with pytest.raises(ValueError):
            install_from_zip(zp2)


class TestBundleFiles:
    def test_add_remove_attachment(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills.market import add_bundle_file, remove_bundle_file
        from my_jarvis.skills.registry import write_skill_doc
        write_skill_doc("att-skill", {"name": "att-skill", "description": "x", "body": "b"})
        p = add_bundle_file("att-skill", "scripts/go.sh", b"echo go")
        assert p == "scripts/go.sh"
        assert (tmp_path / "skills/att-skill/scripts/go.sh").exists()
        # 越界拒绝
        with pytest.raises(ValueError):
            add_bundle_file("att-skill", "../evil", b"x")
        # 删除（SKILL.md 不可删）
        assert remove_bundle_file("att-skill", "scripts/go.sh") is True
        with pytest.raises(ValueError):
            remove_bundle_file("att-skill", "SKILL.md")


class TestMarketAPI:
    def test_market_endpoints(self, client, tmp_path, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 本地市场源（写入配置）
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "api-skill")
        c.put("/api/config", headers=h, json={"skill_market": {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(market_dir)}]}})
        d = c.get("/api/market", headers=h).json()
        assert d["skills"], "market entries present"
        assert all("updatable" in s for s in d["skills"])
        assert any(s["name"] == "api-skill" and s["source"] == "local-mkt"
                   and s["installed"] is False for s in d["skills"])
        # 安装
        r = c.post("/api/market/install", headers=h,
                   json={"name": "api-skill", "source": "local-mkt"})
        assert r.status_code == 200, r.text
        got = c.get("/api/skills/api-skill", headers=h).json()
        assert got["name"] == "api-skill"
        assert got["market_source"] == "local-mkt"  # 溯源透出
        # 再装 → 400
        assert c.post("/api/market/install", headers=h,
                      json={"name": "api-skill", "source": "local-mkt"}).status_code == 400
        # 溯源更新
        assert c.post("/api/market/update", headers=h,
                      json={"name": "api-skill"}).status_code == 200
        # 非 git 源刷新 → detail 提示
        r = c.post("/api/market/refresh", headers=h, json={"source": "local-mkt"})
        assert r.status_code == 200 and r.json()["ok"] is False

    def test_git_update_refresh_fail_blocks(self, client, tmp_path, monkeypatch):
        """git 源更新：先刷新源；刷新失败 → 502，绝不从旧缓存重装。"""
        import my_jarvis.gateway.paths as paths
        import my_jarvis.skills.market as market
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 不联网：直接在缓存目录放置假 git 仓库（含技能包）
        cache = paths.DATA_DIR / "market" / "fake-git"
        d = cache / "skills" / "g-skill"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            "---\nname: g-skill\ndescription: g\n---\n\n# g\nv1\n", encoding="utf-8")
        c.put("/api/config", headers=h, json={"skill_market": {"sources": [
            {"name": "fake-git", "type": "git", "url": "https://example.com/x"}]}})
        r = c.post("/api/market/install", headers=h,
                   json={"name": "g-skill", "source": "fake-git"})
        assert r.status_code == 200, r.text
        # 刷新失败 → 更新被拒
        async def fail_refresh(_name):
            return {"ok": False, "detail": "network down"}
        monkeypatch.setattr(market, "refresh_source", fail_refresh)
        r = c.post("/api/market/update", headers=h, json={"name": "g-skill"})
        assert r.status_code == 502 and "刷新失败" in r.text
        assert "v1" in (paths.SKILLS_DIR / "g-skill" / "SKILL.md").read_text(
            encoding="utf-8")  # 未被旧缓存/新内容覆盖
        # 刷新恢复 → 更新成功
        async def ok_refresh(_name):
            return {"ok": True, "detail": "已同步"}
        monkeypatch.setattr(market, "refresh_source", ok_refresh)
        assert c.post("/api/market/update", headers=h,
                      json={"name": "g-skill"}).status_code == 200

    def test_upload_zip_endpoint(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("SKILL.md", "---\nname: up-skill\ndescription: 上传\n---\n\n# u\n做法\n")
            z.writestr("refs/a.md", "ref")
        r = c.post("/api/skills/upload", headers=h,
                   files={"file": ("skill.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "up-skill" and "refs/a.md" in r.json()["files"]
        got = c.get("/api/skills/up-skill", headers=h).json()
        assert got["files"] == ["refs/a.md"]

    def test_attachment_endpoints(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/skills", headers=h, json={
            "name": "att-api", "description": "x", "body": "# b\n做法"})
        r = c.post("/api/skills/att-api/files", headers=h,
                   files={"file": ("helper.sh", b"echo hi", "text/x-sh")})
        assert r.status_code == 200 and r.json()["path"] == "helper.sh"
        got = c.get("/api/skills/att-api", headers=h).json()
        assert "helper.sh" in got["files"]
        # 越界路径（form 传 path）→ 400
        r = c.post("/api/skills/att-api/files", headers=h,
                   data={"path": "../evil"}, files={"file": ("x", b"1", "text/plain")})
        assert r.status_code == 400
        # 删除附件
        r = c.request("DELETE", "/api/skills/att-api/files", headers=h,
                      json={"path": "helper.sh"})
        assert r.status_code == 200
        assert c.get("/api/skills/att-api", headers=h).json()["files"] == []


class TestMarketConfigHotReload:
    """回归：-m 启动造成 app.py 双导入 → 配置热更新只落在 __main__.CFG。"""

    def test_put_then_market_is_immediate(self, client, tmp_path):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "hot-skill")
        r = c.put("/api/config", headers=h, json={"skill_market": {"sources": [
            {"name": "hot-mkt", "type": "local", "path": str(market_dir)}]}})
        assert r.status_code == 200
        d = c.get("/api/market", headers=h).json()
        assert "hot-mkt" in [s["name"] for s in d["sources"]]
        assert any(s["name"] == "hot-skill" and s["source"] == "hot-mkt"
                   for s in d["skills"])
        # 热重载不能把配置退回旧值
        assert c.post("/api/reload", headers=h).status_code == 200
        assert "hot-mkt" in [s["name"] for s in
                             c.get("/api/market", headers=h).json()["sources"]]

    def test_minus_m_launch_has_one_cfg_and_hot_reload(self, tmp_path):
        """以 __main__ 身份执行 app.py（等价 -m 启动）：规范名导入必须复用同一模块。"""
        import os
        import subprocess
        import sys
        root = Path(__file__).parent.parent
        script = '''
import asyncio, runpy, sys
import uvicorn
uvicorn.run = lambda *a, **k: None          # 只装配模块，不启服务
ns = runpy.run_module("my_jarvis.gateway.app", run_name="__main__", alter_sys=True)
import my_jarvis.gateway.app as canon
assert canon.app is ns["app"], "duplicate FastAPI app object"
assert canon.CFG is ns["CFG"], "duplicate CFG object"
assert canon.store is ns["store"], "duplicate store singleton"
import my_jarvis.skills.market as market
asyncio.run(ns["config_put"](ns["ConfigIn"](skill_market={"sources": [
    {"name": "hot-mkt", "type": "git", "url": "https://example.com/x"}]}), None))
assert "hot-mkt" in [s["name"] for s in market.market_sources()], \\
    "config PUT did not reach market_sources without restart"
assert (canon.CFG.get("skill_market") or {}).get("sources")[0]["name"] == "hot-mkt"
'''
        env = {**os.environ, "JARVIS_HOME": str(tmp_path), "PYTHONPATH": str(root)}
        r = subprocess.run([sys.executable, "-c", script], cwd=str(root), env=env,
                           capture_output=True, encoding="utf-8",
                           errors="replace", timeout=120, check=False)
        assert r.returncode == 0, r.stdout + r.stderr


class TestMarketRefresh:
    """git 源刷新：线程化 / 编码 / 失败自愈 / 路径穿越防护。"""

    URL = "https://example.com/repo.git"

    def _market(self, monkeypatch, tmp_path, sources=None):
        from my_jarvis.gateway import paths
        from my_jarvis.skills import market
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        monkeypatch.setattr(market, "MARKET_CACHE", None)
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": sources or [
            {"name": "git-mkt", "type": "git", "url": self.URL}]})
        return market

    def _fake_run(self, monkeypatch, returncode=0, stderr=""):
        import subprocess
        import threading

        from my_jarvis.skills import market
        calls = []

        def fake(cmd, **kwargs):
            calls.append((cmd, kwargs, threading.current_thread().name))
            return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)
        monkeypatch.setattr(market.subprocess, "run", fake)
        return calls

    def test_clone_runs_in_thread_with_utf8_and_no_prompt(self, monkeypatch, tmp_path):
        import asyncio
        import threading
        market = self._market(monkeypatch, tmp_path)
        calls = self._fake_run(monkeypatch)
        r = asyncio.run(market.refresh_source("git-mkt"))
        assert r["ok"] is True and "未发现 SKILL.md" in r["detail"]
        assert len(calls) == 1
        cmd, kw, thread = calls[0]
        assert cmd == ["git", "-c", "core.autocrlf=false", "clone", "--depth", "1",
                       self.URL, str(tmp_path / "market" / "git-mkt")]
        assert kw["encoding"] == "utf-8" and kw["errors"] == "replace"
        assert kw["capture_output"] is True and kw["timeout"] == 300
        assert kw["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert thread != threading.main_thread().name   # 未阻塞事件循环

    def test_pull_when_cache_is_a_repo(self, monkeypatch, tmp_path):
        import asyncio
        market = self._market(monkeypatch, tmp_path)
        (tmp_path / "market" / "git-mkt" / ".git").mkdir(parents=True)
        calls = self._fake_run(monkeypatch)
        assert asyncio.run(market.refresh_source("git-mkt"))["ok"] is True
        assert calls[0][0] == ["git", "-C", str(tmp_path / "market" / "git-mkt"),
                               "-c", "core.autocrlf=false", "pull", "--ff-only"]

    def test_stale_cache_dir_is_cleaned_before_clone(self, monkeypatch, tmp_path):
        import asyncio
        market = self._market(monkeypatch, tmp_path)
        cache = tmp_path / "market" / "git-mkt"
        cache.mkdir(parents=True)
        (cache / "leftover").write_text("half clone", encoding="utf-8")
        calls = self._fake_run(monkeypatch)
        assert asyncio.run(market.refresh_source("git-mkt"))["ok"] is True
        assert not cache.exists()
        assert calls[0][0][3] == "clone"  # argv: git -c autocrlf clone …

    def test_failure_detail_has_url_and_permission_hint(self, monkeypatch, tmp_path):
        import asyncio
        market = self._market(monkeypatch, tmp_path)
        self._fake_run(monkeypatch, returncode=128,
                       stderr="fatal: remote error: GF Git: Repository not found.")
        r = asyncio.run(market.refresh_source("git-mkt"))
        assert r["ok"] is False
        assert self.URL in r["detail"] and "Repository not found" in r["detail"]
        assert "权限" in r["detail"]

    def test_traversal_source_name_is_rejected(self, monkeypatch, tmp_path):
        import asyncio
        market = self._market(monkeypatch, tmp_path, sources=[
            {"name": "../evil", "type": "git", "url": self.URL}])
        calls = self._fake_run(monkeypatch)
        r = asyncio.run(market.refresh_source("../evil"))
        assert r["ok"] is False and calls == []
        names = [s["name"] for s in market.market_sources()]
        assert "evil" not in names and "../evil" not in names  # 精选源恒在，穿越名被拒
        assert not (tmp_path / "market" / "evil").exists()
