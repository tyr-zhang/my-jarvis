"""Windows 桌面 UI 录制：事件流 → uiautomation 回放脚本。

与 record_ui（macOS/JXA）对偶：事件 schema 相同（win_recorder 产出），产物是
python 类快捷指令（uiautomation 实现点击/键入/激活），回放路径走快捷指令的
python 文件类执行（权限引擎按 shortcut 审计）。

选择器优先级：UIA 控件 "role:name"（ControlType:Name，大小写不敏感，含子串）
> 窗口相对坐标 > 屏幕坐标。坐标步骤标 fragile——换分辨率或窗口布局变了即失效，
这是方法本身的上限。

typeText 用**剪贴板 + Ctrl+V** 而非逐键 SendKeys：VkKeyScan 系 API 对 CJK
等无键位字符无能为力。
"""
from __future__ import annotations
import json

from my_jarvis.shortcuts.record_ui import _strip_stop_click, read_events  # noqa: F401

# 回放脚本头：与录制器的落点语义同构（role = ControlType 去 Control 后缀小写）
_HEADER = r'''# my-jarvis 桌面录制回放脚本（Windows / uiautomation）
# 匹配规则："role:name" 两侧都需命中（空侧忽略），大小写不敏感、含子串
import ctypes
import time

import uiautomation as uia

FIND_BUDGET_S = 6.0
FIND_MAX_NODES = 4000


def _match(c, q):
    role = (c.ControlTypeName or '').replace('Control', '').lower()
    name = (c.Name or '').lower()
    q = q.lower()
    if ':' in q:
        r, n = q.split(':', 1)
        r, n = r.strip(), n.strip()
        return (not r or r in role) and (not n or n in name)
    return q in name or q in role


def _fg_window():
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if hwnd:
        try:
            return uia.ControlFromHandle(hwnd)
        except Exception:
            pass
    return uia.GetRootControl()


def _find(root, q):
    # UIA 全树遍历在巨型树上（浏览器 DOM）会挂——带时间与节点预算，超时即止
    deadline = time.time() + FIND_BUDGET_S
    count = [0]
    queue = [root]
    while queue and time.time() < deadline and count[0] < FIND_MAX_NODES:
        c = queue.pop(0)
        count[0] += 1
        try:
            if _match(c, q):
                return c
            queue.extend(c.GetChildren())
        except Exception:
            continue
    return None


def _click_xy(x, y):
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP


def _win_rect(win):
    try:
        r = win.BoundingRectangle   # (left, top, right, bottom)
        return r[0], r[1]
    except Exception:
        return None


def clickTarget(q, fx, fy):
    hit = _find(_fg_window(), q)
    if hit is not None:
        try:
            hit.SetFocus()
        except Exception:
            pass
        hit.Click(simulateMove=False)
        return
    if fx is not None and fy is not None:
        winClick(fx, fy)
        return
    raise RuntimeError('未找到元素: ' + q)


def winClick(wx, wy):
    # 窗口相对坐标：窗口挪了也能点对；取不到窗口位置退化为绝对坐标
    pos = _win_rect(_fg_window())
    if pos:
        _click_xy(pos[0] + wx, pos[1] + wy)
    else:
        _click_xy(wx, wy)


def typeText(t):
    # 剪贴板粘贴：SendKeys 逐键对 CJK 等无键位字符无能为力
    uia.SetClipboardText(t)
    time.sleep(0.05)
    uia.SendKeys('^v')


KEYS = {'return': '{Enter}', 'tab': '{Tab}', 'delete': '{Delete}',
        'escape': '{Esc}', 'left': '{Left}', 'right': '{Right}',
        'down': '{Down}', 'up': '{Up}'}


def pressKey(k):
    uia.SendKeys(KEYS.get(k, '{Enter}'))


def _exe_name(pid):
    from ctypes import wintypes
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit('\\', 1)[-1]
        return ''
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def activate(app):
    # 按进程名匹配顶层窗口（录制落的是 exe 名，窗口标题通常不含）
    deadline = time.time() + FIND_BUDGET_S
    for win in uia.GetRootControl().GetChildren():
        if time.time() > deadline:
            break
        try:
            if _exe_name(win.ProcessId).lower() == app.lower():
                ctypes.windll.user32.SetForegroundWindow(win.NativeWindowHandle)
                time.sleep(0.4)
                return
        except Exception:
            continue
    # 进程名没匹配上：按窗口标题含子串兜底
    for win in uia.GetRootControl().GetChildren():
        try:
            if app.lower() in (win.Name or '').lower():
                ctypes.windll.user32.SetForegroundWindow(win.NativeWindowHandle)
                time.sleep(0.4)
                return
        except Exception:
            continue
'''


