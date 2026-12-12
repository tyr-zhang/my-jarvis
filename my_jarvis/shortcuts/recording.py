"""录制会话管理：启动 / 轮询 / 停止 / 落盘为快捷指令。

两种录制共用一套会话模型：
  browser → playwright codegen 子进程，窗口关闭即自然结束
  ui      → 桌面录制子进程（macOS: ui_recorder 事件 tap / Windows: win_recorder
            pynput 钩子），由用户点「停止录制」结束

会话表在内存里，但会话描述**落盘**（recordings/<rid>/session.json）：
codegen / 事件监听子进程并不随网关死掉（浏览器窗口还开着），网关重启丢的只是
会话表——不重挂的话「停止录制」会 404、子进程成孤儿、草稿取不回来。启动时
recover() 凭 session.json 重挂：进程还活着 → 继续 running；已退出 → 采集草稿。
没有 session.json 的旧目录按孤儿处理：扫进程表里命令行含该目录的进程。

状态机：running → finished（有草稿）/ failed（有告警无草稿）；草稿经用户确认
后才 create_shortcut 落盘。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("jarvis.shortcuts")

MODES = ("browser", "ui")
_MAX_AGE_S = 6 * 3600
_SESSION_FILE = "session.json"
if hasattr(os, "setsid"):
    _GROUP_KW: dict = {"start_new_session": True}
elif sys.platform == "win32":
    _GROUP_KW = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    _GROUP_KW = {}


def ui_script_kind() -> str:
    """桌面录制产物的脚本类型：macOS → JXA，Windows → python（uiautomation）。"""
    from my_jarvis.platform import ADAPTER
    return "jxa" if ADAPTER.is_mac else "python"


@dataclass
class Recording:
    rid: str
    mode: str
    root: Path
    proc: asyncio.subprocess.Process | None = None
    pid: int | None = None
    grouped: bool = False
    url: str = ""
    profile: str = ""               # 浏览器 profile 名（复用登录态；空=临时会话）
    started_at: float = field(default_factory=time.time)
    script_text: str = ""
    params: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    state: str = "running"          # running | finished | failed
    collected: bool = False

    @property
    def out_file(self) -> Path:
        return self.root / ("recorded.py" if self.mode == "browser" else "events.jsonl")

    def brief(self, include_text: bool = True) -> dict:
        d = {"rid": self.rid, "mode": self.mode, "state": self.state,
             "url": self.url, "started_at": self.started_at,
             "elapsed_s": int(time.time() - self.started_at),
             "params": self.params, "warnings": self.warnings,
             "script_kind": "python" if self.mode == "browser" else ui_script_kind()}
        if include_text:
            d["script_text"] = self.script_text
        return d


def prepare_draft(rec: Recording, data: dict) -> tuple[str, dict]:
    """整理录制草稿，同时强制保留录制器发现的凭据契约。

    AI/客户端可以改进普通说明字段，但不能删除敏感参数、降级 secret 标记，
    或把取密调用改成字符串。浏览器脚本在落盘前统一做语法与 AST 校验。
    """
    edited = data.get("params") or {}
    if not isinstance(edited, dict):
        raise TypeError("快捷指令参数必须为 JSON 对象")
    params = {**rec.params, **edited}
    for name, original in rec.params.items():
        if not (isinstance(original, dict) and original.get("secret")):
            continue
        current = params.get(name)
        if not isinstance(current, dict):
            current = {}
        params[name] = {
            **original,
            **current,
            "type": original.get("type", current.get("type", "string")),
            "required": original.get("required", current.get("required", True)),
            "secret": True,
        }
        if "default" in original:
            params[name]["default"] = original["default"]
        else:
            params[name].pop("default", None)

    text = data.get("script_text") or rec.script_text
    if rec.mode == "browser" and any(
        isinstance(spec, dict) and spec.get("secret") for spec in params.values()
    ):
        from my_jarvis.shortcuts.record_browser import ensure_vault_script
        text = ensure_vault_script(text, params)
    return text, params


_SESSIONS: dict[str, Recording] = {}


def list_sessions() -> list[Recording]:
    return sorted(_SESSIONS.values(), key=lambda r: r.started_at)


def _proc_cmdline(pid: int) -> str:
    """进程命令行。Linux 走 /proc（无宽度截断、零子进程）；其余平台用 ps。

    procps/BSD 的 ps 会按 COLUMNS/终端宽度截断 command 列——路径在长命令行
    尾部时（会话目录参数）被切掉，判活就永远 False（Linux CI 实测 120 列截断），
    因此 ps 路径必须显式放大宽度。
    """
    if sys.platform == "linux":
        try:
            raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
        except OSError:
            return ""
        return raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                           capture_output=True, text=True, timeout=5,
                           env={**os.environ, "COLUMNS": "10000"})
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _alive(rec: Recording) -> bool:
    if rec.proc is not None:
        return rec.proc.returncode is None
    if not rec.pid:
        return False
    return str(rec.root) in _proc_cmdline(rec.pid)


def _signal_group(rec: Recording, sig: int) -> None:
    """终止信号：自有进程组整组杀；重挂的旧会话杀 pid + 直系子进程。"""
    pid = rec.pid or (rec.proc.pid if rec.proc else None)
    if not pid:
        return
    if rec.grouped and hasattr(os, "killpg"):
        try:
            os.killpg(pid, sig)
            return
        except (ProcessLookupError, PermissionError):
            return
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
    if shutil.which("pkill"):
        flag = "-KILL" if sig == signal.SIGKILL else "-TERM"
        try:
            subprocess.run(["pkill", flag, "-P", str(pid)],
                           capture_output=True, timeout=5)
        except Exception:  # noqa: BLE001
            pass


async def _wait_exit(rec: Recording, timeout: float) -> bool:
    if rec.proc is not None:
        try:
            await asyncio.wait_for(rec.proc.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(rec):
            return True
        await asyncio.sleep(0.15)
    return not _alive(rec)


async def _terminate_and_wait(rec: Recording) -> None:
    if not _alive(rec):
        return
    _signal_group(rec, signal.SIGTERM)
    if not await _wait_exit(rec, 5):
        _signal_group(rec, signal.SIGKILL)
        await _wait_exit(rec, 3)


def _root_for(rid: str) -> Path:
    from my_jarvis.gateway import paths
    p = paths.RECORDINGS_DIR / rid
    p.mkdir(parents=True, exist_ok=True)
    return p


def _save_meta(rec: Recording) -> None:
    try:
        (rec.root / _SESSION_FILE).write_text(json.dumps(
            {"rid": rec.rid, "mode": rec.mode, "url": rec.url,
             "started_at": rec.started_at, "pid": rec.pid,
             "grouped": rec.grouped}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        log.warning("recording meta write failed: %s", rec.rid, exc_info=True)


def sweep() -> None:
    """清理已结束超过 6 小时的草稿。仍在录制的会话不动——进程活着就不算过期，
    否则一杀了之会把已录内容（codegen 增量落盘）连目录一起删掉。"""
    for rid, rec in list(_SESSIONS.items()):
        if _alive(rec) or time.time() - rec.started_at <= _MAX_AGE_S:
            continue
        shutil.rmtree(rec.root, ignore_errors=True)
        _SESSIONS.pop(rid, None)


async def start(mode: str, url: str = "", profile: str = "") -> Recording:
    if mode not in MODES:
        raise ValueError(f"mode 须为 {'/'.join(MODES)}")
    sweep()
    if mode == "browser":
        from my_jarvis.shortcuts.record_browser import available
        ok, hint = available()
        if not ok:
            raise RuntimeError(hint)
    else:
        from my_jarvis.platform import ADAPTER
        if ADAPTER.is_mac:
            from my_jarvis.shortcuts.record_ui import recorder_available
            recorder_mod = "my_jarvis.shortcuts.ui_recorder"
        else:
            from my_jarvis.shortcuts.record_ui_win import recorder_available
            recorder_mod = "my_jarvis.shortcuts.win_recorder"
        ok, hint = recorder_available()
        if not ok:
            raise RuntimeError(hint)

    rid = uuid.uuid4().hex[:12]
    rec = Recording(rid=rid, mode=mode, root=_root_for(rid), url=url,
                    profile=str(profile or "").strip())
    if mode == "browser":
        from my_jarvis.shortcuts.record_browser import (
            codegen_argv,
            export_storage_state,
        )
        load_storage = None
        if rec.profile:
            # 预载登录态：profile 导出 storage state → codegen 带会话启动
            ss = rec.root / "prelogin-storage.json"
            try:
                load_storage = await asyncio.to_thread(
                    export_storage_state, rec.profile, ss)
            except Exception:  # noqa: BLE001
                load_storage = None
            if load_storage is None:
                log.info("recording %s: profile %s 无登录态可预载", rid, rec.profile)
        argv = codegen_argv(rec.out_file, url, load_storage)
    else:
        argv = [sys.executable, "-m", recorder_mod, str(rec.out_file)]
    log.info("recording start: %s mode=%s", rid, mode)
    rec.proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE, **_GROUP_KW)
    rec.pid = rec.proc.pid
    rec.grouped = bool(_GROUP_KW)
    _save_meta(rec)
    _SESSIONS[rid] = rec
    return rec


def get(rid: str) -> Recording | None:
    return _SESSIONS.get(rid)


async def poll(rid: str) -> Recording | None:
    """查询状态；录制进程已退出则采集草稿（只采一次）。"""
    rec = _SESSIONS.get(rid)
    if rec is None:
        return None
    if _alive(rec):
        rec.state = "running"
        return rec
    if not rec.collected:
        await _collect(rec)
    return rec


async def stop(rid: str) -> Recording | None:
    """停止录制并采集草稿。整组终止（浏览器窗口一并关闭）。"""
    rec = _SESSIONS.get(rid)
    if rec is None:
        return None
    await _terminate_and_wait(rec)
    if not rec.collected:
        await _collect(rec)
    return rec


async def _collect(rec: Recording) -> None:
    rec.collected = True
    stderr = b""
    if rec.proc is not None:
        try:
            stderr = (await rec.proc.stderr.read()) if rec.proc.stderr else b""
        except Exception:  # noqa: BLE001
            stderr = b""
    if rec.mode == "browser":
        from my_jarvis.shortcuts.record_browser import collect
        rec.script_text, rec.params, rec.warnings = collect(rec.out_file, rec.profile)
    else:
        from my_jarvis.platform import ADAPTER
        if ADAPTER.is_mac:
            from my_jarvis.shortcuts.record_ui import events_to_jxa, read_events
            rec.script_text, rec.warnings = events_to_jxa(read_events(rec.out_file))
        else:
            from my_jarvis.shortcuts.record_ui_win import events_to_py, read_events
            rec.script_text, rec.warnings = events_to_py(read_events(rec.out_file))
        rec.params = {}
    if not rec.script_text:
        rec.state = "failed"
        err = stderr.decode(errors="replace").strip()[-600:]
        if err:
            rec.warnings.append(f"录制进程输出：{err}")
    else:
        rec.state = "finished"
    log.info("recording %s → %s (%d warnings)", rec.rid, rec.state,
             len(rec.warnings))


def discard(rid: str) -> bool:
    """丢弃：杀进程 + 删目录（草稿不要了，直接 SIGKILL，无需缓冲落盘）。"""
    rec = _SESSIONS.pop(rid, None)
    if rec is None:
        return False
    if _alive(rec):
        _signal_group(rec, signal.SIGKILL)
    shutil.rmtree(rec.root, ignore_errors=True)
    return True


def _login_wrapper(python_name: str, sc_dir: str, label: str,
                   fields: list[str], py_exe: str, token_file: str) -> str:
    """生成 agent-pwd 包装脚本（script.sh）：fill 全部密钥字段 → fill apply
    → python 子进程经 env 读值。表单填了一次性值时直接运行（不入库）。"""
    upper = [f.upper() for f in fields]
    fields_argv = " ".join(f"--field {f}" for f in upper)
    fields_json = json.dumps(upper)
    return f"""#!/usr/bin/env bash
