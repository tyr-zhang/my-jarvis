"""编码代理运行器：launch（过权限引擎）→ 子进程（独立进程组）→ 完成推送。

进程模型（吸收连接器/录制两轮的教训）：
- 子进程 start_new_session=True 自成进程组；停止 = killpg 整组
- stdout/stderr 直接重定向到日志文件（不经管道）：网关死掉子进程也能继续写日志，
  重启后凭 pid + ps 重挂监控（recover）
- 发起上下文（入口/工作区）落进运行记录：完成时把摘要推回发起处；
  重挂的运行没有推送目标，只收尾记录
- 权限：launch 前过 guard()——放一个自主编码代理进目录是写级操作，默认确认

环境策略与连接器**相反**：编码代理是用户自己的 CLI，靠用户 shell 里的自有凭据
工作，因此继承完整环境（与 run_command 同策略）；文档里写明这条对比。
"""
from __future__ import annotations
import asyncio
import logging
import os
import shlex
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.devzones")

_GROUP_KW = {"start_new_session": True} if hasattr(os, "setsid") else {}
_TAIL_BYTES = 8000
_PUSH_TAIL_LINES = 20


def _killpg(pid: int, sig: int) -> None:
    if hasattr(os, "killpg"):
        try:
            os.killpg(pid, sig)
            return
        except (ProcessLookupError, PermissionError):
            return
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _pid_alive(pid: int, needle: str = "") -> bool:
    import subprocess
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                           capture_output=True, text=True, timeout=5)
        cmd = (r.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return False
    return bool(cmd) and (not needle or needle in cmd)


def tail_file(path: Path, max_bytes: int = _TAIL_BYTES) -> str:
    try:
        data = path.read_bytes()
        return data[-max_bytes:].decode(errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def read_log_chunk(path: Path, since: int) -> tuple[str, int]:
    """从字节偏移读日志增量，返回 (新内容, 当前总字节)。

    CLI 的实时跟随靠它：`?since=<上次返回的总字节>` → 增量片段。
    """
    try:
        data = path.read_bytes()
    except Exception:  # noqa: BLE001
        return "", 0
    if since >= len(data):
        return "", len(data)
    return data[since:].decode(errors="replace"), len(data)


class AgentRunner:
    """进程内单例：活运行表 + 监控任务。"""

    def __init__(self) -> None:
        self._procs: dict[str, "asyncio.subprocess.Process | None"] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._pids: dict[str, int] = {}
        self._stopping: set[str] = set()  # stop() 发起过终止的 run：非零退出记 stopped

    # ── 启动 ──
    async def launch(self, zone, profile, prompt: str, ctx,
                     timeout_min: int | None = None) -> dict:
        """guard → 建记录 → 拉子进程 → 挂监控。返回运行概要。

        需要调用方先设置 CURRENT_CTX（guard 与推送目标都来自它）。
        """
        from my_jarvis.tools.context import guard

        if not prompt.strip():
            raise ValueError("任务内容不能为空")
        argv = profile.expand(prompt)
        if not argv:
            raise ValueError("代理档案的 command 为空")

        # 权限闸门：放自主代理进目录 = 写级（档案可调）；过 guard，确认默认
        await guard(
            {"tool": "run_code_agent", "kind": "command",
             "command": f"{profile.name} @ {zone.workdir}",
             "code_agent": profile.name, "zone_id": zone.id,
             "risk": profile.risk},
            f"在开发区《{zone.name}》启动编码代理 {profile.name}：{prompt[:120]}")

        run_id = uuid.uuid4().hex[:12]
        log_path = zone.runs_dir / f"{run_id}.log"
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        timeout = timeout_min or profile.timeout_min

        record = {"run_id": run_id, "zone_id": zone.id, "agent": profile.name,
                  "prompt": prompt, "workdir": zone.workdir, "command": argv,
                  "log_path": str(log_path), "entrance": ctx.entrance.value,
                  "workspace_id": ctx.workspace_id or "", "started_at": started}
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # 日志一律 UTF-8：缺省会按系统代码页（Windows 是 GBK/cp1252），prompt 里的
        # emoji 或目录名里的生僻字会直接 UnicodeEncodeError，且发生在 guard 已放行之后
        with open(log_path, "w", encoding="utf-8") as fh:   # 预创建；子进程直接写
            fh.write(f"# my-jarvis 代理运行 {run_id}\n"
                     f"# agent: {' '.join(argv)}\n# workdir: {zone.workdir}\n\n")
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(Path(zone.workdir).expanduser()),
            stdout=open(log_path, "ab"), stderr=asyncio.subprocess.STDOUT,
            **_GROUP_KW)
        record["pid"] = proc.pid
        ctx.store.create_agent_run(record)
        self._procs[run_id] = proc
        self._pids[run_id] = proc.pid
        self._tasks[run_id] = asyncio.get_event_loop().create_task(
            self._monitor(run_id, proc, ctx, timeout))
        log.info("agent run %s: %s @ %s (pid %d)", run_id, profile.name,
                 zone.id, proc.pid)
        return {"run_id": run_id, "agent": profile.name, "zone": zone.id,
                "status": "running", "log_path": str(log_path),
                "pid": proc.pid, "timeout_min": timeout}

    # ── 监控与收尾 ──
    async def _monitor(self, run_id: str, proc, ctx, timeout_min: int) -> None:
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout_min * 60)
            status = "done" if proc.returncode == 0 else "failed"
            exit_code = proc.returncode
            if run_id in self._stopping and proc.returncode != 0:
                # stop() 整组终止的收尾竞态：监控任务的 proc.wait() 先于
                # cancel 落地时，SIGTERM 的非零退出会盖掉 stopped 语义
                status, exit_code = "stopped", None
        except asyncio.TimeoutError:
            _killpg(proc.pid, 15)
            try:
                await asyncio.wait_for(proc.wait(), timeout=10)
            except asyncio.TimeoutError:
                _killpg(proc.pid, 9)
            status, exit_code = "timeout", -1
        finally:
            self._procs.pop(run_id, None)
        duration = int((time.monotonic() - t0) * 1000)
        try:
            ctx.store.finish_agent_run(run_id, status, exit_code, duration)
        except Exception:  # noqa: BLE001
            log.warning("agent run %s finish record failed", run_id, exc_info=True)
        await self._push_result(run_id, ctx, status, exit_code, duration)

    async def _push_result(self, run_id: str, ctx, status: str,
                           exit_code: int | None, duration_ms: int) -> None:
        """完成摘要推回发起处：状态 + 末 20 行 + exit code。"""
        from my_jarvis.gateway.protocol import Entrance, OutboundMessage, OutboundType
        try:
            run = ctx.store.get_agent_run(run_id)
            tail = "\n".join(tail_file(Path(run["log_path"])).splitlines()[-_PUSH_TAIL_LINES:]) \
                if run else ""
            icon = {"done": "✔", "failed": "✘", "timeout": "⏱"}.get(status, "?")
            text = (f"{icon} 编码代理 {run['agent']}（开发区 {run['zone_id']}）{status}"
                    f" · exit {exit_code} · {duration_ms // 1000}s\n"
                    f"任务: {run['prompt'][:200]}\n"
                    f"—— 输出末 {_PUSH_TAIL_LINES} 行 ——\n{tail}")
            await ctx.send(OutboundMessage(
                session_id=ctx.workspace_id or f"agentrun-{run_id}",
                type=OutboundType.push, text=text,
                entrance=ctx.entrance))
        except Exception:  # noqa: BLE001
            log.warning("agent run %s result push failed", run_id, exc_info=True)

    # ── 停止 ──
    async def stop(self, store, run_id: str) -> dict | None:
        run = store.get_agent_run(run_id)
        if run is None or run["status"] != "running":
            return run
        self._stopping.add(run_id)
        pid = run.get("pid")
        if pid:
            _killpg(pid, 15)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and _pid_alive(pid):
                await asyncio.sleep(0.15)
            if _pid_alive(pid):
                _killpg(pid, 9)
        # 收尾交给监控任务（本网关拉起的）；重挂的运行没有监控，这里直接收尾
        if run_id not in self._tasks:
            started = run.get("started_at") or ""
            dur = 0
            try:
                from datetime import datetime
                dur = int((datetime.now() - datetime.fromisoformat(started)).total_seconds() * 1000)
            except Exception:  # noqa: BLE001
                pass
            store.finish_agent_run(run_id, "stopped", None, dur)
        else:
            # 监控任务会以非零退出码收尾为 failed；改成 stopped 语义
            self._tasks[run_id].cancel()
            self._procs.pop(run_id, None)
            store.finish_agent_run(run_id, "stopped", None, 0)
        return store.get_agent_run(run_id)

    # ── 查询 ──
    def status(self, store, run_id: str) -> dict | None:
        run = store.get_agent_run(run_id)
        if run is None:
            return None
        proc = self._procs.get(run_id)
        run["live"] = proc is not None and proc.returncode is None
        if run["status"] == "running" and not run["live"]:
            pid = run.get("pid")
            if pid and run_id not in self._procs:
                # 重挂的运行：凭 pid 判定
                run["live"] = _pid_alive(pid, (run.get("command") or [""])[0])
        run["tail"] = tail_file(Path(run["log_path"]))
        return run

    # ── 崩溃恢复 ──
    async def recover(self, store) -> list[dict]:
        """网关重启：日志文件直写让子进程活了下来；pid + ps 校验后重挂监控。"""
        out = []
        for run in store.running_agent_runs():
            pid = run.get("pid")
            needle = (run.get("command") or [""])[0]
            if pid and _pid_alive(pid, needle):
                self._pids[run["run_id"]] = pid
                self._tasks[run["run_id"]] = asyncio.get_event_loop().create_task(
                    self._monitor_pid(store, run["run_id"], pid, needle))
                log.info("agent run reattached: %s (pid %d)", run["run_id"], pid)
                out.append(run)
            else:
                store.finish_agent_run(run["run_id"], "interrupted", None, 0)
                log.info("agent run interrupted by restart: %s", run["run_id"])
        return out

    async def _monitor_pid(self, store, run_id: str, pid: int, needle: str) -> None:
        """重挂运行的监控：轮询 pid；退出即收尾（无推送目标）。"""
        t0 = time.monotonic()
        while _pid_alive(pid, needle):
            await asyncio.sleep(2)
        self._pids.pop(run_id, None)
        dur = int((time.monotonic() - t0) * 1000)
        store.finish_agent_run(run_id, "done", None, dur)


RUNNER = AgentRunner()
