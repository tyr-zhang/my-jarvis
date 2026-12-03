"""对话历史（chat_msgs）、通道入站消息（channel_msgs）与录制标签选取。"""
from pathlib import Path

import pytest


@pytest.fixture()
def store(tmp_path):
    from my_jarvis.gateway.store import Store
    return Store(tmp_path / "t.db")


def test_chat_history_roundtrip(store):
    store.create_workspace("测试", "ephemeral", ws_id="w1")
    store.log_chat("w1", "user", "你好")
    store.log_chat("w1", "jarvis", "你好，我是 jarvis")
    store.log_chat("w1", "user", "看下磁盘")
    hist = store.chat_history("w1")
    assert [m["role"] for m in hist] == ["user", "jarvis", "user"]
    assert hist[1]["text"].startswith("你好")
    assert store.chat_history("w1", limit=1)[0]["text"] == "看下磁盘"
    assert store.chat_history("other") == []


def test_chat_history_pruned_and_cascades(store):
    store.create_workspace("测试", "ephemeral", ws_id="w1")
    store._CHAT_KEEP = 10
    for i in range(20):
        store.log_chat("w1", "user", f"m{i}")
    assert len(store.chat_history("w1", limit=500)) <= 10
    store.delete_workspace("w1")
    assert store.chat_history("w1") == []


def test_channel_msgs_log_and_read(store):
    store.log_channel_msg("wecom", "zhangsan", "zhangsan", "在吗", True)
    store.log_channel_msg("wecom", "stranger", "stranger", "hello", False)
    store.log_channel_msg("whatsapp", "8613", "8613", "wa 消息", True)
    msgs = store.channel_msgs("wecom")
    assert len(msgs) == 2
    assert msgs[0]["userid"] == "stranger" and msgs[0]["accepted"] == 0   # 新的在前
    assert msgs[1]["accepted"] == 1
    assert len(store.channel_msgs("whatsapp")) == 1


class _FakeControl:
    def __init__(self, name="", ctype="TextControl", parent=None):
        self.Name = name
        self.ControlTypeName = ctype
        self._parent = parent

    def GetParentControl(self):
        return self._parent


def test_pick_label_direct_hit():
    from my_jarvis.shortcuts.win_recorder import _pick_label
    c = _FakeControl("保存", "ButtonControl")
    assert _pick_label(c) == ("button", "保存")


def test_pick_label_walks_to_named_ancestor():
    from my_jarvis.shortcuts.win_recorder import _pick_label
    leaf = _FakeControl("", "TextControl",
                        parent=_FakeControl("", "PaneControl",
                                            parent=_FakeControl("文件(&F)", "MenuItemControl")))
    role, name = _pick_label(leaf)
    assert (role, name) == ("menuitem", "文件(&F)")


def test_pick_label_gives_up_when_no_named_ancestor():
    from my_jarvis.shortcuts.win_recorder import _pick_label
    leaf = _FakeControl("")
    cur = leaf
    for _ in range(10):
        cur._parent = _FakeControl("")
        cur = cur._parent
    assert _pick_label(leaf) == ("", "")
