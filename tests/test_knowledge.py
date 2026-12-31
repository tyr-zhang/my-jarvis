"""知识库：来源登记/克隆/同步 API 与 cron（不含页面试查）。"""

from __future__ import annotations

import asyncio
import importlib
import io
import subprocess
import zipfile
from pathlib import Path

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

    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod, paths


@pytest.fixture()
def fake_git(monkeypatch):
    """记录 git argv；克隆时在目标目录造一个假的 .git 与 README（不联网）。"""
    calls: list[tuple[list[str], dict]] = []

    def run(argv, **kwargs):
        calls.append((list(argv), kwargs))
        if "clone" in argv:
            dest = Path(argv[-1])
            (dest / ".git").mkdir(parents=True, exist_ok=True)
            (dest / "README.md").write_text("hello knowledge", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout="abc123def456\n", stderr="")

    monkeypatch.setattr("my_jarvis.knowledge.sync.subprocess.run", run)
    return calls


def _headers(app_mod):
    return {"X-Jarvis-Token": app_mod.TOKEN}


def test_kb_requires_token(client):
    c, _, _ = client
    for method, path in (
        ("get", "/api/knowledge/repos"),
        ("get", "/api/knowledge/status"),
        ("post", "/api/knowledge/sync"),
    ):
        assert getattr(c, method)(path).status_code == 401, (method, path)


def test_kb_repo_crud_and_url_validation(client, fake_git):
    c, app_mod, paths = client
    h = _headers(app_mod)
    url = "https://github.com/example/knowledge-repo"
    r = c.post("/api/knowledge/repos", headers=h, json={"url": url})
    assert r.status_code == 200, r.text
    rid = r.json()["repo"]["id"]
    assert rid.startswith("kb-") and r.json()["sync"]["ok"] is True
    assert r.json()["repo"]["name"] == "knowledge-repo"  # 由 URL 推导，无需填名称
    assert (paths.KNOWLEDGE_REPOS_DIR / "knowledge-repo" / ".git").is_dir()
    assert (
        c.get("/api/knowledge/repos", headers=h).json()["items"][0]["last_commit"]
        == "abc123def456"
    )

    for bad in (
        "http://github.com/example/repo",
        "https://127.0.0.1/x/y",
        "git@github.com:example/repo.git",
        "ext::sh -c echo hi",
        "-u=https://github.com/a/b",
        "file:///tmp/repo",
    ):
        assert (
            c.post("/api/knowledge/repos", headers=h, json={"url": bad}).status_code
            == 400
        ), bad
    assert (
        c.post("/api/knowledge/repos", headers=h, json={"url": url}).status_code == 400
    )

    assert (
        c.put(f"/api/knowledge/repos/{rid}", headers=h, json={"ref": "dev"}).json()[
            "repo"
        ]["ref"]
        == "dev"
    )
    assert (
        c.put(
            "/api/knowledge/repos/kb-missing", headers=h, json={"ref": "x"}
        ).status_code
        == 404
    )
    assert c.delete(f"/api/knowledge/repos/{rid}", headers=h).json() == {"ok": True}
    assert not (paths.KNOWLEDGE_REPOS_DIR / "knowledge-repo").exists()
    assert c.delete(f"/api/knowledge/repos/{rid}", headers=h).status_code == 404


def test_kb_supports_git_protocol_and_derives_name(client, fake_git):
    c, app_mod, _ = client
    h = _headers(app_mod)
    git_url = "git://github.com/example/git-protocol-repo.git"
    r = c.post("/api/knowledge/repos", headers=h, json={"url": git_url})
    assert r.status_code == 200, r.text
    assert r.json()["repo"]["name"] == "git-protocol-repo"
    assert any(git_url in argv for argv, _ in fake_git if "clone" in argv)


def test_kb_clone_dir_uses_project_name_and_rejects_duplicate(client, fake_git):
    c, app_mod, paths = client
    h = _headers(app_mod)
    r = c.post(
        "/api/knowledge/repos",
        headers=h,
        json={"url": "https://github.com/example/my-project.git"},
    )
    assert r.status_code == 200, r.text
    assert (paths.KNOWLEDGE_REPOS_DIR / "my-project" / ".git").is_dir()
    # 不同地址推导出同一工程名 → 拒绝（目录不能共用）
    dup = c.post(
        "/api/knowledge/repos",
        headers=h,
        json={"url": "git://github.com/other/my-project.git"},
    )
    assert dup.status_code == 400 and "同名工程" in dup.json()["detail"]


