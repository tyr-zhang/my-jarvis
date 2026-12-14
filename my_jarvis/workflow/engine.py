"""工作流执行引擎：按节点图遍历执行（JBPM 风格）。

- 变量域：{{params.x}} / {{steps.<nodeId>.output}} / {{env.xxx}}
- 排他网关：transitions 按 when 顺序求值，命中即走；default 兜底
- 并行网关：branches 各分支并发链式执行至 join 节点，全部完成后续走 join.next
- 人工任务：经确认队列（无通道 → 视为未批准，按 on_failure 处置）
- 脚本 / 快捷指令 / 连接器节点：每个节点各自过一次权限引擎并留审计行
  （见 _run_guarded_node）；节点声明的 risk 不得低于脚本内容的实际等级
- 演练（dry）：script/shortcut 仅执行「声明与内容都只读」的步骤；llm/skill/
  connector/human 跳过并记录。演练不需要确认——需要确认的步骤直接跳过
- 夜间窗口（contexts.schedules）对「实际风险为 readonly」的 script / shortcut 节点
  不生效（声明与内容都只读才免）；写操作与 destructive 在夜里照常要求确认
- 失败策略：abort（中止）/ continue（继续后续）/ notify（中止并推送摘要）
- 无权限上下文（无 PermissionEngine 或 Store，仅见于单测直调）：脚本节点只放行
  内容可核验为只读的步骤，其余拒绝执行（与 guard() 的 fail-closed 一致）
"""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from my_jarvis.gateway.permission import Decision, current_platform
from my_jarvis.gateway.protocol import Entrance
from my_jarvis.params import coerce_params

log = logging.getLogger("jarvis.workflow")

MAX_NODE_STEPS = 300
_OPS = ("<=", ">=", "==", "!=", "<", ">")
_PLACEHOLDER = re.compile(r"\{\{([^{}]+?)\}\}")


