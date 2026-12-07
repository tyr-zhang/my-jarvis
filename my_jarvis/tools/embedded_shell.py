"""脚本语言内嵌的 shell 命令提取：供权限引擎按"实际会执行什么"复核风险。

AppleScript 的 `do shell script "…"` 与 JXA 的 `.doShellScript("…")` 外面是
"应用自动化"的壳，里面是一条原样交给 shell 的命令——不提取出来，`sudo …`、
`git clean -fd`、`diskutil eraseDisk …` 就混在 AppleScript 文本里按"未识别"
的写操作放行。
"""

from __future__ import annotations

import re

_AS = re.compile(r"""do\s+shell\s+script\s*("([^"]*)"|'([^']*)')""", re.IGNORECASE)
_JXA = re.compile(r"""doShellScript\s*\(\s*("([^"]*)"|'([^']*)')""", re.IGNORECASE)


def embedded_shell_text(kind: str, text: str) -> str:
    """返回脚本内嵌的 shell 命令文本（逐条换行拼接）；无法内嵌的 kind 返回空串。"""
    pattern = {"applescript": _AS, "jxa": _JXA}.get(kind)
    if not pattern or not text:
        return ""
    out = []
    for m in pattern.finditer(text):
        out.append(m.group(2) if m.group(2) is not None else (m.group(3) or ""))
    return "\n".join(out)
