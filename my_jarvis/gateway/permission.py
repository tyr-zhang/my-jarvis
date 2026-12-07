"""权限引擎：rules > categories > default_policy；always:true 强制 confirm。

规则 match 类型：
  command  {pattern}            命令文本正则。复合命令（; | && …）要整体放行，必须
                                每一段都是只读或各自被 allow 规则命中——防止
                                `ls; <任意命令>` 借一条 `^ls` 规则免确认
  path     {pattern}            路径 glob（仅对携带 path 字段的工具调用生效）
  script   {id}                 工作流 id（精确）
  shortcut {id}                 快捷指令 id（支持 glob）
  mcp      {server, tool}       连接器工具（两侧均支持 glob，缺省为 *）
规则可带 expires（ISO 日期/时间）：过期规则不再参与判定。

命令分类按平台提供，默认取当前系统平台——Windows 上 PowerShell 的 Remove-Item
必须按 Windows 方言分类，否则 destructive 硬确认形同虚设。复合命令先按
shell 操作符拆成简单命令再逐段分类、取最高风险；无法可靠切分的输入按「未识别」
（write）处理，而不是误判成只读。
"""

from __future__ import annotations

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


# ── 平台命令分类模式库（PlatformAdapter 的内置实现）──
# 逐段匹配：模式作用于拆分后的「简单命令」（锚点 ^ 即该段开头）。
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
            # find 的 -exec/-delete 会执行任意命令 / 删除文件
            r"^find\b.*\s-(delete|exec|execdir|ok)\b",
            # 不可逆的 git 操作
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
            # PowerShell 里 ls/cat/dir/type 等是 Get-* 的别名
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
            # Remove-Item 的别名与 cmd 内建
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

# 出现在命令任何位置（含引号内、替换内）都算 destructive 的记号。两套方言取并集：
# macOS 上可能装了 pwsh，Windows 上有 Git Bash / WSL 的 rm。宁可多一次确认，不可漏判。
ANYWHERE_DESTRUCTIVE = (
    r"\brm\b",
    r"\brmdir\b",
    r"\bdd\b",
    r"\bRemove-\w+",
    r"\bClear-\w+",
    r"\bStop-Process\b",
    r"\bFormat-Volume\b",
)

_SEVERITY = {
    RiskLevel.readonly: 0,
    RiskLevel.write: 1,
    RiskLevel.network: 2,
    RiskLevel.destructive: 3,
    RiskLevel.script: 1,
}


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
    escape = "\\" if posix else "`"  # PowerShell 的转义符是反引号
    segs: list[tuple[str, bool]] = []
    buf: list[str] = []
    redirect = False
    quote: str | None = None
    stack: list[str | None] = []  # 进入括号时的引号状态（替换内引号独立计数）
    backtick = False  # 旧式命令替换 `...` 是否开着
    method = 0  # PowerShell：方法调用括号深度（`$x.M(...)`）
    i, n = 0, len(cmd)

    def flush() -> None:
        nonlocal redirect
        text = "".join(buf).strip()
        if text and not set(text) <= set("'\""):  # 残留的引号定界符不是命令
            segs.append((text, redirect))
        buf.clear()
        redirect = False

    while i < n:
        c = cmd[i]
        nxt = cmd[i + 1] if i + 1 < n else ""
        if quote == "'":
            if c == "'" and not posix and nxt == "'":  # PowerShell: '' = 字面单引号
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
            if c == "$" and nxt == "(":  # 命令替换 / 子表达式
                flush()
                stack.append(quote)
                quote = None
                i += 2
                continue
            if c == "`" and posix:  # 旧式命令替换 `...`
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
        # ── 引号外 ──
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
        if c == "$" and nxt == "{":  # ${var} 是一个词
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
            if backtick:  # 替换结束：恢复外层引号状态
                quote = stack.pop() if stack else quote
                backtick = False
            else:
                stack.append(quote)
                quote = None
                backtick = True
            i += 1
            continue
        if c in "({":  # 子 shell / 脚本块
            if (
                not posix
                and c == "("
                and buf
                and (buf[-1].isalnum() or buf[-1] in "._]$]")
            ):
                method += 1
                buf.append(c)
                i += 1
                continue  # 方法调用：$x.M(...)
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
            if nxt == ">":  # &> file：重定向，见下
                i += 1
                continue
            flush()
            i += 2 if nxt == "&" else 1
            continue
        if c == ">":
            if nxt == "&":  # 2>&1：fd 复制，不落文件
                j = i + 2
                while j < n and cmd[j].isdigit():
                    j += 1
                i = j
                continue
            redirect = True
            i += 2 if nxt == ">" else 1
            continue
        if c == "#" and (not buf or buf[-1].isspace()):  # 注释到行尾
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


# PowerShell 纯表达式（Where-Object { $_.Name -eq "x" } 的块体）没有任何副作用：
# 只能由变量及其属性链、运算符、数字、字符串组成——出现裸词（cmdlet）、括号
# （方法调用）、:: 就不算。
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


