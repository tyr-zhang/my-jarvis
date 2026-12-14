"""统一执行底座：脚本生成 → 子进程执行 → 结构化结果。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from my_jarvis.platform import ADAPTER, GROUP_KW

log = logging.getLogger("jarvis.exec")

SECRET_ENV_NAMES: set[str] = {"OPENAI_API_KEY"}

_IN_FLIGHT: set[asyncio.subprocess.Process] = set()


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """子进程环境：继承当前环境（PATH/HOME 等），剔除网关的模型密钥，叠加 spec.env。"""
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV_NAMES}
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def file_run_command(path: Path, params: dict, args: list[str] | None = None) -> str:
    """文件类脚本（python / playwright）的执行命令行：JARVIS_PARAMS 注入 + 解释器。

    - 解释器用 sys.executable（Windows 无 python3 别名，且保证用回 venv 解释器，
      可选依赖如 uiautomation 才找得到）；
    - 环境注入按 shell 方言：POSIX 前缀 / PowerShell $env: 语句（直接把
      VAR=x cmd 塞给 powershell 是语法错误）；
    - args 追加为 argv（逐个按方言引号包裹，防注入）。
    """
    params_json = json.dumps(params, ensure_ascii=False)
    p = str(path)
    if path.suffix == ".py":
        exe, argv = sys.executable, p
    else:
        exe, argv = "bash", p

    if ADAPTER.is_posix:
        cmd = (
            f"JARVIS_PARAMS={shlex.quote(params_json)} "
            f"{shlex.quote(exe)} {shlex.quote(argv)}"
        )
        q = shlex.quote
    else:

        def psq(s: str) -> str:
            return "'" + s.replace("'", "''") + "'"

        cmd = f"$env:JARVIS_PARAMS={psq(params_json)}; & {psq(exe)} {psq(argv)}"
        q = psq
    if args:
        cmd += " " + " ".join(q(a) for a in args)
    return cmd


@dataclass
class ExecSpec:
    kind: str  # shell | applescript | powershell | playwright | argv
    script_text: str
    timeout: int = 60
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    argv: list[str] | None = None  # kind=argv：直接执行参数列表，不经过 shell


@dataclass
class ExecResult:
    ok: bool
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int

    def brief(self, limit: int = 2000) -> str:
        """给模型看的结果。超长输出保留首尾并显式标注省略——静默截尾会丢掉
        表头与第一个报错，模型据此"看到"的是另一份结果。"""

        def clip(text: str) -> str:
            if len(text) <= limit:
                return text
            head, tail = limit // 4, limit * 3 // 4
            skipped = len(text) - head - tail
            return (
                text[:head]
                + f"\n…[中间省略 {skipped} 字符]…\n"
                + text[len(text) - tail :]
            )

        parts = [f"exit={self.exit_code} ({self.duration_ms}ms)"]
        out, err = clip(self.stdout), clip(self.stderr)
        if out:
            parts.append(f"stdout:\n{out}")
        if err:
            parts.append(f"stderr:\n{err}")
        return "\n".join(parts)


def _kill_group(proc: asyncio.subprocess.Process, sig: int) -> None:
    if hasattr(os, "killpg"):
        try:
            os.killpg(os.getpgid(proc.pid), sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


async def _terminate_tree(proc: asyncio.subprocess.Process) -> None:
    """整组终止：先 TERM，3 秒内没退再 KILL，最后回收，不留僵尸/孤儿。"""
    _kill_group(proc, signal.SIGTERM)
    try:
        proc.terminate()
    except ProcessLookupError:
        pass
    if sys.platform == "win32":
        try:
            await asyncio.to_thread(
                subprocess.run,
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            log.debug("taskkill failed for pid %s", proc.pid, exc_info=True)
    try:
        await asyncio.wait_for(proc.wait(), timeout=3)
    except (TimeoutError, asyncio.CancelledError):
        if hasattr(os, "killpg") and hasattr(signal, "SIGKILL"):
            _kill_group(proc, signal.SIGKILL)
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await asyncio.wait_for(proc.wait(), timeout=3)


async def kill_all() -> None:
    """网关停机：整组终止在跑的子进程。"""
    for proc in list(_IN_FLIGHT):
        try:
            if proc.returncode is None:
                await _terminate_tree(proc)
        except Exception:
            log.debug("failed to terminate subprocess on shutdown", exc_info=True)
    _IN_FLIGHT.clear()


async def run_spec(spec: ExecSpec) -> ExecResult:
    if spec.kind == "argv":
        if not spec.argv:
            return ExecResult(False, "", "argv cannot be empty", -1, 0)
        cmd = list(spec.argv)
    elif spec.kind == "shell":
        cmd = ADAPTER.shell_args + [spec.script_text]
    elif spec.kind == "powershell":
        cmd = (
            ["pwsh", "-NoProfile", "-Command", spec.script_text]
            if ADAPTER.is_posix
            else ["powershell.exe", "-NoProfile", "-Command", spec.script_text]
        )
    elif spec.kind == "applescript":
        cmd = ADAPTER.applescript_args(spec.script_text)
    elif spec.kind == "jxa":
        cmd = ADAPTER.jxa_args(spec.script_text)
    elif spec.kind == "playwright":
        cmd = ADAPTER.shell_args + [spec.script_text]
    else:
        raise ValueError(f"unknown kind: {spec.kind}")

    t0 = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=ADAPTER.expand(spec.cwd) if spec.cwd else None,
            env=child_env(spec.env),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **GROUP_KW,
        )
    except (OSError, ValueError) as e:
        return ExecResult(False, "", str(e), -1, int((time.monotonic() - t0) * 1000))
    _IN_FLIGHT.add(proc)
    try:
        try:
            out, err = await asyncio.wait_for(
                proc.communicate(), timeout=max(1, int(spec.timeout))
            )
        except TimeoutError:
            await _terminate_tree(proc)
            return ExecResult(
                False,
                "",
                f"timeout after {spec.timeout}s",
                -1,
                int((time.monotonic() - t0) * 1000),
            )
        return ExecResult(
            proc.returncode == 0,
            out.decode(errors="replace"),
            err.decode(errors="replace"),
            proc.returncode,
            int((time.monotonic() - t0) * 1000),
        )
    finally:
        _IN_FLIGHT.discard(proc)