def _py_str(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def events_to_py(events: list[dict]) -> tuple[str, list[str]]:
    """事件流 → (python 回放脚本, 告警列表)。"""
    events = _strip_stop_click(events)
    body: list[str] = []
    warnings: list[str] = []
    step = 0
    for ev in events:
        t = ev.get("t")
        if t == "activate" and ev.get("app"):
            body.append(f"activate({_py_str(ev['app'])})")
        elif t == "click":
            step += 1
            label = ev.get("name") or ""
            role = ev.get("role") or ""
            if label:
                sel = f"{role}:{label}" if role else label
                body.append(f"# 步骤 {step}: 点击 {label}")
                # 带上窗口相对坐标：元素找不到时的兜底（窗口挪了也能点对）
                wx, wy = ev.get("wx"), ev.get("wy")
                fx = int(wx) if wx is not None else int(ev.get("x", 0))
                fy = int(wy) if wy is not None else int(ev.get("y", 0))
                body.append(f"clickTarget({_py_str(sel)}, {fx}, {fy})")
            else:
                wx, wy = ev.get("wx"), ev.get("wy")
                if wx is not None and wy is not None:
                    body.append(f"# 步骤 {step}: 窗口相对坐标点击（窗口可移动，布局变了才失效）")
                    body.append(f"winClick({int(wx)}, {int(wy)})")
                else:
                    body.append(f"# 步骤 {step}: 坐标点击（未取到可定位元素，窗口移动会失效）")
                    body.append(f"_click_xy({int(ev.get('x', 0))}, {int(ev.get('y', 0))})")
                warnings.append(f"第 {step} 步按坐标回放（窗口相对：({wx}, {wy})，"
                                "建议改成元素定位或重录该步")
            body.append("time.sleep(0.3)")
        elif t == "type" and ev.get("text"):
            step += 1
            body.append(f"# 步骤 {step}: 键入文本")
            body.append(f"typeText({_py_str(ev['text'])})")
            body.append("time.sleep(0.2)")
        elif t == "key" and ev.get("key"):
            step += 1
            body.append(f"# 步骤 {step}: 按键 {ev['key']}")
            body.append(f"pressKey({_py_str(ev['key'])})")
            body.append("time.sleep(0.3)")
        elif t == "error":
            warnings.append(str(ev.get("message") or "录制失败"))
        elif t == "warn":
            warnings.append(str(ev.get("message") or ""))

    if not body:
        return "", warnings or ["没有捕获到任何操作"]
    script = _HEADER + "\n" + "\n".join(body) + "\nprint('录制回放完成')\n"
    return script, warnings


def recorder_available() -> tuple[bool, str]:
    """检查 Windows 桌面录制依赖（pynput + uiautomation）。"""
    import importlib.util
    from my_jarvis.platform import ADAPTER
    for mod, hint in (("pynput", "pynput"), ("uiautomation", "uiautomation")):
        if importlib.util.find_spec(mod) is None:
            return False, (f"桌面录制（Windows）需要 {hint}。请安装可选依赖："
                           f"{ADAPTER.extra_install_hint('record')}")
    return True, ""
