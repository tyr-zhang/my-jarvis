"""跨平台原生文档读取工具（PDF / DOCX / PPTX / XLSX / HTML / CSV / 文本）。

复用 my_jarvis.notebooks.extract 的成熟抽取器（零新增依赖），避免 AI 在
run_command 里临时拼 python -c 脚本踩缺包或编码坑。
"""

from __future__ import annotations

from agents import function_tool

from my_jarvis.notebooks.extract import extract_text, max_bytes_for
from my_jarvis.notebooks.registry import NotebookError
from my_jarvis.tools.context import PermissionDenied, guard
from my_jarvis.tools.files import _resolve_path
from my_jarvis.tools.offload import offload_if_large

_MAX_DOC_CHARS = 40_000


async def _read_document_impl(
    path: str,
    offset_chars: int = 0,
    max_chars: int = 16000,
) -> str:
    """读取并抽取本地办公文档内容（支持 .pdf / .docx / .pptx / .xlsx / .html / .csv / .md / .txt）。

    读取 PDF、Word、Excel、PPT 时优先用本工具（比 run_command 写脚本更快更稳，且全平台一致）。

    path: 文档路径（绝对路径、~ 路径或相对当前工作区路径）
    offset_chars: 起始字符偏移（用于超长文档分页继续读取，默认 0）
    max_chars: 单次最多返回字符数（默认 16000，上限 40000）
    """
    try:
        target = _resolve_path(path)
    except ValueError as e:
        return f"参数错误：{e}"

    try:
        await guard(
            {"tool": "read_document", "path": str(target), "risk": "readonly"},
            f"读取文档 {target.name}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    if not target.exists():
        return f"文件不存在：{target}"
    if target.is_dir():
        return f"目标是目录而非文档（请改用 glob_files）：{target}"

    try:
        size = target.stat().st_size
    except OSError as e:
        return f"无法访问文件：{e}"

    limit_bytes = max_bytes_for(target.name)
    if size > limit_bytes:
        return f"文件过大（{size} 字节，上限 {limit_bytes} 字节），请先拆分或压缩：{target}"

    try:
        raw = target.read_bytes()
    except OSError as e:
        return f"读取失败：{e}"

    try:
        text = extract_text(target.name, raw)
    except NotebookError as e:
        return f"文档解析失败：{e}"

    total = len(text)
    start = max(0, int(offset_chars or 0))
    cap = max(500, min(int(max_chars or 16000), _MAX_DOC_CHARS))
    if start >= total:
        return f"起始偏移 {start} 超出文档总长度（共 {total} 字符）：{target}"

    chunk = text[start : start + cap]
    end = start + len(chunk)
    header = f"[{target}] 字符 {start}-{end} / 共 {total} 字符"
    if end < total:
        header += f"（后续还有 {total - end} 字符，可传 offset_chars={end} 继续读取）"
    return offload_if_large(f"{header}\n\n{chunk}", label="read_document")


read_document = function_tool(_read_document_impl, name_override="read_document")
