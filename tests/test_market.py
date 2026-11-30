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
        f"---\nname: {name}\ndescription: {name} 方法论\n---\n\n# {name}\n{body}\n")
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
            {"name": "local-mkt", "type": "local", "path": str(market_dir)}]})
        srcs = market.market_sources()
        assert [x["name"] for x in srcs] == ["builtin", "local-mkt"]
        entries = market.scan_market()
        names = {e.skill.name for e in entries}
        assert "organize-downloads" in names        # builtin 源
        assert "m-skill-a" in names                  # local 源
        # builtin 技能已在加载路径 → installed=True；本地市场技能未安装
        inst = {e.skill.name: e.installed for e in entries}
        assert inst["organize-downloads"] is True and inst["m-skill-a"] is False

    def test_install_update_uninstall(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        market_dir = tmp_path / "market-src"
        _mk_market_skill(market_dir, "m-skill-b")
        (market_dir / "m-skill-b" / "helper.sh").write_text("echo helper\n")
        import my_jarvis.skills.market as market
        monkeypatch.setattr(market, "_cfg", lambda: {"sources": [
            {"name": "local-mkt", "type": "local", "path": str(market_dir)}]})
        # 安装（含附件）
        s = market.install_from_market("m-skill-b", "local-mkt")
        assert s.description == "m-skill-b 方法论"
        assert (s.root / "helper.sh").exists()
        # frontmatter 记录来源
        fm = (s.root / "SKILL.md").read_text()
        assert "market_source: local-mkt" in fm
        # 已装 → 拒绝重复
        with pytest.raises(ValueError):
            market.install_from_market("m-skill-b", "local-mkt")
        # 溯源更新（force）
        s2 = market.update_installed("m-skill-b")
        assert s2.name == "m-skill-b"
        # 卸载
        assert market.uninstall("m-skill-b") is True

    def test_refresh_non_git(self):
        import my_jarvis.skills.market as market
        import asyncio
        r = asyncio.run(market.refresh_source("builtin"))
        assert r["ok"] is False and "无需刷新" in r["detail"]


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
        assert any(s["name"] == "api-skill" and s["source"] == "local-mkt"
                   and s["installed"] is False for s in d["skills"])
        # 安装
        r = c.post("/api/market/install", headers=h,
                   json={"name": "api-skill", "source": "local-mkt"})
        assert r.status_code == 200, r.text
        got = c.get("/api/skills/api-skill", headers=h).json()
        assert got["name"] == "api-skill"
        # 再装 → 400
        assert c.post("/api/market/install", headers=h,
                      json={"name": "api-skill", "source": "local-mkt"}).status_code == 400
        # 溯源更新
        assert c.post("/api/market/update", headers=h,
                      json={"name": "api-skill"}).status_code == 200
        # 非 git 源刷新 → detail 提示
        r = c.post("/api/market/refresh", headers=h, json={"source": "local-mkt"})
        assert r.status_code == 200 and r.json()["ok"] is False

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
