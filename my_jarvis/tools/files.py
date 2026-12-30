"""跨平台原生文件工具集（Pathlib + UTF-8 + PermissionEngine 护栏）。

替代用 run_command 拼接 cat/heredoc/sed/ls/grep：
- 天然跨平台（macOS / Linux / Windows 行为一致）
- 写 JSON/脚本无 shell 转义风险
- 只读工具（read_file / glob_files / grep_files）与写工具（write_file / edit_file）
  在权限引擎中严格分层，避免只读探查触发不必要的 shell 确认弹窗。
"""

from __future__ import annotations

import re
from pathlib import Path

from agents import function_tool

from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard
from my_jarvis.tools.offload import offload_if_large

_SKIP_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
})
_MAX_GREP_FILE_BYTES = 2 * 1024 * 1024
_MAX_READ_LIMIT = 1000
_MAX_GLOB_RESULTS = 200
_MAX_GREP_MATCHES = 100


def _resolve_path(raw: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("路径不能为空")
    p = Path(text).expanduser()
    if not p.is_absolute():
        ctx = CURRENT_CTX.get()
        wd = getattr(ctx, "workspace_workdir", "") if ctx is not None else ""
        base = Path(wd).expanduser() if wd else Path.cwd()
        p = base / p
    return p.resolve()


def _is_binary_sample(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def _should_skip(path: Path, root: Path) -> bool:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts
    return any(part in _SKIP_DIRS for part in rel_parts)


async def _read_file_impl(path: str, offset: int = 1, limit: int = 200) -> str:
    """读取本地文本文件内容（带行号、支持分页，跨平台 UTF-8）。

    也适用于按需分段回读被 offload 落盘的长工具输出文件。

    path: 文件路径（绝对路径、~ 路径或相对当前工作区路径）
    offset: 起始行号（1 开始，默认 1）
    limit: 最多读取行数（默认 200，上限 1000）
    """
    try:
        target = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "read_file", "path": str(target), "risk": "readonly"},
            f"读取文件 {target.name}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if not target.exists():
        return f"文件不存在：{target}"
    if target.is_dir():
        return f"目标是目录而非文件（请改用 glob_files）：{target}"

    try:
        raw = target.read_bytes()
    except OSError as e:
        return f"读取失败：{e}"

    if _is_binary_sample(raw):
        return f"目标是二进制文件（{len(raw)} 字节），无法按文本读取（图片请用 read_image）：{target}"

    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    start = max(1, int(offset or 1))
    cap = max(1, min(int(limit or 200), _MAX_READ_LIMIT))
    end = min(total, start + cap - 1)
    if total == 0:
        return f"文件为空（0 行）：{target}"
    if start > total:
        return f"起始行 {start} 超出文件总行数（共 {total} 行）：{target}"

    body = "\n".join(f"{idx:>6}|{lines[idx - 1]}" for idx in range(start, end + 1))
    header = f"[{target}] 行 {start}-{end} / 共 {total} 行"
    if end < total:
        header += f"（后续还有 {total - end} 行，可传 offset={end + 1} 继续读取）"
    return offload_if_large(f"{header}\n{body}", label="read_file")


read_file = function_tool(_read_file_impl, name_override="read_file")


async def _write_file_impl(path: str, content: str) -> str:
    """将完整文本内容写入指定路径（UTF-8 编码，自动创建父目录）。

    写 JSON（如 content.json / meta.json）、配置或脚本时优先使用本工具，避免 shell 转义问题。

    path: 目标文件路径
    content: 完整文件内容
    """
    try:
        target = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "write_file", "path": str(target), "risk": "write"},
            f"写入文件 {target}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if target.exists() and target.is_dir():
        return f"目标是已存在的目录，无法覆盖写入：{target}"

    text = str(content if content is not None else "")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError as e:
        return f"写入失败：{e}"

    line_count = text.count("\n") + (1 if text else 0)
    byte_count = len(text.encode("utf-8"))
    return f"已写入 {target}（{line_count} 行，{byte_count} 字节）"


write_file = function_tool(_write_file_impl, name_override="write_file")


