"""read_image：把本地图片文件作为图像内容回给模型（视觉 QA 用）。

pptx 技能的 Visual QA（SKILL.md "## QA (Required)"）要求把渲染出的幻灯片图
逐页"看"过再交付——Anthropic 沙箱里那是 view tool 的能力；这里用 Agents SDK
0.26 的 ToolOutputImage（data URL，items.py 会转成 input_image 内容块）等价实现。

权限面：纯读、无副作用，声明 risk=readonly 走 guard()（readonly 默认放行，
但照常落审计行）；无 Gateway 上下文（测试直跑）时跳过 guard 直接读。
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

from agents import function_tool
from agents.tool import ToolOutputImage, ToolOutputText

_SUFFIX_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_MAX_BYTES = 10 * 1024 * 1024  # 150dpi 的整副幻灯片渲染图远小于此
_DETAIL_LEVELS = {"low", "high", "auto"}


@function_tool
async def read_image(
    path: str, detail: str = "auto"
) -> ToolOutputText | ToolOutputImage:
    """读取本地图片文件，把图像内容返回给模型查看（视觉检查渲染结果用）。

    path: 图片绝对路径（支持 .png/.jpg/.jpeg/.gif/.webp，最大 10MB）
    detail: 视觉细节级别（low/high/auto，缺省 auto）
    """
    started = time.monotonic()
    p = Path(str(path)).expanduser()

    def _text_err(msg: str) -> ToolOutputText:
        return ToolOutputText(text=msg)

    mime = _SUFFIX_MIME.get(p.suffix.lower())
    if mime is None:
        return _text_err(
            f"不支持的图片格式 {p.suffix or '(无后缀)'}：仅支持 "
            + "/".join(sorted(_SUFFIX_MIME))
        )
    if not p.is_file():
        return _text_err(f"文件不存在：{p}")

    tool_call = {
        "tool": "read_image",
        "kind": "command",
        "command": f"read-image {p}",
        "risk": "readonly",
    }
    from my_jarvis.tools.context import CURRENT_CTX, guard

    ctx = CURRENT_CTX.get()
    row_id: int | None = None
    if ctx is not None:
        row_id = await guard(tool_call, f"读取图片 {p}（视觉检查）")

    try:
        data = p.read_bytes()
    except OSError as e:
        if ctx is not None and row_id is not None:
            ctx.store.audit_set_result(
                row_id, 1, int((time.monotonic() - started) * 1000)
            )
        return _text_err(f"读取失败：{e}")
    if len(data) > _MAX_BYTES:
        if ctx is not None and row_id is not None:
            ctx.store.audit_set_result(
                row_id, 1, int((time.monotonic() - started) * 1000)
            )
        return _text_err(
            f"图片过大（{len(data) // 1024}KB > 上限 {_MAX_BYTES // 1024 // 1024}MB）："
            "降低渲染分辨率后重试"
        )
    if ctx is not None and row_id is not None:
        ctx.store.audit_set_result(row_id, 0, int((time.monotonic() - started) * 1000))

    uri = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    level = detail if detail in _DETAIL_LEVELS else None
    return ToolOutputImage(image_url=uri, detail=level)
