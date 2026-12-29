"""jarvis-core 目标闭环控制器测试（desin.md §4/§5 思路，复用现有 1.x 链路）。"""

from __future__ import annotations

import json

import pytest

from my_jarvis.agent.cognitive import (
    EvaluationSpec,
    FailureKind,
    GoalSpec,
    PlanInvalid,
    PlanSpec,
    StepResult,
    StepSpec,
    TaskStatus,
    classify_failure,
    decide_replan,
    evaluate_machine,
    needs_semantic_verification,
    should_enter_loop,
    transition,
    validate_plan,
)
from my_jarvis.agent.core_loop import CoreLoop, CoreLoopPlan, _to_observation
from my_jarvis.gateway.protocol import Entrance, RiskLevel
from my_jarvis.gateway.router import MessageRouter


def _plan(*titles: str, directive: str = "") -> PlanSpec:
    return PlanSpec(
        strategy="分步完成",
        steps=[
            StepSpec(
                title=t,
                capability="execute_task",
                directive=directive or t,
                side_effect=True,
                acceptance=[t],
            )
            for t in titles
        ],
    )


def test_complexity_classifier_keeps_fast_paths():
    assert not should_enter_loop("你好")
    assert not should_enter_loop("查一下今天的天气")
    assert not should_enter_loop(
        "执行 disk-clean 快捷指令", shortcut_ids=["disk-clean"]
    )
    assert not should_enter_loop(
        "运行 nightly-report 工作流", workflow_ids=["nightly-report"]
    )
    assert should_enter_loop("整理 ~/Downloads 中的文件并生成 Markdown 报告")
    assert should_enter_loop("分析这个 Java 项目的质量，先扫描目录再生成带证据的报告")
    assert should_enter_loop("研究 My Jarvis 2.0 架构并交叉验证")


def test_plan_validator_and_state_machine():
    plan = _plan("扫描", "生成报告")
    plan.steps[1].depends_on = [0]
    assert validate_plan(plan).steps[1].depends_on == [0]
    plan.steps[1].depends_on = [1]
    with pytest.raises(PlanInvalid):
        validate_plan(plan)
    plan.steps[1].depends_on = [0]
    plan.steps[0].capability = "run_shell_directly"
    with pytest.raises(PlanInvalid, match="unknown capability"):
        validate_plan(plan)

    assert transition(TaskStatus.CREATED, TaskStatus.PLANNING) == TaskStatus.PLANNING
    with pytest.raises(ValueError, match="illegal"):
        transition(TaskStatus.COMPLETED, TaskStatus.RUNNING)


def test_evaluator_requires_hard_evidence_not_self_report(tmp_path):
    step = StepSpec(title="写报告", acceptance=["报告存在"])
    # 模型自报 success + verification 文案，但无硬证据 → 不通过
    assert not evaluate_machine(
        step, {"status": "success", "result": "done", "verification": "已完成"}
    ).passed
    report = tmp_path / "report.md"
    report.write_text("# 报告", encoding="utf-8")
    good = evaluate_machine(
        step,
        {
            "status": "success",
            "result": "done",
            "verification": "机器验证通过",
            "exit_code": 0,
            "files": [str(report)],
        },
    )
    assert isinstance(good, EvaluationSpec) and good.passed
    bad = evaluate_machine(
        step, {"status": "success", "result": "done", "exit_code": 2}
    )
    assert not bad.passed
    assert not evaluate_machine(
        step,
        {
            "status": "success",
            "result": "done",
            "files": ["~/.my-jarvis/config/permissions.yaml"],
        },
    ).passed
    assert needs_semantic_verification(
        StepSpec(title="分类问题", acceptance=["每项有证据和建议"])
    )


