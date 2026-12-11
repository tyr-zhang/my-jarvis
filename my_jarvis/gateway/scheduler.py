"""调度器：cron 定时任务（技能 / 脚本 / 快捷指令 / 工作流 / LLM 推理 / 群聊发言）+ 确认队列过期扫描。

任务模型（schedules 表）：
  id, name, cron, kind ∈ skill|script|shortcut|workflow|llm|bot_group, payload_json,
  push_entrance, enabled, created_at, last_run_at, last_status

payload：
  skill     {skill, task?}               按技能方法论执行（agent 预载 SKILL.md）
  script    {kind: shell|applescript|jxa, text, risk}
  shortcut  {shortcut, params?}          执行一条快捷指令（走权限引擎）
  workflow  {workflow, params?}          直跑流程（入 runs 历史）
  llm       {prompt}                     agent 推理后推送结果
  bot_group {group_id, message}          以用户口吻向群聊发一条消息（host 正常调度）

工作流 manifest 的 on.schedule 由 sync_workflow_triggers 同步为 kind=workflow 任务（id 前缀 wf:）。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

log = logging.getLogger("jarvis.scheduler")

KINDS = ("skill", "script", "shortcut", "workflow", "llm", "bot_group")


class JarvisScheduler:
    def __init__(self, router):
        self.router = router
        self.sched = AsyncIOScheduler()

    def start(self) -> None:
        self._load()
        self.sched.start()
        self.sched.add_job(self._sweep, "interval", seconds=60, id="confirm-sweep",
                            max_instances=1, replace_existing=True)
        self.sync_workflow_triggers()
        log.info("scheduler started: %d job(s) + confirm-sweep",
                 len(self.sched.get_jobs()) - 1)

    def stop(self) -> None:
        self.sched.shutdown(wait=False)

    def _load(self) -> None:
        rows = self.router.store.conn.execute(
            "SELECT * FROM schedules WHERE enabled=1").fetchall()
        for row in rows:
            try:
                self.sched.add_job(self._fire, CronTrigger.from_crontab(row["cron"]),
                                   args=[row["id"]], id=row["id"], replace_existing=True)
            except Exception as e:  # noqa: BLE001
                log.warning("schedule %s invalid cron %r: %s", row["id"], row["cron"], e)

    def list_schedules(self) -> list[dict]:
        rows = self.router.store.conn.execute(
            "SELECT * FROM schedules ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                payload = json.loads(d.get("payload_json") or "{}")
            except Exception:
                payload = {}
            d["payload"] = payload
            d.pop("payload_json", None)
            job = None
            try:
                job = self.sched.get_job(d["id"])
            except Exception:
                pass
            d["next_run_at"] = (job.next_run_time.isoformat()
                                if job and job.next_run_time else None)
            out.append(d)
        return out

    def add(self, cron: str, kind: str, payload: dict, push_entrance: str = "web",
            name: str = "", sid: str | None = None) -> str:
        """注册定时任务。校验 cron 与 kind。"""
        CronTrigger.from_crontab(cron)
        if kind not in KINDS:
            raise ValueError(f"kind 须为 {'/'.join(KINDS)}")
        sid = sid or f"job-{uuid.uuid4().hex[:8]}"
        self.router.store.conn.execute(
            "INSERT OR REPLACE INTO schedules (id, cron, target, push_entrance, enabled,"
            " created_at, kind, payload_json, name) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, cron, f"{kind}:{payload.get('skill') or payload.get('workflow') or payload.get('shortcut') or ''}",
             push_entrance or "web", 1, datetime.now().isoformat(), kind,
             json.dumps(payload, ensure_ascii=False), name or ""))
        self.router.store.conn.commit()
        self.sched.add_job(self._fire, CronTrigger.from_crontab(cron),
                           args=[sid], id=sid, replace_existing=True)
        log.info("schedule added: %s kind=%s cron=%r", sid, kind, cron)
        return sid

    def remove(self, sid: str) -> bool:
        if sid.startswith("wf:"):
            raise ValueError("wf: 任务由工作流 on.schedule 声明，请在工作流编辑器中修改")
        cur = self.router.store.conn.execute("DELETE FROM schedules WHERE id=?", (sid,))
        self.router.store.conn.commit()
        removed = cur.rowcount > 0
        try:
            self.sched.remove_job(sid)
        except Exception:  # noqa: BLE001
            pass
        if removed:
            log.info("schedule removed: %s", sid)
        return removed

    def toggle(self, sid: str) -> str | None:
        if sid.startswith("wf:"):
            raise ValueError("wf: 任务由工作流 on.schedule 声明，请在工作流编辑器中修改")
        row = self.router.store.conn.execute(
            "SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        enabled = 0 if row["enabled"] else 1
        self.router.store.conn.execute("UPDATE schedules SET enabled=? WHERE id=?",
                                        (enabled, sid))
        self.router.store.conn.commit()
        if enabled:
            self.sched.add_job(self._fire, CronTrigger.from_crontab(row["cron"]),
                               args=[sid], id=sid, replace_existing=True)
        else:
            try:
                self.sched.remove_job(sid)
            except Exception:  # noqa: BLE001
                pass
        log.info("schedule %s -> %s", sid, "enabled" if enabled else "disabled")
        return "enabled" if enabled else "disabled"

    def run_now(self, sid: str) -> str:
        """手动立即执行（异步投递）。"""
        row = self.router.store.conn.execute(
            "SELECT id FROM schedules WHERE id=?", (sid,)).fetchone()
        if not row:
            raise KeyError(sid)
        import asyncio
        asyncio.get_event_loop().create_task(self._fire(sid))
        return "queued"

    def register_heartbeat(self, cron: str, prompt: str, push_entrance: str = "web") -> str:
        return self.add(cron, "llm", {"prompt": prompt}, push_entrance,
                        name="心跳简报", sid="heartbeat-main")

    def sync_workflow_triggers(self) -> None:
        """active 工作流 manifest.on.schedule → kind=workflow 任务（wf:<id>，受保护）。"""
        from my_jarvis.workflow import load_workflows
        conn = self.router.store.conn
        workflows = {w.id: w for w in load_workflows()}
        wanted = {w.id: (w.on.get("schedule"), w.on.get("entrance", "web"))
                  for w in workflows.values()
                  if w.is_active() and (w.on or {}).get("schedule")}
        rows = conn.execute("SELECT id, cron FROM schedules WHERE id LIKE 'wf:%'").fetchall()
        resync: list[str] = []
        for r in rows:
            wid = r["id"][3:]
            if wid not in wanted:
                conn.execute("DELETE FROM schedules WHERE id=?", (r["id"],))
                try:
                    self.sched.remove_job(r["id"])
                except Exception:  # noqa: BLE001
                    pass
            elif r["cron"] != wanted[wid][0]:
                conn.execute("UPDATE schedules SET cron=? WHERE id=?",
                             (wanted[wid][0], r["id"]))
                resync.append(r["id"])
        for wid, (cron, entrance) in wanted.items():
            sid = f"wf:{wid}"
            row = conn.execute("SELECT cron FROM schedules WHERE id=?", (sid,)).fetchone()
            if row and row["cron"] == cron and self._job_exists(sid) and sid not in resync:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO schedules (id, cron, target, push_entrance,"
                " enabled, created_at, kind, payload_json, name)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, cron, f"workflow:{wid}", entrance or "web", 1,
                 datetime.now().isoformat(), "workflow",
                 json.dumps({"workflow": wid}, ensure_ascii=False),
                 f"流程触发器 {wid}"))
            try:
                self.sched.add_job(self._fire, CronTrigger.from_crontab(cron),
                                   args=[sid], id=sid, replace_existing=True)
            except Exception as e:  # noqa: BLE001
                log.warning("workflow trigger %s invalid cron %r: %s", wid, cron, e)
        conn.commit()
        log.info("workflow triggers synced: %d", len(wanted))

    def _job_exists(self, sid: str) -> bool:
        try:
            return self.sched.get_job(sid) is not None
        except Exception:  # noqa: BLE001
            return False

    async def _fire(self, schedule_id: str) -> None:
        row = self.router.store.conn.execute(
            "SELECT * FROM schedules WHERE id=?", (schedule_id,)).fetchone()
        if not row:
            return
        kind = row["kind"] or "llm"
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except Exception:
            payload = {}
        entrance = row["push_entrance"] or "web"
        log.info("schedule fired: %s kind=%s", schedule_id, kind)
        status, summary = "failed", ""
        started_at = datetime.now().isoformat()
        try:
            status, summary = await self._execute(kind, payload, entrance, schedule_id)
        except Exception as e:  # noqa: BLE001
            log.exception("schedule %s failed", schedule_id)
            summary = f"执行异常: {e}"
        self.router.store.conn.execute(
            "UPDATE schedules SET last_run_at=?, last_status=? WHERE id=?",
            (datetime.now().isoformat(), status, schedule_id))
        self.router.store.conn.commit()
        try:
            import uuid as _uuid
            self.router.store.add_schedule_run({
                "run_id": _uuid.uuid4().hex[:12], "schedule_id": schedule_id,
                "status": status, "summary": (summary or "")[:2000],
                "started_at": started_at, "finished_at": datetime.now().isoformat()})
        except Exception:
            log.exception("schedule run record failed (schedule=%s)", schedule_id)
        if summary:
            await self._push(entrance, f"[定时任务 {row['name'] or schedule_id}] {summary}")

    async def _execute(self, kind: str, payload: dict, entrance: str,
                       schedule_id: str) -> tuple[str, str]:
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.base import run_spec
        from my_jarvis.tools.context import guard
        try:
            ent = Entrance(entrance)
        except ValueError:
            ent = Entrance.web

        if kind == "workflow":
            from my_jarvis.workflow import get_workflow, make_runner
            wf = get_workflow(str(payload.get("workflow") or ""))
            if wf is None or not wf.is_active():
                return "failed", f"流程 {payload.get('workflow')} 不存在或未启用"
            runner = make_runner(store=self.router.store, send=self.router.send,
                                 entrance=entrance, on_failure=wf.on_failure,
                                 engine=self.router.engine, confirm_timeout_min=1,
                                 destructive_timeout_min=1)
            rec = await runner.run(wf, payload.get("params") or {}, mode="full",
                                    trigger=f"schedule:{schedule_id}")
            if rec.get("error"):
                return "failed", f"流程 {wf.id} 失败：{rec['error']}"
            return rec["status"], self._summary(rec["steps"])

        if kind == "skill":
            from my_jarvis.skills.registry import get_skill
            s = get_skill(str(payload.get("skill") or ""))
            if s is None or not s.is_active():
                return "failed", f"技能 {payload.get('skill')} 不存在或已禁用"
            task = payload.get("task") or "按该技能的方法论完成相应工作，并汇报结果。"
            prompt = (f"【定时任务·技能 {s.name}】\n{s.description}\n\n{s.body[:6000]}"
                      f"\n\n—— 请严格按上述方法论执行 ——\n{task}")
            return await self._run_agent(prompt, ent, schedule_id)

        if kind == "script":
            from my_jarvis.tools.base import ExecSpec
            from my_jarvis.tools.context import (
                CURRENT_CTX,
                PermissionDenied,
                ToolContext,
            )
            from my_jarvis.tools.embedded_shell import embedded_shell_text
            text = str(payload.get("text") or "")
            if not text:
                return "failed", "脚本内容为空"
            kind_ = str(payload.get("kind") or "shell")
            tool_call = {"tool": "run_script", "kind": "command", "command": text,
                         "schedule_id": schedule_id, "trigger": "schedule:script",
                         "_exact": True}
            if payload.get("risk"):
                tool_call["risk"] = str(payload["risk"])
            tool_call["_classify"] = (text if kind_ == "shell"
                                      else embedded_shell_text(kind_, text))
            ctx = ToolContext(entrance=ent, session_id=f"cron-{schedule_id}",
                              engine=self.router.engine, store=self.router.store,
                              send=self.router.send, confirm_timeout_min=1,
                              destructive_timeout_min=1)
            token = CURRENT_CTX.set(ctx)
            try:
                row_id = await guard(tool_call, f"[定时任务] 执行脚本: {text[:120]}")
                r = await run_spec(ExecSpec(kind=kind_, script_text=text,
                                            timeout=int(payload.get("timeout", 300))))
                ctx.store.audit_set_result(row_id, r.exit_code, r.duration_ms)
            except PermissionDenied as e:
                return "failed", f"定时脚本被权限系统拒绝（无人值守时不会挂起等待）：{e}"
            finally:
                CURRENT_CTX.reset(token)
            return ("ok" if r.ok else "failed"), r.brief(limit=1200)

        if kind == "shortcut":
            from my_jarvis.shortcuts import get_shortcut, run_shortcut_def
            from my_jarvis.tools.context import (
                CURRENT_CTX,
                PermissionDenied,
                ToolContext,
            )
            sc = get_shortcut(str(payload.get("shortcut") or ""))
            if sc is None or not sc.is_active():
                return "failed", f"快捷指令 {payload.get('shortcut')} 不存在或已禁用"
            ctx = ToolContext(entrance=ent, session_id=f"cron-{schedule_id}",
                              engine=self.router.engine, store=self.router.store,
                              send=self.router.send, confirm_timeout_min=1,
                              destructive_timeout_min=1)
            token = CURRENT_CTX.set(ctx)
            try:
                res = await run_shortcut_def(sc, payload.get("params") or {})
            except PermissionDenied as e:
                return "failed", f"快捷指令《{sc.name}》被权限系统拒绝：{e}"
            finally:
                CURRENT_CTX.reset(token)
            return ("ok" if res["ok"] else "failed"), res["output"][:1200]

        if kind == "bot_group":
            return await self._run_bot_group(payload, ent, schedule_id)

        # llm
        prompt = str(payload.get("prompt") or "")
        if not prompt:
            return "failed", "提示词为空"
        return await self._run_agent(prompt, ent, schedule_id)

    async def _run_bot_group(self, payload: dict, entrance, schedule_id: str) -> tuple[str, str]:
        """群聊定时发言：以用户口吻向群聊投递一条消息，host 正常调度（点名/接力）。"""
        from my_jarvis.gateway.protocol import InboundMessage

        gid = str(payload.get("group_id") or "")
        ws = self.router.store.workspace(gid)
        if ws is None or ws.get("type") != "bot_group":
            return "failed", f"群聊 {gid} 不存在或已解散"
        message = str(payload.get("message") or "").strip()
        if not message:
            return "failed", "消息内容为空"
        out = await self.router.handle(InboundMessage(
            entrance=entrance, workspace_id=gid, text=message))
        text = out.text or ""
        if text.startswith("群聊执行失败"):
            return "failed", text[:2000]
        return "ok", (text[:2000] if text else "（本轮无人发言）")

    async def _run_agent(self, prompt: str, entrance, schedule_id: str) -> tuple[str, str]:
        from my_jarvis.gateway.protocol import InboundMessage
        out = await self.router.handle(InboundMessage(
            entrance=entrance, text=prompt, session_id=f"cron-{schedule_id}"))
        text = out.text or ""
        failed = text.startswith("任务执行失败")
        return ("failed" if failed else "ok"), text[:2000]

    def _summary(self, steps: list) -> str:
        lines = []
        for s in steps:
            icon = {"ok": "✔", "failed": "✘", "skipped": "⏭"}.get(s.get("status"), "?")
            lines.append(f"{icon} {s.get('id')}: {(s.get('output') or '')[:200]}")
        return "\n".join(lines)

    async def _push(self, entrance: str, text: str) -> None:
        from my_jarvis.gateway.protocol import Entrance, OutboundMessage
        try:
            ent = Entrance(entrance)
        except ValueError:
            ent = Entrance.web
        try:
            await self.router.send(OutboundMessage(session_id="scheduler",
                                                    text=text, entrance=ent))
        except Exception:  # noqa: BLE001
            log.warning("push to %s failed", entrance, exc_info=True)

    async def _sweep(self) -> None:
        """过期确认流转 + 临时会话清理。"""
        from my_jarvis.tools.confirmbus import notify
        expired = self.router.store.expire_sweep()
        for action_id in expired:
            notify(action_id, False)
        if expired:
            log.info("confirm sweep: %d action(s) expired", len(expired))
        try:
            from my_jarvis.gateway.sysconfig import session_cfg
            try:
                days = max(1, int(session_cfg().get("retention_days") or 30))
            except (TypeError, ValueError):
                days = 30
            removed = self.router.store.sweep_ephemeral(days)
            if removed:
                log.info("ephemeral workspaces swept: %s", removed)
        except Exception:  # noqa: BLE001
            log.warning("workspace sweep failed", exc_info=True)
        try:
            expired = self.router.store.expire_memories()
            if expired:
                log.info("memories expired: %d", expired)
        except Exception:  # noqa: BLE001
            log.warning("memory expire sweep failed", exc_info=True)
