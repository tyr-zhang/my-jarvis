"""工作流执行器：顺序/并行/条件编排 + 运行记录（runs 表）+ 断点重跑。

变量域：{{params.x}}、{{steps.<id>.output}}（agent 步骤可声明 output 变量名）。
权限语义：dry 只执行 readonly 技能与只读命令（agent/confirm/写类跳过）；
full 全量执行（仅限 active 工作流）；confirm 闸门走现有确认队列，
无人批准则超时失败 → on_failure 决定中止/继续/通知。
"""
from __future__ import annotations
import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime
from typing import Any

log = logging.getLogger("jarvis.workflow")

_OPS = ("<", "<=", ">", ">=", "==", "!=")


def render(text: str, variables: dict) -> str:
    """{{params.x}} / {{steps.y.output}} 模板注入（未知变量原样保留）。"""
    out = text
    for k, v in variables.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out


def _eval_condition(cond: str, variables: dict) -> bool:
    """受限条件求值：`a <op> b`（数值可比则数值比较，否则字符串等值比较）。"""
    cond = render(cond, variables).strip()
    for op in sorted(_OPS, key=len, reverse=True):
        if op in cond:
            left, _, right = cond.partition(op)
            l, r = left.strip(), right.strip()
            # 去引号
            if len(l) >= 2 and l[0] == l[-1] and l[0] in "'\"":
                l = l[1:-1]
            if len(r) >= 2 and r[0] == r[-1] and r[0] in "'\"":
                r = r[1:-1]
            try:
                return float(l) < float(r) if op == "<" else \
                    float(l) <= float(r) if op == "<=" else \
                    float(l) > float(r) if op == ">" else \
                    float(l) >= float(r) if op == ">=" else \
                    float(l) == float(r) if op == "==" else float(l) != float(r)
            except ValueError:
                return (l == r) if op in ("==", "!=") else False
    # 无操作符：非空/非 false 视为真
    return cond.lower() not in ("", "false", "0", "no")