def test_failure_classification_and_bounded_replan():
    assert classify_failure("permission denied") == FailureKind.PERMISSION
    assert classify_failure("用户拒绝") == FailureKind.PERMISSION
    assert classify_failure("connection timeout") == FailureKind.TRANSIENT
    assert classify_failure("invalid argument") == FailureKind.PARAMETER
    assert classify_failure("no such file") == FailureKind.ENVIRONMENT
    assert classify_failure("goal unreachable") == FailureKind.GOAL_UNREACHABLE

    plan = _plan("扫描", "报告")
    seen: set[str] = set()
    revised = decide_replan(plan, 0, FailureKind.TRANSIENT, 1, 3, seen)
    assert revised is not None and len(revised.steps) == 2
    assert decide_replan(plan, 0, FailureKind.PERMISSION, 1, 3, seen) is None
    assert decide_replan(plan, 0, FailureKind.GOAL_UNREACHABLE, 1, 3, seen) is None
    assert decide_replan(plan, 0, FailureKind.PERMANENT, 1, 3, seen) is None
    assert decide_replan(plan, 0, FailureKind.TRANSIENT, 3, 3, seen) is None


def test_structured_step_result_normalization():
    assert (
        _to_observation(StepResult(status="success", exit_code=0))["status"]
        == "success"
    )
    assert (
        _to_observation(json.dumps({"status": "success", "exit_code": 0}))["status"]
        == "success"
    )
    assert _to_observation("plain text")["status"] == "failed"


async def test_run_structured_step_passes_output_type(monkeypatch):
    from agents import Runner

    from my_jarvis.agent.core import run_structured_step
    from my_jarvis.subagents.registry import Built

    captured: dict = {}

    class _FakeAgent:
        def clone(self, **kwargs):
            captured.update(kwargs)
            return self

    monkeypatch.setattr(
        "my_jarvis.agent.core.build_orchestrator",
        lambda *a, **kw: Built(
            orchestrator=_FakeAgent(),
            executor_tools={},
            max_turns=10,
            identity="id",
            skipped=[],
            warnings=[],
            skills=[],
        ),
    )
    monkeypatch.setattr("my_jarvis.agent.core._mcp_servers", list)

    async def fake_runner(*args, **kwargs):
        class _R:
            final_output = StepResult(status="success", exit_code=0)

        return _R()

    monkeypatch.setattr(Runner, "run", fake_runner)
    result = await run_structured_step("do step", StepResult)
    assert result.status == "success"
    assert captured["output_type"] is StepResult


async def test_core_loop_happy_path_persists_state(tmp_path):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    report = tmp_path / "report.md"
    report.write_text("# 报告", encoding="utf-8")
    calls: list[str] = []

    async def fake_planner(text, workspace):
        return CoreLoopPlan(
            goal=GoalSpec(goal=text, success_criteria=["扫描完成", "报告存在"]),
            plan=_plan("扫描目录", "生成报告"),
        )

    async def fake_step(
        directive, output_type=None, script_tools=None, session=None, workspace=None
    ):
        assert output_type is StepResult
        calls.append(directive)
        return StepResult(
            status="success",
            result="done",
            changes="已生成报告",
            verification="机器验证通过",
            exit_code=0,
            files=[str(report)],
        )

    loop = CoreLoop(store, run_step=fake_step, planner=fake_planner)
    reply = await loop.run("整理 ~/Downloads 中的文件并生成报告", {"id": "ws1"})
    assert "已完成" in reply and "验证：机器验证通过" in reply
    assert len(calls) == 2
    assert "单步执行" in calls[0] and "不要执行其他步骤" in calls[0]
    assert "仅输出一个 JSON" not in calls[0]
    tasks = store.conn.execute("SELECT * FROM core_tasks").fetchall()
    assert len(tasks) == 1 and tasks[0]["status"] == "COMPLETED"
    task_id = tasks[0]["id"]
    assert len(store.core_steps(task_id)) == 2
    assert store.core_checkpoint_get(task_id)["task_id"] == task_id
    events = {e["event_type"] for e in store.core_events(task_id)}
    assert {
        "GoalCreated",
        "TaskPlanned",
        "StepStarted",
        "ObservationRecorded",
        "EvaluationCompleted",
        "TaskCompleted",
    }.issubset(events)


