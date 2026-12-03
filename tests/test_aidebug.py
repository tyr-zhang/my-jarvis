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
    lg = aidebug.log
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
    assert len(recs) == 2
    r, s = recs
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


def test_client_has_hooks(monkeypatch):
    import my_jarvis.agent.core as core
    core._CLIENTS.clear()
    c = core._client_for("https://relay.example.com/v1", "sk-test")
    core._CLIENTS.clear()
    hooks = c._client._event_hooks if hasattr(c, "_client") else None
    assert hooks is not None and hooks["request"] and hooks["response"]
