"""网页终端：会话（双向流 + 窗口尺寸）。

POSIX 用真伪终端：子进程挂在 pty 的 slave 上，拿到 isatty、TERM、回显与作业
控制；网页前端（xterm.js）经 WebSocket 双向转发字节，并同步窗口尺寸
（TIOCSWINSZ）。Windows 通过 pywinpty 使用 ConPTY/winpty 提供真 PTY；
pywinpty 缺失时退化为管道模式（依赖 TTY 的 TUI 不可用）。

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
import logging
import os
import struct
import sys
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.terminal")

_READ_CHUNK = 65536
_IS_WINDOWS = sys.platform == "win32"
_GROUP_KW = {} if _IS_WINDOWS else {"start_new_session": True}


def _killpg(pid: int, sig: int) -> None:
    """杀进程组（POSIX）；Windows 没有进程组，退化为单进程。"""
    if _IS_WINDOWS:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        return
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _winpty_process_cls():
    """Windows 真 PTY：pywinpty（ConPTY，旧系统回落 winpty）。缺失时返回 None。"""
    try:
        from winpty import PtyProcess
    except ImportError:
        return None
    return PtyProcess


class _WinPtyProcess:
    """把 pywinpty 的 PtyProcess 适配成 asyncio 子进程接口。"""

    def __init__(self, pty):
        self._pty = pty
        self.pid = pty.pid
        self.returncode = None
        self._wait_task: asyncio.Task | None = None
        self._closed = False
        self.stdin = self._Stdin(self)
        self.stdout = self._Stdout(self)

    class _Stdin:
        def __init__(self, outer: "_WinPtyProcess"):
            self._outer = outer

        def write(self, data: bytes) -> None:
            # pywinpty 的 write 接 str；xterm.js 发来的字节按 UTF-8 还原。
            self._outer._pty.write(data.decode("utf-8", errors="replace"))

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            self._outer.close()

    class _Stdout:
        def __init__(self, outer: "_WinPtyProcess"):
            self._outer = outer

        async def read(self, size: int) -> bytes:
            if self._outer._closed:
                return b""
            try:
                data = await asyncio.to_thread(self._outer._pty.read, size)
            except (EOFError, OSError):
                return b""
            return data.encode("utf-8", errors="replace") if isinstance(data, str) else data

    async def wait(self) -> int:
        if self._wait_task is None:
            self._wait_task = asyncio.create_task(
                asyncio.to_thread(self._pty.wait))
        code = await self._wait_task
        self.returncode = code if code is not None else 0
        return self.returncode

    def terminate(self) -> None:
        try:
            self._pty.terminate(force=False)
        except (OSError, RuntimeError):
            pass

    def kill(self) -> None:
        try:
            self._pty.terminate(force=True)
        except (OSError, RuntimeError):
            pass

    def setwinsize(self, rows: int, cols: int) -> None:
        try:
            self._pty.setwinsize(rows, cols)
        except (OSError, RuntimeError):
            pass

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._pty.close()
            except (OSError, RuntimeError):
                pass


class TermSession:
    """一个终端会话：POSIX/winpty 为真 PTY，管道模式为普通子进程。"""

    def __init__(self, sid: str, argv: list[str], cwd: str, master_fd: int | None,
                 proc: asyncio.subprocess.Process, log_path: Path | None,
                 zone_id: str = "", agent: str = "", mode: str | None = None):
        self.sid = sid
        self.argv = argv
        self.cwd = cwd
        self.master = master_fd
        self.mode = mode or ("pipe" if _IS_WINDOWS else "pty")
        self._use_pty = self.mode in ("pty", "winpty")
        self.proc = proc
        self.log_path = log_path
        self.zone_id = zone_id
        self.agent = agent
        self.clients: set[Any] = set()          # WebSocket
        self.exited = False
        self.exit_code: int | None = None
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        self._log_fh = open(log_path, "a", encoding="utf-8") if log_path else None
        self._reader_task: asyncio.Task | None = None
        self._waiter_task: asyncio.Task | None = None
        self.on_exit: Any = None          # 会话退出回调（开发区会话收尾记录用）
        self.manager: "TerminalManager | None" = None   # 注册表归属

    # ── 输入/尺寸（WS 收到后调用）──
    def write_input(self, data: bytes) -> None:
        if self.exited:
            return
        try:
            if self.mode == "pty":
                os.write(self.master, data)
                return
            stdin = self.proc.stdin
            if stdin is None:
                return
            stdin.write(data)
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            loop.create_task(self._drain_stdin())
        except (OSError, ValueError):
            pass

    async def _drain_stdin(self) -> None:
        stdin = self.proc.stdin
        if stdin is None:
            return
        try:
            await stdin.drain()
        except (OSError, ConnectionError):
            pass

    def resize(self, cols: int, rows: int) -> None:
        if self.mode == "winpty":
            self.proc.setwinsize(rows, cols)
            return
        # 管道模式没有 TIOCSWINSZ；xterm.js 的行列同步在彼端无效但无害。
        if not self._use_pty:
            return
        try:
            import fcntl
            import termios
            fcntl.ioctl(self.master, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except (ImportError, OSError):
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
        """输出 → 广播 + 落日志；POSIX 走 PTY fd，Windows 走管道。"""
        if self.mode == "pty":
            await self._read_loop_pty()
        else:
            await self._read_loop_pipe()

    async def _read_loop_pipe(self) -> None:
        stdout = self.proc.stdout
        if stdout is None:
            return
        try:
            while not self.exited:
                chunk = await stdout.read(_READ_CHUNK)
                if not chunk:
                    break
                await self.broadcast(chunk)
        except (OSError, ValueError):
            pass

    async def _read_loop_pty(self) -> None:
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
        if self.mode == "pty":
            try:
                os.close(self.master)
            except OSError:
                pass
        else:
            stdin = self.proc.stdin
            if stdin is not None:
                try:
                    stdin.close()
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
        if self.mode == "pty":
            _killpg(self.proc.pid, 15)
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                _killpg(self.proc.pid, 9)
                await self.proc.wait()
        else:
            try:
                self.proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
                await self.proc.wait()
        # 不清 clients：退出事件由 _wait_exit → send_exit 广播给在场客户端
        # （先清空会让前端永远等不到「会话已结束」）

    def brief(self) -> dict:
        return {"sid": self.sid, "command": self.argv, "cwd": self.cwd,
                "zone_id": self.zone_id, "agent": self.agent,
                "pty": self._use_pty, "mode": self.mode,
                "started_at": self.started_at, "exited": self.exited,
                "clients": len(self.clients),
                "log_path": str(self.log_path) if self.log_path else ""}


class TerminalManager:
    def __init__(self) -> None:
        self._sessions: dict[str, TermSession] = {}

    async def open(self, argv: list[str], cwd: str, ctx,
                   zone_id: str = "", agent: str = "",
                   log_path: Path | None = None) -> TermSession:
        """guard（写级：一个终端能干任何事）→ 起会话 → 注册。

        POSIX 用 PTY；Windows 优先 pywinpty（ConPTY），缺失时退化为管道。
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
        mode = "pty"
        if _IS_WINDOWS:
            PtyProcess = _winpty_process_cls()
            if PtyProcess is not None:
                # 真 PTY：claude/codex 等 CLI 看到 isatty 才会进 TUI，
                # 否则会把 stdin 当管道并落到 --print 模式报错。
                mode = "winpty"
                master = None
                proc = _WinPtyProcess(PtyProcess.spawn(
                    argv, cwd=cwd, env=dict(os.environ), dimensions=(32, 120)))
            else:
                # 兜底：标准库没有 PTY 时退化为管道（依赖 TTY 的 TUI 不可用）。
                mode = "pipe"
                master = None
                proc = await asyncio.create_subprocess_exec(
                    *argv, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=cwd, env=dict(os.environ))
        else:
            import pty
            master, slave = pty.openpty()
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=slave, stdout=slave, stderr=slave,
                cwd=cwd, env=dict(os.environ), **_GROUP_KW)
            os.close(slave)                    # 父进程只留 master
        session = TermSession(sid=sid, argv=argv, cwd=cwd, master_fd=master,
                              proc=proc, log_path=log_path,
                              zone_id=zone_id, agent=agent, mode=mode)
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
