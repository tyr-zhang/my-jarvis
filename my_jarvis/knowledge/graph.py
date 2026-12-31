"""codegraph CLI 运行器：agent 侧只包装只读查询命令，索引由同步流程维护。

`update_index()` 只在代码同步成功之后调用（首次 `init -y`，之后 `sync -q`），
不是 agent 工具；查询类 agent 工具永远不会创建或重建索引。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from my_jarvis.knowledge import registry

QUERY_COMMANDS = frozenset(
    {
        "files",
        "status",
        "query",
        "explore",
        "context",
        "node",
        "callers",
        "callees",
        "impact",
        "affected",
    }
)
_MAX_OUT_CHARS = 20_000
_MAX_ARG_CHARS = 2000
_TIMEOUT = 90
_INDEX_TIMEOUT = 600

# 命令 → 允许的选项（内部名 → CLI flag）；不在表内的参数一律丢弃。
_OPTIONS: dict[str, dict[str, str]] = {
    "files": {
        "filter": "--filter",
        "pattern": "--pattern",
        "format": "--format",
        "max_depth": "--max-depth",
        "no_metadata": "--no-metadata",
        "json_output": "-j",
    },
    "status": {"json_output": "-j"},
    "query": {"limit": "-l", "kind": "-k", "json_output": "-j"},
    "explore": {"max_files": "--max-files"},
    "context": {"format": "-f", "max_nodes": "-n", "no_code": "--no-code"},
    "node": {
        "file": "-f",
        "offset": "--offset",
        "limit": "--limit",
        "symbols_only": "--symbols-only",
    },
    "callers": {"limit": "-l", "json_output": "-j"},
    "callees": {"limit": "-l", "json_output": "-j"},
    "impact": {"depth": "-d", "json_output": "-j"},
    "affected": {"depth": "-d", "filter": "-f", "quiet": "-q", "json_output": "-j"},
}
_BOOL_OPTIONS = frozenset(
    {"no_metadata", "json_output", "no_code", "symbols_only", "quiet"}
)
_INT_OPTIONS: dict[str, int] = {
    "limit": 200,
    "offset": 100000,
    "max_files": 50,
    "max_nodes": 50,
    "max_depth": 10,
    "depth": 10,
}
_FORMAT_OPTIONS: dict[str, frozenset[str]] = {
    "files": frozenset({"tree", "flat", "grouped"}),
    "context": frozenset({"markdown", "json"}),
}
_PATH_OPTIONS = frozenset({"file", "filter"})
_KIND_MAX = 64


def find_codegraph() -> Path | None:
    """可选外部二进制：环境变量覆盖 → PATH → 平台常见位置。"""
    override = os.environ.get("JARVIS_CODEGRAPH_BIN", "").strip()
    if override:
        p = Path(override).expanduser()
        return p if p.is_file() else None
    found = shutil.which("codegraph")
    if found:
        return Path(found)
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        cand = (
            local / "Programs" / "codegraph" / "codegraph.cmd" if str(local) else None
        )
        return cand if cand and cand.is_file() else None
    for cand in (
        Path.home() / ".local" / "bin" / "codegraph",
        Path.home() / ".codegraph" / "current" / "bin" / "codegraph",
    ):
        if cand.is_file():
            return cand
    return None


def _clamp_int(key: str, value: object) -> int:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(n, _INT_OPTIONS[key]))


def _safe_positional(value: object) -> str:
    text = str(value or "")
    if not text or len(text) > _MAX_ARG_CHARS or text.startswith("-"):
        raise registry.KnowledgeError("查询参数不合法（不能为空、以 - 开头或过长）")
    return text


def _repo_path(value: str, root: Path) -> str:
    """把仓库内相对路径规范化，并拒绝越界/符号链接。"""
    target = registry.kb_rel(root, value)
    return target.relative_to(root.resolve()).as_posix()


def build_argv(
    command: str,
    repo_id: str,
    options: dict | None = None,
    positionals: list[str] | None = None,
) -> list[str]:
    """拼装 argv 列表；`--path` 永远来自注册表，模型无法提供任意路径。"""
    if command not in QUERY_COMMANDS:
        raise registry.KnowledgeError(f"不支持的 codegraph 命令: {command}")
    binary = find_codegraph()
    if binary is None:
        raise registry.KnowledgeError(
            "未安装 codegraph CLI（可选外部工具）；安装后即可使用知识库查询工具"
        )
    repo = registry.get_repo(repo_id)
    if repo is None:
        raise registry.KnowledgeError(f"知识库仓库不存在: {repo_id}")
    target = registry.clone_dir(repo_id)
    argv = [str(binary), command]
    if command != "status":
        argv += ["-p", str(target)]
    for key, flag in _OPTIONS[command].items():
        value = (options or {}).get(key)
        if value in (None, "", False, 0):
            continue
        if key in _BOOL_OPTIONS:
            if value:
                argv.append(flag)
        elif key in _INT_OPTIONS:
            argv += [flag, str(_clamp_int(key, value))]
        elif key == "format":
            fmt = str(value)[:_KIND_MAX]
            if fmt not in _FORMAT_OPTIONS[command]:
                raise registry.KnowledgeError("输出格式不合法")
            argv += [flag, fmt]
        elif key == "kind":
            argv += [flag, _safe_positional(value)]
        elif key in _PATH_OPTIONS:
            argv += [flag, _repo_path(_safe_positional(value), target)]
        else:
            argv += [flag, _safe_positional(value)]
    for item in positionals or []:
        text = _safe_positional(item)
        if command == "affected":
            text = _repo_path(text, target)
        argv.append(text)
    if command == "status":
        argv.append(str(target))
    return argv


async def run_query(
    command: str,
    repo_id: str,
    options: dict | None = None,
    positionals: list[str] | None = None,
) -> dict:
    try:
        argv = build_argv(command, repo_id, options, positionals)
        target = registry.clone_dir(repo_id)
    except registry.KnowledgeError as e:
        return {
            "ok": False,
            "output": str(e),
            "exit_code": None,
            "duration_ms": 0,
            "truncated": False,
            "hint": "",
        }
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    started = time.monotonic()
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT,
            check=False,
            env=env,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return {
            "ok": False,
            "output": f"codegraph 查询超时或执行失败（{_TIMEOUT}s）: {e}",
            "exit_code": None,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "truncated": False,
            "hint": "",
        }
    out = str(result.stdout or "")
    if result.stderr:
        out += ("\n" if out else "") + str(result.stderr)
    truncated = len(out) > _MAX_OUT_CHARS
    if truncated:
        out = out[:_MAX_OUT_CHARS] + f"\n\n[已截断，原文共 {len(out)} 字符]"
    hint = ""
    if result.returncode != 0 and not (target / ".codegraph").is_dir():
        hint = "索引不存在：请在知识库页点「立即同步」自动更新 codegraph 索引"
    return {
        "ok": result.returncode == 0,
        "output": out or "（无输出）",
        "exit_code": result.returncode,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "truncated": truncated,
        "hint": hint,
    }


async def update_index(target: Path) -> dict:
    """代码同步后更新 codegraph 索引：无索引用 init -y，有索引用 sync -q。

    不是 agent 工具（agent 侧仍只有查询类命令）；未安装 CLI/超时/失败均不阻断 git 同步，
    由调用方把状态写入清单并在页面展示。
    """
    binary = find_codegraph()
    if binary is None:
        return {
            "ok": False,
            "skipped": True,
            "command": "",
            "detail": "未安装 codegraph CLI，跳过索引更新",
        }
    command = "sync" if (target / ".codegraph").is_dir() else "init"
    argv = [str(binary), command]
    argv += ["-q"] if command == "sync" else ["-y"]
    argv.append(str(target))
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    started = time.monotonic()
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_INDEX_TIMEOUT,
            check=False,
            env=env,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return {
            "ok": False,
            "skipped": False,
            "command": command,
            "detail": f"codegraph {command} 超时或执行失败（{_INDEX_TIMEOUT}s）: {e}",
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    detail = (str(result.stderr or "") or str(result.stdout or "")).strip()
    return {
        "ok": result.returncode == 0,
        "skipped": False,
        "command": command,
        "detail": (detail or "索引已更新")[:300],
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
