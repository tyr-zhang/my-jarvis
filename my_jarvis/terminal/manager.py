"""网页终端：PTY 会话（双向流 + 窗口尺寸）。

「和终端一样」必须是真伪终端：子进程挂在 pty 的 slave 上，拿到 isatty、
TERM、回显与作业控制；网页前端（xterm.js）经 WebSocket 双向转发字节，
并同步窗口尺寸（TIOCSWINSZ）。

两类会话：
- 通用命令/shell —— 不落日志（pty 会回显你敲的字符，日志等于把密码记下来）
- 开发区代理交互会话 —— 与一次性运行同待遇：记入 agent_runs、输出落日志
  （编码代理里一般不打密码；仍要注意日志含回显）

生命周期：进程退出即会话结束；浏览器关闭只是断开（detach），随时可再
attach——与 CLI 的 zones attach 同一语义。
"""
from __future__ import annotations
import asyncio
import base64
import fcntl
import logging
import os
import pty
import struct
import termios
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.terminal")

_READ_CHUNK = 65536
_GROUP_KW = {"start_new_session": True} if hasattr(os, "setsid") else {}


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


class TermSession:
    """一个 PTY 会话：master fd + 子进程 + 已连接的 WebSocket 客户端。"""

    def __init__(self, sid: str, argv: list[str], cwd: str, master_fd: int,
                 proc: asyncio.subprocess.Process, log_path: Path | None,
                 zone_id: str = "", agent: str = ""):
        self.sid = sid
        self.argv = argv
        self.cwd = cwd
        self.master = master_fd
        self.proc = proc
        self.log_path = log_path
        self.zone_id = zone_id
        self.agent = agent
        self.clients: set[Any] = set()          # WebSocket
        self.exited = False
        self.exit_code: int | None = None
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        self._log_fh = open(log_path, "a") if log_path else None
        self._reader_task: asyncio.Task | None = None
        self._waiter_task: asyncio.Task | None = None
        self.on_exit: Any = None          # 会话退出回调（开发区会话收尾记录用）
        self.manager: "TerminalManager | None" = None   # 注册表归属

    # ── 输入/尺寸（WS 收到后调用）──
    def write_input(self, data: bytes) -> None:
        if self.exited:
            return
        try:
            os.write(self.master, data)
        except OSError:
            pass

    def resize(self, cols: int, rows: int) -> None:
        try:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    # ── 输出广播 ──
    async def broadcast(self, data: bytes) -> None:
        if self._log_fh:
            try:
                self._log_fh.write(data.decode(errors="replace"))
                self._log_fh.flush()
            except Exception:  # noqa: BLE001
                pass
        if not self.clients:
            return
        msg = base64.b64encode(data).decode()
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json({"t": "o", "d": msg})
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def send_exit(self) -> None:
        self.exited = True
        for ws in list(self.clients):
            try:
                await ws.send_json({"t": "e", "code": self.exit_code})
            except Exception:  # noqa: BLE001
                pass

    # ── 读循环 ──
    def start(self) -> None:
        loop = asyncio.get_event_loop()
        self._reader_task = loop.create_task(self._read_loop())
        self._waiter_task = loop.create_task(self._wait_exit())

    async def _read_loop(self) -> None:
        """master fd 上的输出 → 广播 + 落日志。EOF（EIO）即结束。"""
        loop = asyncio.get_event_loop()
        pending: list[bytes] = []
        self._eof = False

        def _reader() -> None:
            try:
                chunk = os.read(self.master, _READ_CHUNK)
            except (OSError, ValueError):
                loop.remove_reader(self.master)
                self._eof = True
                return
            if not chunk:
                loop.remove_reader(self.master)
                self._eof = True
                return
            pending.append(chunk)

        loop.add_reader(self.master, _reader)
        while not self._eof and not self.exited:
            await asyncio.sleep(0.05)
            if pending:
                data = b"".join(pending)
                pending.clear()
                await self.broadcast(data)
        # 收尾：drain 残留
        try:
            while True:
                chunk = os.read(self.master, _READ_CHUNK)
                if not chunk:
                    break
                await self.broadcast(chunk)
        except (OSError, ValueError):
            pass

    async def _wait_exit(self) -> None:
        await self.proc.wait()
        if self._reader_task:
            try:
                await asyncio.wait_for(self._reader_task, timeout=5)
            except asyncio.TimeoutError:
                self._reader_task.cancel()
        self.exit_code = self.proc.returncode
        try:
            os.close(self.master)
        except OSError:
            pass
        if self._log_fh:
            self._log_fh.close()
        await self.send_exit()
        if self.on_exit is not None:
            try:
                await self.on_exit(self)
            except Exception:  # noqa: BLE001
                log.warning("term session %s exit callback failed", self.sid,
                            exc_info=True)
        if self.manager is not None:
            self.manager._sessions.pop(self.sid, None)
        log.info("term session %s exited (%s)", self.sid, self.exit_code)

    # ── 停止 ──
    async def kill(self) -> None:
        _killpg(self.proc.pid, 15)
        try:
            await asyncio.wait_for(self.proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            _killpg(self.proc.pid, 9)
            await self.proc.wait()
        # 不清 clients：退出事件由 _wait_exit → send_exit 广播给在场客户端
        # （先清空会让前端永远等不到「会话已结束」）

    def brief(self) -> dict:
        return {"sid": self.sid, "command": self.argv, "cwd": self.cwd,
                "zone_id": self.zone_id, "agent": self.agent,
                "started_at": self.started_at, "exited": self.exited,
                "clients": len(self.clients),
                "log_path": str(self.log_path) if self.log_path else ""}


class TerminalManager:
    def __init__(self) -> None:
        self._sessions: dict[str, TermSession] = {}

    async def open(self, argv: list[str], cwd: str, ctx,
                   zone_id: str = "", agent: str = "",
                   log_path: Path | None = None) -> TermSession:
        """guard（写级：一个终端能干任何事）→ pty 拉起 → 注册。

        需要调用方先设置 CURRENT_CTX。
        """
        from my_jarvis.tools.context import guard

        if not argv:
            raise ValueError("命令不能为空")
        cwd = str(Path(cwd).expanduser())
        if not Path(cwd).is_dir():
            raise ValueError(f"目录不存在: {cwd}")
        label = agent or " ".join(argv[:3])
        await guard(
            {"tool": "terminal", "kind": "command",
             "command": f"term {label} @ {cwd}", "risk": "write",
             "term_command": " ".join(argv), "zone_id": zone_id},
            f"在网页终端运行交互命令「{label}」（目录 {cwd}）")

        sid = uuid.uuid4().hex[:12]
        master, slave = pty.openpty()
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=slave, stdout=slave, stderr=slave,
            cwd=cwd, env=dict(os.environ), **_GROUP_KW)
        os.close(slave)                        # 父进程只留 master
        session = TermSession(sid=sid, argv=argv, cwd=cwd, master_fd=master,
                              proc=proc, log_path=log_path,
                              zone_id=zone_id, agent=agent)
        session.manager = self
        session.resize(120, 32)                # 初始窗口尺寸，attach 时再同步
        self._sessions[sid] = session
        session.start()
        log.info("term session %s: %s @ %s (pid %d)", sid, label, cwd, proc.pid)
        return session

    def get(self, sid: str) -> TermSession | None:
        return self._sessions.get(sid)

    def list(self) -> list[dict]:
        return [s.brief() for s in self._sessions.values()]

    async def kill(self, sid: str) -> dict | None:
        s = self._sessions.get(sid)
        if s is None:
            return None
        await s.kill()
        return s.brief()


MANAGER = TerminalManager()
