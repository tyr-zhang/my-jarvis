"""Windows 桌面录制：事件流 → 回放脚本（record_ui_win）与平台分支。

events_to_py 是纯字符串生成，不 import pynput/uiautomation，macOS 上可直接测。
"""
import pytest

from my_jarvis.shortcuts.record_ui_win import events_to_py


def _events():
    return [
        {"t": "start", "at": 1.0},
        {"t": "activate", "app": "notepad.exe", "at": 1.1},
        {"t": "click", "x": 500, "y": 300, "wx": 20, "wy": 40,
         "role": "button", "name": "保存", "app": "notepad.exe", "at": 1.2},
        {"t": "type", "text": "你好，世界", "at": 1.5},
        {"t": "key", "key": "return", "at": 1.6},
        {"t": "click", "x": 10, "y": 20, "wx": 5, "wy": 6,
         "name": "停止录制", "app": "chrome.exe", "at": 1.9},
        {"t": "end", "at": 2.0},
    ]


def test_events_to_py_generates_steps():
    script, warnings = events_to_py(_events())
    assert 'activate("notepad.exe")' in script
    # 元素点击：role:name 选择器 + 窗口相对坐标兜底
    assert 'clickTarget("button:保存", 20, 40)' in script
    # 文本走剪贴板粘贴（CJK 可靠）
    assert 'typeText("你好，世界")' in script
    assert "SetClipboardText" in script
    assert 'pressKey("return")' in script
    # 「停止录制」收尾点击被剥离
    assert "停止录制" not in script
    assert warnings == []


def test_events_to_py_fragile_coordinate_click():
    events = [{"t": "start", "at": 1.0},
              {"t": "click", "x": 100, "y": 200, "wx": 30, "wy": 50, "at": 1.1},
              {"t": "end", "at": 2.0}]
    script, warnings = events_to_py(events)
    assert "winClick(30, 50)" in script
    assert warnings and "坐标回放" in warnings[0]


def test_events_to_py_absolute_fallback_without_window_offset():
    events = [{"t": "start", "at": 1.0},
              {"t": "click", "x": 100, "y": 200, "at": 1.1},
              {"t": "end", "at": 2.0}]
    script, _ = events_to_py(events)
    assert "_click_xy(100, 200)" in script


def test_events_to_py_empty():
    script, warnings = events_to_py([{"t": "start", "at": 1.0}, {"t": "end"}])
    assert script == "" and warnings


def test_recording_platform_branch(monkeypatch, tmp_path):
    """recording.start：Windows 分支用 win_recorder，script_kind=python。"""
    from my_jarvis.platform import ADAPTER
    from my_jarvis.shortcuts import recording

    monkeypatch.setattr(ADAPTER, "name", "windows")
    monkeypatch.setattr(recording, "_root_for", lambda rid: _mk(tmp_path, rid))
    monkeypatch.setattr("my_jarvis.shortcuts.record_ui_win.recorder_available",
                        lambda: (True, ""))
    assert recording.ui_script_kind() == "python"

    captured = {}

    class _Proc:
        pid = 1234
        stderr = None
        returncode = None

    async def fake_exec(*argv, **kw):
        captured["argv"] = argv
        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    import asyncio
    rec = asyncio.run(recording.start("ui"))
    assert any("win_recorder" in a for a in captured["argv"])
    assert rec.brief()["script_kind"] == "python"
    recording._SESSIONS.pop(rec.rid, None)


def test_recording_mac_branch_unchanged(monkeypatch):
    from my_jarvis.platform import ADAPTER
    from my_jarvis.shortcuts import recording
    monkeypatch.setattr(ADAPTER, "name", "darwin")
    assert recording.ui_script_kind() == "jxa"


def _mk(tmp_path, rid):
    p = tmp_path / rid
    p.mkdir(parents=True, exist_ok=True)
    return p
