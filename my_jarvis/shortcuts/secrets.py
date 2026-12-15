"""录制产物的明文凭据清洗。

playwright codegen 会把录制时手输的内容原样写进脚本：
    page.get_by_label("密码").fill("hunter2")
直接落盘等于把密码明文写进 ~/.my-jarvis。本模块在保存前把这类字面量换成
参数占位符 {{params.<name>}}，由调用方提示用户改走参数或钥匙串。

判定只看"填到哪个控件里"（选择器/标签含 password、pwd、密码 等），不看值本身——
按值猜密码既会漏也会误伤正常文本。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SECRET_HINTS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "apikey",
    "api_key",
    "credential",
    "otp",
    "verifycode",
    "captcha",
    "密码",
    "口令",
    "密钥",
    "令牌",
    "验证码",
)
_IDENTITY_HINTS = (
    "username",
    "user name",
    "account",
    "login",
    "email",
    "用户名",
    "账号",
    "邮箱",
)
# page.<anything>(...<selector>...).fill("value") / page.fill("selector", "value")
_FILL_CHAINED = re.compile(
    r"""(?P<head>[\w.]*?(?P<target>\((?:[^()]|\([^()]*\))*\))\s*\.\s*fill\s*\(\s*)
        (?P<q>["'])(?P<value>(?:\\.|(?!(?P=q)).)*)(?P=q)""",
    re.VERBOSE,
)
_FILL_DIRECT = re.compile(
    r"""(?P<head>\.\s*fill\s*\(\s*(?P<q1>["'])(?P<sel>(?:\\.|(?!(?P=q1)).)*)(?P=q1)\s*,\s*)
        (?P<q>["'])(?P<value>(?:\\.|(?!(?P=q)).)*)(?P=q)""",
    re.VERBOSE,
)


@dataclass
class ScrubResult:
    text: str
    params: dict
    replaced: list[str]
    values: dict[str, str] = field(default_factory=dict, repr=False)


def _is_secret_target(blob: str) -> bool:
    low = blob.lower()
    return any(h in low for h in _SECRET_HINTS)


def _param_name(taken: set[str]) -> str:
    base = "secret"
    i = 1
    while f"{base}{i}" in taken:
        i += 1
    return f"{base}{i}"


def scrub_script(text: str) -> ScrubResult:
    """把填进敏感控件的字面量替换为 {{params.secretN}}。"""
    params: dict = {}
    values: dict[str, str] = {}
    replaced: list[str] = []

    def _sub(m: "re.Match[str]") -> str:
        target = m.groupdict().get("target") or m.groupdict().get("sel") or ""
        value = m.group("value")
        if not value or not _is_secret_target(target):
            return m.group(0)
        name = _param_name(set(params))
        params[name] = {
            "type": "string",
            "required": True,
            "description": f"录制时填入 {target[:60]} 的敏感值（已清除明文）",
        }
        values[name] = value
        replaced.append(name)
        return m.group("head") + m.group("q") + "{{params." + name + "}}" + m.group("q")

    out = _FILL_CHAINED.sub(_sub, text)
    out = _FILL_DIRECT.sub(_sub, out)
    return ScrubResult(text=out, params=params, replaced=replaced, values=values)


def capture_username(text: str) -> str:
    """从录制脚本中识别账号输入，仅用于创建凭据；不修改脚本。"""
    for pattern in (_FILL_CHAINED, _FILL_DIRECT):
        for match in pattern.finditer(text or ""):
            groups = match.groupdict()
            target = groups.get("target") or groups.get("sel") or ""
            value = match.group("value")
            low = target.lower()
            if value and any(hint in low for hint in _IDENTITY_HINTS):
                return value
    return ""


def scrub_warning(res: ScrubResult) -> str:
    if not res.replaced:
        return ""
    return (
        "录制脚本中有 "
        + str(len(res.replaced))
        + " 处填入敏感控件的明文已替换为参数（"
        + "、".join(res.replaced)
        + "）。保存后请在参数里填值，"
        "或改为由连接器凭据（钥匙串）提供——不要把密码写回脚本。"
    )
