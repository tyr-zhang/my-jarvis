"""jarvis-core 目标闭环控制器（desin.md §4/§5 思路，复用现有 1.x 能力与权限）。

只有复杂/多步任务进入此闭环；快捷指令、workflow、技能与简单问答仍走原快速路由。
状态落在现有 jarvis.db 的 core_* 表；每一步仍通过现有 jarvis-core 工具面与 guard()。
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from pydantic import BaseModel

from my_jarvis.agent.cognitive import (
    EvaluationSpec,
    ExecutionBudget,
    FailureKind,
    GoalSpec,
    PlanSpec,
    StepResult,
    StepSpec,
    StepStatus,
    TaskStatus,
    classify_failure,
    decide_replan,
    evaluate_machine,
    format_working_state,
    input_hash,
    needs_semantic_verification,
    ready_wave,
    step_signature,
    transition,
    validate_plan,
)
from my_jarvis.agent.core import run_structured_step

log = logging.getLogger("jarvis.core_loop")

PLANNER_INSTRUCTIONS = """You are jarvis-core's planner for a personal AI assistant.
Turn the user's request into a goal with verifiable acceptance criteria and a compact step plan.
Rules:
- Preserve the user's goal and explicit constraints (paths, format, scope); never invent facts.
- Use 2-5 coarse steps, each delegating to one existing capability:
  execute_shortcuts (registered shortcut), execute_workflow (registered workflow),
  execute_skill (methodology skill / atomic operation), execute_task (multi-step general work),
  execute_deck (slides), answer (plain response with no side effects).
