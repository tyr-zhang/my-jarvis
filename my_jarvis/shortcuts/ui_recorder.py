"""macOS 人工操作录制器（**独立进程**运行）。

    python3 -m my_jarvis.shortcuts.ui_recorder <out.jsonl>

为什么独立进程：CGEventTap 要挂在 CFRunLoop 上，与 Gateway 的 asyncio 事件循环
不能共存。本进程每捕获一步就往 jsonl 追加一行并 flush，Gateway 只读文件；
终止本进程即结束录制。

捕获内容：
  鼠标左键按下 → 用辅助功能（AX）取光标处元素的 role/title，生成稳定选择器；
                 取不到就退回屏幕坐标，并在该步标记 fragile=true
  键盘输入     → 聚合为一段文本，遇到回车或下一次点击时落一步

需要两项系统权限：**辅助功能**（读 AX 元素）与**输入监控**（事件 tap）。
缺失时写一行 {"t":"error"} 后退出，由管理台提示用户去授权。
"""
from __future__ import annotations
import json
import signal
import sys
import time


# 特殊键 → 事件名：这些键不进文本缓冲（原始控制字符/私用区码混进文本会让
# 回放的 keystroke 出错），单独落成 key 步骤
_SPECIAL_KEYS = {36: "return", 48: "tab", 51: "delete", 53: "escape",
                 123: "left", 124: "right", 125: "down", 126: "up"}


def _emit(fh, obj: dict) -> None:
    fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    fh.flush()


def _printable(chars: str) -> str:
    """过滤非打印字符：macOS 的 Unicode 事件字段把方向键/功能键表示成
    U+F700–U+F8FF 私用区码，控制字符（退格 \x08 等）同样不该进文本。"""
    return "".join(c for c in chars
                   if ord(c) >= 0x20 and ord(c) != 0x7f
                   and not (0xF700 <= ord(c) <= 0xF8FF))


def _ax_element_at(x: float, y: float) -> dict:
    """AX 查询光标处元素。返回 {role, name, app}，取不到则空 dict。"""
    try:
        from ApplicationServices import (AXUIElementCopyAttributeValue,
                                         AXUIElementCopyElementAtPosition,
                                         AXUIElementCreateSystemWide)
    except Exception:  # noqa: BLE001
        return {}
    try:
        sys_el = AXUIElementCreateSystemWide()
        err, el = AXUIElementCopyElementAtPosition(sys_el, x, y, None)
        if err != 0 or el is None:
            return {}
        out = {}
        for attr, key in (("AXRole", "role"), ("AXTitle", "name"),
                          ("AXDescription", "desc"), ("AXValue", "value")):
            try:
                e2, v = AXUIElementCopyAttributeValue(el, attr, None)
                if e2 == 0 and v is not None:
                    out[key] = str(v)[:120]
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception:  # noqa: BLE001
        return {}


def _frontmost_app() -> str:
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.localizedName()) if app else ""
    except Exception:  # noqa: BLE001
        return ""


def _frontmost_window_bounds() -> tuple | None:
    """前台应用主窗口的位置（左上角 x, y）。用于把屏幕坐标转成窗口相对坐标。"""
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if not app:
            return None
        pid = app.processIdentifier()
        from ApplicationServices import AXUIElementCreateApplication
        app_el = AXUIElementCreateApplication(pid)
        err, focused = AXUIElementCopyAttributeValue(app_el, "AXFocusedWindow", None)
        if err != 0 or focused is None:
            return None
        err2, pos = AXUIElementCopyAttributeValue(focused, "AXPosition", None)
        if err2 != 0 or pos is None:
            return None
        # pos 是 CGPoint-like，value() 取值
        try:
            v = pos.value()
            return (v.x, v.y)
        except Exception:
            return None
    except Exception:
        return None


def _typed_chars(Quartz, event) -> str:
    """取按键对应的字符。pyobjc 把 out 参数并进返回元组，版本间顺序略有差异，
    故不按固定下标取，而是挑出其中第一个非空字符串。"""
    try:
        res = Quartz.CGEventKeyboardGetUnicodeString(event, 16, None, None)
    except Exception:  # noqa: BLE001
        return ""
    for item in (res if isinstance(res, tuple) else (res,)):
        if isinstance(item, str) and item:
            return item
    return ""