async def test_core_loop_semantic_verifier_can_reject(tmp_path):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    report = tmp_path / "report.md"
    report.write_text("# 报告", encoding="utf-8")

    async def fake_planner(text, workspace):
        return CoreLoopPlan(
            goal=GoalSpec(goal=text),
            plan=PlanSpec(
                steps=[
                    StepSpec(
                        title="分类问题",
                        capability="execute_task",
                        acceptance=["每项有证据和建议"],
                        side_effect=True,
                    )
                ]
            ),
        )

    async def fake_step(*args, **kwargs):
        return StepResult(
            status="success", result="done", exit_code=0, files=[str(report)]
        )

    async def strict_verifier(goal, step, observation):
        return EvaluationSpec(passed=False, gaps=["缺少真实证据"])

    loop = CoreLoop(
        store,
        run_step=fake_step,
        planner=fake_planner,
        semantic_verifier=strict_verifier,
    )
    reply = await loop.run("分析并报告结果")
    assert "未完成" in reply and "缺少真实证据" in reply


async def test_core_loop_retries_transient_but_not_permission(tmp_path):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    report = tmp_path / "ok.txt"
    report.write_text("ok", encoding="utf-8")

    async def fake_planner(text, workspace):
        return CoreLoopPlan(goal=GoalSpec(goal=text), plan=_plan("执行操作"))

    attempts = {"n": 0}

    async def transient_then_ok(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return StepResult(
                status="failed", error="connection timeout", failure_kind="transient"
            )
        return StepResult(
            status="success",
            result="ok",
            verification="exit=0",
            exit_code=0,
            files=[str(report)],
        )

    loop = CoreLoop(store, run_step=transient_then_ok, planner=fake_planner)
    reply = await loop.run("分析并报告结果")
    assert "已完成" in reply and attempts["n"] == 2
    task_id = store.conn.execute("SELECT id FROM core_tasks").fetchone()["id"]
    assert any(e["event_type"] == "PlanRevised" for e in store.core_events(task_id))

    denied = {"n": 0}

    async def permission_denied(*args, **kwargs):
        denied["n"] += 1
        return StepResult(
            status="failed", error="permission denied", failure_kind="permission"
        )

    loop2 = CoreLoop(store, run_step=permission_denied, planner=fake_planner)
    reply2 = await loop2.run("分析并报告结果")
    assert "未完成" in reply2 and "不会通过其他执行器绕过" in reply2
    assert denied["n"] == 1  # 权限拒绝绝不重试


async def test_resume_uses_original_task_checkpoint_without_replanning(tmp_path):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    report = tmp_path / "final.md"
    report.write_text("# final", encoding="utf-8")
    planner_calls = {"n": 0}
    step_calls = {"n": 0}

    async def fake_planner(text, workspace):
        planner_calls["n"] += 1
        return CoreLoopPlan(
            goal=GoalSpec(goal="生成报告"),
            plan=_plan("第一步", "第二步"),
        )

    async def fake_step(*args, **kwargs):
        step_calls["n"] += 1
        if step_calls["n"] == 1:
            return StepResult(
                status="failed", error="permission denied", failure_kind="permission"
            )
        return StepResult(
            status="success", result="ok", exit_code=0, files=[str(report)]
        )

    loop = CoreLoop(store, run_step=fake_step, planner=fake_planner)
    first = await loop.run("先扫描再生成报告", {"id": "ws1"})
    assert "未完成" in first
    task_id = store.core_task_open("ws1")["id"]
    assert store.core_task_get(task_id)["status"] == "WAITING_APPROVAL"
    assert store.core_checkpoint_get(task_id)["task_id"] == task_id

    # 仍有待确认时不重复执行，直接提示等待批准
    store.add_pending(
        "ws1", Entrance.web, "tool", {}, RiskLevel.readonly, "confirm?", 10
    )
    waiting = await loop.run("", {"id": "ws1"}, resume=True)
    assert "仍有待确认动作" in waiting
    assert step_calls["n"] == 1
    store.finish(store.pending_list()[0]["action_id"], True)

    # 批准后从原 task_id 恢复，不再重新规划
    resumed = await loop.run("", {"id": "ws1"}, resume=True)
    assert "已完成" in resumed
    assert planner_calls["n"] == 1
    task_ids = {
        r["id"] for r in store.conn.execute("SELECT id FROM core_tasks").fetchall()
    }
    assert task_ids == {task_id}
    assert any(
        e["event_type"] == "CheckpointRestored" for e in store.core_events(task_id)
    )


def test_checkpoint_restore_semantics():
    checkpoint = {
        "steps": [
            {
                "title": "扫描",
                "capability": "execute_task",
                "status": "completed",
                "input_hash": __import__(
                    "my_jarvis.agent.cognitive", fromlist=["input_hash"]
                ).input_hash(
                    StepSpec(title="扫描", capability="execute_task", side_effect=False)
                ),
            },
            {"title": "写文件", "capability": "execute_task", "status": "completed"},
        ]
    }
    steps = [
        StepSpec(title="扫描", capability="execute_task", side_effect=False),
        StepSpec(title="写文件", capability="execute_task", side_effect=True),
    ]
    assert CoreLoop.restore_readonly(checkpoint, steps) == {0: "reuse", 1: "reobserve"}


async def test_router_uses_loop_only_for_complex_tasks(tmp_path, monkeypatch):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    router = MessageRouter(store, None, lambda _m: None)

    plain_calls = []
    loop_calls = []

    async def fake_run_agent(text, **kwargs):
        plain_calls.append(text)
        return "plain reply"

    async def fake_loop_run(text, **kwargs):
        loop_calls.append((text, kwargs.get("resume")))
        return "loop reply"

    monkeypatch.setattr("my_jarvis.gateway.router.run_agent", fake_run_agent)
    monkeypatch.setattr(router.core_loop, "run", fake_loop_run)

    ws = {"id": "ws1"}
    assert await router._run_with_goal_loop("你好", ws, None, "ws1") == "plain reply"
    assert not loop_calls
    assert (
        await router._run_with_goal_loop("继续昨天的讨论", ws, None, "ws1")
        == "plain reply"
    )
    assert (
        await router._run_with_goal_loop(
            "整理 ~/Downloads 中的文件并生成 Markdown 报告", ws, None, "ws1"
        )
        == "loop reply"
    )
    assert loop_calls[-1] == ("整理 ~/Downloads 中的文件并生成 Markdown 报告", False)
    assert await router._run_with_goal_loop("继续", ws, None, "ws1") == "loop reply"
    assert loop_calls[-1] == ("继续", True)


def test_yaml_prompt_upgrades_declare_goal_loop_protocol():
    from pathlib import Path

    root = Path(__file__).parent.parent / "my_jarvis" / "subagents" / "builtin"
    core = (root / "jarvis-core.yaml").read_text(encoding="utf-8")
    task = (root / "task_execute.yaml").read_text(encoding="utf-8")
    assert "Goal loop protocol" in core
    assert "failure_kind=permission" in core
    assert (
        "failure_kind" in task
        and "Never claim completion without verification evidence" in task
    )


async def test_core_loop_propagates_working_state_and_emits_progress(tmp_path):
    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import OutboundType
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    store = Store(tmp_path / "jarvis.db")
    store.upsert_memory(
        "deploy/port", "测试环境使用 8080 端口", scope="workspace", workspace_id="ws1"
    )
    artifact = tmp_path / "scan.json"
    artifact.write_text('{"ok": true}', encoding="utf-8")
    directives: list[str] = []
    progress_msgs: list[str] = []

    async def send(msg):
        if msg.type == OutboundType.task_progress:
            progress_msgs.append(msg.text)

    async def fake_planner(text, workspace):
        return CoreLoopPlan(
            goal=GoalSpec(goal=text),
            plan=_plan("扫描目录", "汇总结论"),
        )

    async def fake_step(
        directive, output_type=None, script_tools=None, session=None, workspace=None
    ):
        directives.append(directive)
        return StepResult(
            status="success",
            result="step ok",
            changes="发现 3 个待优化模块",
            verification="exit=0",
            exit_code=0,
            files=[str(artifact)],
        )

    perm_path = tmp_path / "perm.yaml"
    perm_path.write_text("version: 1\n", encoding="utf-8")
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id="ws1",
        engine=PermissionEngine(perm_path),
        store=store,
        send=send,
        workspace_id="ws1",
    )
    loop = CoreLoop(store, run_step=fake_step, planner=fake_planner)

    # 验证规划器输入注入工作区与召回记忆
    planner_in = loop._planner_input(
        "检查测试环境端口", {"id": "ws1", "name": "demo", "workdir": str(tmp_path)}
    )
    assert "demo" in planner_in and "8080" in planner_in

    token = CURRENT_CTX.set(ctx)
    try:
        reply = await loop.run("排查 src/app.py 并生成总结", {"id": "ws1"})
    finally:
        CURRENT_CTX.reset(token)

    assert "已完成" in reply
    # 第二步收到第一步的 Working State（改动与产物文件）
    assert "Working State" in directives[1]
    assert "发现 3 个待优化模块" in directives[1]
    assert str(artifact) in directives[1]
    # 实时推送了规划、步骤开始与完成事件
    assert any("已规划 2 步" in m for m in progress_msgs)
    assert any("步骤 1/2" in m for m in progress_msgs)
    assert any("✔ 步骤 2/2 完成" in m for m in progress_msgs)