class WorkflowRunner:
    def __init__(self, store=None, send=None, entrance="web",
                 confirm_timeout_min: int = 10, engine=None):
        self.store = store            # None → 不落 runs 表（测试）
        self.send = send              # async (OutboundMessage) -> None；确认/推送用
        self.entrance = entrance
        self.confirm_timeout_min = confirm_timeout_min
        self.engine = engine          # agent 步骤的权限引擎（None → 工具全部拒绝）

    async def run(self, wf, params: dict, mode: str = "dry",
                  session_id: str | None = None) -> dict:
        if mode == "full" and not wf.is_active():
            return {"error": "full 运行仅限已转正的工作流（candidate 无执行权限）"}
        self._wf_on_failure = wf.on_failure  # manifest 声明优先于构造默认
        self.wf_root = wf.root               # entry 步骤文件定位
        self.wf_params = wf.fill_defaults(params)
        self.wf_timeout = wf.manifest.get("timeout", 1800)
        run_id = uuid.uuid4().hex[:12]
        started = datetime.now()
        record = {"run_id": run_id, "workflow_id": wf.id, "description": wf.description,
                  "mode": mode, "status": "running", "params": wf.fill_defaults(params),
                  "steps": [], "error": None,
                  "started_at": started.isoformat(), "finished_at": None}
        if self.store is not None:
            self.store.create_run(record)

        variables = {f"params.{k}": v for k, v in record["params"].items()}
        status = "succeeded"
        try:
            step_results, ok = await self._run_steps(wf.steps, variables, mode,
                                                     record["steps"])
            record["steps"] = step_results
            if not ok:
                status = "failed" if wf.on_failure == "abort" else "completed_with_errors"
        except _StepAbort as e:
            record["steps"] = e.results
            record["error"] = str(e)
            status = "failed"
        record["status"] = status
        record["finished_at"] = datetime.now().isoformat()
        if self.store is not None:
            self.store.finish_run(record)
        log.info("workflow %s run %s → %s (%s steps)", wf.id, run_id, status,
                 len(record["steps"]))
        return record

    # ── 步骤执行 ──

    async def _run_steps(self, steps: list, variables: dict, mode: str,
                         sink: list) -> tuple[list, bool]:
        """执行步骤序列；返回 (结果列表, 全部成功)。失败按 on_failure 处置。"""
        ok_all = True
        for st in steps:
            res = await self._exec_step(st, variables, mode, sink)
            sink.append(res)
            if res.get("status") == "failed":
                ok_all = False
                if self._on_failure == "abort":
                    raise _StepAbort(res, sink)
        return sink, ok_all

    @property
    def _on_failure(self) -> str:
        return getattr(self, "_wf_on_failure", "abort")

    async def _exec_step(self, st: dict, variables: dict, mode: str,
                         sink: list) -> dict:
        sid = st.get("id", "?")
        base = {"id": sid, "status": "skipped", "output": "", "duration_ms": 0}
        t0 = time.monotonic()

        if "inline" in st:  # 内联命令（v1.1 SOP 迁移形态）
            inline = st["inline"]
            script = render(inline.get("script_text", ""), variables)
            risk = inline.get("risk", "write")
            if mode == "dry" and risk != "readonly":
                base.update(status="skipped",
                            output=f"[演练跳过 risk={risk}] {script[:200]}")
                return base
            from my_jarvis.tools.base import ExecSpec, run_spec
            r = await run_spec(ExecSpec(kind=inline.get("type", "shell"),
                                        script_text=script, timeout=120))
            base.update(status="ok" if r.ok else "failed", output=r.brief(limit=1500),
                        duration_ms=int((time.monotonic() - t0) * 1000))
            variables[f"steps.{sid}.output"] = r.stdout.strip()[-2000:]
            return base

        if "entry" in st:  # legacy 单文件执行（params 经 JARVIS_PARAMS 注入）
            entry = str(st["entry"])
            script_path = self.wf_root / entry
            if not script_path.exists():
                base.update(status="failed", output=f"entry 文件不存在: {entry}")
                return base
            merged = self.wf_params
            runner = f'python3 "{script_path}"' if script_path.suffix == ".py" \
                else f'bash "{script_path}"'
            env_prefix = f"JARVIS_PARAMS='{json.dumps(merged, ensure_ascii=False)}' "
            from my_jarvis.tools.base import ExecSpec, run_spec
            r = await run_spec(ExecSpec(kind="shell", script_text=env_prefix + runner,
                                        timeout=int(self.wf_timeout or 300)))
            base.update(status="ok" if r.ok else "failed",
                        output=r.brief(limit=1500),
                        duration_ms=int((time.monotonic() - t0) * 1000))
            variables[f"steps.{sid}.output"] = r.stdout.strip()[-2000:]
            return base

        if "agent" in st:  # agentic 步骤
            if mode == "dry":
                base.update(status="skipped", output=f"[演练跳过 agent] {st['agent'][:120]}")
                return base
            from my_jarvis.agent.core import run_agent
            prompt = render(st["agent"], variables)
            try:
                out = await self._run_agent(prompt)
                base.update(status="ok", output=out[:2000])
                variables[f"steps.{sid}.output"] = out[:2000]
                if st.get("output"):
                    variables[f"steps.{sid}.{st['output']}"] = out[:2000]
            except Exception as e:  # noqa: BLE001
                base.update(status="failed", output=f"agent 步骤失败: {e}"[:500])
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if "confirm" in st:  # 人工闸门
            if mode == "dry":
                base.update(status="skipped", output=f"[演练跳过确认] {st['confirm'][:120]}")
                return base
            approved = await self._confirm(st["confirm"])
            base.update(status="ok" if approved else "failed",
                        output="已批准" if approved else "拒绝或超时")
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if "if" in st:  # 条件分支
            hit = _eval_condition(st["if"], variables)
            base["condition"] = render(st["if"], variables)
            base["branch"] = "then" if hit else "else"
            sub = (st.get("then") if hit else st.get("else")) or []
            try:
                _, ok = await self._run_steps(sub, variables, mode, sink)
                base.update(status="ok" if ok else "failed",
                            output=f"分支 {base['branch']} 执行 {'成功' if ok else '失败'}")
            except _StepAbort as e:
                base.update(status="failed", output=f"分支 {base['branch']} 失败中止")
                raise
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if "parallel" in st:  # 并行组
            if mode == "dry":
                skipped = [x.get("id", "?") for x in st["parallel"]]
                base.update(status="skipped",
                            output=f"[演练跳过并行组] {skipped}")
                return base
            results = await asyncio.gather(*[
                self._run_steps([x], variables, mode, []) for x in st["parallel"]],
                return_exceptions=True)
            outs, all_ok = [], True
            for r in results:
                if isinstance(r, Exception):
                    outs.append({"id": "?", "status": "failed", "output": str(r)[:300],
                                 "duration_ms": 0})
                    all_ok = False
                else:
                    steps_res, ok = r
                    outs.extend(steps_res)
                    all_ok = all_ok and ok
                    for sr in steps_res:
                        variables[f"steps.{sr['id']}.output"] = sr.get("output", "")[:2000]
            sink.extend(outs)
            base.update(status="ok" if all_ok else "failed",
                        output=f"并行 {len(outs)} 步：{'全部成功' if all_ok else '存在失败'}",
                        duration_ms=int((time.monotonic() - t0) * 1000))
            base["children"] = outs
            return base

        base.update(status="failed", output="未知步骤类型")
        return base

    async def _run_agent(self, prompt: str) -> str:
        """agent 步骤：带权限上下文运行（工具经 PermissionEngine；确认走队列）。"""
        from my_jarvis.agent.core import run_agent
        if self.engine is None or self.store is None:
            return await run_agent(prompt, session=None)
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        entrance = Entrance(self.entrance) if self.entrance in Entrance.__members__ \
            else Entrance.web
        ctx = ToolContext(entrance=entrance, session_id=f"workflow-agent",
                          engine=self.engine, store=self.store, send=self.send,
                          confirm_timeout_min=self.confirm_timeout_min)
        token = CURRENT_CTX.set(ctx)
        try:
            return await run_agent(prompt, session=None)
        finally:
            CURRENT_CTX.reset(token)

    async def _confirm(self, summary: str) -> bool:
        """经现有确认队列请人批准；无发送通道（无人值守）时等待超时。"""
        if self.store is None or self.send is None:
            await asyncio.sleep(0)
            return False
        from datetime import timedelta
        from my_jarvis.gateway.protocol import (ConfirmRequest, Entrance, OutboundMessage,
                                                OutboundType, RiskLevel)
        from my_jarvis.tools.confirmbus import wait_approved
        entrance = Entrance(self.entrance) if self.entrance in Entrance.__members__ \
            else Entrance.web
        action_id = self.store.add_pending(
            f"workflow-gate", entrance, "workflow_confirm",
            {"summary": summary}, RiskLevel.write, summary, self.confirm_timeout_min)
        await self.send(OutboundMessage(
            session_id="workflow-gate", type=OutboundType.confirm_request,
            text=f"[工作流闸门] {summary}",
            confirm=ConfirmRequest(action_id=action_id, summary=summary,
                                   risk_level=RiskLevel.write,
                                   expires_at=datetime.now() + timedelta(
                                       minutes=self.confirm_timeout_min)),
            entrance=entrance))
        approved = await wait_approved(action_id, timeout_min=self.confirm_timeout_min)
        self.store.finish(action_id, approved)
        return approved


class _StepAbort(Exception):
    def __init__(self, failed_step: dict, results: list):
        super().__init__(f"步骤 {failed_step.get('id')} 失败：{failed_step.get('output', '')[:200]}")
        self.results = results


def make_runner(store, send=None, entrance="web", on_failure="abort",
                confirm_timeout_min: int = 10, engine=None) -> WorkflowRunner:
    r = WorkflowRunner(store=store, send=send, entrance=entrance,
                       confirm_timeout_min=confirm_timeout_min, engine=engine)
    r._wf_on_failure = on_failure
    return r