def test_kb_clone_uses_argv_list_with_encoding_and_no_shell(client, fake_git):
    c, app_mod, _ = client
    c.post(
        "/api/knowledge/repos",
        headers=_headers(app_mod),
        json={"url": "https://github.com/example/repo", "ref": "main"},
    )
    clone = next(a for a, _ in fake_git if "clone" in a)
    assert clone[:2] == ["git", "-c"]
    assert "--depth" in clone and "1" in clone and "--branch" in clone
    assert clone[-1].endswith("repo")  # 克隆目录按工程名存放
    kwargs = next(k for a, k in fake_git if "clone" in a)
    assert kwargs["encoding"] == "utf-8" and kwargs["check"] is False
    assert not kwargs.get("shell") and kwargs["timeout"] > 0
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_kb_sync_pull_and_error_are_recorded(client, fake_git, monkeypatch):
    c, app_mod, _ = client
    h = _headers(app_mod)
    rid = c.post(
        "/api/knowledge/repos",
        headers=h,
        json={"url": "https://github.com/example/repo"},
    ).json()["repo"]["id"]
    fake_git.clear()
    assert c.post(f"/api/knowledge/repos/{rid}/sync", headers=h).json()["ok"] is True
    assert "pull" in fake_git[0][0] and "--ff-only" in fake_git[0][0]

    def failing(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="network down")

    monkeypatch.setattr("my_jarvis.knowledge.sync.subprocess.run", failing)
    assert c.post("/api/knowledge/sync", headers=h).json()["ok"] is False
    row = c.get("/api/knowledge/repos", headers=h).json()["items"][0]
    assert row["status"] == "error" and "network down" in row["last_error"]
    assert row["sync_state"] == "idle"


def test_kb_containment_and_recover(client, fake_git):
    from my_jarvis.knowledge import registry

    _, _, paths = client
    with pytest.raises(registry.KnowledgeError):
        registry.clone_dir("../escape")
    root = paths.KNOWLEDGE_REPOS_DIR
    with pytest.raises(registry.KnowledgeError):
        registry.kb_rel(root, "../outside.py")
    with pytest.raises(registry.KnowledgeError):
        registry.kb_rel(root, "/etc/passwd")
    assert registry.kb_rel(root, "src/main.py").is_relative_to(root.resolve())

    repos = registry.load_repos()
    repos.append({"id": "kb-interrupt", "sync_state": "running", "status": "ready"})
    registry.save_state(repos)
    registry.recover()
    row = next(r for r in registry.load_repos() if r["id"] == "kb-interrupt")
    assert row["sync_state"] == "idle" and row["status"] == "missing"


def test_kb_cron_task_is_registered(client, fake_git):
    c, app_mod, _ = client
    h = _headers(app_mod)
    status = c.get("/api/knowledge/status", headers=h).json()
    assert status["cron"] == "0 */6 * * *"
    assert status["max_repos"] == 20 and status["count"] == 0
    job = next(s for s in app_mod.scheduler.list_schedules() if s["id"] == "kb-sync-6h")
    assert job["kind"] == "knowledge_sync" and job["enabled"] == 1
    assert job["next_run_at"]


def test_kb_trial_query_endpoint_is_removed(client, fake_git):
    """页面试查已取消：不再有 /api/knowledge/query 与 trial_query 辅助函数。"""
    from my_jarvis.tools import codegraph as tools_mod

    c, app_mod, _ = client
    r = c.post(
        "/api/knowledge/query",
        headers=_headers(app_mod),
        json={"repo_id": "kb-any", "command": "files", "args": {}},
    )
    assert r.status_code in (404, 405)  # 无路由；静态挂载对非 GET 返回 405
    assert not hasattr(tools_mod, "trial_query")
    assert "codegraph_trial" not in (
        Path(__file__).resolve().parent.parent / "my_jarvis" / "tools" / "codegraph.py"
    ).read_text(encoding="utf-8")


def test_kb_backup_excludes_clone_dirs(client, fake_git):
    c, app_mod, _ = client
    c.post(
        "/api/knowledge/repos",
        headers=_headers(app_mod),
        json={"url": "https://github.com/example/repo"},
    )
    r = c.get("/api/backup/export", headers=_headers(app_mod))
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert not any(n.startswith("knowledge/") for n in zf.namelist())