def main(out_path: str) -> int:
    try:
        import Quartz
    except Exception as e:  # noqa: BLE001
        from my_jarvis.platform import ADAPTER
        with open(out_path, "a", encoding="utf-8") as fh:
            _emit(fh, {"t": "error", "message":
                       f"缺少 pyobjc（桌面录制依赖）：{e}。"
                       f"请安装可选依赖：{ADAPTER.extra_install_hint('record')}"})
        return 2

    fh = open(out_path, "a", encoding="utf-8")     # _emit 用 ensure_ascii=False：必须 UTF-8
    pending_keys: list[str] = []
    last_app = {"name": ""}

    def flush_keys() -> None:
        if pending_keys:
            text = "".join(pending_keys)
            pending_keys.clear()
            if text:
                _emit(fh, {"t": "type", "text": text, "at": time.time()})

    def callback(proxy, etype, event, refcon):
        try:
            if etype == Quartz.kCGEventLeftMouseDown:
                flush_keys()
                pt = Quartz.CGEventGetLocation(event)
                el = _ax_element_at(pt.x, pt.y)
                app = _frontmost_app()
                win = _frontmost_window_bounds()
                step = {"t": "click", "x": round(pt.x), "y": round(pt.y),
                        "app": app, "at": time.time()}
                if win:
                    step["wx"], step["wy"] = round(pt.x - win[0]), round(pt.y - win[1])
                step.update({k: v for k, v in el.items() if k in ("role", "name", "desc")})
                label = el.get("name") or el.get("desc") or ""
                step["fragile"] = not bool(label)
                if app and app != last_app["name"]:
                    _emit(fh, {"t": "activate", "app": app, "at": time.time()})
                    last_app["name"] = app
                _emit(fh, step)
            elif etype == Quartz.kCGEventKeyDown:
                keycode = Quartz.CGEventGetIntegerValueField(
                    event, Quartz.kCGKeyboardEventKeycode)
                # 退格/删除：从缓冲弹出（用户在纠正，不是真的在按删除键）
                # 只在缓冲空时才单独记录（用户确实想按删除键删除已有内容）
                if keycode == 51:  # delete/backspace
                    if pending_keys and pending_keys[-1]:
                        pending_keys[-1] = pending_keys[-1][:-1]
                        if not pending_keys[-1]:
                            pending_keys.pop()
                    else:
                        flush_keys()
                        _emit(fh, {"t": "key", "key": "delete", "at": time.time()})
                elif keycode == 117:  # forward-delete
                    flush_keys()
                    _emit(fh, {"t": "key", "key": "delete", "at": time.time()})
                else:
                    special = _SPECIAL_KEYS.get(keycode)
                    if special:
                        flush_keys()
                        _emit(fh, {"t": "key", "key": special, "at": time.time()})
                    else:
                        chars = _typed_chars(Quartz, event)
                        if chars:
                            pending_keys.append(_printable(chars))
        except Exception as e:  # noqa: BLE001
            _emit(fh, {"t": "warn", "message": f"事件处理异常: {e}"})
        return event

    mask = (Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDown)
            | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown))
    tap = Quartz.CGEventTapCreate(
        Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
        Quartz.kCGEventTapOptionListenOnly, mask, callback, None)
    if not tap:
        _emit(fh, {"t": "error", "message":
                   "无法创建事件监听（需「输入监控」权限）。请在 系统设置 → 隐私与安全性 → "
                   "输入监控 中为运行 Gateway 的终端/应用授权后重试。"})
        return 3

    _emit(fh, {"t": "start", "at": time.time()})
    source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
    Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), source,
                              Quartz.kCFRunLoopCommonModes)
    Quartz.CGEventTapEnable(tap, True)

    # 「停止录制」发的是 SIGTERM。CFRunLoopRun() 是一个长驻的 C 调用，期间 Python
    # 的信号处理器根本轮不到执行，进程会被直接杀掉——尚未落盘的键入缓冲（也就是
    # 你停止前刚打的那串字）就丢了。改成按 0.25s 切片跑 run loop：每片之间回到
    # Python，信号得以处理，停止时还能把缓冲冲干净。
    stopping = {"flag": False}

    def _on_signal(_sig, _frame):
        stopping["flag"] = True

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _on_signal)
        except ValueError:      # 非主线程（不会发生，防御）
            pass

    try:
        while not stopping["flag"]:
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.25, False)
    except KeyboardInterrupt:
        pass
    finally:
        Quartz.CGEventTapEnable(tap, False)
        flush_keys()
        _emit(fh, {"t": "end", "at": time.time()})
        fh.close()
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: python3 -m my_jarvis.shortcuts.ui_recorder <out.jsonl>",
              file=sys.stderr)
        raise SystemExit(64)
    raise SystemExit(main(sys.argv[1]))
