"""全局测试夹具：把权限引擎的"现在"固定在正午，测试结果不取决于几点运行。

权限引擎有夜间窗口（permissions.yaml 的 contexts.schedules：23:00–07:00 强制
confirm）。GitHub runner 的本地时间是 UTC：在 23:00–07:00 UTC 之间触发的 CI 会让
所有"默认取当前时间"的 judge / guard 调用变成 confirm——只读命令也要确认，用例
要么断言失败，要么各等满一次确认超时（一次 CI 跑 15+ 分钟、挂十几个用例）。

做法：给 PermissionEngine.judge 的 now 参数补一个固定的白天缺省值。显式传
now= 的用例（夜间窗口、规则过期等）不受影响。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from my_jarvis.gateway.permission import PermissionEngine

# 夜间窗口 23:00-07:00 之外（周一，任何日期都可以）
DAYTIME = datetime(2026, 1, 5, 12, 0)

_REAL_JUDGE = PermissionEngine.judge


def _judge_in_daytime(
    self: PermissionEngine, tool_call: dict, entrance, now: datetime | None = None
):
    return _REAL_JUDGE(self, tool_call, entrance, now or DAYTIME)


@pytest.fixture(autouse=True, scope="session")
def _freeze_permission_clock():
    PermissionEngine.judge = _judge_in_daytime
    yield
    PermissionEngine.judge = _REAL_JUDGE


@pytest.fixture(autouse=True)
def isolate_subagents_dir(tmp_path, monkeypatch):
    """子 agent 的用户定义目录指到 tmp：任何测试都不会读到真实的
    ~/.my-jarvis/subagents（用户在那儿放的覆盖会改变被测的编排结构）。"""
    import my_jarvis.gateway.paths as paths

    monkeypatch.setattr(paths, "SUBAGENTS_DIR", tmp_path / "subagents")
    yield