def render(text: str, variables: dict) -> str:
    """模板渲染：只替换模板里现成的 {{占位符}}。

    单趟扫描、不对替换进去的值二次展开——参数值或上一步 LLM 输出里如果
    含有 `{{steps.x.output}}` / `{{env.HOME}}`，不会被当成新占位符再渲染一遍
    （否则"值"可以驱动"模板"，形成数据驱动的模板注入）。
    """
    def sub(m: re.Match) -> str:
        key = m.group(1)
        return str(variables[key]) if key in variables else m.group(0)

    out = _PLACEHOLDER.sub(sub, text)
    for k, v in variables.items():
        if "{" in k or "}" in k:
            out = out.replace("{{" + k + "}}}", str(v))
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
                 confirm_timeout_min: int = 10, on_failure: str = "abort",
                 destructive_timeout_min: int | None = None):
        self.store = store
        self.send = send
        self.entrance = entrance
        self.perm_engine = engine
        self.confirm_timeout_min = confirm_timeout_min
        self.destructive_timeout_min = destructive_timeout_min
        self.on_failure = on_failure
        self.wf_root = None
        self.wf_params: dict = {}
        self.workflow_id = ""
        self.workspace_id = ""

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
        self.wf_params, param_errs = coerce_params(wf.params, wf.fill_defaults(params))
        if param_errs:
            return {"error": f"参数不合法: {'; '.join(param_errs)}"}
        self.workflow_id = wf.id
        self.workspace_id = workspace_id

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

    async def _exec_task(self, node: dict, mode: str) -> dict:
        nid, t = node.get("id", "?"), node.get("type")
        base = {"id": nid, "type": t, "status": "skipped", "output": "", "duration_ms": 0}
        t0 = time.monotonic()

        if t == "script":
            res = await self._script_node(nid, node, mode)
            base.update(status=res["status"], output=res["output"],
                        duration_ms=res["duration_ms"])
            if "exit_code" in res:
                base["exit_code"] = res["exit_code"]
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
            dry = mode == "dry"
            out = await self._run_guarded_node(
                lambda: self._run_shortcut(sc, params, dry), f"快捷指令 {sc.id}",
                dry=dry, readonly_at_night=True)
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

    def _platform(self) -> str:
        return getattr(self.perm_engine, "platform", None) or current_platform()

    def _entrance(self) -> Entrance:
        try:
            return Entrance(self.entrance)
        except ValueError:
            return Entrance.web

    def _entry_path(self, text: str) -> Path | None:
        """entry 节点要执行的文件：必须位于本流程目录内（解析后的真实路径比较）。

        `text` 经过 {{params.x}} 渲染，来自调用方——`../../x.py` 不能把执行面带出流程目录。
        """
        if self.wf_root is None or not str(text).strip():
            return None
        try:
            root = Path(self.wf_root).resolve()
            path = (Path(self.wf_root) / str(text)).resolve()
        except OSError:
            return None
        return path if path.is_relative_to(root) and path.is_file() else None

    def _data_dir(self) -> Path:
        from my_jarvis.gateway import paths
        return paths.DATA_DIR

    def _builtin_script_path(self, text: str) -> Path | None:
        """builtin 节点要执行的脚本：用户配置目录优先，随包内置库兜底。

        `text` 经 {{params.x}} / {{steps.x.output}} 渲染，来自流程定义——
        解析后的真实路径必须仍在库目录内，`../` 与绝对路径一律拒绝。
        """
        if not str(text).strip():
            return None
        from my_jarvis.gateway import paths
        from my_jarvis.workflow.registry import builtin_scripts_root
        rel = str(text).strip()
        for base in (paths.SCRIPTS_DIR, builtin_scripts_root()):
            try:
                root = base.resolve()
                path = (base / rel).resolve()
            except OSError:
                continue
            if path.is_relative_to(root) and path.is_file():
                return path
        return None

    async def _script_node(self, nid: str, node: dict, mode: str) -> dict:
        """script 节点：权限判定（+审计行）→ 执行 → 输出进变量域。

        节点声明的 risk 不得低于脚本内容的实际等级（`_exact`）：manifest 里写
        `risk: readonly` 的脚本如果内容是 `sudo …`，按 destructive 强制确认。
        """
        from my_jarvis.gateway.permission import RiskLevel, classify_command
        from my_jarvis.tools.base import ExecSpec, file_run_command, run_spec
        from my_jarvis.tools.context import rehearsal_now
        from my_jarvis.tools.embedded_shell import embedded_shell_text
        t0 = time.monotonic()

        def done(status: str, output: str, **extra: Any) -> dict:
            return {"status": status, "output": output,
                    "duration_ms": int((time.monotonic() - t0) * 1000), **extra}

        s = node.get("script") or {}
        allowed_exit_codes = frozenset(s.get("allowed_exit_codes") or ())
        text = render(str(s.get("text", "")), self.variables)
        declared = str(s.get("risk", "write"))
        kind = str(s.get("kind", "shell"))
        classify_text = ""
        # 文件型脚本（entry/builtin）的运行环境：venv 解释器 + 用户数据目录
        # （.py 由 file_run_command 直接用 sys.executable，.sh 经
        # JARVIS_PYTHON 找到 venv python；JARVIS_HOME 供脚本定位用户配置）
        file_env = {"JARVIS_PYTHON": sys.executable,
                    "JARVIS_HOME": str(self._data_dir())}
        if kind == "entry":
            path = self._entry_path(text)
            if path is None:
                return done("failed", f"entry 文件不存在或不在流程目录内: {text}")
            spec = ExecSpec(kind="shell", script_text=file_run_command(path, self.wf_params),
                            timeout=int(s.get("timeout", 300)), env=file_env)
            display = f"entry {text}"
        elif kind == "builtin":
            path = self._builtin_script_path(text)
            if path is None:
                return done("failed", f"内置脚本不存在: {text}")
            rendered_args = [render(str(a), self.variables)
                             for a in (s.get("args") or [])]
            args = [a for a in rendered_args if a.strip()]
            spec = ExecSpec(kind="shell",
                            script_text=file_run_command(path, self.wf_params, args),
                            timeout=int(s.get("timeout", 120)),
                            env=file_env)
            # 内置脚本随包审阅（同 entry 的信任模型）：内容不参与分类，
            # 风险以节点声明为准；args 已逐个引号包裹，不构成注入面
            display = f"builtin {text}" + (" " + " ".join(args) if args else "")
        else:
            spec = ExecSpec(kind=kind, script_text=text, timeout=int(s.get("timeout", 120)))
            classify_text = text if kind == "shell" else embedded_shell_text(kind, text)
            display = text
        content = classify_command(classify_text, self._platform()) if classify_text else None
        readonly = declared == "readonly" and content in (None, RiskLevel.readonly)
        if mode == "dry" and not readonly:
            note = ("" if content in (None, RiskLevel.readonly)
                    else f"，内容按 {content.value} 判定")
            return done("skipped", f"[演练跳过 risk={declared}{note}] {display[:200]}")

        tool_call = {"tool": "workflow_script", "kind": "command", "command": display,
                     "risk": declared, "_exact": True, "_classify": classify_text,
                     "workflow_id": self.workflow_id, "node_id": nid}

        def finish(res: dict) -> dict:
            stdout = res.pop("stdout", "")
            if "exit_code" in res:
                self.variables[f"steps.{nid}.exit_code"] = res["exit_code"]
            if res["status"] == "ok":
                self.variables[f"steps.{nid}.output"] = stdout
            return res

        if self.perm_engine is None or self.store is None:
            if not readonly:
                return done("failed", f"脚本节点 {nid} 需要权限上下文"
                                      "（无 PermissionEngine/Store，已拒绝执行）")
            r = await run_spec(spec)
            ok = r.ok or r.exit_code in allowed_exit_codes
            return finish(done("ok" if ok else "failed", r.brief(limit=1500),
                               stdout=r.stdout.strip()[-2000:], exit_code=r.exit_code))
        if mode == "dry":
            verdict = self.perm_engine.judge(tool_call, self._entrance(), now=rehearsal_now())
            if verdict.decision != Decision.allow:
                return done("skipped", f"[演练跳过：权限判定 {verdict.decision.value}"
                                       f"（{verdict.matched_rule}）] {display[:120]}")
        out = await self._run_guarded_node(
            lambda: self._exec_script(
                tool_call, f"执行脚本节点 {nid}: {display[:200]}", spec, allowed_exit_codes),
            f"脚本节点 {nid}", dry=(mode == "dry"), readonly_at_night=True)
        extra = {"stdout": out.get("stdout", "")}
        if "exit_code" in out:
            extra["exit_code"] = out["exit_code"]
        return finish(done(out["status"], out["output"], **extra))

    async def _exec_script(self, tool_call: dict, summary: str, spec,
                           allowed_exit_codes: frozenset[int] = frozenset()) -> dict:
        from my_jarvis.tools.context import exec_guarded
        r = await exec_guarded(tool_call, summary, spec)
        ok = r.ok or r.exit_code in allowed_exit_codes
        return {"status": "ok" if ok else "failed", "output": r.brief(limit=1500),
                "stdout": r.stdout.strip()[-2000:], "exit_code": r.exit_code}

    async def _run_shortcut(self, sc, params: dict, dry: bool = False) -> dict:
        from my_jarvis.shortcuts import run_shortcut_def
        res = await run_shortcut_def(sc, params, dry=dry)
        if res.get("skipped"):
            return {"status": "skipped", "output": res["output"]}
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

    def _tool_context(self, dry: bool = False, readonly_at_night: bool = False):
        """为需要过权限引擎的节点准备 ToolContext（与 _run_agent 同款）。"""
        from my_jarvis.tools.context import ToolContext
        return ToolContext(entrance=self._entrance(), session_id=f"workflow-{self.workflow_id}",
                           engine=self.perm_engine, store=self.store, send=self.send,
                           confirm_timeout_min=self.confirm_timeout_min, dry_run=dry,
                           readonly_at_night=readonly_at_night,
                           destructive_timeout_min=self.destructive_timeout_min,
                           workspace_id=self.workspace_id)

    async def _run_guarded_node(self, fn, what: str, dry: bool = False,
                                readonly_at_night: bool = False) -> dict:
        """在权限上下文内执行一个节点动作（script / shortcut / connector）。

        每个节点各自判定、各留一行审计：脚本节点声明 risk，快捷指令有自己的
        风险等级，连接器是对外副作用——工作流入口的一次确认不能替它们全包。

        readonly_at_night：节点实际风险为 readonly（声明与内容都只读）时不受夜间
        窗口影响——夜里触发的定时流程不必为一个 `echo` / `df` 等人批准；写操作
        与 destructive 照常按夜间窗口确认。
        """
        from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied
        if self.perm_engine is None or self.store is None:
            return {"status": "failed",
                    "output": f"{what} 需要权限上下文（无 PermissionEngine/Store，已拒绝执行）"}
        token = None
        if CURRENT_CTX.get() is None:
            token = CURRENT_CTX.set(self._tool_context(dry, readonly_at_night))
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
                          confirm_timeout_min=self.confirm_timeout_min,
                          workspace_id=self.workspace_id)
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

        from my_jarvis.gateway.protocol import (
            ConfirmRequest,
            Entrance,
            OutboundMessage,
            OutboundType,
            RiskLevel,
        )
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
                confirm_timeout_min: int = 10, on_failure: str = "abort",
                destructive_timeout_min: int | None = None) -> ProcessEngine:
    return ProcessEngine(store=store, send=send, entrance=entrance, engine=engine,
                         confirm_timeout_min=confirm_timeout_min, on_failure=on_failure,
                         destructive_timeout_min=destructive_timeout_min)