_ENV_PREFIX = re.compile(  # POSIX 的 VAR=value 前缀（LANG=C sort …）
    r"^(?:[A-Za-z_]\w*(?:\+=|=)(?:'[^']*'|\"[^\"]*\"|\S+)\s+)+"
)
_MAX_UNWRAP = 3  # 包装层（bash -c … / powershell -Command …）递归上限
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
    return RiskLevel.write  # 未识别 → 按写操作处理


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
        return RiskLevel.write  # 重定向落文件不是只读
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
        return RiskLevel.write  # 无法可靠切分 → 未识别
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
    """求值：rules(先命中先赢) → categories → default_policy；always 后置强制。

    规则来源两份：用户手写的 permissions.yaml（不动，保注释）+ 「始终允许」
    自动追加的 permissions.auto.yaml（同目录，缺失视为空）。主文件规则在前。

    入口信任（contexts.entrances.<e>.trust: full）：只放宽 write 类、来自
    categories/default_policy 的 confirm——network（MCP，可能对外发数据）不在
    放宽范围；显式 rule 命中的 confirm 是用户有意为之，不被降级；夜间窗口与
    destructive always 硬约束同样不受影响。

    deny 是终态：夜间窗口与 destructive always 只会「升级到 confirm」，绝不把
    deny 降成 confirm。policy 非法的规则在加载时丢弃并告警（配置页落盘前由
    check() 严格校验）。
    """

    AUTO_HEADER = "# 由「始终允许」自动追加的规则，可手工删除整行\n"
    POLICIES = ("allow", "confirm", "deny")
    # 子命令型工具：「始终允许」学到「工具 + 子命令」，而不是整个工具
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
        self.platform = platform or current_platform()
        cats = self.cfg.get("categories")
        self.categories: dict[str, dict] = cats if isinstance(cats, dict) else {}
        ctxs = self.cfg.get("contexts")
        self.contexts: dict = ctxs if isinstance(ctxs, dict) else {}
        self.rules: list[dict] = []
        rules = self.cfg.get("rules") or []  # `rules:` 留空时是 None
        for rule in [*rules, *self._load_auto_rules()]:
            if not self._rule_wellformed(rule):
                log.warning("permission rule dropped (invalid): %r", rule)
                continue
            self.rules.append(rule)

    @classmethod
    def check(cls, config_path: Path) -> None:
        """严格校验一份权限配置（配置页落盘前调用）：有问题抛 ValueError。"""
        raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
        # 这里一律抛 ValueError：配置页据此返回 400 并回显原因（接口契约）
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
        """「始终允许」：按 tool_call 生成一条 allow 规则追加到 auto 文件并就地生效。

        destructive 类命令始终需要确认（categories.destructive.always），学不到
        放行规则——直接拒绝，避免积累永远不生效的规则。
        """
        rule = self._rule_for(tool_call)
        if rule in self.rules:  # 幂等：不重复追加
            return rule
        rules = self._load_auto_rules()
        rules.append(rule)
        body = yaml.safe_dump({"rules": rules}, allow_unicode=True, sort_keys=False)
        self.auto_path.write_text(self.AUTO_HEADER + body, encoding="utf-8")
        self.rules.append(rule)
        return rule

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
            # 命令规则匹配的是完整命令文本；复合命令按首段学习
            pattern = r"^" + re.escape(toks[0]) + r"\b"
            if toks[0] in self.SUBCOMMAND_TOOLS:
                # 子命令型工具只学到「工具 + 子命令」；不是子命令形态（如 git --version）
                # 就只放行这一条命令，避免 `^git\b` 连 push/clean 一起放行
                if len(toks) > 1 and re.fullmatch(r"[a-z][\w-]*", toks[1]):
                    pattern = (
                        r"^" + re.escape(toks[0]) + r"\s+" + re.escape(toks[1]) + r"\b"
                    )
                else:
                    pattern = "^" + re.escape(cmd) + "$"
            return {"match": {"type": "command", "pattern": pattern}, "policy": "allow"}
        raise ValueError("该调用没有可学习的标识（无 command/shortcut/mcp/script）")

    # ── 主入口 ──
    def judge(
        self, tool_call: dict[str, Any], entrance: Entrance, now: datetime | None = None
    ) -> Verdict:
        now = now or datetime.now()
        risk = self._risk_of(tool_call)
        night = self._in_night_window(now)

        for rule in self.rules:
            if self._rule_expired(rule, now):
                continue
            hit, why = self._match_rule(rule.get("match", {}), tool_call, risk)
            if not hit:
                continue
            v = Decision(rule["policy"])
            if v == Decision.allow and not self._allow_covers_command(
                rule, tool_call, now
            ):
                # 放行规则命中，但复合命令里有未被放行的部分：不能整体放行
                continue
            return Verdict(
                self._constrain(v, risk, night), f"rule:{why}", f"matched rule {why}"
            )

        cat = self.categories.get(risk.value, {})
        v = Decision(cat.get("policy", self.cfg.get("default_policy", "confirm")))
        if (
            v == Decision.confirm
            and not night
            and risk == RiskLevel.write
            and self._trust_of(entrance) == "full"
        ):
            # 受信入口：类别级 confirm 降级放行
            return Verdict(
                self._constrain(Decision.allow, risk, night),
                f"trust:{entrance.value}",
                f"trusted entrance {entrance.value}",
            )
        return Verdict(
            self._constrain(v, risk, night),
            f"category:{risk.value}",
            f"category {risk.value}",
        )

    # ── 内部 ──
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
            # 连接器工具：server + tool 皆支持通配；缺省侧视为匹配全部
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
            return True  # 写错了按过期处理（fail-closed）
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
            except Exception:  # noqa: BLE001, S112  # 写坏的窗口配置跳过，不影响其余策略
                continue
        return False