async def _edit_file_impl(
    path: str,
    old_text: str,
    new_text: str,
    replace_all: bool = False,
) -> str:
    """精确局部替换文件内容（UTF-8，安全替代 sed）。

    默认要求 old_text 在文件中唯一匹配，避免误改；若需全部替换设 replace_all=True。

    path: 目标文件路径
    old_text: 要被替换的原文本片段
    new_text: 替换后的新文本片段
    replace_all: 是否替换所有匹配项（默认 False）
    """
    if not old_text:
        return "参数错误：old_text 不能为空"
    if old_text == new_text:
        return "参数错误：old_text 与 new_text 相同，无需修改"

    try:
        target = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "edit_file", "path": str(target), "risk": "write"},
            f"编辑文件 {target}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if not target.exists():
        return f"文件不存在：{target}"
    if target.is_dir():
        return f"目标是目录而非文件：{target}"

    try:
        original = target.read_text(encoding="utf-8")
    except OSError as e:
        return f"读取失败：{e}"

    count = original.count(old_text)
    if count == 0:
        return f"未找到匹配的 old_text，文件未修改：{target}"
    if count > 1 and not replace_all:
        return (
            f"old_text 在文件中匹配了 {count} 处（不唯一），未修改。"
            "请补充更多上下文使其唯一，或传 replace_all=True。"
        )

    updated = (
        original.replace(old_text, new_text)
        if replace_all
        else original.replace(old_text, new_text, 1)
    )
    try:
        target.write_text(updated, encoding="utf-8")
    except OSError as e:
        return f"写入失败：{e}"

    replaced = count if replace_all else 1
    return f"已更新 {target}（替换 {replaced} 处）"


edit_file = function_tool(_edit_file_impl, name_override="edit_file")


async def _glob_files_impl(pattern: str = "*", path: str = ".") -> str:
    """按通配符查找文件或列出目录（跨平台，自动跳过 .git / node_modules / .venv 等目录）。

    pattern: glob 模式，如 "*"、"*.py"、"**/*.md"
    path: 搜索根目录（默认当前工作区目录）
    """
    pat = str(pattern or "*").strip() or "*"
    try:
        base = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "glob_files", "path": str(base), "risk": "readonly"},
            f"查找文件 {base} ({pat})",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if not base.exists():
        return f"目录不存在：{base}"
    if not base.is_dir():
        return f"路径不是目录：{base}"

    matches: list[str] = []
    truncated = False
    try:
        for entry in sorted(base.glob(pat)):
            if _should_skip(entry, base):
                continue
            rel = str(entry.relative_to(base))
            suffix = "/" if entry.is_dir() else ""
            matches.append(f"{rel}{suffix}")
            if len(matches) >= _MAX_GLOB_RESULTS:
                truncated = True
                break
    except OSError as e:
        return f"遍历失败：{e}"

    if not matches:
        return f"未找到匹配 {pat!r} 的文件（目录：{base}）"
    header = f"[{base}] 匹配 {pat!r} 共 {len(matches)}{'+' if truncated else ''} 项："
    return header + "\n" + "\n".join(matches)


glob_files = function_tool(_glob_files_impl, name_override="glob_files")


async def _grep_files_impl(
    pattern: str,
    path: str = ".",
    file_glob: str = "*",
) -> str:
    """在本地文本文件中按正则搜索内容（跨平台，自动跳过二进制与依赖目录）。

    pattern: 正则表达式
    path: 搜索文件或目录（默认当前工作区目录）
    file_glob: 当 path 是目录时，过滤文件名的 glob（如 "*.py"、"*.md"，默认 "*"）
    """
    if not pattern:
        return "参数错误：pattern 不能为空"
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return f"正则表达式语法错误：{e}"

    try:
        base = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "grep_files", "path": str(base), "risk": "readonly"},
            f"搜索文本 {pattern!r} @ {base}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if not base.exists():
        return f"路径不存在：{base}"

    if base.is_file():
        candidates = [base]
        root = base.parent
    else:
        root = base
        fg = str(file_glob or "*").strip() or "*"
        candidates = [
            p
            for p in sorted(base.rglob(fg))
            if p.is_file() and not _should_skip(p, base)
        ]

    hits: list[str] = []
    truncated = False
    for fp in candidates:
        try:
            if fp.stat().st_size > _MAX_GREP_FILE_BYTES:
                continue
            raw = fp.read_bytes()
        except OSError:
            continue
        if _is_binary_sample(raw):
            continue
        rel = str(fp.relative_to(root)) if fp != base else fp.name
        for lineno, line in enumerate(
            raw.decode("utf-8", errors="replace").splitlines(), start=1
        ):
            if regex.search(line):
                hits.append(f"{rel}:{lineno}: {line[:240]}")
                if len(hits) >= _MAX_GREP_MATCHES:
                    truncated = True
                    break
        if truncated:
            break

    if not hits:
        return f"未找到匹配 {pattern!r} 的内容（范围：{base}）"
    header = f"[{base}] 命中 {len(hits)}{'+' if truncated else ''} 处："
    return offload_if_large(header + "\n" + "\n".join(hits), label="grep_files")


grep_files = function_tool(_grep_files_impl, name_override="grep_files")
