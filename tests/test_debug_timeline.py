"""上下文窗口时间线（debug_timeline）：真实日志还原、子代理隔离与端点门控。"""

from __future__ import annotations

import importlib
import json

import pytest


@pytest.fixture()
def log_dir(tmp_path, monkeypatch):
    from my_jarvis.gateway import paths

    monkeypatch.setattr(paths, "LOG_DIR", tmp_path / "logs")
    return paths.LOG_DIR


def _write_log(log_dir, records: list[dict]) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for rec in records:
        raw = json.dumps(rec, ensure_ascii=False, default=str).encode("utf-8")
        lines.append(raw.decode("utf-8"))
    (log_dir / "ai-debug.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _req(messages, *, session="ws-1", subagent=None, rid="r1", tools=None, ts="t1"):
    rec = {
        "ts": ts,
        "kind": "openai-req",
        "rid": rid,
        "session": session,
        "model": "m1",
        "messages": len(messages),
        "tools": len(tools or []),
        "payload": {"model": "m1", "messages": messages, "tools": tools or []},
    }
    if subagent:
        rec["subagent"] = subagent
    return rec


def _res(
    *, prompt=1000, completion=50, session="ws-1", subagent=None, rid="r1", ts="t2"
):
    rec = {
        "ts": ts,
        "kind": "openai-res",
        "rid": rid,
        "session": session,
        "status": 200,
        "elapsed_ms": 120,
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }
    if subagent:
        rec["subagent"] = subagent
    return rec


def _sys(text="你是 jarvis，按约定工作。"):
    return {"role": "system", "content": text}


def _user(text):
    return {"role": "user", "content": text}


def _assistant(text="", tool_calls=None):
    msg = {"role": "assistant", "content": text}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return msg


def _tool(call_id, text):
    return {"role": "tool", "tool_call_id": call_id, "content": text}


def _timeline(session="ws-1"):
    from my_jarvis.agent.debug_timeline import context_timeline

    return context_timeline(session=session)


def test_multi_round_append_events_and_real_usage(log_dir):
    tc = {
        "id": "call_1",
        "function": {"name": "run_command", "arguments": '{"cmd":"df -h"}'},
    }
    m1 = [
        _sys(),
        _user("看下磁盘"),
        _assistant(tool_calls=[tc]),
        _tool("call_1", "100% full"),
    ]
    m2 = m1 + [_assistant("磁盘已满")]
    _write_log(
        log_dir,
        [
            _req(
                [_sys(), _user("看下磁盘")], rid="r1", tools=[{"name": "run_command"}]
            ),
            _res(prompt=1000, completion=40, rid="r1"),
            _req(m1, rid="r2", tools=[{"name": "run_command"}]),
            _res(prompt=1200, completion=30, rid="r2"),
            _req(m2, rid="r3", tools=[{"name": "run_command"}]),
            _res(prompt=1300, completion=20, rid="r3"),
        ],
    )
    data = _timeline()
    assert data["source"] == "real"
    assert len(data["rounds"]) == 3
    assert [r["prompt_tokens"] for r in data["rounds"]] == [1000, 1200, 1300]
    assert all(r["usage_source"] == "api" for r in data["rounds"])

    by_id = {e["id"]: e for e in data["events"]}
    first = data["rounds"][0]
    assert first["reset"] is None
    assert {e["category"] for e in (by_id[i] for i in first["new_events"])} >= {
        "system",
        "you",
        "tools",
    }
    you_ev = next(
        by_id[e] for e in first["new_events"] if by_id[e]["category"] == "you"
    )
    tools_ev = next(
        by_id[e] for e in first["new_events"] if by_id[e]["category"] == "tools"
    )
    assert you_ev["visibility"] == "full"
    assert tools_ev["visibility"] == "hidden"

    second = data["rounds"][1]
    ev2 = [by_id[i] for i in second["new_events"]]
    assert any(
        e["category"] == "action" and e["label"] == "🔧 run_command" for e in ev2
    )
    assert any(e["category"] == "output" and e["label"] == "👁 run_command" for e in ev2)
    assert len(second["active_event_ids"]) > len(first["active_event_ids"])

    third = data["rounds"][2]
    ev3 = [by_id[i] for i in third["new_events"]]
    assert len(ev3) == 1 and ev3[0]["category"] == "claude"
    assert ev3[0]["visibility"] == "full"
    assert (
        sum(by_id[i]["est_tokens"] for i in third["active_event_ids"])
        == third["estimated_total"]
    )
    assert all(len(e["preview"]) <= 501 for e in data["events"])


def test_subagent_lane_is_isolated(log_dir):
    main_msgs = [_sys(), _user("研究超时设置")]
    sub_msgs = [_sys(), _user("研究 session.ts")]
    _write_log(
        log_dir,
        [
            _req(main_msgs, rid="m1", ts="t1"),
            _req(sub_msgs, subagent="research", rid="s1", ts="t2"),
            _res(prompt=800, completion=30, subagent="research", rid="s1", ts="t3"),
            _res(prompt=500, completion=20, rid="m1", ts="t4"),
        ],
    )
    data = _timeline()
    assert [r["lane"] for r in data["rounds"]] == ["main", "research"]
    assert {x["name"] for x in data["lanes"]} == {"main", "research"}
    main, sub = data["rounds"]
    assert main["prompt_tokens"] == 500  # rid 配对，不受响应乱序干扰
    assert sub["prompt_tokens"] == 800
    assert not (set(main["active_event_ids"]) & set(sub["active_event_ids"]))
    assert all(
        e["subagent"] == "research" for e in data["events"] if e["lane"] == "research"
    )


def test_compaction_clear_and_system_update_are_distinguished(log_dir):
    s1 = _sys("你是 jarvis")
    s2 = _sys("你是 jarvis · 记忆已更新")
    u = _user("查磁盘")
    a = _assistant("磁盘 100%")
    _write_log(
        log_dir,
        [
            _req([s1, u, a], rid="r1", ts="t1"),
            _res(prompt=900, rid="r1"),
            _req([s2, u, a], rid="r2", ts="t2"),
            _res(prompt=950, rid="r2"),
            _req([s2, _user("【前情摘要】此前讨论过磁盘问题")], rid="r3", ts="t3"),
            _res(prompt=400, rid="r3"),
            _req([s2, _user("新任务")], rid="r4", ts="t4"),
            _res(prompt=120, rid="r4"),
        ],
    )
    data = _timeline()
    resets = [r["reset"] for r in data["rounds"]]
    assert resets == [None, "system-update", "compact", "clear"]
    by_id = {e["id"]: e for e in data["events"]}
    assert by_id[data["rounds"][1]["new_events"][0]]["label"] == "系统提示词更新"
    assert by_id[data["rounds"][2]["new_events"][0]]["category"] == "compact"
    assert any(
        by_id[i]["category"] == "summary" for i in data["rounds"][2]["active_event_ids"]
    )
    assert data["rounds"][3]["prompt_tokens"] < data["rounds"][2]["prompt_tokens"]
    assert not any(
        by_id[i]["category"] == "summary" for i in data["rounds"][3]["active_event_ids"]
    )


def test_truncated_record_and_bad_lines_do_not_break(log_dir):
    _write_log(
        log_dir,
        [
            _req([_sys(), _user("开始")], rid="r1"),
            _res(prompt=300, rid="r1"),
            {
                "ts": "t2",
                "kind": "openai-req",
                "session": "ws-1",
                "rid": "r2",
                "truncated": True,
                "payload": {"_truncated": True},
            },
            "not-json",
            _req([_sys(), _user("继续")], rid="r3"),
            _res(prompt=400, rid="r3"),
        ],
    )
    # 手工追加坏行以覆盖 json.loads 失败分支
    with (log_dir / "ai-debug.log").open("a", encoding="utf-8") as f:
        f.write("{broken\n")
    data = _timeline()
    assert len(data["rounds"]) == 3
    assert data["rounds"][1]["reset"] == "gap"
    assert data["rounds"][1]["truncated"] is True
    assert data["rounds"][2]["usage_source"] == "api"
    assert data["rounds"][2]["prompt_tokens"] == 400


def test_session_filter_and_no_usage_esimation(log_dir):
    _write_log(
        log_dir,
        [
            _req([_sys(), _user("A")], session="ws-a", rid="a1"),
            _req([_sys(), _user("B")], session="ws-b", rid="b1"),
            _res(prompt=777, session="ws-b", rid="b1"),
        ],
    )
    a = _timeline("ws-a")
    b = _timeline("ws-b")
    assert len(a["rounds"]) == 1 and a["rounds"][0]["usage_source"] == "estimated"
    assert a["rounds"][0]["prompt_tokens"] is None
    assert "A" in [e["preview"] for e in a["events"]]
    assert len(b["rounds"]) == 1 and b["rounds"][0]["prompt_tokens"] == 777
    assert "B" in [e["preview"] for e in b["events"]]


def test_dump_truncation_keeps_valid_json(log_dir, monkeypatch):
    import asyncio

    from my_jarvis.agent import aidebug

    monkeypatch.setattr(aidebug, "_handler", None)
    monkeypatch.setattr(aidebug, "_react_handler", None)
    for lg in (aidebug.log, aidebug.react_log):
        for h in list(lg.handlers):
            lg.removeHandler(h)
    monkeypatch.setattr(aidebug, "debug_enabled", lambda: True)
    huge = "x" * 200_000

    class _Req:
        url = "https://example.com/v1/chat/completions"
        content = json.dumps(
            {"model": "m", "messages": [{"role": "user", "content": huge}]}
        ).encode()

    asyncio.run(aidebug._on_request(_Req()))
    lines = (log_dir / "ai-debug.log").read_text(encoding="utf-8").splitlines()
    assert lines
    rec = json.loads(lines[0])  # 必须是合法 JSON，不再有半截 JSON 行
    assert rec["truncated"] is True
    assert rec["kind"] == "openai-req"
    assert len(rec["rid"]) == 12


def test_request_response_correlation_rid(log_dir, monkeypatch):
    import asyncio

    from my_jarvis.agent import aidebug

    monkeypatch.setattr(aidebug, "_handler", None)
    monkeypatch.setattr(aidebug, "_react_handler", None)
    for lg in (aidebug.log, aidebug.react_log):
        for h in list(lg.handlers):
            lg.removeHandler(h)
    monkeypatch.setattr(aidebug, "debug_enabled", lambda: True)

    class _Req:
        url = "https://example.com/v1/chat/completions"

        def __init__(self):
            self.extensions = {}
            self.content = json.dumps(
                {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
            ).encode()

    class _Res:
        status_code = 200
        elapsed = None
        _body = b'{"usage": {"prompt_tokens": 10}}'

        def __init__(self, req):
            self.request = req

        async def aread(self):
            return self._body

    req = _Req()
    asyncio.run(aidebug._on_request(req))
    asyncio.run(aidebug._on_response(_Res(req)))
    recs = [
        json.loads(l)
        for l in (log_dir / "ai-debug.log").read_text(encoding="utf-8").splitlines()
    ]
    assert recs[0]["rid"] == req.extensions["jarvis_debug_rid"] == recs[1]["rid"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod, paths


def test_context_endpoint_gate_and_shape(client, log_dir):
    c, app_mod, paths = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}
    assert c.get("/api/debug/context", headers=h).status_code == 404  # 调试关

    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (paths.CONFIG_DIR / "jarvis.yaml").write_text(
        "system:\n  debug: true\n", encoding="utf-8"
    )
    assert c.get("/api/debug/context?session=ws-1", headers=h).json()["rounds"] == []

    _write_log(
        log_dir,
        [
            _req([_sys(), _user("hello secret")], rid="r1"),
            _res(prompt=321, completion=9, rid="r1"),
        ],
    )
    resp = c.get("/api/debug/context?session=ws-1", headers=h)
    assert resp.status_code == 200
    data = resp.json()
    assert data["context_limit"] > 0
    assert data["auto_compact_threshold"] > 0
    assert len(data["rounds"]) == 1
    assert data["rounds"][0]["prompt_tokens"] == 321
    assert "payload" not in data
    assert "hello secret" in data["events"][0]["preview"] or any(
        "hello secret" in e["preview"] for e in data["events"]
    )