def test_kb_startup_sync_is_inert_under_pytest(client, fake_git, monkeypatch):
    from my_jarvis.knowledge import sync as kb_sync

    async def forbidden():
        raise AssertionError("startup sync must not run under pytest")

    monkeypatch.setattr(kb_sync, "sync_all", forbidden)
    asyncio.run(kb_sync.startup_sync_missing())


def _index_fake_git(monkeypatch, calls, *, index_rc=0):
    """git 与 codegraph 共用一个 argv 记录器；init 时造 .codegraph 目录。"""

    def run(argv, **kwargs):
        calls.append(list(argv))
        if "clone" in argv:
            dest = Path(argv[-1])
            (dest / ".git").mkdir(parents=True, exist_ok=True)
            (dest / "README.md").write_text("hello", encoding="utf-8")
            return subprocess.CompletedProcess(
                argv, 0, stdout="abc123def456\n", stderr=""
            )
        if "rev-parse" in argv:
            return subprocess.CompletedProcess(
                argv, 0, stdout="abc123def456\n", stderr=""
            )
        if len(argv) > 1 and argv[1] in ("init", "sync"):
            if argv[1] == "init" and index_rc == 0:
                (Path(argv[-1]) / ".codegraph").mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(
                argv, index_rc, stdout="", stderr="index failed" if index_rc else ""
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr("my_jarvis.knowledge.sync.subprocess.run", run)


def test_kb_sync_updates_codegraph_index(client, monkeypatch, tmp_path):
    c, app_mod, _ = client
    h = _headers(app_mod)
    fake_bin = tmp_path / "codegraph"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CODEGRAPH_BIN", str(fake_bin))
    calls: list[list[str]] = []
    _index_fake_git(monkeypatch, calls)
    r = c.post(
        "/api/knowledge/repos",
        headers=h,
        json={"url": "https://github.com/example/indexed-repo"},
    )
    assert r.status_code == 200 and r.json()["sync"]["index"]["ok"] is True
    first = [a for a in calls if len(a) > 1 and a[1] in ("init", "sync")]
    assert len(first) == 1 and first[0][1] == "init" and "-y" in first[0]
    assert first[0][0] == str(fake_bin) and first[0][-1].endswith("indexed-repo")
    row = c.get("/api/knowledge/repos", headers=h).json()["items"][0]
    assert row["index_state"] == "ready" and row["index_command"] == "init"
    assert row["last_index_at"]

    rid = row["id"]
    calls.clear()
    assert c.post(f"/api/knowledge/repos/{rid}/sync", headers=h).json()["ok"] is True
    second = [a for a in calls if len(a) > 1 and a[1] in ("init", "sync")]
    assert len(second) == 1 and second[0][1] == "sync" and "-q" in second[0]
    row = c.get("/api/knowledge/repos", headers=h).json()["items"][0]
    assert row["index_command"] == "sync" and row["index_state"] == "ready"


def test_kb_index_failure_or_missing_cli_does_not_fail_git_sync(
    client, monkeypatch, tmp_path
):
    c, app_mod, _ = client
    h = _headers(app_mod)
    fake_bin = tmp_path / "codegraph"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CODEGRAPH_BIN", str(fake_bin))
    calls: list[list[str]] = []
    _index_fake_git(monkeypatch, calls, index_rc=1)
    r = c.post(
        "/api/knowledge/repos",
        headers=h,
        json={"url": "https://github.com/example/broken-index"},
    )
    assert r.json()["sync"]["ok"] is True
    assert r.json()["sync"]["index"]["ok"] is False
    row = c.get("/api/knowledge/repos", headers=h).json()["items"][0]
    assert row["status"] == "ready" and row["index_state"] == "error"
    assert "index failed" in row["index_error"]

    monkeypatch.setenv("JARVIS_CODEGRAPH_BIN", str(tmp_path / "missing"))
    monkeypatch.setattr("my_jarvis.knowledge.graph.shutil.which", lambda _: None)
    monkeypatch.setattr("my_jarvis.knowledge.graph.sys.platform", "win32")
    assert c.post("/api/knowledge/sync", headers=h).json()["ok"] is True
    row = c.get("/api/knowledge/repos", headers=h).json()["items"][0]
    assert row["index_state"] == "skipped" and "未安装 codegraph" in row["index_error"]
    assert (
        "codegraph 索引更新"
        in c.post("/api/knowledge/sync", headers=h).json()["summary"]
    )