# 凭据经 agent-pwd fill 注入（vault jarvis，label: {label}）。
# 一次性运行：运行表单把全部密钥参数（{", ".join(fields)}）填了值 → 直接执行，不入库。
set -uo pipefail
DIR="${{JARVIS_SC_DIR:-{sc_dir}}}"
PY="${{JARVIS_PYTHON:-{py_exe}}}"
eval "$(PYTHONUTF8=1 "$PY" - <<'PY'
import json, os, shlex
p = {{}}
try:
    p = json.loads(os.environ.get("JARVIS_PARAMS") or "{{}}")
except Exception:
    pass
need = {fields_json}
print("ONE_SHOT=" + shlex.quote("1" if all(str(p.get(k, "")) for k in need) else ""))
PY
)"
if [ "${{ONE_SHOT:-}}" = "1" ]; then
  exec "$PY" "$DIR/{python_name}"
fi
H=$(agent-pwd fill --vault jarvis --cred {label} {fields_argv} 2>&1)
if ! printf '%s' "$H" | grep -q '"handle"'; then
  CODE=$(printf '%s' "$H" | "$PY" -c "import json,sys
try: print(json.load(sys.stdin).get('error',{{}}).get('code',1))
except Exception: print(1)")
  if [ "$CODE" = "20" ] && [ -f "{token_file}" ]; then
    agent-pwd unlock --vault jarvis --password "$(cat {token_file})" >/dev/null 2>&1
    H=$(agent-pwd fill --vault jarvis --cred {label} {fields_argv} 2>&1)
  fi
fi
HANDLE=$(printf '%s' "$H" | "$PY" -c "import json,sys
try: print(json.load(sys.stdin).get('handle',''))
except Exception: print('')")
if [ -z "$HANDLE" ]; then
  echo "fill 失败：请确认 vault jarvis 已解锁且凭据 {label} 存在" >&2
  exit 1
fi
exec agent-pwd fill apply --vault jarvis --handle "$HANDLE" -- "$PY" "$DIR/{python_name}"
"""


def save_as_shortcut(rid: str, data: dict):
    """草稿 → 快捷指令。data 为页面上编辑后的最终字段。

    录制中检测到密钥参数（scrub 产出，secret:true）时：保存产物改为
    **agent-pwd 包装**——script.kind=shell（script.sh：fill 全部密钥字段 →
    fill apply → python 子进程读 env），录制脚本本体落为同级 script.py；
    明文不再经运行参数/执行记录流转。"""
    import sys as _sys
    from urllib.parse import urlsplit

    from my_jarvis.shortcuts.registry import create_shortcut
    rec = _SESSIONS.get(rid)
    if rec is None:
        raise KeyError(rid)
    if not (data.get("script_text") or rec.script_text):
        raise ValueError("录制脚本为空，无法保存")
    python_text, merged_params = prepare_draft(rec, data)
    merged = {
        **data,
        "script_text": python_text,
        "script": {"kind": "python" if rec.mode == "browser" else ui_script_kind(),
                   "risk": (data.get("script") or {}).get("risk") or "write",
                   "timeout": int((data.get("script") or {}).get("timeout") or 300)},
        "params": merged_params,
        "recorded_from": rec.mode,
    }
    from my_jarvis.shortcuts.registry import get_shortcut, update_shortcut
    sid = str(data.get("id") or "")
    if sid and get_shortcut(sid) is not None:
        merged.pop("id", None)
        sc = update_shortcut(sid, merged)
    else:
        sc = create_shortcut(merged)
    # 密钥参数 → agent-pwd 包装（python 本体落为兄弟文件，wrapper 引用之）
    secret_fields = sorted(
        k for k, v in (merged.get("params") or {}).items()
        if isinstance(v, dict) and v.get("secret"))
    if rec.mode == "browser" and secret_fields and python_text:
        from my_jarvis.gateway import paths
        host = urlsplit(rec.url or "").hostname or "cred"
        label = str(data.get("vault_label") or "").strip() or host
        sc_dir = str(paths.SHORTCUTS_DIR / sc.id)
        wrapper = _login_wrapper(
            "script.py", sc_dir, label, secret_fields,
            _sys.executable, str(paths.DATA_DIR / "token"))
        merged2 = {**merged, "script": {**merged["script"],
                                        "kind": "shell", "file": "script.sh"},
                   "script_text": wrapper}
        if sc.root.parent == paths.SHORTCUTS_DIR and get_shortcut(sc.id) is not None:
            sc = update_shortcut(sc.id, merged2)
        else:
            sc = create_shortcut({**merged2, "id": sc.id})
        (sc.root / "script.py").write_text(python_text, encoding="utf-8")
    discard(rid)
    return sc


async def recover() -> list[Recording]:
    """重挂磁盘上的录制会话：进程活着 → running；已退出 → 采集草稿。"""
    from my_jarvis.gateway import paths
    base = paths.RECORDINGS_DIR
    if not base.exists():
        return []
    out: list[Recording] = []
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        if d.name in _SESSIONS:
            continue
        try:
            rec = _recover_dir(d)
        except Exception:
            log.warning("recording dir %s recover failed", d, exc_info=True)
            continue
        if rec is None:
            continue
        _SESSIONS[rec.rid] = rec
        out.append(rec)
        if _alive(rec):
            rec.state = "running"
            log.info("recording reattached: %s (%s)", rec.rid, rec.mode)
        else:
            await _collect(rec)
            log.info("recording collected after restart: %s → %s",
                     rec.rid, rec.state)
    return out


def _recover_dir(d: Path) -> Recording | None:
    meta_path = d / _SESSION_FILE
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            meta = {}
        mode = meta.get("mode")
        if mode not in MODES:
            mode = _mode_from_files(d)
        if mode is None:
            shutil.rmtree(d, ignore_errors=True)
            return None
        return Recording(
            rid=str(meta.get("rid") or d.name), mode=mode, root=d,
            url=str(meta.get("url") or ""),
            started_at=float(meta.get("started_at") or time.time()),
            pid=(int(meta["pid"]) if meta.get("pid") else None),
            grouped=bool(meta.get("grouped")))
    mode = _mode_from_files(d)
    pid = _find_orphan_pid(d)
    if mode is None and pid is None:
        shutil.rmtree(d, ignore_errors=True)
        return None
    return Recording(rid=d.name, mode=mode or "browser", root=d, pid=pid)


def _mode_from_files(d: Path) -> str | None:
    if (d / "recorded.py").exists():
        return "browser"
    if (d / "events.jsonl").exists():
        return "ui"
    return None


def _find_orphan_pid(d: Path) -> int | None:
    """ps 扫描命令行含该目录的录制子进程，取子树最顶端（python 包装进程）。

    codegen 的 node 子进程命令行同样含该目录（-o 参数），杀顶端即可连带退出。
    """
    try:
        r = subprocess.run(["ps", "-eo", "pid=,ppid=,command="],
                           capture_output=True, text=True, timeout=10,
                           env={**os.environ, "COLUMNS": "10000"})
        lines = r.stdout.splitlines()
    except Exception:  # noqa: BLE001
        return None
    target = str(d)
    rows = []
    for line in lines:
        parts = line.strip().split(None, 2)
        if len(parts) != 3 or target not in parts[2]:
            continue
        if "ps -eo" in parts[2] or "pkill" in parts[2]:
            continue
        try:
            rows.append((int(parts[0]), int(parts[1])))
        except ValueError:
            continue
    if not rows:
        return None
    pids = {p for p, _ in rows}
    top = [p for p, pp in rows if pp not in pids]
    return (top or [rows[0][0]])[0]
