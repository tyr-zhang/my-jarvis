"""jarvis-core 目标闭环领域逻辑（desin.md §4 / §5 思路的落地）。

纯逻辑、无 I/O：目标建模、计划校验、状态机、失败分类、验收与有界重规划。
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    EVALUATING = "EVALUATING"
    REPLANNING = "REPLANNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class FailureKind(str, Enum):
    TRANSIENT = "transient"
    PERMANENT = "permanent"
    PARAMETER = "parameter"
    PERMISSION = "permission"
    ENVIRONMENT = "environment"
    GOAL_UNREACHABLE = "goal_unreachable"


class GoalSpec(BaseModel):
    """意图与约束建模（desin.md §4.1）。"""

    goal: str
    success_criteria: list[str] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = "medium"
    clarification_required: bool = False
    rationale: str = ""


class StepSpec(BaseModel):
    """一个可执行步骤；capability 对应现有 executor / 工具名。"""

    title: str
    capability: str = "execute_task"
    directive: str = ""
    depends_on: list[int] = Field(default_factory=list)
    risk: str = "medium"
    side_effect: bool = True
    acceptance: list[str] = Field(default_factory=list)
    status: StepStatus = StepStatus.PENDING
    observation: dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    failure_kind: str = ""


class PlanSpec(BaseModel):
    """结构化分层计划（desin.md §4.3）。"""

    strategy: str = ""
    steps: list[StepSpec] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    estimated_turns: int = 0


class StepResult(BaseModel):
    """单步执行的结构化输出契约（由 Agents SDK output_type 强约束）。"""

    status: str = "failed"
    result: str = ""
    changes: str = ""
    verification: str = ""
    files: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    error: str = ""
    failure_kind: str = ""


class EvaluationSpec(BaseModel):
    """独立验收结论（desin.md §4.5）：模型自报完成不算证据。"""

    passed: bool = False
    evidence: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    verified_by: str = "machine"
    next_action: str = ""


_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset({TaskStatus.PLANNING, TaskStatus.CANCELLED}),
    TaskStatus.PLANNING: frozenset(
        {TaskStatus.READY, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.READY: frozenset({TaskStatus.RUNNING, TaskStatus.CANCELLED}),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_APPROVAL,
            TaskStatus.EVALUATING,
            TaskStatus.REPLANNING,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.WAITING_APPROVAL: frozenset(
        {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.EVALUATING: frozenset(
        {
            TaskStatus.COMPLETED,
            TaskStatus.REPLANNING,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.REPLANNING: frozenset(
        {TaskStatus.READY, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}

_PERMISSION = re.compile(
    r"permission denied|denied by|未批准|需要确认|拒绝|forbidden|unauthori[sz]ed|"
    r"用户拒绝|确认超时",
    re.IGNORECASE,
)
_TRANSIENT = re.compile(
    r"timeout|timed out|connection reset|temporarily|rate limit|502|503|504|超时|网络",
    re.IGNORECASE,
)
_PARAMETER = re.compile(
    r"invalid argument|bad parameter|参数|格式错误|schema|unknown option", re.IGNORECASE
)
_ENVIRONMENT = re.compile(
    r"not found|no such file|missing|command not found|找不到|不存在", re.IGNORECASE
)
_UNREACHABLE = re.compile(r"unreachable|impossible|不可达|无法满足", re.IGNORECASE)

_MULTI_MARKERS = re.compile(
    r"先.{1,40}再|然后|接着|之后|同时|并(?:且|生成|整理|修复|分析|检查|验证|汇报|输出|提交|保存|发)|"
    r"；|;|计划|规划|分步|步骤|闭环|验收|直到完成|逐步|完整|一套|逐页|批量|交叉验证",
    re.IGNORECASE,
)
_COMPLEX_VERBS = re.compile(
    r"整理|重构|修复|排查|分析|研究|调研|梳理|生成报告|质量分析|技术债|迁移|搭建|优化|对比|重构方案|实现",
    re.IGNORECASE,
)
_SIMPLE_HINTS = re.compile(
    r"^(?:你好|hi|hello|谢谢|thanks|在吗|你是谁|什么意思|解释一下)",
    re.IGNORECASE,
)
_TARGET_HINTS = re.compile(
    r"(?:~[/\\]|[/\\][\w.-]+|\b[\w.-]+\.(?:py|js|ts|tsx|java|go|rs|md|yaml|yml|json|sql|sh|csv|xlsx|pdf|pptx)\b|https?://)",
    re.IGNORECASE,
)
_ALLOWED_CAPABILITIES = frozenset(
    {
        "execute_task",
        "execute_skill",
        "execute_shortcuts",
        "execute_workflow",
        "execute_deck",
        "answer",
    }
)


class InvalidTransition(ValueError):
    pass


class PlanInvalid(ValueError):
    pass


def transition(current: TaskStatus, target: TaskStatus) -> TaskStatus:
    if target not in _TRANSITIONS.get(current, frozenset()):
        msg = f"illegal core task transition: {current.value} -> {target.value}"
        raise InvalidTransition(msg)
    return target


def classify_failure(error: str) -> FailureKind:
    """失败分类（desin.md §4.6），权限拒绝单列且不可绕过。"""
    text = (error or "").strip()
    try:
        return FailureKind(text.lower())
    except ValueError:
        pass
    if _PERMISSION.search(text):
        return FailureKind.PERMISSION
    if _UNREACHABLE.search(text):
        return FailureKind.GOAL_UNREACHABLE
    if _TRANSIENT.search(text):
        return FailureKind.TRANSIENT
    if _PARAMETER.search(text):
        return FailureKind.PARAMETER
    if _ENVIRONMENT.search(text):
        return FailureKind.ENVIRONMENT
    return FailureKind.PERMANENT


def should_enter_loop(
    text: str,
    shortcut_ids: list[str] | None = None,
    workflow_ids: list[str] | None = None,
) -> bool:
    """让复杂/多步/带明确执行目标的任务进入闭环；快捷指令、workflow 与简单问答仍走快速路由。"""
    raw = (text or "").strip()
    if not raw or len(raw) < 12 or _SIMPLE_HINTS.match(raw):
        return False
    for sid in shortcut_ids or []:
        if sid and sid.lower() in raw.lower():
            return False
    for wid in workflow_ids or []:
        if wid and wid.lower() in raw.lower():
            return False
    if len(raw) > 70 and _COMPLEX_VERBS.search(raw):
        return True
    if _TARGET_HINTS.search(raw) and _COMPLEX_VERBS.search(raw):
        return True
    return bool(
        _MULTI_MARKERS.search(raw) and (_COMPLEX_VERBS.search(raw) or len(raw) > 30)
    )


def format_working_state(steps: list[StepSpec], max_chars: int = 2400) -> str:
    """汇总前序已完成步骤的观察与产物，作为工作内存传给后续步骤（消除步骤间失忆）。"""
    lines: list[str] = []
    used = 0
    for idx, st in enumerate(steps):
        if st.status != StepStatus.COMPLETED or not st.observation:
            continue
        obs = st.observation
        parts: list[str] = [f"- 步骤 {idx + 1}（{st.title}）已完成"]
        if obs.get("changes"):
            parts.append(f"改动: {str(obs['changes'])[:240]}")
        elif obs.get("result"):
            parts.append(f"结论: {str(obs['result'])[:240]}")
        files = obs.get("files") or []
        if files:
            parts.append("产物文件: " + ", ".join(str(f) for f in files[:6]))
        if obs.get("verification"):
            parts.append(f"验证: {str(obs['verification'])[:160]}")
        entry = " | ".join(parts)
        if used + len(entry) > max_chars:
            break
        lines.append(entry)
        used += len(entry)
    return "\n".join(lines)


def validate_plan(plan: PlanSpec, max_steps: int = 8) -> PlanSpec:
    """校验计划依赖、能力白名单、步骤上限与循环签名。"""
    if not plan.steps:
        msg = "plan has no steps"
        raise PlanInvalid(msg)
    if len(plan.steps) > max_steps:
        msg = "plan exceeds step budget"
        raise PlanInvalid(msg)
    seen: set[int] = set()
    signatures: set[str] = set()
    for i, step in enumerate(plan.steps):
        if not step.title.strip():
            msg = f"step {i} has empty title"
            raise PlanInvalid(msg)
        if step.capability not in _ALLOWED_CAPABILITIES:
            msg = f"step {i} uses unknown capability: {step.capability}"
            raise PlanInvalid(msg)
        for dep in step.depends_on:
            if dep not in seen or dep >= i:
                msg = f"step {i} has invalid dependency {dep}"
                raise PlanInvalid(msg)
        sig = step_signature(step)
        if sig in signatures:
            msg = f"duplicate step signature at {i}"
            raise PlanInvalid(msg)
        signatures.add(sig)
        seen.add(i)
    return plan


def step_signature(step: StepSpec) -> str:
    payload = json.dumps(
        {"capability": step.capability, "directive": step.directive},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def input_hash(step: StepSpec) -> str:
    return step_signature(step)


_ARTIFACT_WORDS = ("报告", "文件", "生成", "保存", "写入", "产出", "产物", "文档")
_SEMANTIC_WORDS = (
    "证据",
    "建议",
    "分类",
    "质量",
    "完整",
    "准确",
    "来源",
    "合理",
    "可行性",
    "规范",
)


def needs_semantic_verification(step: StepSpec) -> bool:
    """内容质量类验收需要额外语义验证；纯机器条件不需要。"""
    text = " ".join(step.acceptance) + " " + step.title
    return any(word in text for word in _SEMANTIC_WORDS)


def evaluate_machine(step: StepSpec, observation: dict[str, Any]) -> EvaluationSpec:
    """独立机器验证：只认硬证据，不采信自报 success 或 verification 文案。"""
    evidence: list[str] = []
    gaps: list[str] = []
    status = str(observation.get("status") or "").lower()
    if status in ("success", "completed", "ok"):
        evidence.append(f"status={status}")
    else:
        gaps.append(f"status={status or 'unknown'}")
    code = observation.get("exit_code")
    if code is not None:
        if int(code) == 0:
            evidence.append("exit_code=0")
        else:
            gaps.append(f"exit_code={code}")

    verified_files: list[str] = []
    for path in observation.get("files", []) or []:
        from pathlib import Path

        resolved = Path(str(path)).expanduser().resolve()
        sensitive = any(
            part in str(resolved) for part in (".my-jarvis/config", ".my-jarvis/token")
        )
        if sensitive:
            gaps.append(f"unauthorized artifact path: {path}")
            continue
        exists = resolved.exists()
        (evidence if exists else gaps).append(f"file_exists={exists}:{path}")
        if exists:
            verified_files.append(str(path))

    acceptance_text = " ".join(step.acceptance)
    if any(word in acceptance_text for word in _ARTIFACT_WORDS) and not verified_files:
        gaps.append("no verified artifact file")
    result = str(observation.get("result") or "").strip()
    hard = any(e.startswith(("exit_code=0", "file_exists=True")) for e in evidence)
    if not hard and not result:
        gaps.append("no hard evidence")
    return EvaluationSpec(
        passed=not gaps and bool(evidence), evidence=evidence, gaps=gaps
    )


def decide_replan(
    plan: PlanSpec,
    failed_index: int,
    failure: FailureKind,
    attempts: int,
    max_attempts: int = 3,
    seen_signatures: set[str] | None = None,
) -> PlanSpec | None:
    """失败分类 → 有界重试/重规划；权限拒绝与目标不可达一律终止。"""
    if failure in (FailureKind.PERMISSION, FailureKind.GOAL_UNREACHABLE):
        return None
    if attempts >= max_attempts:
        return None
    if failed_index < 0 or failed_index >= len(plan.steps):
        return None
    if failure == FailureKind.PERMANENT:
        return None
    revised = plan.model_copy(deep=True)
    step = revised.steps[failed_index]
    step.status = StepStatus.PENDING
    step.error = ""
    if failure == FailureKind.PARAMETER:
        step.directive = (
            step.directive + "\n补充：修正参数后重试，不得猜测关键参数。"
        ).strip()
    elif failure == FailureKind.ENVIRONMENT:
        step.directive = (
            step.directive + "\n补充：先重新观察环境，再改用可用路径或能力。"
        ).strip()
    if seen_signatures is not None and step_signature(step) in seen_signatures:
        return None  # 循环检测：同一动作重复出现即停止
    if seen_signatures is not None:
        seen_signatures.add(step_signature(step))
    for later in revised.steps[failed_index + 1 :]:
        later.status = StepStatus.PENDING
    return revised


class ExecutionBudget(BaseModel):
    """任务级执行预算护栏：防止复杂重规划无限消耗步骤或墙钟时间。"""

    max_steps: int = 16
    max_wall_s: float = 600.0
    used_steps: int = 0
    started_at: float = 0.0

    def exceeded_reason(self, now: float | None = None) -> str | None:
        import time

        if self.used_steps >= self.max_steps:
            return f"已达到最大步骤执行预算（{self.used_steps}/{self.max_steps}）"
        if self.started_at > 0:
            cur = time.monotonic() if now is None else now
            elapsed = cur - self.started_at
            if elapsed >= self.max_wall_s:
                return f"已达到最大执行时长预算（{int(elapsed)}s/{int(self.max_wall_s)}s）"
        return None


def ready_wave(steps: list[StepSpec]) -> list[int]:
    """基于 depends_on 返回当前可执行波次（所有前置依赖均已 COMPLETED 的 PENDING 步骤索引）。"""
    wave: list[int] = []
    for i, st in enumerate(steps):
        if st.status != StepStatus.PENDING:
            continue
        if all(
            0 <= dep < len(steps) and steps[dep].status == StepStatus.COMPLETED
            for dep in st.depends_on
        ):
            wave.append(i)
    return wave
