"""Windows 人工操作录制器（**独立进程**运行）。

    python -m my_jarvis.shortcuts.win_recorder <out.jsonl>

与 macOS ui_recorder 同构：每捕获一步追加一行 jsonl 并 flush，Gateway 只读
文件；终止本进程即结束录制。

捕获内容：
  鼠标左键按下 → 用 UIA（uiautomation 库）取光标处控件的 ControlType/Name，
                 生成稳定选择器；取不到退回坐标并标 fragile=true
  键盘输入     → 聚合为一段文本；回车/特殊键/点击时落一步

与 macOS 的关键差异：Windows 的 SIGTERM 等价 TerminateProcess **硬杀**，
Python 信号处理器不会执行（macOS 靠 runloop 分片在退出前冲缓冲）。这里的
对策是**空闲去抖**：超过 _IDLE_FLUSH_S 没有后续按键就把键入缓冲落成 type
步骤，把停止时的丢失限制在最后一段停顿内。

依赖：pynput（全局键鼠钩子）+ uiautomation（UIA 控件解析），均为延迟导入，
macOS 上 import 本模块不会炸（供测试与类型检查）。
"""
from __future__ import annotations
import json
import sys
import threading
import time

# 空闲去抖：停顿超过该值即把键入缓冲落盘（见模块 docstring）
_IDLE_FLUSH_S = 1.2

# pynput Key → 事件名：这些键不进文本缓冲，单独落成 key 步骤
_SPECIAL_NAMES = {"enter": "return", "tab": "tab", "esc": "escape",
                  "left": "left", "right": "right", "up": "up", "down": "down"}


def _emit(fh, obj: dict) -> None:
    fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    fh.flush()


def _exe_name_of_pid(pid: int) -> str:
    """进程可执行文件名（ctypes，避免引 pywin32）。"""
    import ctypes
    from ctypes import wintypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    try:
        h = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                    h, 0, buf, ctypes.byref(size)):
                path = buf.value
                return path.rsplit("\\", 1)[-1]
            return ""
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return ""


def _uia_element_at(uia, x: int, y: int) -> dict:
    """UIA 查询光标处控件。返回 {role, name, app, wx, wy, top}；取不到则空 dict。

    role = ControlTypeName 去掉 Control 后缀并小写（button/edit/...），与回放
    脚本的匹配规则一致；wx/wy = 相对顶层窗口左上角的偏移。
    """
    out: dict = {}
    try:
        c = uia.ControlFromPoint(x, y)
        if not c:
            return {}
        role = (c.ControlTypeName or "").replace("Control", "")
        name = (c.Name or "")[:120]
        if role:
            out["role"] = role.lower()
        if name:
            out["name"] = name
        # 顶层窗口：沿父链走到 WindowControl
        top, depth = c, 0
        while depth < 20:
            try:
                if top.ControlTypeName == "WindowControl":
                    break
                p = top.GetParentControl()
            except Exception:  # noqa: BLE001
                break
            if not p:
                break
            top, depth = p, depth + 1
        try:
            rect = top.BoundingRectangle  # (left, top, right, bottom)
            out["wx"], out["wy"] = round(x - rect[0]), round(y - rect[1])
            out["top_name"] = (top.Name or "")[:120]
        except Exception:  # noqa: BLE001
            pass
        try:
            out["app"] = _exe_name_of_pid(top.ProcessId) or _exe_name_of_pid(c.ProcessId)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        return {}
    return out


def main(out_path: str) -> int:
    try:
        from pynput import keyboard, mouse
        import uiautomation as uia
    except Exception as e:  # noqa: BLE001
        with open(out_path, "a", encoding="utf-8") as fh:
            _emit(fh, {"t": "error", "message":
                       f"缺少桌面录制依赖（pynput/uiautomation）：{e}。"
                       "请安装 my-jarvis[record] 后重试。"})
        return 2

    fh = open(out_path, "a", encoding="utf-8")
    lock = threading.Lock()
    pending: list[str] = []
    last_key_at = [0.0]
    last_app = {"name": ""}
    stop_ev = threading.Event()

    def flush_keys() -> None:
        with lock:
            if not pending:
                return
            text = "".join(pending)
            pending.clear()
        if text:
            _emit(fh, {"t": "type", "text": text, "at": time.time()})

    def debounce_loop() -> None:
        while not stop_ev.wait(0.3):
            with lock:
                idle = bool(pending) and (time.time() - last_key_at[0]) > _IDLE_FLUSH_S
            if idle:
                flush_keys()

    def on_click(x, y, button, pressed):
        try:
            if not pressed or button != mouse.Button.left:
                return
            flush_keys()
            el = _uia_element_at(uia, int(x), int(y))
            app = el.pop("app", "")
            el.pop("top_name", None)
            step = {"t": "click", "x": round(x), "y": round(y),
                    "app": app, "at": time.time()}
            step.update({k: v for k, v in el.items() if k in ("role", "name", "wx", "wy")})
            label = el.get("name") or ""
            step["fragile"] = not bool(label)
            if app and app != last_app["name"]:
                _emit(fh, {"t": "activate", "app": app, "at": time.time()})
                last_app["name"] = app
            _emit(fh, step)
        except Exception as e:  # noqa: BLE001
            _emit(fh, {"t": "warn", "message": f"点击事件处理异常: {e}"})

    def on_press(key):
        try:
            last_key_at[0] = time.time()
            if key == keyboard.Key.backspace:
                with lock:
                    if pending:
                        pending[-1] = pending[-1][:-1]
                        if not pending[-1]:
                            pending.pop()
                        return
                # 缓冲为空：用户确实在删已有内容，落成 key 步骤
                flush_keys()
                _emit(fh, {"t": "key", "key": "delete", "at": time.time()})
                return
            if key == keyboard.Key.delete:
                flush_keys()
                _emit(fh, {"t": "key", "key": "delete", "at": time.time()})
                return
            name = getattr(key, "name", None)
            special = _SPECIAL_NAMES.get(name or "")
            if special:
                flush_keys()
                _emit(fh, {"t": "key", "key": special, "at": time.time()})
                return
            char = getattr(key, "char", None)
            if char and ord(char) >= 0x20 and ord(char) != 0x7F:
                with lock:
                    pending.append(char)
            # 其余（Ctrl/Alt/Shift 等修饰键与功能键）不记录
        except Exception as e:  # noqa: BLE001
            _emit(fh, {"t": "warn", "message": f"键盘事件处理异常: {e}"})

    _emit(fh, {"t": "start", "at": time.time()})
    m_listener = mouse.Listener(on_click=on_click)
    k_listener = keyboard.Listener(on_press=on_press)
    m_listener.start()
    k_listener.start()
    janitor = threading.Thread(target=debounce_loop, daemon=True)
    janitor.start()
    try:
        # 主线程挂起等待；pynput 监听器在自己的线程里跑。Windows 上停止=
        # 硬杀（无 finally 机会），缓冲安全靠去抖落盘保证
        while True:
            stop_ev.wait(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop_ev.set()
        try:
            m_listener.stop()
            k_listener.stop()
        except Exception:  # noqa: BLE001
            pass
        flush_keys()
        _emit(fh, {"t": "end", "at": time.time()})
        fh.close()
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: python -m my_jarvis.shortcuts.win_recorder <out.jsonl>",
              file=sys.stderr)
        raise SystemExit(64)
    raise SystemExit(main(sys.argv[1]))
