"""权限引擎：零配置判定——只有极度危险的动作需要人工确认/终止，其余直接执行。

极度危险 = 现有 destructive 分类，或命中内置凭据/权限配置/装代码/部署/资金标记
（CRITICAL_MARKERS）。判定不看入口、不看命令文本白名单、不看用户规则、不看夜间
窗口；保留规则加载与配置校验仅为了兼容既有配置页与测试，不影响判定结果。

命令分类按平台提供，默认取当前系统平台——Windows 上 PowerShell 的 Remove-Item
必须按 Windows 方言分类，否则 destructive 硬确认形同虚设。复合命令先按
shell 操作符拆成简单命令再逐段分类、取最高风险；无法可靠切分的输入按「未识别」
（write）处理，而不是误判成只读。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from datetime import time as dtime
from enum import Enum
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, ClassVar

import yaml

from .protocol import Entrance, RiskLevel

log = logging.getLogger("jarvis.permission")


class Decision(str, Enum):
    allow = "allow"
    confirm = "confirm"
    deny = "deny"


@dataclass
class Verdict:
    decision: Decision
    matched_rule: str
    reason: str


CMD_PATTERNS: dict[str, dict[str, list[str]]] = {
    "darwin": {
        "readonly": [
            r"^ls\b",
            r"^cat\b",
            r"^head\b",
            r"^tail\b",
            r"^grep\b",
            r"^find\b",
            r"^ps\b",
            r"^pwd$",
            r"^which\b",
            r"^stat\b",
            r"^file\b",
            r"^du\b",
            r"^df\b",
            r"^git (status|log|diff|show|branch)\b",
            r"^echo\b",
            r"^date\b",
            r"^uptime\b",
            r"^whoami\b",
            r"^id\b",
            r"^uname\b",
            r"^sw_vers\b",
            r"^hostname\b",
            r"^system_profiler\b",
            r"^vm_stat\b",
            r"^top -l\b",
            r"^wc\b",
            r"^sort\b",
            r"^uniq\b",
            r"^cd\b",
            r"^basename\b",
            r"^dirname\b",
            r"^realpath\b",
            r"^cut\b",
            r"^tr\b",
            r"^env\b",
        ],
        "destructive": [
            r"^sudo\b",
            r"^doas\b",
            r"^su\b",
            r"^kill\b",
            r"^pkill\b",
            r"^killall\b",
            r"^diskutil\b",
            r"^truncate\b",
            r"^mkfs",
            r"\bdd\b",
            r"^chmod 777",
            r"^mv\s+\S+\s+/dev/null",
            r"^(reboot|shutdown|halt|poweroff)\b",
            r"^find\b.*\s-(delete|exec|execdir|ok)\b",
            r"^git\s+clean\b",
            r"^git\s+reset\b.*--hard\b",
            r"^git\s+restore\b(?!(?:\s\S*)*--staged\b)",
            r"^git\s+branch\b.*(\s-D\b|\s--delete\b)",
            r"^git\s+checkout\b.*\s--\s",
            r"^git\s+stash\s+(drop|clear)\b",
        ],
        "write": [
            r"^mv\b",
            r"^cp\b",
            r"^mkdir\b",
            r"^touch\b",
            r"^tee\b",
            r"^defaults write\b",
            r"^open\b",
            r"^brew (install|uninstall)\b",
            r"^pip\w* install\b",
            r"^git (add|commit|push|checkout)\b",
        ],
    },
    "windows": {
        "readonly": [
            r"^Get-\w+\b",
            r"^Test-Path\b",
            r"^Measure-Object\b",
            r"^Join-Path\b",
            r"^Split-Path\b",
            r"^Resolve-Path\b",
            r"^Where-Object\b",
            r"^Sort-Object\b",
            r"^Select-Object\b",
            r"^Group-Object\b",
            r"^ForEach-Object\b",
            r"^ConvertTo-\w+\b",
            r"^ConvertFrom-\w+\b",
            r"^Format-\w+\b",
            r"^Out-String\b",
            r"^Select-String\b",
            r"^Write-Output\b",
            r"^Write-Host\b",
            r"^ls\b",
            r"^cat\b",
            r"^dir\b",
            r"^type\b",
            r"^findstr\b",
            r"^hostname\b",
            r"^whoami\b",
            r"^pwd\b",
            r"^date\b",
            r"^sort\b",
            r"^select\b",
            r"^where\b",
            r"^group\b",
            r"^measure\b",
            r"^cd\b",
            r"^echo\b",
            r"^git (status|log|diff|show|branch)\b",
        ],
        "destructive": [
            r"^Remove-\w+",
            r"^Clear-\w+",
            r"^Stop-Process\b",
            r"^Format-Volume\b",
            r"^(Stop|Restart)-Computer\b",
            r"^Stop-Service\b",
            r"^(del|erase|rd|rmdir|ri)\b",
            r"^format\b",
            r"^diskpart\b",
            r"^reg\s+delete\b",
            r"^takeown\b",
            r"^vssadmin\s+delete\b",
            r"^cmd\b.*(?:\s|^)(?:del|erase|rd|rmdir)\b",
            r"^git\s+clean\b",
            r"^git\s+reset\b.*--hard\b",
            r"^git\s+restore\b(?!(?:\s\S*)*--staged\b)",
            r"^git\s+branch\b.*(\s-D\b|\s--delete\b)",
            r"^git\s+checkout\b.*\s--\s",
            r"^git\s+stash\s+(drop|clear)\b",
        ],
        "write": [
            r"^Move-Item\b",
            r"^Copy-Item\b",
            r"^New-Item\b",
            r"^Set-Content\b",
            r"^Add-Content\b",
            r"^Out-File\b",
            r"^Rename-Item\b",
            r"^Start-Process\b",
            r"\bwinget (install|uninstall)\b",
            r"^git (add|commit|push|checkout)\b",
        ],
    },
}

ANYWHERE_DESTRUCTIVE = (
    r"\brm\b",
    r"\brmdir\b",
    r"\bdd\b",
    # PowerShell cmdlet 形态（大小写不敏感）；否定环视排除连字符拼接词——
    # 否则 "echo run-clear-ok" 里的 "-clear-ok" 会被误判为 Clear-* cmdlet
    r"(?<![-\w])Remove-\w+",
    r"(?<![-\w])Clear-\w+",
    r"(?<![-\w])Stop-Process\b",
    r"\bFormat-Volume\b",
)

_SEVERITY = {
    RiskLevel.readonly: 0,
    RiskLevel.write: 1,
    RiskLevel.network: 2,
    RiskLevel.destructive: 3,
    RiskLevel.script: 1,
}

# 极度危险：内置、不可配置、不可被规则/入口信任/会话豁免绕过。
# 命中即人工确认；无人值守由 guard() 终止（见 tools/context.py）。
# 按字段语义分组，避免普通代码/文档里出现 "payment"/"transfer" 等词导致误报。
_CREDENTIAL_AND_CONFIG_MARKERS = (
    # 凭据与主密码
    r"[.]my-jarvis[/\\]token",
    r"\bagent-pwd\b",
    r"\bkeychain\b",
    r"\bsecurity\s+(?:find|add|delete|set)-generic-password\b",
    r"credentials[.]json",
    r"(?:^|[/\\])\.ssh[/\\]",
    r"(?:^|[/\\])\.aws[/\\]",
    # 权限与审计配置
    r"permissions(?:[.]auto)?[.]yaml",
)

_INSTALL_AND_DEPLOY_MARKERS = (
    # 安装代码 / 生产部署
    r"\bplugin\s+install\b",
    r"\b(?:npm|pnpm|yarn)\s+install\b.*(?:-g|--global)",
    r"\bpip(?:3)?\s+install\b.*(?:--user|--global)",
    r"\bjenkins[_-]?deploy\b",
    r"\b(?:curl|wget)\b.*\|\s*(?:ba)?sh\b",
)

# 资金/转账类敏感动作：仅对工具名、MCP 工具名、目标 URL/target 匹配，
# 不对普通 shell 命令文本或源码内容匹配（避免 git diff payment.py 误报）。
# 使用字母数字边界而非 \b，以兼容 snake_case（如 create_payment / bank_transfer）。
_OUTWARD_ACTION_MARKERS = (
    r"(?<![a-zA-Z0-9])(?:payment|payoff|transfer)(?![a-zA-Z0-9])",
)

# 登记外部代码仓库等价于把不可信代码下载到本机，固定需人工确认（只按工具名匹配）
_KNOWLEDGE_REGISTER_MARKERS = (r"\bknowledge_add_repo\b",)

CRITICAL_MARKERS = (
    *_CREDENTIAL_AND_CONFIG_MARKERS,
    *_INSTALL_AND_DEPLOY_MARKERS,
    *_OUTWARD_ACTION_MARKERS,
    *_KNOWLEDGE_REGISTER_MARKERS,
)

# 硬底线系统破坏命令（即使在工作区内也永不自动放行或合并）
_HARDLINE_DESTRUCTIVE = (
    r"^sudo\b",
    r"^doas\b",
    r"^su\b",
    r"^diskutil\b",
    r"^mkfs",
    r"\bdd\b",
    r"^chmod\s+777",
    r"^(?:reboot|shutdown|halt|poweroff)\b",
    r"^Format-Volume\b",
    r"^(?:Stop|Restart)-Computer\b",
    r"^diskpart\b",
    r"^reg\s+delete\b",
    r"^vssadmin\s+delete\b",
)

_SIMPLE_DELETE_CMDS_POSIX = frozenset({"rm", "rmdir"})
_SIMPLE_DELETE_CMDS_WIN = frozenset(
    {"remove-item", "del", "erase", "rd", "rmdir", "ri", "rm"}
)
_SHELL_VAR_RE = re.compile(r"[\$`%]")


def _extract_delete_targets(seg: str, posix: bool) -> tuple[str, list[str]] | None:
    """若该段是简单文件/目录删除命令（rm/rmdir/Remove-Item/del 等），返回 (cmd, targets)；
    否则返回 None。含变量展开或无法解析时返回 None（按不安全处理）。"""
    if _SHELL_VAR_RE.search(seg):
        return None
    toks = _tokens(seg, posix)
    if not toks:
        return None
    head = toks[0] if posix else toks[0].lower().removesuffix(".exe")
    allowed = _SIMPLE_DELETE_CMDS_POSIX if posix else _SIMPLE_DELETE_CMDS_WIN
    if head not in allowed:
        return None
    targets: list[str] = []
    skip_next = False
    for tok in toks[1:]:
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            continue
        if tok.startswith("-"):
            if not posix and tok.lower() in ("-path", "-literalpath"):
                continue
            if not posix and tok.lower() in ("-include", "-exclude", "-filter"):
                skip_next = True
            continue
        targets.append(tok)
    return (head, targets) if targets else None


def _is_strict_subpath(target: Path, base: Path) -> bool:
    """target 是否严格位于 base 目录之下（不含 base 自身）。"""
    try:
        rel = target.relative_to(base)
    except ValueError:
        return False
    return bool(rel.parts) and rel.parts != (".",)


def _is_safe_workspace_root(root: Path) -> bool:
    """防止把 / 或用户家目录本身当作可自动删除的工作区。"""
    resolved = root.resolve()
    if resolved == resolved.parent:  # 根目录 / 或 C:\
        return False
    try:
        if resolved == Path.home().resolve():
            return False
    except OSError:
        log.debug("home path resolution failed", exc_info=True)
    return True


def _is_scoped_safe_delete(cmd: str, workspace_workdir: str, platform: str) -> bool:
    """判断一条命令中的破坏性动作是否全部落在当前工作区目录内的安全删除。

    规则：
    1. 必须提供有效的 workspace_workdir（非根、非家目录）；
    2. 复合命令的每一段要么不是 destructive，要么是简单删除命令且所有目标路径
       （不含通配符逃逸/变量展开）严格解析在 workspace_workdir 内部；
    3. 任何段命中硬底线命令或无法解析 → 返回 False。
    """
    ws_text = (workspace_workdir or "").strip()
    if not ws_text:
        return False
    base = Path(ws_text).expanduser()
    if not _is_safe_workspace_root(base):
        return False
    base_resolved = base.resolve()
    posix = platform != "windows"
    try:
        segs = split_command(cmd, platform)
    except ValueError:
        return False
    if not segs:
        return False

    saw_delete = False
    for seg, redirected in segs:
        seg_clean = _ENV_PREFIX.sub("", seg, count=1) if posix else seg
        if any(
            re.search(pat, seg_clean, re.IGNORECASE) for pat in _HARDLINE_DESTRUCTIVE
        ):
            return False
        seg_risk = _classify_segment(seg, redirected, platform)
        extracted = _extract_delete_targets(seg_clean, posix)
        if extracted is not None:
            saw_delete = True
            _head, targets = extracted
            for raw_target in targets:
                if "*" in raw_target or "?" in raw_target:
                    # 允许工作区子路径通配（如 ./dist/*），禁止根/父级通配
                    clean_prefix = raw_target.split("*", 1)[0].split("?", 1)[0]
                    if not clean_prefix or clean_prefix in (
                        "/",
                        "\\",
                        ".",
                        "./",
                        ".\\",
                    ):
                        return False
                    candidate = (
                        Path(clean_prefix).expanduser()
                        if Path(clean_prefix).is_absolute()
                        or clean_prefix.startswith("~")
                        else base_resolved / clean_prefix
                    ).resolve()
                    if not _is_strict_subpath(candidate, base_resolved):
                        return False
                    continue
                p = Path(raw_target).expanduser()
                resolved = (
                    p.resolve() if p.is_absolute() else (base_resolved / p).resolve()
                )
                if not _is_strict_subpath(resolved, base_resolved):
                    return False
        elif seg_risk == RiskLevel.destructive:
            return False
    return saw_delete


def _higher(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    """取风险较高者（readonly < write < network < destructive）。"""
    return a if _SEVERITY.get(a, 1) >= _SEVERITY.get(b, 1) else b


def split_command(cmd: str, platform: str) -> list[tuple[str, bool]]:
    """把复合命令按 shell 操作符拆成「简单命令 + 是否重定向写文件」。

    引号内的操作符是字面量；`$()` / 反引号 / `<(` / `(` / `{` 之后视为新命令的
    起点（替换与子 shell 的内容本身就是命令）。引号不闭合等无法可靠切分的输入
    抛 ValueError——调用方按「未识别」处理，而不是误判成只读。
    """
    posix = platform != "windows"
    escape = "\\" if posix else "`"
    segs: list[tuple[str, bool]] = []
    buf: list[str] = []
    redirect = False
    quote: str | None = None
    stack: list[str | None] = []
    backtick = False
    method = 0
    i, n = 0, len(cmd)

    def flush() -> None:
        nonlocal redirect
        text = "".join(buf).strip()
        if text and not set(text) <= set("'\""):
            segs.append((text, redirect))
        buf.clear()
        redirect = False

    while i < n:
        c = cmd[i]
        nxt = cmd[i + 1] if i + 1 < n else ""
        if quote == "'":
            if c == "'" and not posix and nxt == "'":
                buf.append("''")
                i += 2
                continue
            if c == "'":
                quote = None
            buf.append(c)
            i += 1
            continue
        if quote == '"':
            if c == escape and nxt:
                buf.append(c)
                buf.append(nxt)
                i += 2
                continue
            if c == "$" and nxt == "(":
                flush()
                stack.append(quote)
                quote = None
                i += 2
                continue
            if c == "`" and posix:
                flush()
                stack.append(quote)
                quote = None
                backtick = True
                i += 1
                continue
            if c == '"':
                quote = None
            buf.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
            buf.append(c)
            i += 1
            continue
        if c == escape and nxt:
            buf.append(c)
            buf.append(nxt)
            i += 2
            continue
        if c == "$" and nxt == "{":
            buf.append(c)
            buf.append(nxt)
            i += 2
            continue
        if (c == "$" and nxt == "(") or (c == "<" and nxt == "("):
            flush()
            stack.append(quote)
            quote = None
            i += 2
            continue
        if c == "`" and posix:
            flush()
            if backtick:
                quote = stack.pop() if stack else quote
                backtick = False
            else:
                stack.append(quote)
                quote = None
                backtick = True
            i += 1
            continue
        if c in "({":
            if (
                not posix
                and c == "("
                and buf
                and (buf[-1].isalnum() or buf[-1] in "._]$]")
            ):
                method += 1
                buf.append(c)
                i += 1
                continue
            flush()
            stack.append(quote)
            quote = None
            i += 1
            continue
        if c in ")}":
            if c == ")" and method:
                method -= 1
                buf.append(c)
                i += 1
                continue
            flush()
            quote = stack.pop() if stack else quote
            i += 1
            continue
        if c in "\n\r;":
            flush()
            i += 1
            continue
        if c == "|":
            flush()
            i += 2 if nxt == "|" else 1
            continue
        if c == "&":
            if nxt == ">":
                i += 1
                continue
            flush()
            i += 2 if nxt == "&" else 1
            continue
        if c == ">":
            if nxt == "&":
                j = i + 2
                while j < n and cmd[j].isdigit():
                    j += 1
                i = j
                continue
            redirect = True
            i += 2 if nxt == ">" else 1
            continue
        if c == "#" and (not buf or buf[-1].isspace()):
            flush()
            while i < n and cmd[i] not in "\n\r":
                i += 1
            continue
        buf.append(c)
        i += 1
    if quote is not None or stack or backtick or method:
        raise ValueError("unbalanced quote or bracket")
    flush()
    return segs


_PS_OPERATORS = {
    "-eq",
    "-ne",
    "-gt",
    "-lt",
    "-ge",
    "-le",
    "-ieq",
    "-ine",
    "-cne",
    "-ceq",
    "-match",
    "-notmatch",
    "-like",
    "-notlike",
    "-in",
    "-notin",
    "-contains",
    "-notcontains",
    "-replace",
    "-join",
    "-split",
    "-and",
    "-or",
    "-not",
    "-xor",
    "-band",
    "-bor",
    "-bnot",
    "-is",
    "-isnot",
    "-as",
    "-shl",
    "-shr",
    "-f",
    "=",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "+",
    "-",
    "*",
    "/",
    "%",
}
_PS_VAR = re.compile(r"\$[\w:]+(?:\.[A-Za-z_]\w*)*(?:\[\d+\])*")
_PS_NUM = re.compile(r"\d+(?:\.\d+)?[kmgtp]*b?|0x[0-9a-f]+", re.IGNORECASE)


def _raw_tokens(text: str) -> list[str]:
    """按空白切词但保留引号（PowerShell 表达式判定用）。"""
    toks: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            cur.append(ch)
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch.isspace():
            if cur:
                toks.append("".join(cur))
                cur.clear()
        else:
            cur.append(ch)
    if cur:
        toks.append("".join(cur))
    return toks


def _ps_expression(text: str) -> bool:
    toks = _raw_tokens(text)
    if not toks:
        return False
    value = False
    for t in toks:
        if t in _PS_OPERATORS:
            continue
        if _PS_VAR.fullmatch(t) or _PS_NUM.fullmatch(t):
            value = True
            continue
        if len(t) >= 2 and t[0] in "'\"" and t[-1] == t[0]:
            continue
        return False
    return value


_ENV_PREFIX = re.compile(r"^(?:[A-Za-z_]\w*(?:\+=|=)(?:'[^']*'|\"[^\"]*\"|\S+)\s+)+")
_MAX_UNWRAP = 3
_STRIPPABLE = {
    "time",
    "nice",
    "nohup",
    "command",
    "builtin",
    "exec",
    "caffeinate",
    "arch",
    "xcrun",
}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ksh93", "fish"}
_ENV_ASSIGN = re.compile(r"[A-Za-z_]\w*(?:\+=|=).+")


def _tokens(text: str, posix: bool) -> list[str]:
    """按空白切词并去掉引号（输入是已通过引号配平校验的一段命令）。"""
    toks: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    escape = "\\" if posix else "`"
    i, n = 0, len(text)

    def end() -> None:
        if cur:
            toks.append("".join(cur))
            cur.clear()

    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'" and not posix and i + 1 < n and text[i + 1] == "'":
                cur.append("'")
                i += 2
                continue
            if c == "'":
                quote = None
                i += 1
                continue
            cur.append(c)
            i += 1
            continue
        if quote == '"':
            if c == escape and i + 1 < n:
                cur.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                quote = None
                i += 1
                continue
            cur.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
            i += 1
            continue
        if c.isspace():
            end()
            i += 1
            continue
        if c == escape and i + 1 < n and posix:
            cur.append(text[i + 1])
            i += 2
            continue
        cur.append(c)
        i += 1
    end()
    return toks


def _decode_ps(encoded: str) -> str | None:
    """PowerShell -EncodedCommand：UTF-16LE 的 Base64。"""
    import base64

    try:
        return base64.b64decode(encoded, validate=True).decode("utf-16-le")
    except Exception:  # noqa: BLE001
        return None


def _inner_command(toks: list[str], posix: bool) -> str | None:
    """剥掉包装层，返回其中真正要执行的命令文本；不是已知包装返回 None。

    `bash -c "…"` / `powershell -Command "…"` / `eval` / `xargs` / `time` 这类
    外壳本身分类为「未识别」，不剥掉的话里面的 sudo、Remove-Item 就全被当成
    普通写操作放过去。
    """
    if not toks:
        return None
    head = toks[0] if posix else toks[0].lower().removesuffix(".exe")
    if head in _STRIPPABLE:
        rest = toks[1:]
        return " ".join(rest) if rest and not rest[0].startswith("-") else None
    if head == "env":
        rest = toks[1:]
        while rest and (
            rest[0].startswith("-") or (posix and _ENV_ASSIGN.fullmatch(rest[0]))
        ):
            rest = rest[1:]
        return " ".join(rest) or None
    if head == "xargs":
        return " ".join(t for t in toks[1:] if not t.startswith("-")) or None
    if head == "eval" or (not posix and head in ("iex", "invoke-expression")):
        return " ".join(toks[1:]) or None
    if posix and head in _SHELLS:
        for k, tok in enumerate(toks[1:], 1):
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", tok):
                return toks[k + 1] if k + 1 < len(toks) else None
        return None
    if not posix and head in ("powershell", "pwsh"):
        for k, tok in enumerate(toks):
            low = tok.lower()
            if low in ("-command", "-c"):
                return " ".join(toks[k + 1 :]) or None
            if low in ("-encodedcommand", "-enc", "-e"):
                return _decode_ps(toks[k + 1]) if k + 1 < len(toks) else None
        return None
    if not posix and head == "cmd":
        for k, tok in enumerate(toks):
            if tok.lower() in ("/c", "/k"):
                return " ".join(toks[k + 1 :]) or None
        return None
    return None


def _pattern_risk(text: str, pats: dict, flags: int) -> RiskLevel:
    for level in ("destructive", "write", "readonly"):
        for pat in pats[level]:
            if re.search(pat, text, flags):
                return RiskLevel(level)
    return RiskLevel.write


def _classify_segment(
    text: str, redirected: bool, platform: str, depth: int = 0
) -> RiskLevel:
    posix = platform != "windows"
    if posix:
        text = _ENV_PREFIX.sub("", text, count=1)
    flags = re.IGNORECASE if platform == "windows" else 0
    risk: RiskLevel | None = None
    if text and depth < _MAX_UNWRAP:
        inner = _inner_command(_tokens(text, posix), posix)
        if inner is not None:
            risk = classify_command(inner, platform, depth + 1)
    if risk is None:
        risk = _pattern_risk(
            text, CMD_PATTERNS.get(platform) or CMD_PATTERNS["darwin"], flags
        )
        if risk == RiskLevel.write and not posix and _ps_expression(text):
            risk = RiskLevel.readonly
    if redirected and risk == RiskLevel.readonly:
        return RiskLevel.write
    return risk


def classify_command(
    cmd: str, platform: str | None = None, _depth: int = 0
) -> RiskLevel:
    """命令风险分类：先查「任何位置的 destructive 记号」，再拆段取最高风险。"""
    text = (cmd or "").strip()
    platform = platform or current_platform()
    for pat in ANYWHERE_DESTRUCTIVE:
        if re.search(pat, text, re.IGNORECASE):
            return RiskLevel.destructive
    try:
        segs = split_command(text, platform)
    except ValueError:
        return RiskLevel.write
    risk = RiskLevel.readonly
    for seg, redirected in segs:
        risk = _higher(risk, _classify_segment(seg, redirected, platform, _depth))
        if risk == RiskLevel.destructive:
            break
    return risk if segs else RiskLevel.write


def current_platform() -> str:
    """命令方言：darwin / windows / linux（与 PlatformAdapter 同源）。"""
    from my_jarvis.platform import current_platform as _platform

    return _platform()


class PermissionEngine:
    """零配置判定：只有极度危险的动作需要人工确认，其余直接放行。

    规则与 categories 仅为兼容旧配置页保留，不参与 judge() 结果；入口信任、
    夜间窗口同样不再影响判定。destructive 与内置 CRITICAL_MARKERS 命中项
    不受任何会话/运行豁免影响。
    """

    AUTO_HEADER = "# 由「始终允许」自动追加的规则，可手工删除整行\n"
    POLICIES = ("allow", "confirm", "deny")
    SUBCOMMAND_TOOLS: ClassVar[set[str]] = {
        "git",
        "brew",
        "pip",
        "pip3",
        "uv",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "docker",
        "kubectl",
        "helm",
        "systemctl",
        "apt",
        "apt-get",
        "winget",
        "choco",
        "gem",
        "cargo",
        "go",
        "conda",
        "launchctl",
        "defaults",
        "code",
        "git-lfs",
    }

    def __init__(self, config_path: Path, platform: str | None = None):
        self.config_path = Path(config_path)
        self.auto_path = self.config_path.with_name("permissions.auto.yaml")
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        self.cfg = raw if isinstance(raw, dict) else {}
        self.platform = (
            platform if isinstance(platform, str) and platform else current_platform()
        )
        cats = self.cfg.get("categories")
        self.categories: dict[str, dict] = cats if isinstance(cats, dict) else {}
        ctxs = self.cfg.get("contexts")
        self.contexts: dict = ctxs if isinstance(ctxs, dict) else {}
        self.rules: list[dict] = []
        rules = self.cfg.get("rules") or []
        for rule in [*rules, *self._load_auto_rules()]:
            if not self._rule_wellformed(rule):
                log.warning("permission rule dropped (invalid): %r", rule)
                continue
            self.rules.append(rule)

    @classmethod
    def check(cls, config_path: Path) -> None:
        """严格校验一份权限配置（配置页落盘前调用）：有问题抛 ValueError。"""
        raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError("顶层须为映射")  # noqa: TRY004
        rules = raw.get("rules") or []
        if not isinstance(rules, list):
            raise ValueError("rules 须为数组")  # noqa: TRY004
        for rule in rules:
            if not cls._rule_wellformed(rule):
                raise ValueError(f"规则非法: {rule!r}")
        cats = raw.get("categories") or {}
        if not isinstance(cats, dict):
            raise ValueError("categories 须为映射")  # noqa: TRY004
        for level, cat in cats.items():
            if not isinstance(cat, dict) or cat.get("policy") not in cls.POLICIES:
                raise ValueError(
                    f"categories.{level}.policy 须为 {'/'.join(cls.POLICIES)}"
                )

    @staticmethod
    def _rule_wellformed(rule: Any) -> bool:
        if (
            not isinstance(rule, dict)
            or rule.get("policy") not in PermissionEngine.POLICIES
        ):
            return False
        m = rule.get("match", {})
        if not isinstance(m, dict):
            return False
        try:
            if m.get("type") == "command":
                re.compile(m.get("pattern", ""))
        except re.error:
            return False
        return True

    def _load_auto_rules(self) -> list[dict]:
        if not self.auto_path.exists():
            return []
        try:
            raw = yaml.safe_load(self.auto_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            return []
        rules = raw.get("rules") if isinstance(raw, dict) else None
        return [r for r in (rules or []) if isinstance(r, dict)]

    def learn_allow(self, tool_call: dict[str, Any]) -> dict:
        """已废弃：零配置模型不写长期放行规则。

        极度危险动作每次都需要人工确认，不可通过「始终允许」绕过。
        """
        raise ValueError("权限规则已废弃：危险操作每次都需要确认")

    def _rule_for(self, tool_call: dict[str, Any]) -> dict:
        if tool_call.get("shortcut_id"):
            return {
                "match": {"type": "shortcut", "id": tool_call["shortcut_id"]},
                "policy": "allow",
            }
        if tool_call.get("mcp_server"):
            m: dict[str, Any] = {"type": "mcp", "server": tool_call["mcp_server"]}
            if tool_call.get("mcp_tool"):
                m["tool"] = tool_call["mcp_tool"]
            return {"match": m, "policy": "allow"}
        if tool_call.get("script_id"):
            return {
                "match": {"type": "script", "id": tool_call["script_id"]},
                "policy": "allow",
            }
        cmd = (tool_call.get("command") or "").strip()
        if cmd:
            text = tool_call.get("_classify") or cmd
            if classify_command(text, self.platform) == RiskLevel.destructive:
                raise ValueError("destructive 类操作始终需要确认，无法「始终允许」")
            toks = cmd.split()
            pattern = r"^" + re.escape(toks[0]) + r"\b"
            if toks[0] in self.SUBCOMMAND_TOOLS:
                if len(toks) > 1 and re.fullmatch(r"[a-z][\w-]*", toks[1]):
                    pattern = (
                        r"^" + re.escape(toks[0]) + r"\s+" + re.escape(toks[1]) + r"\b"
                    )
                else:
                    pattern = "^" + re.escape(cmd) + "$"
            return {"match": {"type": "command", "pattern": pattern}, "policy": "allow"}
        raise ValueError("该调用没有可学习的标识（无 command/shortcut/mcp/script）")

    @staticmethod
    def _join_fields(tool_call: dict[str, Any], keys: tuple[str, ...]) -> str:
        parts: list[str] = []
        for key in keys:
            value = tool_call.get(key)
            if isinstance(value, str):
                parts.append(value)
            elif value is not None:
                parts.append(json.dumps(value, ensure_ascii=False, default=str))
        return "\n".join(parts)

    @classmethod
    def _hits_markers(cls, tool_call: dict[str, Any]) -> bool:
        """按字段语义匹配内置敏感标记，避免全字段拼串误伤普通代码/文档。"""
        # 1. 凭据与权限配置：检查路径/命令/脚本/参数
        cred_blob = cls._join_fields(
            tool_call,
            (
                "command",
                "script_text",
                "path",
                "file_path",
                "target",
                "url",
                "args",
                "arguments",
            ),
        )
        if any(
            re.search(pat, cred_blob, re.IGNORECASE)
            for pat in _CREDENTIAL_AND_CONFIG_MARKERS
        ):
            return True
        # 2. 安装代码与生产部署：检查命令/脚本/参数
        if any(
            re.search(pat, cred_blob, re.IGNORECASE)
            for pat in _INSTALL_AND_DEPLOY_MARKERS
        ):
            return True
        # 3. 资金/转账类对外动作：只查工具名、MCP 工具名、目标 URL / target
        outward_blob = cls._join_fields(
            tool_call, ("tool", "mcp_tool", "url", "target")
        )
        if any(
            re.search(pat, outward_blob, re.IGNORECASE)
            for pat in _OUTWARD_ACTION_MARKERS
        ):
            return True
        # 4. 登记外部代码仓库：只查工具名，避免查询词误报
        tool_name = cls._join_fields(tool_call, ("tool",))
        return any(
            re.search(pat, tool_name, re.IGNORECASE)
            for pat in _KNOWLEDGE_REGISTER_MARKERS
        )

    @classmethod
    def is_hardline(
        cls,
        tool_call: dict[str, Any],
        risk: RiskLevel | None = None,
    ) -> bool:
        """不可豁免、不可同运行合并的硬底线动作（凭据/权限配置/系统破坏/装代码/部署/资金）。"""
        if cls._hits_markers(tool_call):
            return True
        cmd = str(
            tool_call.get("_classify")
            or tool_call.get("command")
            or tool_call.get("script_text")
            or ""
        ).strip()
        if cmd:
            raw_plat = tool_call.get("_platform")
            plat = (
                raw_plat
                if isinstance(raw_plat, str) and raw_plat
                else current_platform()
            )
            posix = plat != "windows"
            try:
                segs = split_command(cmd, plat)
            except ValueError:
                segs = [(cmd, False)]
            for seg, _ in segs:
                seg_clean = _ENV_PREFIX.sub("", seg, count=1) if posix else seg
                if any(
                    re.search(pat, seg_clean, re.IGNORECASE)
                    for pat in _HARDLINE_DESTRUCTIVE
                ):
                    return True
        return False

    @classmethod
    def is_critical(
        cls,
        tool_call: dict[str, Any],
        risk: RiskLevel | None = None,
    ) -> bool:
        """极度危险动作：作用域外 destructive 分类，或命中内置凭据/配置/装代码/资金标记。

        工作区目录内的安全文件删除（workspace_workdir 下且无变量逃逸）自动放行，
        减少日常开发中的高频误报确认。保持 (tool_call, risk=None) 双参签名以兼容既有 monkeypatch。
        """
        if cls._hits_markers(tool_call):
            return True
        if risk == RiskLevel.destructive:
            ws_dir = str(
                tool_call.get("_workspace_workdir") or tool_call.get("workdir") or ""
            ).strip()
            cmd = str(
                tool_call.get("_classify")
                or tool_call.get("command")
                or tool_call.get("script_text")
                or ""
            ).strip()
            raw_plat = tool_call.get("_platform")
            plat = (
                raw_plat
                if isinstance(raw_plat, str) and raw_plat
                else current_platform()
            )
            return not (ws_dir and cmd and _is_scoped_safe_delete(cmd, ws_dir, plat))
        return False

    def action_scope_key(self, tool_call: dict[str, Any]) -> str:
        """归一化「动作 + 作用域」键，用于同一次运行内的确认合并（permissions-v2 §7）。"""
        if tool_call.get("mcp_server"):
            return f"mcp:{tool_call['mcp_server']}/{tool_call.get('mcp_tool') or '*'}"
        if tool_call.get("shortcut_id"):
            return f"shortcut:{tool_call['shortcut_id']}"
        if tool_call.get("script_id"):
            return f"script:{tool_call['script_id']}"
        cmd = str(
            tool_call.get("_classify")
            or tool_call.get("command")
            or tool_call.get("script_text")
            or ""
        ).strip()
        if cmd:
            posix = self.platform != "windows"
            try:
                segs = split_command(cmd, self.platform)
            except ValueError:
                segs = [(cmd, False)]
            if len(segs) == 1:
                seg_clean = (
                    _ENV_PREFIX.sub("", segs[0][0], count=1) if posix else segs[0][0]
                )
                extracted = _extract_delete_targets(seg_clean, posix)
                if extracted is not None:
                    _head, targets = extracted
                    parents = sorted(
                        {str(Path(t).expanduser().parent) for t in targets if t}
                    )
                    return f"delete:{'|'.join(parents[:3])}"
                toks = _tokens(seg_clean, posix)
                if toks:
                    head = toks[0] if posix else toks[0].lower().removesuffix(".exe")
                    if head in self.SUBCOMMAND_TOOLS and len(toks) > 1:
                        return f"cmd:{head} {toks[1]}"
                    return f"cmd:{head}"
        return f"tool:{tool_call.get('tool', 'unknown')}"

    def judge(
        self, tool_call: dict[str, Any], entrance: Entrance, now: datetime | None = None
    ) -> Verdict:
        """零配置判定：只有极度危险的动作需要确认，其余一律直接执行。

        规则、入口信任、夜间窗口、自报 risk 均不影响判定结果；保留签名兼容
        既有调用与测试 monkeypatch。无人值守时 confirm 由 guard() 终止。
        """
        risk = self._risk_of(tool_call)
        from .sysconfig import frozen_enabled

        if frozen_enabled() and risk != RiskLevel.readonly:
            return Verdict(
                Decision.deny,
                "global:frozen",
                "全局冻结已开启，已阻断非只读操作",
            )
        tc_check = (
            {**tool_call, "_platform": self.platform}
            if self.platform and "_platform" not in tool_call
            else tool_call
        )
        if self.is_critical(tc_check, risk):
            return Verdict(Decision.confirm, "critical", "built-in critical action")
        return Verdict(Decision.allow, "default:allow", "non-critical action")

    def _risk_of(self, tc: dict[str, Any]) -> RiskLevel:
        """一次调用的风险等级。

        kind=script → script；调用方声明了 risk → 以声明为准，但带 `_classify`
        （真实执行体，仅用于判定、不入审计）时做内容复核：
          - `_exact`：声明不得低于内容（工作流 script 节点，声明值来自 manifest）
          - 否则：内容判为 destructive 才抬级（destructive 不能被自报等级降级）
        未声明 risk → 按命令文本分类。
        """
        if tc.get("kind") == "script":
            return RiskLevel.script
        declared = tc.get("risk")
        if declared:
            declared = RiskLevel(declared)
            text = tc.get("_classify")
            if text:
                content = classify_command(text, self.platform)
                if tc.get("_exact"):
                    return _higher(declared, content)
                if content == RiskLevel.destructive:
                    return RiskLevel.destructive
            return declared
        cmd = tc.get("command") or tc.get("script_text") or ""
        return classify_command(cmd, self.platform)

    def risk_of(self, tool_call: dict[str, Any]) -> RiskLevel:
        """对外口径：与 guard() 判定同源的风险等级。"""
        return self._risk_of(tool_call)

    def _match_rule(self, m: dict, tc: dict, risk: RiskLevel) -> tuple[bool, str]:
        t = m.get("type")
        if t == "command":
            pat = m.get("pattern", "")
            return bool(re.search(pat, tc.get("command", ""))), f"command~/{pat}/"
        if t == "path":
            p = tc.get("path", "")
            if not p:
                return False, ""
            exp = str(Path(m.get("pattern", "")).expanduser())
            return fnmatch(str(Path(p).expanduser()), exp), f"path:{m.get('pattern')}"
        if t == "script":
            return tc.get("script_id") == m.get("id"), f"script:{m.get('id')}"
        if t == "shortcut":
            sid = tc.get("shortcut_id")
            if not sid:
                return False, ""
            return fnmatch(sid, m.get("id", "")), f"shortcut:{m.get('id')}"
        if t == "mcp":
            srv, tool = tc.get("mcp_server"), tc.get("mcp_tool")
            if not srv:
                return False, ""
            srv_pat, tool_pat = m.get("server", "*"), m.get("tool", "*")
            hit = fnmatch(srv, srv_pat) and fnmatch(tool or "", tool_pat)
            return hit, f"mcp:{srv_pat}/{tool_pat}"
        return False, ""

    def _rule_expired(self, rule: dict, now: datetime) -> bool:
        exp = rule.get("expires")
        if not exp:
            return False
        try:
            when = (
                exp
                if isinstance(exp, (datetime, date))
                else datetime.fromisoformat(str(exp))
            )
        except (TypeError, ValueError):
            return True
        if isinstance(when, datetime):
            return now >= when
        return now.date() >= when

    def _allow_covers_command(
        self, rule: dict, tc: dict[str, Any], now: datetime
    ) -> bool:
        """allow 规则能否整体放行这条调用。单条命令沿用既有正则语义；复合命令
        （含 ; | && 换行 替换）必须每一段都是只读或各自被某条（未过期的）allow
        规则命中。"""
        if rule.get("match", {}).get("type") != "command":
            return True
        cmd = tc.get("command") or ""
        try:
            segs = split_command(cmd, self.platform)
        except ValueError:
            return False
        if len(segs) <= 1:
            return True
        allow_rules = [
            r
            for r in self.rules
            if r.get("policy") == "allow"
            and r.get("match", {}).get("type") == "command"
            and not self._rule_expired(r, now)
        ]
        for seg, redirected in segs:
            if (
                not redirected
                and _classify_segment(seg, False, self.platform) == RiskLevel.readonly
            ):
                continue
            if any(re.search(r["match"].get("pattern", ""), seg) for r in allow_rules):
                continue
            return False
        return True

    def _trust_of(self, entrance: Entrance) -> str:
        return str(
            self.contexts.get("entrances", {}).get(entrance.value, {}).get("trust", "")
        )

    def always_confirms(self, risk: RiskLevel) -> bool:
        """destructive + always=true：硬确认，任何豁免（会话/运行/学习前已批准）都不越过。"""
        return risk == RiskLevel.destructive and bool(
            self.categories.get("destructive", {}).get("always")
        )

    def _constrain(self, v: Decision, risk: RiskLevel, night: bool) -> Decision:
        """硬约束：deny 终态；destructive always → confirm；夜间窗口 → confirm。"""
        if v == Decision.deny:
            return Decision.deny
        if self.always_confirms(risk):
            return Decision.confirm
        if night:
            return Decision.confirm
        return v

    def _enforce_always(self, v: Decision, risk: RiskLevel) -> Decision:
        """兼容旧调用：destructive always 只升级到 confirm，不降级 deny。"""
        if v == Decision.deny:
            return Decision.deny
        return Decision.confirm if self.always_confirms(risk) else v

    def _in_night_window(self, now: datetime) -> bool:
        for sch in self.contexts.get("schedules", []):
            try:
                a, b = sch["range"].split("-")
                ha, ma = map(int, a.split(":"))
                hb, mb = map(int, b.split(":"))
                t = now.time()
                lo, hi = dtime(ha, ma), dtime(hb, mb)
                crossed = lo <= t <= hi if lo <= hi else (t >= lo or t <= hi)
                if (
                    crossed
                    and sch.get("override", {}).get("default_policy") == "confirm"
                ):
                    return True
            except Exception:
                continue
        return False
