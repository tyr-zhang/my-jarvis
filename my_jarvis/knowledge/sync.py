"""知识库 Git 同步：登记后自动克隆、定时/手动更新。

所有 git 调用都是 argv 列表 + 显式 encoding，禁止 shell=True / Unix 专属命令；
网络操作统一走 asyncio.to_thread，避免阻塞 Gateway 事件循环。
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from datetime import datetime

from my_jarvis.knowledge import registry

log = logging.getLogger("jarvis.knowledge.sync")
_GIT_TIMEOUT = 300
_ERROR_MAX = 300
_LOCKS: dict[str, asyncio.Lock] = {}


async def _git(argv: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return await asyncio.to_thread(
        subprocess.run,
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT,
        check=False,
        env=env,
    )


def _err(result: subprocess.CompletedProcess) -> str:
    return str(result.stderr or result.stdout or "git 命令失败").strip()[:_ERROR_MAX]


def _clear_target(target) -> None:
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        import shutil

        shutil.rmtree(target, onerror=registry._rm_ro)


def _seed_disabled() -> bool:
    return (
        "pytest" in sys.modules
        or os.environ.get("JARVIS_NO_SEED")
        or os.environ.get("JARVIS_NO_KB_SYNC")
    )


async def sync_repo(repo_id: str) -> dict:
    """克隆或更新单个仓库；失败只落 last_error，不抛异常。"""
    repo = registry.get_repo(repo_id)
    if repo is None:
        return {"ok": False, "id": repo_id, "detail": "仓库不存在"}
    lock = _LOCKS.setdefault(repo_id, asyncio.Lock())
    if lock.locked():
        return {"ok": False, "id": repo_id, "detail": "同步进行中"}
    async with lock:
        try:
            registry.update_state(repo_id, sync_state="running", last_error="")
            target = registry.clone_dir(repo_id)
            if (target / ".git").is_dir():
                argv = [
                    "git",
                    "-C",
                    str(target),
                    "-c",
                    "core.autocrlf=false",
                    "pull",
                    "--ff-only",
                ]
            else:
                _clear_target(target)
                argv = [
                    "git",
                    "-c",
                    "core.autocrlf=false",
                    "clone",
                    "--depth",
                    "1",
                    "--single-branch",
                    "--no-tags",
                ]
                if repo.get("ref"):
                    argv += ["--branch", str(repo["ref"])]
                argv += [str(repo["url"]), str(target)]
            result = await _git(argv)
            if result.returncode != 0:
                raise ValueError(_err(result))
            head = await _git(["git", "-C", str(target), "rev-parse", "HEAD"])
            if head.returncode != 0:
                raise ValueError(_err(head))
            files, size = registry.repo_size(target)
            # 代码同步成功后再更新 codegraph 索引（init -y / sync -q），失败不回滚 git 结果。
            from my_jarvis.knowledge import graph

            index = await graph.update_index(target)
            index_state = (
                "ready" if index["ok"] else ("skipped" if index["skipped"] else "error")
            )
            registry.update_state(
                repo_id,
                sync_state="idle",
                status="ready",
                last_sync_at=datetime.now().isoformat(),
                last_commit=(head.stdout or "").strip()[:12],
                file_count=files,
                size_bytes=size,
                last_error="",
                index_state=index_state,
                index_command=index["command"],
                index_error="" if index["ok"] else str(index["detail"])[:_ERROR_MAX],
                last_index_at=datetime.now().isoformat() if index["ok"] else "",
            )
            return {
                "ok": True,
                "id": repo_id,
                "name": repo.get("name", ""),
                "commit": (head.stdout or "").strip()[:12],
                "index": index,
            }
        except (subprocess.TimeoutExpired, OSError, ValueError) as e:
            detail = str(e)[:_ERROR_MAX]
            registry.update_state(
                repo_id, sync_state="idle", status="error", last_error=detail
            )
            log.warning("knowledge sync failed repo=%s: %s", repo_id, detail)
            return {"ok": False, "id": repo_id, "detail": detail}


async def sync_all() -> dict:
    """串行同步全部来源；供 cron 与「同步全部」按钮调用，从不出错中断。"""
    results = [await sync_repo(str(r.get("id") or "")) for r in registry.load_repos()]
    ok = sum(1 for r in results if r.get("ok"))
    idx_ok = sum(1 for r in results if r.get("index", {}).get("ok"))
    return {
        "ok": ok == len(results),
        "results": results,
        "summary": (
            f"知识库同步完成：成功 {ok}/{len(results)}，"
            f"codegraph 索引更新 {idx_ok}/{len(results)}"
        ),
    }


def startup_recover() -> None:
    """同步版重启恢复，供 lifespan 在启动其它任务前调用。"""
    registry.recover()


async def startup_sync_missing() -> None:
    """只补拉缺失克隆，且测试/CI/显式门禁下绝不联网。"""
    startup_recover()
    if _seed_disabled():
        return
    missing = [
        str(r.get("id")) for r in registry.load_repos() if r.get("status") == "missing"
    ]
    if missing:
        await sync_all()
