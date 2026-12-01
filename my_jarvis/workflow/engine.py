"""工作流执行引擎：按节点图遍历执行（JBPM 风格）。

- 变量域：{{params.x}} / {{steps.<nodeId>.output}} / {{env.xxx}}
- 排他网关：transitions 按 when 顺序求值，命中即走；default 兜底
- 并行网关：branches 各分支并发链式执行至 join 节点，全部完成后续走 join.next
- 人工任务：经确认队列（无通道 → 视为未批准，按 on_failure 处置）
- 快捷指令 / 连接器节点：各自过一次权限引擎（见 _run_guarded_node）
- 演练（dry）：script/shortcut 仅执行 risk=readonly；llm/skill/connector/human 跳过并记录
- 失败策略：abort（中止）/ continue（继续后续）/ notify（中止并推送摘要）
"""
from __future__ import annotations
import asyncio
import logging
import re
import time
import uuid
from datetime import datetime
from typing import Any

log = logging.getLogger("jarvis.workflow")

MAX_NODE_STEPS = 300
_OPS = ("<=", ">=", "==", "!=", "<", ">")


def render(text: str, variables: dict) -> str:
    out = text
    for k, v in variables.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out


def eval_condition(expr: str, variables: dict) -> bool:
    """受限条件：`a <op> b`（可数值则数值比较，否则字符串），或单值真值判断。"""
    cond = render(expr, variables).strip()
    for op in _OPS:
        if op in cond:
            left, _, right = cond.partition(op)
            l, r = left.strip(), right.strip()
            for side in (l, r):
                pass
            if len(l) >= 2 and l[0] == l[-1] and l[0] in "'\"":
                l = l[1:-1]
            if len(r) >= 2 and r[0] == r[-1] and r[0] in "'\"":
                r = r[1:-1]
            try:
                a, b = float(l), float(r)
                return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b,
                        "==": a == b, "!=": a != b}[op]
            except ValueError:
                return {"==": l == r, "!=": l != r}.get(op, False)
    return cond.lower() not in ("", "false", "0", "no", "null", "none")


class _Abort(Exception):
    def __init__(self, node_id: str, message: str):
        super().__init__(message)
        self.node_id = node_id


