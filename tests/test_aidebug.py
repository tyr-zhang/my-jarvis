"""AI 调试日志（aidebug）：debug 开关门控与报文记录。"""
import json
import tempfile
from pathlib import Path

import pytest


@pytest.fixture()
def _state(monkeypatch, tmp_path):
    """临时日志目录 + debug 开关可控。"""
    import my_jarvis.gateway.paths as paths
    from my_jarvis.agent import aidebug
    monkeypatch.setattr(paths, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(aidebug, "_handler", None)
    monkeypatch.setattr(aidebug, "_react_handler", None)
    monkeypatch.setitem(aidebug._ROUND, "n", 0)
    for lg in (aidebug.log, aidebug.react_log):
        for h in list(lg.handlers):
            lg.removeHandler(h)
    state = {"debug": True}
    monkeypatch.setattr(aidebug, "debug_enabled", lambda: state["debug"])
    return state, tmp_path / "logs"


class _FakeRequest:
    def __init__(self, payload: dict):
        self.url = "https://relay.example.com/v1/chat/completions"
        self.content = json.dumps(payload).encode()


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self.status_code = status
        self.request = None
        self.elapsed = None
        self._body = json.dumps(payload).encode()

    async def aread(self):
        return self._body


def _records(log_dir: Path) -> list[dict]:
    p = log_dir / "ai-debug.log"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def test_writes_req_and_res_with_usage(_state):
    import asyncio

    from my_jarvis.agent import aidebug
    state, log_dir = _state
    req = _FakeRequest({"model": "hy4", "messages": [{"role": "user", "content": "hi"}],
                        "tools": [{"name": "a"}], "stream": False})
    res = _FakeResponse({"usage": {"prompt_tokens": 1234, "completion_tokens": 56,
                                   "total_tokens": 1290},
                         "choices": [{"message": {"content": "ok"}}]})
    asyncio.run(aidebug._on_request(req))
    asyncio.run(aidebug._on_response(res))
    recs = _records(log_dir)
    raw = [r for r in recs if r["kind"] in ("openai-req", "openai-res")]
    assert len(raw) == 2
    r, s = raw
    assert r["kind"] == "openai-req" and r["model"] == "hy4"
    assert r["messages"] == 1 and r["tools"] == 1 and r["req_bytes"] > 0
    assert s["kind"] == "openai-res" and s["status"] == 200
    assert s["usage"]["total_tokens"] == 1290   # 上下文大小
    assert s["res_bytes"] > 0


def test_silent_when_debug_off(_state):
    import asyncio

    from my_jarvis.agent import aidebug
    state, log_dir = _state
    state["debug"] = False
    asyncio.run(aidebug._on_request(_FakeRequest({"model": "m", "messages": []})))
    asyncio.run(aidebug._on_response(_FakeResponse({"usage": {}})))
    assert _records(log_dir) == []
    assert not (log_dir / "ai-react.log").exists()


def test_react_trace_expands_thought_action_observation(_state):
    """ReAct 轨迹：请求里的 system/user/assistant thought+action/tool observation 逐步展开。"""
    import asyncio

    from my_jarvis.agent import aidebug
    state, log_dir = _state
    req = _FakeRequest({
        "model": "hy4",
        "messages": [
            {"role": "system", "content": "你是 jarvis"},
            {"role": "user", "content": "看下磁盘"},
            {"role": "assistant", "reasoning_content": "先看磁盘占用",
             "tool_calls": [{"id": "call_1", "function":
                             {"name": "run_command", "arguments": '{"command":"df -h"}'}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "Filesystem 100% used"},
        ],
        "tools": [{"name": "run_command"}],
    })
    res = _FakeResponse({
        "choices": [{"message": {"reasoning_content": "磁盘快满了", "content": "已检查，磁盘 100%"}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 30, "total_tokens": 930},
    })
    asyncio.run(aidebug._on_request(req))
    asyncio.run(aidebug._on_response(res))
    recs = _records(log_dir)
    trace = [r for r in recs if r["kind"] == "react-req"]
    assert len(trace) == 1 and trace[0]["context_chars"] > 0
    steps = "\n".join(trace[0]["steps"])
    assert "[system/0]" in steps and "[user/1]" in steps
    assert "💭 Thought: 先看磁盘占用" in steps
    assert "🔧 Action: run_command" in steps and "df -h" in steps
    assert "[tool/3]" in steps and "👁 Observation" in steps and "call_1" in steps
    resp = [r for r in recs if r["kind"] == "react-res"][0]
    assert "💭 Thought: 磁盘快满了" in resp["steps"][0]
    assert any("💬 Final: 已检查" in s for s in resp["steps"])
    readable = (log_dir / "ai-react.log").read_text(encoding="utf-8")
    assert "ROUND 1" in readable and "上下文" in readable
    assert "usage=" in readable and "prompt_tokens" in readable


def test_client_has_hooks(monkeypatch):
    import my_jarvis.agent.core as core
    core._CLIENTS.clear()
    c = core._client_for("https://relay.example.com/v1", "sk-test")
    core._CLIENTS.clear()
    hooks = c._client._event_hooks if hasattr(c, "_client") else None
    assert hooks is not None and hooks["request"] and hooks["response"]