- Every side-effecting step must have acceptance criteria that can be checked from its result.
- If critical parameters are missing, set clarification_required=true and put the question in rationale.
- Do not include secrets or pretend permissions are granted.
Return only the structured object.
"""

SEMANTIC_INSTRUCTIONS = """You are an independent evaluator of one execution step.
Judge whether the observed result truly satisfies the acceptance criteria, using only
concrete evidence. Do not accept a self-declared success without evidence.
Return passed=true only when every criterion is supported; otherwise list concrete gaps.
"""


class CoreLoopPlan(BaseModel):
    """规划器输出：目标 + 分层计划。"""

    goal: GoalSpec
    plan: PlanSpec


def _to_observation(raw: Any) -> dict[str, Any]:
    """把结构化输出（或测试注入的 dict/str）归一为观察字典。"""
    if isinstance(raw, StepResult):
        return raw.model_dump()
    if isinstance(raw, dict):
        return StepResult.model_validate(raw).model_dump()
    if isinstance(raw, str):
        try:
            return StepResult.model_validate(json.loads(raw)).model_dump()
        except (json.JSONDecodeError, ValueError):
            pass
    return StepResult(
        status="failed", result=str(raw)[:2000], error="unstructured step output"
    ).model_dump()


class CoreLoop:
    """确定性闭环：Plan → Step → Observe → Evaluate → Replan/Complete。

    增强特性：
    - 规划期注入工作区上下文与按需召回记忆；模型不支持严格 output_type 时自动走 JSON 兜底；
    - 步骤间通过 WorkingState 传递前序观察与产物文件（消除步骤失忆）；
    - 失败时支持 LLM 动态重规划（权限拒绝与目标不可达硬终止，循环签名防死循环）；
    - 关键节点通过 OutboundType.task_progress 实时推送执行进度。
    """

    def __init__(
        self,
        store: Any,
        run_step: Any = None,
        planner: Any = None,
        semantic_verifier: Any = None,
        replanner: Any = None,
        max_attempts: int = 3,
        max_step_executions: int = 16,
        max_wall_s: float = 600.0,
    ) -> None:
        self.store = store
        self._run_step = run_step or run_structured_step
        self._planner = planner
        self._semantic_verifier = semantic_verifier
        self._replanner = replanner
        self.max_attempts = max_attempts
        self.max_step_executions = max_step_executions
        self.max_wall_s = max_wall_s

    def _planner_input(self, text: str, workspace: dict | None) -> str:
        """为规划器注入工作区上下文与相关长期记忆，避免盲规划。"""
        parts: list[str] = [f"User request:\n{text}"]
        if workspace:
            ws_lines: list[str] = []
            if workspace.get("name"):
                ws_lines.append(f"Workspace: {workspace['name']} (id={workspace.get('id', '')})")
            if workspace.get("workdir"):
                ws_lines.append(f"Workdir: {workspace['workdir']}")
            if workspace.get("description"):
                ws_lines.append(f"Description: {str(workspace['description'])[:300]}")
            if workspace.get("pinned_skills"):
                ws_lines.append(f"Pinned skills: {', '.join(workspace['pinned_skills'])}")
            if ws_lines:
                parts.append("Workspace context:\n" + "\n".join(ws_lines))
        ws_id = str((workspace or {}).get("id") or "")
        if self.store is not None and hasattr(self.store, "recall_memories"):
            try:
                recalled = self.store.recall_memories(text, workspace_id=ws_id, limit=5)
                if recalled:
                    mem_lines = [
                        f"- {r['key']}: {str(r['value'])[:200]}" for r in recalled
                    ]
                    parts.append("Relevant memories:\n" + "\n".join(mem_lines))
            except Exception:
                log.debug("planner memory recall skipped", exc_info=True)
        return "\n\n".join(parts)

    async def _plan_via_json_fallback(self, prompt_text: str) -> CoreLoopPlan | None:
        """中转网关/模型不支持严格 output_type 时的 JSON 兜底规划。"""
        import re as _re

        from my_jarvis.agent.core import _client_for, _resolve_route

        name, base_url, api_key, _, _env = _resolve_route("strong")
        if not api_key:
            return None
        client = _client_for(base_url, api_key)
        schema_hint = (
            "Return ONLY a single valid JSON object (no markdown fences) matching:\n"
            '{"goal": {"goal": "...", "success_criteria": ["..."], "constraints": {}, '
            '"risk_level": "medium", "clarification_required": false, "rationale": ""}, '
            '"plan": {"strategy": "...", "steps": [{"title": "...", '
            '"capability": "execute_task|execute_skill|execute_shortcuts|execute_workflow|execute_deck|answer", '
            '"directive": "...", "depends_on": [], "risk": "medium", "side_effect": true, '
            '"acceptance": ["..."]}], "risks": [], "estimated_turns": 4}}'
        )
        resp = await client.chat.completions.create(
            model=name,
            temperature=0.1,
            messages=[
                {"role": "system", "content": PLANNER_INSTRUCTIONS + "\n" + schema_hint},
                {"role": "user", "content": prompt_text},
            ],
        )
        raw = (resp.choices[0].message.content or "").strip()
        cleaned = _re.sub(r"^```[\w]*\n?|\n?```$", "", raw)
        return CoreLoopPlan.model_validate_json(cleaned)

    async def _make_plan(
        self, text: str, workspace: dict | None
    ) -> CoreLoopPlan | None:
        if self._planner is not None:
            return await self._planner(text, workspace)
        planner_text = self._planner_input(text, workspace)
        try:
            from agents import Agent, Runner

            from my_jarvis.agent.core import _model_for

            planner = Agent(
                name="jarvis-core-planner",
                instructions=PLANNER_INSTRUCTIONS,
                output_type=CoreLoopPlan,
                model=_model_for("strong"),
            )
            result = await Runner.run(planner, planner_text, max_turns=2)
            return result.final_output
        except Exception as exc:  # noqa: BLE001
            log.warning("structured planner failed (%s), trying JSON fallback", exc)
            try:
                return await self._plan_via_json_fallback(planner_text)
            except Exception as exc2:  # noqa: BLE001
                log.warning("core loop planner unavailable, falling back: %s", exc2)
                return None

    async def _emit_progress(self, text: str) -> None:
        """向当前会话推送轻量实时进度（无上下文或推送失败时静默跳过）。"""
        from my_jarvis.tools.context import CURRENT_CTX

        ctx = CURRENT_CTX.get()
        if ctx is None or ctx.send is None:
            return
        try:
            from my_jarvis.gateway.protocol import OutboundMessage, OutboundType

            await ctx.send(
                OutboundMessage(
                    session_id=ctx.session_id,
                    type=OutboundType.task_progress,
                    text=text,
                    entrance=ctx.entrance,
                )
            )
        except Exception:
            log.debug("progress push skipped", exc_info=True)

    async def _llm_replan(
        self,
        goal: GoalSpec,
        plan: PlanSpec,
        steps: list[StepSpec],
        failed_index: int,
        failure: FailureKind,
        error: str,
    ) -> PlanSpec | None:
        """利用 LLM 基于已完成工作状态与失败原因动态修订后续计划。"""
        import re as _re

        from my_jarvis.agent.core import _client_for, _resolve_route

        name, base_url, api_key, _, _env = _resolve_route("strong")
        if not api_key:
            return None
        client = _client_for(base_url, api_key)
        ws_summary = format_working_state(steps[:failed_index]) or "（无已完成前置步骤）"
        failed_step = steps[failed_index]
        remaining = [
            {"index": i, "title": s.title, "capability": s.capability, "directive": s.directive}
            for i, s in enumerate(steps[failed_index:], failed_index)
        ]
        prompt = (
            "You are jarvis-core's dynamic replanner. A step failed; revise the failed and "
            "remaining steps to recover cleanly without repeating the exact same failed action.\n"
            f"Goal: {goal.goal}\n"
            f"Completed steps:\n{ws_summary}\n"
            f"Failed step #{failed_index + 1}: {failed_step.title} ({failed_step.capability})\n"
            f"Failure kind: {failure.value}\n"
            f"Error: {error[:800]}\n"
            f"Remaining steps: {json.dumps(remaining, ensure_ascii=False)}\n"
            "Return ONLY JSON matching {\"strategy\": \"...\", \"steps\": [StepSpec...]} "
            "for the revised remaining steps (from the failed step onward). "
            "Never suggest bypassing a permission denial."
        )
        resp = await client.chat.completions.create(
            model=name,
            temperature=0.1,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = _re.sub(
            r"^```[\w]*\n?|\n?```$",
            "",
            (resp.choices[0].message.content or "").strip(),
        )
        patch = PlanSpec.model_validate_json(raw)
        if not patch.steps:
            return None
        merged_steps = [
            s.model_copy(deep=True) for s in steps[:failed_index]
        ] + [s.model_copy(deep=True) for s in patch.steps]
        return PlanSpec(
            strategy=patch.strategy or plan.strategy,
            steps=merged_steps,
            risks=plan.risks,
            estimated_turns=plan.estimated_turns,
        )

    async def _replan(
        self,
        goal: GoalSpec,
        plan: PlanSpec,
        steps: list[StepSpec],
        failed_index: int,
        failure: FailureKind,
        attempts: int,
        signatures: set[str],
        last_error: str,
    ) -> PlanSpec | None:
        """统一重规划入口：权限/不可达/超限硬终止；支持动态重规划并做循环签名校验。"""
        if failure in (FailureKind.PERMISSION, FailureKind.GOAL_UNREACHABLE):
            return None
        if attempts >= self.max_attempts:
            return None
        if self._replanner is not None:
            candidate = await self._replanner(
                goal, plan, steps, failed_index, failure, last_error
            )
            if candidate is not None:
                validated = validate_plan(candidate)
                if failed_index < len(validated.steps):
                    sig = step_signature(validated.steps[failed_index])
                    if sig in signatures:
                        return None
                    signatures.add(sig)
                return validated
        # 真实运行期（未注入测试 fake planner）对环境/参数/永久失败尝试 LLM 动态重规划
        if self._planner is None and failure in (
            FailureKind.ENVIRONMENT,
            FailureKind.PARAMETER,
            FailureKind.PERMANENT,
        ):
            try:
                candidate = await self._llm_replan(
                    goal, plan, steps, failed_index, failure, last_error
                )
                if candidate is not None:
                    validated = validate_plan(candidate)
                    if failed_index < len(validated.steps):
                        sig = step_signature(validated.steps[failed_index])
                        if sig not in signatures:
                            signatures.add(sig)
                            return validated
            except Exception as exc:  # noqa: BLE001
                log.warning("dynamic LLM replan failed, falling back: %s", exc)
        return decide_replan(
            plan, failed_index, failure, attempts, self.max_attempts, signatures
        )

    async def _semantic_evaluate(
        self, goal: str, step: StepSpec, observation: dict[str, Any]
    ) -> EvaluationSpec | None:
        """内容质量类步骤的独立语义验收（与执行者分离的模型调用）。"""
        if not needs_semantic_verification(step):
            return None
        verifier = self._semantic_verifier or default_semantic_verifier
        return await verifier(goal, step, observation)

    def _event(self, task_id: str, event_type: str, payload: dict[str, Any]) -> None:
        self.store.core_event(task_id, event_type, payload)

    def _save_checkpoint(
        self,
        task_id: str,
        workspace_id: str,
        goal: GoalSpec,
        plan: PlanSpec,
        steps: list[StepSpec],
        attempts: int,
        signatures: list[str],
    ) -> None:
        self.store.core_checkpoint_save(
            task_id,
            {
                "task_id": task_id,
                "workspace_id": workspace_id,
                "goal": goal.model_dump(mode="json"),
                "plan": plan.model_dump(mode="json"),
                "steps": [s.model_dump(mode="json") for s in steps],
                "attempts": attempts,
                "signatures": signatures,
            },
        )

    @staticmethod
    def restore_readonly(
        checkpoint: dict[str, Any], steps: list[StepSpec]
    ) -> dict[int, str]:
        """§5.4 恢复语义：只读步骤输入未变可复用，副作用步骤重观察。"""
        saved = {
            s["title"] + ":" + s["capability"]: s for s in checkpoint.get("steps", [])
        }
        decisions: dict[int, str] = {}
        for idx, step in enumerate(steps):
            key = step.title + ":" + step.capability
            old = saved.get(key)
            if old is None or old.get("status") != "completed":
                decisions[idx] = "rerun"
            elif step.side_effect:
                decisions[idx] = "reobserve"
            elif old.get("input_hash") == input_hash(step):
                decisions[idx] = "reuse"
            else:
                decisions[idx] = "rerun"
        return decisions

    async def _execute_step(
        self,
        task_id: str,
        goal: str,
        plan: PlanSpec,
        step: StepSpec,
        index: int,
        workspace: dict | None,
        script_tools: list | None,
        prior_steps: list[StepSpec] | None = None,
        prior_error: str = "",
    ) -> dict[str, Any]:
        ws_text = format_working_state(prior_steps or [])
        ws_block = f"\n前序步骤观察与产物（Working State）：\n{ws_text}\n" if ws_text else ""
        retry_block = (
            f"\n上次尝试失败原因（请据此调整，勿原样重复）：{prior_error[:400]}\n"
            if prior_error
            else ""
        )
        directive = (
            "【jarvis-core 目标闭环 · 单步执行】\n"
            f"任务ID: {task_id}\n总体目标: {goal}\n"
            f"当前步骤 {index + 1}/{len(plan.steps)}: {step.title}\n"
            f"建议能力: {step.capability}\n"
            f"执行要求: {step.directive or step.title}\n"
            f"验收条件: {'; '.join(step.acceptance) if step.acceptance else '步骤真实完成且可验证'}\n"
            f"{ws_block}{retry_block}\n"
            "只执行这一个步骤，不要执行其他步骤；充分利用前序步骤产物，使用现有 executor/工具，"
            "禁止绕过权限拒绝。最终按结构化输出契约返回结果。"
        )
        # 不传入 session：避免把单步协议塞进用户对话历史，减少上下文噪声
        raw = await self._run_step(
            directive,
            output_type=StepResult,
            script_tools=script_tools,
            session=None,
            workspace=workspace,
        )
        return _to_observation(raw)

    def _compose_answer(
        self, goal: str, steps: list[StepSpec], status: TaskStatus, error: str = ""
    ) -> str:
        lines: list[str] = []
        if status == TaskStatus.COMPLETED:
            lines.append(f"已完成：{goal}")
        else:
            lines.append(f"未完成：{goal}")
            if error:
                lines.append(f"原因：{error}")
        changes = [
            s.observation.get("changes") or s.observation.get("result", "")
            for s in steps
            if s.status == StepStatus.COMPLETED
            and (s.observation.get("changes") or s.observation.get("result"))
        ]
        if changes:
            lines.append("改动与结论：" + "；".join(str(c)[:200] for c in changes[:3]))
        evidence = [
            s.observation.get("verification")
            for s in steps
            if s.status == StepStatus.COMPLETED and s.observation.get("verification")
        ]
        lines.append(
            "验证："
            + (
                "；".join(str(e)[:160] for e in evidence[:3])
                if evidence
                else "无可用机器证据"
            )
        )
        if status != TaskStatus.COMPLETED:
            lines.append(
                "下一步：修正失败条件或补充参数后可重试；权限拒绝不会被自动绕过。"
            )
        return "\n".join(lines)

    def _load_resume_state(
        self, workspace_id: str
    ) -> tuple[str, GoalSpec, PlanSpec, list[StepSpec], int, set[str]] | None:
        """从原任务的 task_id 检查点恢复，不重新规划。"""
        open_task = self.store.core_task_open(workspace_id)
        if not open_task:
            return None
        task_id = str(open_task["id"])
        checkpoint = self.store.core_checkpoint_get(task_id)
        if not checkpoint:
            return None
        goal = GoalSpec.model_validate(checkpoint["goal"])
        plan = validate_plan(PlanSpec.model_validate(checkpoint["plan"]))
        steps = [StepSpec.model_validate(s) for s in checkpoint["steps"]]
        attempts = int(checkpoint.get("attempts", 0))
        signatures = set(checkpoint.get("signatures", []))
        return task_id, goal, plan, steps, attempts, signatures

    async def run(
        self,
        text: str,
        workspace: dict | None = None,
        session: Any = None,
        script_tools: list | None = None,
        resume: bool = False,
    ) -> str | None:
        """执行闭环；规划不可用时返回 None，由路由回退到原 run_agent。"""
        workspace_id = str((workspace or {}).get("id") or "")
        restored = (
            self._load_resume_state(workspace_id) if resume and workspace_id else None
        )

        if restored is not None:
            task_id, goal_spec, plan, steps, attempts, signatures = restored
            if (
                self.store.core_task_get(task_id)["status"]
                == TaskStatus.WAITING_APPROVAL.value
            ):
                pendings = [
                    a
                    for a in self.store.pending_list()
                    if a["session_id"] == workspace_id
                ]
                if pendings:
                    return "已恢复：仍有待确认动作，请先批准或拒绝后再继续。"
            self._event(
                task_id,
                "CheckpointRestored",
                {"task_id": task_id, "attempts": attempts},
            )
        else:
            task_id = f"core_{uuid.uuid4().hex[:12]}"
            core = await self._make_plan(text, workspace)
            if core is None:
                return None
            goal_spec = core.goal
            if goal_spec.clarification_required:
                self.store.core_task_create(
                    task_id,
                    workspace_id,
                    goal_spec.goal,
                    goal_spec.model_dump_json(),
                    max_attempts=self.max_attempts,
                )
                self.store.core_task_update(
                    task_id,
                    status=TaskStatus.FAILED.value,
                    last_error=goal_spec.rationale or "缺少关键参数",
                )
                return goal_spec.rationale or "缺少关键参数，请先补充后再执行。"
            try:
                plan = validate_plan(core.plan)
            except Exception as exc:  # noqa: BLE001
                log.warning("core loop plan invalid, falling back: %s", exc)
                return None
            steps = [s.model_copy(deep=True) for s in plan.steps]
            attempts = 0
            signatures = set()
            self.store.core_task_create(
                task_id,
                workspace_id,
                goal_spec.goal,
                goal_spec.model_dump_json(),
                plan.model_dump_json(),
                max_attempts=self.max_attempts,
            )
            self._event(task_id, "GoalCreated", goal_spec.model_dump(mode="json"))
            self._event(task_id, "TaskPlanned", plan.model_dump(mode="json"))
            plan_preview = " → ".join(s.title for s in steps[:5])
            await self._emit_progress(
                f"📋 已规划 {len(steps)} 步：{plan_preview}"
            )

        import asyncio
        import time as _time

        budget = ExecutionBudget(
            max_steps=self.max_step_executions,
            max_wall_s=self.max_wall_s,
            started_at=_time.monotonic(),
        )
        status = TaskStatus.READY
        last_error = ""
        retry_error = ""
        while True:
            self.store.core_task_update(task_id, status=status.value, attempts=attempts)
            status = transition(status, TaskStatus.RUNNING)
            last_error = ""
            failed_index = -1

            # 预检：若有多个前置依赖已满足且无副作用的步骤，并发跑完其观察并按序验收
            wave = ready_wave(steps)
            parallel_obs: dict[int, dict[str, Any]] = {}
            ro_wave = [i for i in wave if not steps[i].side_effect]
            if len(ro_wave) > 1 and not retry_error:
                await self._emit_progress(
                    f"⚡ 并发执行 {len(ro_wave)} 个只读步骤…"
                )
                gathered = await asyncio.gather(
                    *(
                        self._execute_step(
                            task_id,
                            goal_spec.goal,
                            plan,
                            steps[i],
                            i,
                            workspace,
                            script_tools,
                            prior_steps=steps[:i],
                            prior_error="",
                        )
                        for i in ro_wave
                    )
                )
                for i, obs in zip(ro_wave, gathered):
                    parallel_obs[i] = obs

            for index, step in enumerate(steps):
                if step.status == StepStatus.COMPLETED:
                    continue
                reason = budget.exceeded_reason()
                if reason:
                    self._event(task_id, "BudgetExceeded", {"seq": index, "reason": reason})
                    status = transition(status, TaskStatus.FAILED)
                    self.store.core_task_update(
                        task_id, status=status.value, final_summary=reason
                    )
                    return f"任务已触达执行预算护栏并停止：{reason}"
                budget.used_steps += 1
                step.status = StepStatus.RUNNING
                self.store.core_step_save(task_id, index, step.model_dump(mode="json"))
                self._event(task_id, "StepStarted", {"seq": index, "title": step.title})
                await self._emit_progress(
                    f"▶ 步骤 {index + 1}/{len(steps)}：{step.title}"
                )
                if index in parallel_obs:
                    observation = parallel_obs[index]
                else:
                    observation = await self._execute_step(
                        task_id,
                        goal_spec.goal,
                        plan,
                        step,
                        index,
                        workspace,
                        script_tools,
                        prior_steps=steps[:index],
                        prior_error=retry_error,
                    )
                retry_error = ""
                evaluation = evaluate_machine(step, observation)
                semantic = await self._semantic_evaluate(
                    goal_spec.goal, step, observation
                )
                if semantic is not None:
                    evaluation = EvaluationSpec(
                        passed=evaluation.passed and semantic.passed,
                        evidence=evaluation.evidence + semantic.evidence,
                        gaps=evaluation.gaps + semantic.gaps,
                        verified_by="machine+model",
                    )
                step.observation = observation
                self.store.core_step_save(task_id, index, step.model_dump(mode="json"))
                self._event(
                    task_id, "ObservationRecorded", {"seq": index, **observation}
                )
                self._event(
                    task_id, "EvaluationCompleted", evaluation.model_dump(mode="json")
                )
                if evaluation.passed:
                    step.status = StepStatus.COMPLETED
                    step.error = ""
                    self.store.core_step_save(
                        task_id, index, step.model_dump(mode="json")
                    )
                    self._save_checkpoint(
                        task_id,
                        workspace_id,
                        goal_spec,
                        plan,
                        steps,
                        attempts,
                        sorted(signatures),
                    )
                    await self._emit_progress(
                        f"✔ 步骤 {index + 1}/{len(steps)} 完成：{step.title}"
                    )
                    continue
                step.status = StepStatus.FAILED
                step.error = "; ".join(evaluation.gaps) or str(
                    observation.get("error") or "verification failed"
                )
                step.failure_kind = str(
                    observation.get("failure_kind")
                    or classify_failure(step.error).value
                )
                self.store.core_step_save(task_id, index, step.model_dump(mode="json"))
                self._event(
                    task_id,
                    "StepFailed",
                    {"seq": index, "error": step.error, "kind": step.failure_kind},
                )
                await self._emit_progress(
                    f"✖ 步骤 {index + 1}/{len(steps)} 失败：{step.title}（{step.error[:120]}）"
                )
                failed_index = index
                last_error = step.error
                break

            if failed_index < 0:
                status = transition(status, TaskStatus.EVALUATING)
                status = transition(status, TaskStatus.COMPLETED)
                self.store.core_task_update(task_id, status=status.value, last_error="")
                self._event(task_id, "TaskCompleted", {"goal": goal_spec.goal})
                return self._compose_answer(goal_spec.goal, steps, status)

            failure = classify_failure(
                steps[failed_index].failure_kind or steps[failed_index].error
            )
            self._save_checkpoint(
                task_id,
                workspace_id,
                goal_spec,
                plan,
                steps,
                attempts,
                sorted(signatures),
            )
            if failure == FailureKind.PERMISSION:
                self.store.core_task_update(
                    task_id,
                    status=TaskStatus.WAITING_APPROVAL.value,
                    last_error=last_error,
                )
                self._event(
                    task_id,
                    "ApprovalRequested",
                    {"seq": failed_index, "error": last_error},
                )
                return self._compose_answer(
                    goal_spec.goal,
                    steps,
                    TaskStatus.FAILED,
                    "权限拒绝或需要人工确认，已停止（不会通过其他执行器绕过）",
                )
            attempts += 1
            status = transition(status, TaskStatus.REPLANNING)
            revised = await self._replan(
                goal_spec,
                plan,
                steps,
                failed_index,
                failure,
                attempts,
                signatures,
                last_error,
            )
            if revised is None:
                status = transition(status, TaskStatus.FAILED)
                self.store.core_task_update(
                    task_id, status=status.value, last_error=last_error
                )
                self._event(
                    task_id, "TaskFailed", {"error": last_error, "attempts": attempts}
                )
                return self._compose_answer(goal_spec.goal, steps, status, last_error)
            plan = validate_plan(revised)
            # 保留已完成的前序步骤状态与观察，仅重置失败步及后续步骤
            new_steps = [s.model_copy(deep=True) for s in plan.steps]
            for i in range(min(failed_index, len(new_steps), len(steps))):
                if steps[i].status == StepStatus.COMPLETED:
                    new_steps[i] = steps[i].model_copy(deep=True)
            steps = new_steps
            retry_error = last_error
            self.store.core_task_update(
                task_id,
                status=TaskStatus.REPLANNING.value,
                plan_json=plan.model_dump_json(),
                attempts=attempts,
            )
            self._event(
                task_id, "PlanRevised", {"version": attempts, "failure": failure.value}
            )
            await self._emit_progress(
                f"↻ 动态重规划（第 {attempts} 次，原因：{failure.value}）"
            )
            status = TaskStatus.READY


async def default_semantic_verifier(
    goal: str, step: StepSpec, observation: dict[str, Any]
) -> EvaluationSpec:
    """独立模型语义验收：与执行者分离的一次 evaluate 调用。"""
    from agents import Agent, Runner

    from my_jarvis.agent.core import _model_for

    evaluator = Agent(
        name="jarvis-core-evaluator",
        instructions=SEMANTIC_INSTRUCTIONS,
        output_type=EvaluationSpec,
        model=_model_for("cheap"),
    )
    prompt = (
        f"Goal: {goal}\nStep: {step.title}\n"
        f"Acceptance: {'; '.join(step.acceptance) or step.title}\n"
        f"Observation: {json.dumps(observation, ensure_ascii=False, default=str)[:3000]}"
    )
    return (await Runner.run(evaluator, prompt, max_turns=1)).final_output