async def test_core_loop_dynamic_replanner_keeps_completed_prefix(tmp_path):
    from my_jarvis.gateway.store import Store

    store = Store(tmp_path / "jarvis.db")
    out_file = tmp_path / "fixed.txt"
    out_file.write_text("ok", encoding="utf-8")

    async def fake_planner(text, workspace):
        return CoreLoopPlan(
            goal=GoalSpec(goal=text),
            plan=_plan("收集日志", "执行旧方案"),
        )

    step_runs: list[str] = []

    async def fake_step(directive, **kwargs):
        step_runs.append(directive)
        if "执行旧方案" in directive:
            return StepResult(
                status="failed", error="command not found", failure_kind="environment"
            )
        return StepResult(
            status="success",
            result="ok",
            verification="exit=0",
            exit_code=0,
            files=[str(out_file)],
        )

    async def fake_replanner(goal, plan, steps, failed_index, failure, error):
        assert failed_index == 1 and failure == FailureKind.ENVIRONMENT
        revised = plan.model_copy(deep=True)
        revised.steps[1] = StepSpec(
            title="改用备用方案",
            capability="execute_task",
            directive="改用 Python 标准库完成",
            acceptance=["完成"],
        )
        return revised

    loop = CoreLoop(
        store,
        run_step=fake_step,
        planner=fake_planner,
        replanner=fake_replanner,
    )
    reply = await loop.run("排查 src/app.py 的错误日志")
    assert "已完成" in reply
    # 第一步「收集日志」只执行 1 次，重规划后直接从修改后的第二步继续（且第二步拿到第一步 Working State）
    assert sum("当前步骤 1/2: 收集日志" in d for d in step_runs) == 1
    assert any("改用 Python 标准库完成" in d for d in step_runs)
    assert len(step_runs) == 3
    # 明确带文件目标的复杂动作也会进入闭环
    assert should_enter_loop("排查 src/app.py 里的内存泄漏")
