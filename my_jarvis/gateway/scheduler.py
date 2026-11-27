"""调度器：cron 定时任务 + 心跳推送 + 确认队列过期扫描。"""
from __future__ import annotations
import logging
import uuid

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

log = logging.getLogger("jarvis.scheduler")


class JarvisScheduler:
    def __init__(self, router):
        self.router = router
        self.sched = AsyncIOScheduler()

    # ── 生命周期 ──
    def start(self) -> None:
        self._load()
        self.sched.start()
        # 确认队列后台扫描：过期 pending → rejected，并唤醒挂起的等待者
        self.sched.add_job(self._sweep, "interval", seconds=60, id="confirm-sweep",
                            max_instances=1, replace_existing=True)
        self.sync_workflow_triggers()
        log.info("scheduler started: %d job(s) + confirm-sweep", len(self.sched.get_jobs()) - 1)

    def sync_workflow_triggers(self) -> None:
        """工作流 on.schedule 触发器同步：active 的注册为 wf:<id> 任务，失活的移除。

        wf: 前缀任务由工作流 manifest 声明，schedule 管理面只读（增删请在工作流编辑器操作）。
        """
        from my_jarvis.workflow import load_workflows
        conn = self.router.store.conn
        workflows = {w.id: w for w in load_workflows()}
        wanted = {w.id: (w.on.get("schedule"), w.on.get("entrance", "web"))
                  for w in workflows.values()
                  if w.is_active() and (w.on or {}).get("schedule")}
        # 移除失效的 wf: 行/任务
        rows = conn.execute("SELECT id, cron FROM schedules WHERE id LIKE 'wf:%'").fetchall()
        for r in rows:
            wid = r["id"][3:]
            cron, _en = wanted.get(wid, (None, "web"))
            if wid not in wanted:
                conn.execute("DELETE FROM schedules WHERE id=?", (r["id"],))
                try:
                    self.sched.remove_job(r["id"])
                except Exception:  # noqa: BLE001
                    pass
            elif r["cron"] != cron:  # cron 变更 → 更新
                conn.execute("UPDATE schedules SET cron=? WHERE id=?", (cron, r["id"]))
        # 注册新的/变更的
        for wid, (cron, entrance) in wanted.items():
            sid = f"wf:{wid}"
            row = conn.execute("SELECT cron FROM schedules WHERE id=?", (sid,)).fetchone()
            if row and row["cron"] == cron and self.sched.get_job(sid):
                continue
            conn.execute("INSERT OR REPLACE INTO schedules VALUES (?,?,?,?,?,?)",
                         (sid, cron, f"workflow:{wid}", entrance or "web", 1, None))
            try:
                self.sched.add_job(self._fire, CronTrigger.from_crontab(cron),
                                   args=[sid, f"workflow:{wid}", entrance or "web"],
                                   id=sid, replace_existing=True)
            except Exception as e:  # noqa: BLE001
                log.warning("workflow trigger %s invalid cron %r: %s", wid, cron, e)
        conn.commit()
        log.info("workflow triggers synced: %d", len(wanted))

    def stop(self) -> None:
        self.sched.shutdown(wait=False)

    def _load(self) -> None:
        rows = self.router.store.conn.execute("SELECT * FROM schedules WHERE enabled=1").fetchall()
        for row in rows:
            try:
                self.sched.add_job(self._fire, CronTrigger.from_crontab(row["cron"]),
                                   args=[row["id"], row["target"], row["push_entrance"]],
                                   id=row["id"], replace_existing=True)
            except Exception as e:  # noqa: BLE001
                log.warning("schedule %s invalid cron %r: %s", row["id"], row["cron"], e)

    # ── 管理面（REST/CLI 调用）──
    def list_schedules(self) -> list[dict]:
        rows = self.router.store.conn.execute(
            "SELECT * FROM schedules ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            job = None
            try:
                job = self.sched.get_job(d["id"])
            except Exception:  # noqa: BLE001  # scheduler 未启动（测试环境）
                pass
            d["next_run_at"] = (job.next_run_time.isoformat()
                                if job and job.next_run_time else None)
            out.append(d)
        return out

    def add(self, cron: str, target: str, push_entrance: str = "web",
            sid: str | None = None) -> str:
        """注册定时任务。target 为脚本 id 或 'agent:<提示词>'。"""
        CronTrigger.from_crontab(cron)  # 校验，非法即抛
        sid = sid or f"job-{uuid.uuid4().hex[:8]}"
        self.router.store.conn.execute(
            "INSERT OR REPLACE INTO schedules VALUES (?,?,?,?,?,?)",
            (sid, cron, target, push_entrance, 1, None))
        self.router.store.conn.commit()
        self.sched.add_job(self._fire, CronTrigger.from_crontab(cron),
                           args=[sid, target, push_entrance],
                           id=sid, replace_existing=True)
        log.info("schedule added: %s cron=%r target=%r", sid, cron, target[:60])
        return sid

    def remove(self, sid: str) -> bool:
        if sid.startswith("wf:"):
            raise ValueError("wf: 任务由工作流 on.schedule 声明，请在工作流编辑器中修改")
        cur = self.router.store.conn.execute("DELETE FROM schedules WHERE id=?", (sid,))
        self.router.store.conn.commit()
        removed = cur.rowcount > 0
        try:
            self.sched.remove_job(sid)
        except Exception:  # noqa: BLE001  # job 未注册（disabled 或已移除）
            pass
        if removed:
            log.info("schedule removed: %s", sid)
        return removed

    def toggle(self, sid: str) -> str | None:
        """启用/停用切换，返回新状态；不存在返回 None。wf: 任务不可切换。"""
        if sid.startswith("wf:"):
            raise ValueError("wf: 任务由工作流 on.schedule 声明，请在工作流编辑器中修改")
        row = self.router.store.conn.execute(
            "SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        enabled = 0 if row["enabled"] else 1
        self.router.store.conn.execute("UPDATE schedules SET enabled=? WHERE id=?", (enabled, sid))
        self.router.store.conn.commit()
        if enabled:
            self.sched.add_job(self._fire, CronTrigger.from_crontab(row["cron"]),
                               args=[sid, row["target"], row["push_entrance"]],
                               id=sid, replace_existing=True)
        else:
            try:
                self.sched.remove_job(sid)
            except Exception:  # noqa: BLE001
                pass
        log.info("schedule %s -> %s", sid, "enabled" if enabled else "disabled")
        return "enabled" if enabled else "disabled"

    def register_heartbeat(self, cron: str, prompt: str, push_entrance: str = "web") -> str:
        """心跳任务（HEARTBEAT 语义）：固定 id，配置覆盖而非叠加。"""
        return self.add(cron, f"agent:{prompt}", push_entrance, sid="heartbeat-main")

    # ── 触发 ──
    async def _fire(self, schedule_id: str, target: str, push_entrance: str) -> None:
        """触发：target 为技能/工作流 id、'workflow:<id>'（直跑入历史）或 'agent:<提示词>'。"""
        from my_jarvis.gateway.protocol import Entrance, InboundMessage
        log.info("schedule fired: %s target=%r", schedule_id, target[:80])
        if target.startswith("workflow:"):
            # 工作流直跑：不经 agent，结果入 runs 历史；闸门超时按 on_failure 处置
            from my_jarvis.workflow import get_workflow, make_runner
            wf = get_workflow(target[len("workflow:"):])
            if wf is None or not wf.is_active():
                log.warning("workflow %s not found/inactive, skipped", target)
                return
            runner = make_runner(store=self.router.store, send=None,
                                 entrance=push_entrance or "web",
                                 on_failure=wf.on_failure, engine=self.router.engine,
                                 confirm_timeout_min=1)
            await runner.run(wf, {}, mode="full")
            return
        text = f"[定时任务 {schedule_id}] " + (
            f"运行 {target}" if not target.startswith("agent:")
            else target[len("agent:"):])
        try:
            entrance = Entrance(push_entrance or "web")
        except ValueError:
            entrance = Entrance.web
        msg = InboundMessage(entrance=entrance, text=text, session_id=f"cron-{schedule_id}")
        await self.router.handle(msg)

    async def _sweep(self) -> None:
        """过期确认流转：DB 状态翻转 + 唤醒等待中的工具调用。"""
        from my_jarvis.tools.confirmbus import notify
        expired = self.router.store.expire_sweep()
        for action_id in expired:
            notify(action_id, False)
        if expired:
            log.info("confirm sweep: %d action(s) expired", len(expired))
