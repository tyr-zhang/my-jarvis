"""桌面 UI 工具的 Windows 实现（uiautomation）。

与 macOS 侧（tools/ui.py 的 JXA）同一匹配语义："role:name" 双侧包含匹配
（role = ControlType 去 Control 后缀小写），仅名称时匹配 Name 子串。

uiautomation 基于 COM，在 asyncio.to_thread 的工作线程里使用必须线程内
CoInitialize——每个入口函数开头 _init_com()。uiautomation 与 PIL 均为
延迟导入：macOS 上 import 本模块无副作用（供测试与类型检查）。
"""
from __future__ import annotations
import json
import time


def _init_com() -> None:
    try:
        from comtypes import CoInitialize
        CoInitialize()
    except Exception:  # noqa: BLE001  # 已初始化 / 非 Windows
        pass


def _match(c, q: str) -> bool:
    role = (c.ControlTypeName or "").replace("Control", "").lower()
    name = (c.Name or "").lower()
    q = q.lower()
    if ":" in q:
        r, n = q.split(":", 1)
        r, n = r.strip(), n.strip()
        return (not r or r in role) and (not n or n in name)
    return q in name or q in role


def _fg_window(uia):
    import ctypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if hwnd:
        try:
            return uia.ControlFromHandle(hwnd)
        except Exception:  # noqa: BLE001
            pass
    return uia.GetRootControl()


def _find(root, q: str, budget_s: float = 6.0, max_nodes: int = 4000):
    """BFS 带时间/节点预算（巨型 UIA 树全遍历会挂，同 macOS 教训）。"""
    deadline = time.time() + budget_s
    count = 0
    queue = [root]
    while queue and time.time() < deadline and count < max_nodes:
        c = queue.pop(0)
        count += 1
        try:
            if _match(c, q):
                return c
            queue.extend(c.GetChildren())
        except Exception:  # noqa: BLE001
            continue
    return None


def inspect_tree(max_depth: int = 3) -> str:
    """前台窗口 UI 元素树（JSON 字符串）。"""
    _init_com()
    import uiautomation as uia
    max_depth = max(1, min(max_depth, 6))

    def dump(c, depth):
        o = {"role": (c.ControlTypeName or "").replace("Control", "").lower(),
             "name": c.Name or ""}
        try:
            v = c.GetValuePattern().Value
            if v:
                o["value"] = v[:200]
        except Exception:  # noqa: BLE001
            pass
        if depth < max_depth:
            ch = []
            try:
                kids = c.GetChildren()
            except Exception:  # noqa: BLE001
                kids = []
            for k in kids[:40]:
                try:
                    ch.append(dump(k, depth + 1))
                except Exception:  # noqa: BLE001
                    continue
            if ch:
                o["children"] = ch
        return o

    win = _fg_window(uia)
    out = {"app": "", "windows": []}
    try:
        out["app"] = win.Name or ""
        out["windows"].append(dump(win, 0))
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    return json.dumps(out, ensure_ascii=False)[:6000]


def click(target: str) -> str:
    """点击前台窗口内匹配的控件，返回结果说明。"""
    _init_com()
    import uiautomation as uia
    hit = _find(_fg_window(uia), target)
    if hit is None:
        return json.dumps({"error": f"not found: {target}"}, ensure_ascii=False)
    try:
        hit.SetFocus()
    except Exception:  # noqa: BLE001
        pass
    try:
        hit.Click(simulateMove=False)
        label = f"{hit.ControlTypeName} {hit.Name or ''}".strip()
        return json.dumps({"clicked": label}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": f"元素不支持 click: {e}"}, ensure_ascii=False)


def type_text(text: str) -> str:
    """向当前聚焦控件键入文本（剪贴板 + Ctrl+V，CJK 可靠；会覆盖剪贴板）。"""
    _init_com()
    import uiautomation as uia
    uia.SetClipboardText(text)
    time.sleep(0.05)
    uia.SendKeys("^v")
    return "ok"


def screenshot(target: str) -> None:
    """全屏截图保存到 target（PIL ImageGrab）。抛异常由调用方转成说明。"""
    from PIL import ImageGrab
    ImageGrab.grab().save(target)
