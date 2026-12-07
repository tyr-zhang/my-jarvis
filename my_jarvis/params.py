"""参数类型校验：流程 / 快捷指令的 {{params.x}} 在落进脚本文本之前先过这里。

声明为 integer / number / boolean 的参数强制转换（LLM 给的 JSON 里数字常以
字符串形式出现）；文本类参数限制长度并拒绝 NUL 等控制字符（换行、制表除外，
多行文本参数是合法用法）——文本参数会被原样插值进 shell / AppleScript / Python
源码，"5; rm -rf x" 这样的值不能当数字用。插值后的脚本文本另由权限引擎按内容
复核风险等级，插值本身不再是一条绕过判定的通道。
"""

from __future__ import annotations

MAX_TEXT_LEN = 4000
_CONTROL = {chr(c) for c in range(32) if c not in (9, 10, 13)} | {"\x7f", "\0"}


def coerce_params(spec: dict | None, given: dict) -> tuple[dict, list[str]]:
    """按声明类型规范化 given 中出现的参数。返回 (规范化后的值, 错误列表)。

    given 里未在 spec 中声明的键一律丢弃（调用方只能用声明过的参数名）。
    """
    out: dict = {}
    errs: list[str] = []
    for name, ps in (spec or {}).items():
        if name not in given:
            continue
        value = given[name]
        kind = (
            str((ps or {}).get("type") or "string").lower()
            if isinstance(ps, dict)
            else "string"
        )
        try:
            if kind in ("integer", "int"):
                if isinstance(value, (bool, float)):
                    raise ValueError("须为整数")
                out[name] = int(value)
            elif kind in ("number", "float"):
                if isinstance(value, bool):
                    raise ValueError("须为数字")
                out[name] = float(value)
            elif kind in ("boolean", "bool"):
                if isinstance(value, bool):
                    out[name] = value
                elif str(value).strip().lower() in ("true", "1", "yes"):
                    out[name] = True
                elif str(value).strip().lower() in ("false", "0", "no"):
                    out[name] = False
                else:
                    raise ValueError("须为 true/false")
            else:
                text = value if isinstance(value, str) else str(value)
                if len(text) > MAX_TEXT_LEN:
                    raise ValueError(f"超过 {MAX_TEXT_LEN} 字符")
                bad = sorted({ch for ch in text if ch in _CONTROL})
                if bad:
                    raise ValueError(f"含控制字符 {bad!r}")
                out[name] = text
        except (TypeError, ValueError) as e:
            errs.append(f"参数 {name}（{kind}）不合法：{e}")
    return out, errs
