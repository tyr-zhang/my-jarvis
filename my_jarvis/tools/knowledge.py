"""知识库 agent 工具：列出、登记与同步已登记的代码仓库。

检索代码用 codegraph_* 工具；本模块负责「更新」侧动作，全部过 guard() 与审计。
登记会从公开地址克隆外部代码到本机，因此是写动作且固定触发人工确认。
"""

from __future__ import annotations

import asyncio
import time

from agents import function_tool

from my_jarvis.knowledge import registry as kb
from my_jarvis.knowledge import sync as kb_sync
from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard

_MAX_OUT = 6000


async def _guard(tool_name: str, risk: str, summary: str, extra: dict | None = None):
    call = {"tool": tool_name, "risk": risk, **(extra or {})}
    try:
        return await guard(call, summary), ""
    except PermissionDenied as e:
        return None, f"权限拒绝：{e}"


def _finish(row_id, started: float, ok: bool, text: str) -> str:
    ctx = CURRENT_CTX.get()
    if ctx and row_id is not None:
        ctx.store.audit_set_result(
            row_id, 0 if ok else 1, int((time.monotonic() - started) * 1000)
        )
    return text[:_MAX_OUT]


async def _list_repos_impl() -> str:
    """列出知识库已登记的仓库及其同步/索引状态（只读）。

    返回每行一个仓库：id、工程名、URL、状态、索引状态、上次同步、提交与错误。
    """
    started = time.monotonic()
    row_id, err = await _guard("knowledge_list_repos", "readonly", "查看知识库仓库清单")
    if err:
        return err
    repos = await asyncio.to_thread(kb.load_repos)
    if not repos:
        return _finish(row_id, started, True, "知识库暂无已登记仓库")
    lines = []
    for r in repos:
        lines.append(
            f"- {r.get('id')} | {r.get('name')} | {r.get('url')} | "
            f"status={r.get('status')} | index={r.get('index_state', 'pending')} | "
            f"last_sync={r.get('last_sync_at') or '—'} | commit={r.get('last_commit') or '—'}"
            + (f" | error={r.get('last_error')}" if r.get("last_error") else "")
            + (f" | index_error={r.get('index_error')}" if r.get("index_error") else "")
        )
    return _finish(row_id, started, True, "\n".join(lines))


async def _add_repo_impl(url: str, ref: str = "") -> str:
    """登记一个公开 https / git 协议仓库并自动克隆、更新 codegraph 索引（需人工确认）。

    url: 公开 https:// 或 git:// 仓库地址（不接受内网、SSH、本地路径）
    ref: 可选分支名
    """
    started = time.monotonic()
    row_id, err = await _guard("knowledge_add_repo", "write", "登记并克隆外部代码仓库")
    if err:
        return err
    try:
        repo = await asyncio.to_thread(kb.add_repo, str(url or ""), str(ref or ""))
    except ValueError as e:
        return _finish(row_id, started, False, f"参数错误：{e}")
    result = await kb_sync.sync_repo(repo["id"])
    index = result.get("index", {})
    text = (
        f"已登记 {repo['name']} ({repo['id']})：{repo['url']}\n"
        f"git 同步 {'成功' if result.get('ok') else '失败'}："
        f"{result.get('detail') or result.get('commit')}\n"
        f"codegraph 索引：{index.get('command') or '未运行'} · "
        f"{'成功' if index.get('ok') else index.get('detail')}"
    )
    return _finish(row_id, started, bool(result.get("ok")), text)


async def _sync_repo_impl(repo_id: str) -> str:
    """立即同步一个已登记仓库（git pull + codegraph 索引更新）。

    repo_id: 已登记仓库 id（用 knowledge_list_repos 查）
    """
    started = time.monotonic()
    row_id, err = await _guard(
        "knowledge_sync_repo",
        "write",
        f"同步知识库仓库 {repo_id}",
        {"repo_id": repo_id},
    )
    if err:
        return err
    result = await kb_sync.sync_repo(str(repo_id or ""))
    index = result.get("index", {})
    text = (
        f"{result.get('id')}：{'同步成功' if result.get('ok') else '同步失败'} · "
        f"{result.get('detail') or result.get('commit') or ''}\n"
        f"codegraph 索引：{index.get('command') or '未运行'} · "
        f"{'成功' if index.get('ok') else index.get('detail')}"
    )
    return _finish(row_id, started, bool(result.get("ok")), text)


async def _sync_all_impl() -> str:
    """立即同步全部已登记仓库（git pull + codegraph 索引更新）。"""
    started = time.monotonic()
    row_id, err = await _guard("knowledge_sync_all", "write", "同步全部知识库仓库")
    if err:
        return err
    result = await kb_sync.sync_all()
    return _finish(row_id, started, bool(result.get("ok")), result["summary"])


knowledge_list_repos = function_tool(
    _list_repos_impl, name_override="knowledge_list_repos"
)
knowledge_add_repo = function_tool(_add_repo_impl, name_override="knowledge_add_repo")
knowledge_sync_repo = function_tool(
    _sync_repo_impl, name_override="knowledge_sync_repo"
)
knowledge_sync_all = function_tool(_sync_all_impl, name_override="knowledge_sync_all")