class ProcessEngine:
    def __init__(self, store=None, send=None, entrance="web", engine=None,
                 confirm_timeout_min: int = 10, on_failure: str = "abort"):
        self.store = store
        self.send = send
        self.entrance = entrance
        self.perm_engine = engine
        self.confirm_timeout_min = confirm_timeout_min
        self.on_failure = on_failure
        self.wf_root = None
        self.wf_params: dict = {}
        self.workflow_id = ""

    # ── 入口 ──
    async def run(self, wf, params: dict, mode: str = "dry",
                  workspace_id: str = "", trigger: str = "manual") -> dict:
        if mode == "full" and not wf.is_active():
            return {"error": "full 运行仅限已转正的工作流（candidate 无执行权限）"}
        nodes = {n["id"]: n for n in wf.nodes if isinstance(n, dict) and n.get("id")}
        start_id = wf.manifest.get("start") or next(
            (n["id"] for n in wf.nodes if n.get("type") == "start"), None)
        if not nodes or start_id not in nodes:
            return {"error": "流程定义缺少 start 节点"}

        self.on_failure = wf.on_failure
        self.wf_root = wf.root
        self.wf_params = wf.fill_defaults(params)
        self.workflow_id = wf.id

        run_id = uuid.uuid4().hex[:12]
        record = {"run_id": run_id, "workflow_id": wf.id, "description": wf.description,
                  "mode": mode, "status": "running", "params": self.wf_params,
                  "steps": [], "error": None, "workspace_id": workspace_id,
                  "trigger": trigger,
                  "started_at": datetime.now().isoformat(), "finished_at": None}
        if self.store is not None:
            self.store.create_run(record)

        self.variables = {f"params.{k}": v for k, v in self.wf_params.items()}
        self.variables.update({f"env.{k}": v for k, v in self.wf_params.items()})
        self._budget = MAX_NODE_STEPS
        status = "succeeded"
        try:
            await self._walk(nodes[start_id]["next"] if nodes[start_id].get("next") else None,
                             nodes, mode, record["steps"])
        except _Abort as e:
            record["error"] = str(e)
            status = "failed"
        except Exception as e:  # noqa: BLE001
            log.exception("workflow %s crashed", wf.id)
            record["error"] = f"执行异常: {e}"
            status = "failed"

        failed = any(s.get("status") == "failed" for s in record["steps"])
        if status != "failed" and failed:
            status = "failed" if self.on_failure == "abort" else "completed_with_errors"
        record["status"] = status
        record["finished_at"] = datetime.now().isoformat()
        if self.store is not None:
            self.store.finish_run(record)
        if status == "failed" and self.on_failure == "notify" and self.send is not None:
            await self._notify_failure(wf, record)
        log.info("workflow %s run %s → %s (%d nodes)", wf.id, run_id, status,
                 len(record["steps"]))
        return record

    # ── 图遍历 ──
    async def _walk(self, node_id: str | None, nodes: dict, mode: str,
                    sink: list) -> None:
        """顺序执行链，直到 end 或无可走连线。"""
        while node_id:
            if self._budget <= 0:
                raise _Abort(node_id, f"超过最大节点执行数 {MAX_NODE_STEPS}（疑似环路）")
            self._budget -= 1
            node = nodes.get(node_id)
            if node is None:
                raise _Abort(node_id, f"节点不存在: {node_id}")
            t = node.get("type")
            if t == "end":
                return
            if t == "start":
                node_id = node.get("next")
                continue
            if t == "parallel":
                sink.append(await self._run_parallel(node, nodes, mode, sink))
                node_id = node.get("join")
                continue
            if t == "exclusive":
                nxt = self._pick_branch(node)
                sink.append({"id": node["id"], "type": "exclusive", "status": "ok",
                             "output": f"→ {nxt or '(无命中)'}", "duration_ms": 0})
                node_id = nxt
                continue

            res = await self._exec_task(node, mode)
            sink.append(res)
            if res["status"] == "failed":
                if self.on_failure in ("abort", "notify"):
                    raise _Abort(node["id"], res.get("output", "")[:200])
            node_id = node.get("next")

    def _pick_branch(self, node: dict) -> str | None:
        default = None
        for tr in node.get("transitions") or []:
            if not isinstance(tr, dict):
                continue
            if tr.get("default"):
                default = tr.get("to")
                continue
            if tr.get("when") and eval_condition(str(tr["when"]), self.variables):
                return tr.get("to")
        return default

    async def _run_parallel(self, node: dict, nodes: dict, mode: str,
                            sink: list) -> dict:
        t0 = time.monotonic()
        join_id = node.get("join")
        results: list[dict] = []

        async def branch(start: str) -> None:
            await self._walk_branch(start, nodes, mode, results, join_id)

        await asyncio.gather(*[branch(b) for b in node.get("branches") or []],
                             return_exceptions=False)
        ok = all(r.get("status") != "failed" for r in results)
        sink.extend(results)
        return {"id": node.get("id", "parallel"), "type": "parallel",
                "status": "ok" if ok else "failed",
                "output": f"并行 {len(results)} 节点：{'全部完成' if ok else '存在失败'}",
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "children": results}

    async def _walk_branch(self, node_id: str | None, nodes: dict, mode: str,
                           sink: list, stop_at: str | None) -> None:
        """并行分支：走到 stop_at（join）为止。"""
        while node_id and node_id != stop_at:
            node = nodes.get(node_id)
            if node is None:
                return
            if node.get("type") in ("end", "start"):
                if node.get("type") == "start":
                    node_id = node.get("next")
                    continue
                return
            if node.get("type") == "exclusive":
                nxt = self._pick_branch(node)
                sink.append({"id": node["id"], "type": "exclusive", "status": "ok",
                             "output": f"→ {nxt or '(无命中)'}", "duration_ms": 0})
                node_id = nxt
                continue
            res = await self._exec_task(node, mode)
            sink.append(res)
            if res["status"] == "failed" and self.on_failure in ("abort", "notify"):
                return
            node_id = node.get("next")

    # ── 单节点执行 ──
    async def _exec_task(self, node: dict, mode: str) -> dict:
        nid, t = node.get("id", "?"), node.get("type")
        base = {"id": nid, "type": t, "status": "skipped", "output": "", "duration_ms": 0}
        t0 = time.monotonic()

        if t == "script":
            s = node.get("script") or {}
            text = render(str(s.get("text", "")), self.variables)
            risk = s.get("risk", "write")
            if mode == "dry" and risk != "readonly":
                base["output"] = f"[演练跳过 risk={risk}] {text[:200]}"
                return base
            from my_jarvis.tools.base import ExecSpec, run_spec
            if s.get("kind") == "entry":
                # legacy 单文件：从流程目录执行，参数经 JARVIS_PARAMS 注入
                import json as _json
                path = (self.wf_root / text) if self.wf_root else None
                if path is None or not path.exists():
                    base.update(status="failed", output=f"entry 文件不存在: {text}")
                    return base
                runner = f'python3 "{path}"' if path.suffix == ".py" else f'bash "{path}"'
                env = f"JARVIS_PARAMS='{_json.dumps(self.wf_params, ensure_ascii=False)}' "
                r = await run_spec(ExecSpec(kind="shell", script_text=env + runner,
                                            timeout=int(s.get("timeout", 300))))
                base.update(status="ok" if r.ok else "failed", output=r.brief(limit=1500),
                            duration_ms=int((time.monotonic() - t0) * 1000))
                self.variables[f"steps.{nid}.output"] = r.stdout.strip()[-2000:]
                return base
            r = await run_spec(ExecSpec(kind=s.get("kind", "shell"), script_text=text,
                                        timeout=int(s.get("timeout", 120))))
            base.update(status="ok" if r.ok else "failed", output=r.brief(limit=1500),
                        duration_ms=int((time.monotonic() - t0) * 1000))
            self.variables[f"steps.{nid}.output"] = r.stdout.strip()[-2000:]
            return base

        if t == "llm":
            if mode == "dry":
                base["output"] = f"[演练跳过 llm] {str(node.get('prompt', ''))[:120]}"
                return base
            prompt = render(str(node.get("prompt", "")), self.variables)
            try:
                out = await self._run_agent(prompt)
                base.update(status="ok", output=out[:2000])
                self.variables[f"steps.{nid}.output"] = out[:2000]
                if node.get("output"):
                    self.variables[f"steps.{nid}.{node['output']}"] = out[:2000]
            except Exception as e:  # noqa: BLE001
                base.update(status="failed", output=f"LLM 推理失败: {e}"[:500])
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if t == "skill":
            if mode == "dry":
                base["output"] = f"[演练跳过 skill] {node.get('skill')}"
                return base
            from my_jarvis.skills.registry import get_skill
            s = get_skill(str(node.get("skill")))
            if s is None or not s.is_active():
                base.update(status="failed", output=f"技能 {node.get('skill')} 不存在或已禁用")
                return base
            task = render(str(node.get("task") or "按该技能的方法论完成相应工作，并汇报结果。"),
                          self.variables)
            prompt = (f"【技能：{s.name}】\n{s.description}\n\n{s.body[:6000]}\n\n"
                      f"—— 请严格按上述方法论完成以下任务 ——\n{task}")
            try:
                out = await self._run_agent(prompt)
                base.update(status="ok", output=out[:2000])
                self.variables[f"steps.{nid}.output"] = out[:2000]
                if node.get("output"):
                    self.variables[f"steps.{nid}.{node['output']}"] = out[:2000]
            except Exception as e:  # noqa: BLE001
                base.update(status="failed", output=f"技能执行失败: {e}"[:500])
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if t == "human":
            summary = render(str(node.get("summary", "继续执行？")), self.variables)
            if mode == "dry":
                base["output"] = f"[演练跳过 human] {summary[:120]}"
                return base
            approved = await self._confirm(summary, int(node.get("timeout_min",
                                                                self.confirm_timeout_min)))
            base.update(status="ok" if approved else "failed",
                        output="已批准" if approved else "拒绝或超时")
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if t == "shortcut":
            from my_jarvis.shortcuts import get_shortcut
            sc = get_shortcut(str(node.get("shortcut")))
            if sc is None or not sc.is_active():
                base.update(status="failed",
                            output=f"快捷指令 {node.get('shortcut')} 不存在或已禁用")
                return base
            if mode == "dry" and sc.risk != "readonly":
                base["output"] = f"[演练跳过 shortcut risk={sc.risk}] {sc.id}"
                return base
            params = {k: render(str(v), self.variables) if isinstance(v, str) else v
                      for k, v in (node.get("params") or {}).items()}
            out = await self._run_guarded_node(
                lambda: self._run_shortcut(sc, params), f"快捷指令 {sc.id}")
            base.update(**out)
            self._export_output(nid, node, out)
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        if t == "connector":
            cid, tool = str(node.get("connector")), str(node.get("tool"))
            if mode == "dry":
                base["output"] = f"[演练跳过 connector] {cid}/{tool}"
                return base
            args = {k: render(str(v), self.variables) if isinstance(v, str) else v
                    for k, v in (node.get("arguments") or {}).items()}
            out = await self._run_guarded_node(
                lambda: self._call_connector(cid, tool, args), f"连接器 {cid}/{tool}")
            base.update(**out)
            self._export_output(nid, node, out)
            base["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return base

        base.update(status="failed", output=f"未知节点类型: {t}")
        return base

    def _export_output(self, nid: str, node: dict, out: dict) -> None:
        """成功节点的输出进变量域（供后续节点 {{steps.<nid>.output}} 引用）。"""
        if out.get("status") != "ok":
            return
        text = str(out.get("output", ""))[:2000]
        self.variables[f"steps.{nid}.output"] = text
        if node.get("output"):
            self.variables[f"steps.{nid}.{node['output']}"] = text

    async def _run_shortcut(self, sc, params: dict) -> dict:
        from my_jarvis.shortcuts import run_shortcut_def
        res = await run_shortcut_def(sc, params)
        return {"status": "ok" if res["ok"] else "failed",
                "output": str(res.get("output", ""))[:2000]}

    async def _call_connector(self, cid: str, tool: str, args: dict) -> dict:
        """工作流 connector 节点：引擎直调 MCP server，绕过了 SDK 的工具包装层，
        所以这里必须自己过一次权限判定——否则对外调用既不判定也不留审计。"""
        import json as _json
        from my_jarvis.connectors.guardrail import guard_mcp_call
        from my_jarvis.connectors.manager import MANAGER
        from my_jarvis.connectors.registry import get_connector
        c = get_connector(cid)
        await guard_mcp_call(cid, (c.name if c else cid), tool,
                             _json.dumps(args, ensure_ascii=False))
        out = await MANAGER.call_tool(cid, tool, args)
        return {"status": "ok", "output": out[:2000]}

    # ── 外部依赖 ──
    def _tool_context(self):
        """为需要过权限引擎的节点准备 ToolContext（与 _run_agent 同款）。"""
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import ToolContext
        try:
            entrance = Entrance(self.entrance)
        except ValueError:
            entrance = Entrance.web
        return ToolContext(entrance=entrance, session_id=f"workflow-{self.workflow_id}",
                           engine=self.perm_engine, store=self.store, send=self.send,
                           confirm_timeout_min=self.confirm_timeout_min)

    async def _run_guarded_node(self, fn, what: str) -> dict:
        """在权限上下文内执行一个节点动作（shortcut / connector）。

        script 节点是工作流内部步骤、由入口一次性确认覆盖；这两类不同：
        快捷指令有自己的风险等级，连接器是对外副作用，各自单独判定。
        """
        from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied
        if self.perm_engine is None or self.store is None:
            return {"status": "failed",
                    "output": f"{what} 需要权限上下文（无 PermissionEngine/Store，已拒绝执行）"}
        token = None
        if CURRENT_CTX.get() is None:
            token = CURRENT_CTX.set(self._tool_context())
        try:
            return await fn()
        except PermissionDenied as e:
            return {"status": "failed", "output": f"{what} 被权限系统拒绝：{e}"}
        except Exception as e:  # noqa: BLE001
            log.warning("node %s failed", what, exc_info=True)
            return {"status": "failed", "output": f"{what} 执行失败：{e}"[:500]}
        finally:
            if token is not None:
                CURRENT_CTX.reset(token)

    async def _run_agent(self, prompt: str) -> str:
        """LLM/技能节点：带权限上下文运行 agent（工具受 PermissionEngine 管控）。"""
        from my_jarvis.agent.core import run_agent
        if self.perm_engine is None or self.store is None:
            return await run_agent(prompt, session=None)
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        try:
            entrance = Entrance(self.entrance)
        except ValueError:
            entrance = Entrance.web
        ctx = ToolContext(entrance=entrance, session_id=f"workflow-{self.workflow_id}",
                          engine=self.perm_engine, store=self.store, send=self.send,
                          confirm_timeout_min=self.confirm_timeout_min)
        token = CURRENT_CTX.set(ctx)
        try:
            return await run_agent(prompt, session=None)
        finally:
            CURRENT_CTX.reset(token)

    async def _confirm(self, summary: str, timeout_min: int) -> bool:
        if self.store is None or self.send is None:
            await asyncio.sleep(0)
            return False
        from datetime import timedelta
        from my_jarvis.gateway.protocol import (ConfirmRequest, Entrance, OutboundMessage,
                                                OutboundType, RiskLevel)
        from my_jarvis.tools.confirmbus import wait_approved
        try:
            entrance = Entrance(self.entrance)
        except ValueError:
            entrance = Entrance.web
        action_id = self.store.add_pending(
            f"workflow-{self.workflow_id}", entrance, "workflow_human",
            {"summary": summary}, RiskLevel.write, summary, timeout_min)
        await self.send(OutboundMessage(
            session_id=f"workflow-{self.workflow_id}", type=OutboundType.confirm_request,
            text=f"[流程人工任务] {summary}",
            confirm=ConfirmRequest(action_id=action_id, summary=summary,
                                   risk_level=RiskLevel.write,
                                   expires_at=datetime.now() + timedelta(
                                       minutes=timeout_min)),
            entrance=entrance))
        approved = await wait_approved(action_id, timeout_min=timeout_min)
        self.store.finish(action_id, approved)
        return approved

    async def _notify_failure(self, wf, record: dict) -> None:
        try:
            lines = [f"⚠️ 流程 {wf.id} 运行失败：{record.get('error') or ''}"]
            for s in record["steps"]:
                if s.get("status") == "failed":
                    lines.append(f"✘ {s['id']}: {(s.get('output') or '')[:300]}")
            from my_jarvis.gateway.protocol import Entrance, OutboundMessage
            try:
                entrance = Entrance(self.entrance)
            except ValueError:
                entrance = Entrance.web
            await self.send(OutboundMessage(session_id=f"workflow-{wf.id}",
                                            text="\n".join(lines), entrance=entrance))
        except Exception:  # noqa: BLE001
            log.warning("failure notify skipped", exc_info=True)


def make_engine(store, send=None, entrance="web", engine=None,
                confirm_timeout_min: int = 10, on_failure: str = "abort") -> ProcessEngine:
    return ProcessEngine(store=store, send=send, entrance=entrance, engine=engine,
                         confirm_timeout_min=confirm_timeout_min, on_failure=on_failure)
