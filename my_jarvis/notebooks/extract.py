"""上传来源的文本抽取：docx / pptx / xlsx / pdf / html / 纯文本 → 纯文本。

依赖取舍：pptx 用 python-pptx、xlsx 用 openpyxl、pdf 用 pypdf（均为现有
依赖）；docx 刻意不引 python-docx——docx 本质是 zip+XML，标准库
zipfile + ElementTree 抽取 word/document.xml 的 <w:t> 即可，零新增依赖。
旧二进制格式（.doc / .xls）没有可靠的纯 Python 抽取路径，明确报错引导
用户另存为新格式。
"""
from __future__ import annotations

import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from my_jarvis.notebooks.registry import NotebookError

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text", ".log", ".csv",
                 ".json", ".yaml", ".yml", ".xml", ".py", ".sh", ".sql"}
MAX_TEXT_BYTES = 2_000_000        # 纯文本上限（维持原值）
MAX_DOC_BYTES = 10_000_000        # 二进制文档（zip 容器 / pdf）上限

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XLSX_MAX_ROWS = 5000


def max_bytes_for(filename: str) -> int:
    return MAX_TEXT_BYTES if Path(filename).suffix.lower() in TEXT_SUFFIXES \
        else MAX_DOC_BYTES


def extract_text(filename: str, data: bytes) -> str:
    """按扩展名抽取文本；不支持/抽不到内容时抛 NotebookError。"""
    suffix = Path(filename or "").suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return _decode_text(data)
    if suffix in (".html", ".htm"):
        return _html_to_text(_decode_text(data))
    if suffix == ".pdf":
        return _pdf_to_text(data)
    if suffix == ".docx":
        return _docx_to_text(data)
    if suffix == ".pptx":
        return _pptx_to_text(data)
    if suffix in (".xlsx", ".xlsm"):
        return _xlsx_to_text(data)
    if suffix in (".doc", ".xls"):
        raise NotebookError(
            "不支持旧版二进制格式（.doc/.xls）——请先用 Office 另存为 .docx/.xlsx")
    # 其它扩展名：按纯文本兜底（沿用旧行为），但拒掉明显是二进制的
    if b"\x00" in data[:4096]:
        raise NotebookError(f"不支持的文件类型: {suffix or '(无扩展名)'}")
    return _decode_text(data)


def _decode_text(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise NotebookError("未能从文件中抽取到文本内容")
    return text


# ── HTML：剥标签保结构 ──

_HTML_SKIP = {"script", "style", "head", "noscript"}
_HTML_BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5",
               "h6", "section", "article", "header", "footer", "table",
               "ul", "ol", "pre", "blockquote"}


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _HTML_SKIP:
            self._skip += 1
        elif tag in _HTML_BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _HTML_SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data)


def _html_to_text(html: str) -> str:
    parser = _HTMLText()
    try:
        parser.feed(html)
    except Exception as e:  # noqa: BLE001 — 畸形 HTML 降级为剥标签后的残文
        raise NotebookError(f"HTML 解析失败: {str(e)[:120]}")
    text = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    if not text:
        raise NotebookError("未能从 HTML 中抽取到文本内容")
    return text


# ── DOCX：zip + XML（零依赖） ──

def _docx_to_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xml = zf.read("word/document.xml")
    except KeyError:
        raise NotebookError("不是有效的 .docx（缺少 word/document.xml）")
    except zipfile.BadZipFile:
        raise NotebookError("不是有效的 .docx（zip 容器损坏）")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise NotebookError(f".docx 内容解析失败: {str(e)[:120]}")
    lines: list[str] = []
    for p in root.iter(f"{_W_NS}p"):
        parts = []
        for node in p.iter():
            if node.tag == f"{_W_NS}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_W_NS}tab":
                parts.append("\t")
            elif node.tag == f"{_W_NS}br":
                parts.append("\n")
        lines.append("".join(parts))
    text = "\n".join(lines).strip()
    if not text:
        raise NotebookError("未能从 .docx 中抽取到文本内容")
    return text


# ── PPTX：python-pptx ──

def _pptx_to_text(data: bytes) -> str:
    try:
        from pptx import Presentation
    except ImportError:
        raise NotebookError("需要 python-pptx 依赖：uv sync --extra notebook")
    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001 — 损坏文件统一转用户可读错误
        raise NotebookError(f"不是有效的 .pptx: {str(e)[:120]}")
    lines: list[str] = []
    for i, slide in enumerate(prs.slides, 1):
        lines.append(f"## Slide {i}")
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                line = "".join(run.text for run in para.runs).strip()
                if line:
                    lines.append(line)
    text = "\n".join(lines).strip()
    if not text:
        raise NotebookError("未能从 .pptx 中抽取到文本内容（可能是纯图片幻灯片）")
    return text


# ── XLSX：openpyxl ──

def _xlsx_to_text(data: bytes) -> str:
    try:
        import openpyxl
    except ImportError:
        raise NotebookError("需要 openpyxl 依赖：uv sync")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True,
                                    data_only=True)
    except Exception as e:  # noqa: BLE001
        raise NotebookError(f"不是有效的 .xlsx: {str(e)[:120]}")
    lines: list[str] = []
    for ws in wb.worksheets:
        lines.append(f"## Sheet: {ws.title}")
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                lines.append(" | ".join(cells).strip())
            if len(lines) >= _XLSX_MAX_ROWS:
                lines.append(f"…（超过 {_XLSX_MAX_ROWS} 行，已截断）")
                break
    text = "\n".join(lines).strip()
    if not text:
        raise NotebookError("未能从 .xlsx 中抽取到文本内容")
    return text


# ── PDF：pypdf ──

def _pdf_to_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise NotebookError("需要 pypdf 依赖：uv sync")
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception as e:  # noqa: BLE001
        raise NotebookError(f"不是有效的 .pdf: {str(e)[:120]}")
    text = "\n\n".join(f"## Page {i}\n{t.strip()}"
                       for i, t in enumerate(pages, 1) if t.strip())
    if not text.strip():
        raise NotebookError("未能从 PDF 中抽取到文本内容（可能是扫描件/纯图片）")
    return text
