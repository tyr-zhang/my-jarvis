"""agent-pwd 凭据代理（固定 vault: jarvis）。

agent-pwd 是 credential proxy：可以“使用”凭据，不能读取明文。
本模块只做元数据查询、添加/修改（隐藏输入）、解锁/锁定和固定的只读验证。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

VAULT = "jarvis"
CRED_TYPES = ("web", "ssh", "db", "redis", "envvar")
# daemon 的 cred verify 契约（agent-password v1.2）：--field 接受逗号列表（重复
# --field 会被 CLI 按逗号拼接后传入），按各类型的固定顺序提示；不传 --field 时
# 只比对登录身份对。字段集为该类型存储的全部单行字段，私钥等多行材料除外。
VERIFY_FIELDS = {
    "web": ("username", "password"),
    "ssh": ("host", "port", "server_user", "password", "key_path", "passphrase"),
    "db": ("protocol", "host", "port", "server_user", "password", "database"),
    "redis": ("host", "port", "password"),
}
# 不传 --field 时 daemon 的默认比对集（登录身份对），保持对旧 CLI 的兼容。
IDENTITY_FIELDS = {
    "web": ("username", "password"),
    "ssh": ("server_user", "password"),
    "db": ("server_user", "password"),
    "redis": ("password",),
}
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
log = logging.getLogger("jarvis.credentials.agentpwd")
_VERIFY_RESULTS: dict[str, dict] = {}
_PTY_SESSIONS: dict[str, Any] = {}
_PTY_TTL = 300


class AgentPwdError(Exception):
    def __init__(self, code: str | int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _binary() -> str:
    path = os.environ.get("AGENT_PWD_BIN") or shutil.which("agent-pwd")
    if not path:
        raise AgentPwdError("not_installed", "未找到 agent-pwd CLI，请先安装 agent-pwd")
    return path


def _env() -> dict[str, str]:
    """最小环境：不继承模型密钥、网关 token 或其他无关凭据。"""
    keep = (
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "LANG",
        "LC_ALL",
    )
    env = {k: os.environ[k] for k in keep if os.environ.get(k)}
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("USERPROFILE", str(Path.home()))
    env["TERM"] = "dumb"
    return env


def _argv(args: list[str]) -> list[str]:
    argv = [_binary(), *args]
    if "--" in args:
        # `--` 后是子命令参数，vault 必须放在分隔符之前。
        index = args.index("--")
        return [argv[0], *args[:index], "--vault", VAULT, *args[index:]]
    return [*argv, "--vault", VAULT]


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text.strip() or "null")
    except json.JSONDecodeError as e:
        raise AgentPwdError("bad_output", f"agent-pwd 返回了非 JSON 内容: {e}") from e


def _error_from(stdout: str, stderr: str, returncode: int) -> AgentPwdError:
    for raw in (stdout, stderr):
        try:
            data = json.loads(raw.strip() or "null")
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            err = data["error"]
            return AgentPwdError(
                err.get("code", returncode),
                str(err.get("message") or "agent-pwd 操作失败"),
            )
    message = (stderr.strip() or stdout.strip() or "agent-pwd 操作失败")[:300]
    return AgentPwdError(returncode, message)


async def run_cli(args: list[str], timeout: float = 20.0) -> Any:
    """运行 agent-pwd 并解析 JSON；命令不经过 shell。"""
    argv = _argv(args)
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(Path.home()),
            env=_env(),
        )
    except (OSError, ValueError) as e:
        raise AgentPwdError("spawn_failed", f"无法启动 agent-pwd: {e}") from e
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise AgentPwdError("timeout", "agent-pwd 操作超时") from None
    out = stdout.decode("utf-8", errors="replace")
    err = stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise _error_from(out, err, proc.returncode or 1)
    return _parse_json(out)


def _normalize_credential(item: dict) -> dict:
    tags = item.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    return {
        "label": str(item.get("label") or item.get("name") or item.get("id") or ""),
        "type": str(item.get("type") or item.get("kind") or ""),
        "tags": tags,
        "created_at": item.get("created_at") or item.get("created") or "",
        "updated_at": item.get("updated_at") or item.get("updated") or "",
    }


def _credential_items(data: Any) -> list[dict]:
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        raw_items = (
            data.get("credentials") or data.get("items") or data.get("creds") or []
        )
    else:
        raw_items = []
    return [_normalize_credential(x) for x in raw_items if isinstance(x, dict)]


async def status() -> dict:
    """固定 jarvis 库的 daemon/解锁状态；不读取任何秘密。"""
    data = await run_cli(["status"])
    if not isinstance(data, dict):
        raise AgentPwdError("bad_output", "agent-pwd status 返回格式异常")
    return {
        "installed": True,
        "vault": VAULT,
        "unlocked": bool(data.get("unlocked")),
        "audit_ok": data.get("audit_ok"),
        "idle_timeout_seconds": data.get("idle_timeout_seconds"),
        "fill_ttl_seconds": data.get("fill_ttl_seconds"),
        "version": data.get("version", ""),
    }


async def list_credentials() -> list[dict]:
    """凭据元数据列表；永不返回明文。"""
    data = await run_cli(["cred", "list"])
    items = _credential_items(data)
    for item in items:
        item["verification"] = _VERIFY_RESULTS.get(item["label"])
    return items


def _validate_type(value: str) -> str:
    if value not in CRED_TYPES:
        raise AgentPwdError("bad_type", f"凭据类型须为 {'/'.join(CRED_TYPES)}")
    return value


def validate_verify_fields(cred_type: str, fields: list[str]) -> list[str]:
    """按类型校验要验证的字段，并统一为 daemon 的提示顺序。

    daemon 接受 --field 逗号列表：非 envvar 类型按固定顺序提示，
    envvar 按排序后的变量名序提示，因此两侧都按该顺序归一。
    """
    _validate_type(cred_type)
    if cred_type == "envvar":
        keys = [str(x or "").strip() for x in fields]
        valid = list(dict.fromkeys(k for k in keys if _ENV_KEY_RE.fullmatch(k)))
        if not valid:
            raise AgentPwdError("no_verify_fields", "未选择有效的环境变量名")
        return sorted(valid)
    allowed = VERIFY_FIELDS[cred_type]
    chosen = list(dict.fromkeys(str(x or "").strip() for x in fields))
    unknown = [x for x in chosen if x not in allowed]
    if unknown:
        raise AgentPwdError(
            "bad_verify_field",
            f"{cred_type} 类型仅支持验证 {'/'.join(allowed)}",
        )
    if not chosen:
        raise AgentPwdError("no_verify_fields", "未选择验证字段")
    return [x for x in allowed if x in chosen]


def build_verify_args(label: str, cred_type: str, fields: list[str]) -> list[str]:
    label = _validate_label(label)
    selected = validate_verify_fields(cred_type, fields)
    if cred_type != "envvar" and tuple(selected) == IDENTITY_FIELDS[cred_type]:
        # 恰为登录身份对时省略 --field，与 daemon 默认行为一致，兼容旧 CLI。
        return ["cred", "verify", label]
    # 其余子集走逗号列表；daemon 按类型固定顺序提示，与 selected 顺序一致。
    return ["cred", "verify", label, "--field", ",".join(selected)]


async def cred_verify_supported() -> bool:
    """探测 CLI 是否已提供 cred verify；旧版本回退到固定只读命令。"""
    try:
        docs = await run_cli(["docs", "--format", "json"], timeout=5)
    except AgentPwdError:
        return False
    commands = docs.get("commands") if isinstance(docs, dict) else None
    if not isinstance(commands, list):
        return False
    return any(
        isinstance(command, dict) and command.get("name") == "cred verify"
        for command in commands
    )


def _validate_label(value: str) -> str:
    label = str(value or "").strip()
    if not label or len(label) > 128 or any(ord(c) < 32 for c in label):
        raise AgentPwdError("bad_label", "凭据标签不能为空且不能包含控制字符")
    return label


def validate_new_credential(cred_type: str, label: str, tags: list[str]) -> None:
    _validate_type(cred_type)
    _validate_label(label)
    if any(not str(t).strip() or len(str(t)) > 64 for t in tags):
        raise AgentPwdError("bad_tags", "tags 不能为空且每项不超过 64 字符")


def validate_update_credential(
    cred_type: str, label: str, tags: list[str], existing: list[dict]
) -> None:
    _validate_label(label)
    _validate_type(cred_type)
    validate_new_credential(cred_type, label, tags)
    current = next((x for x in existing if x["label"] == label), None)
    if current is None:
        raise AgentPwdError("not_found", f"凭据 {label} 不存在")
    if current["type"] and current["type"] != cred_type:
        raise AgentPwdError("type_locked", "修改凭据时不能更改类型")


async def auto_unlock() -> None:
    """用网关 token 通过 PTY 自动解锁；token 不进入命令行参数或日志。"""
    from my_jarvis.gateway.app import TOKEN

    if not TOKEN:
        raise AgentPwdError("unlock_failed", "网关 token 不可用，无法自动解锁")
    started = await start_pty("unlock")
    session = get_pty(started["sid"])
    if session is None:
        raise AgentPwdError("unlock_failed", "无法启动自动解锁会话")
    write_pty(started["sid"], (TOKEN + "\n").encode("utf-8"))
    try:
        await asyncio.wait_for(session.proc.wait(), timeout=15)
    except TimeoutError:
        await session.kill()
        raise AgentPwdError("unlock_failed", "自动解锁超时") from None
    state = await status()
    if not state["unlocked"]:
        raise AgentPwdError(
            20, "自动解锁失败，请检查网关 token 是否为 jarvis 保险库主密码"
        )


async def ensure_unlocked() -> dict:
    try:
        state = await status()
    except AgentPwdError as e:
        if e.code != 20:
            raise
        state = None
    if state is not None and state["unlocked"]:
        return state
    await auto_unlock()
    state = await status()
    if not state["unlocked"]:
        raise AgentPwdError(20, "jarvis 保险库未解锁")
    return state


async def prepare_add(cred_type: str, label: str, tags: list[str]) -> None:
    await ensure_unlocked()
    validate_new_credential(cred_type, label, tags)
    if any(x["label"] == label for x in await list_credentials()):
        raise AgentPwdError("exists", f"凭据 {label} 已存在，请使用修改")


async def prepare_update(cred_type: str, label: str, tags: list[str]) -> None:
    await ensure_unlocked()
    validate_update_credential(cred_type, label, tags, await list_credentials())


async def rename_credential(label: str, new_label: str) -> dict:
    """重命名凭据标签；ID、秘密与历史保持不变（cred rename）。"""
    label = _validate_label(label)
    new_label = _validate_label(new_label)
    await ensure_unlocked()
    existing = {x["label"] for x in await list_credentials()}
    if label not in existing:
        raise AgentPwdError("not_found", f"凭据 {label} 不存在")
    if new_label != label and new_label in existing:
        raise AgentPwdError("exists", f"凭据 {new_label} 已存在")
    if new_label == label:
        return {"status": "renamed", "label": label, "unchanged": True}
    try:
        data = await run_cli(["cred", "rename", label, new_label])
    except AgentPwdError:
        store_audit("agent_pwd.rename", new_label, 1)
        raise
    store_audit("agent_pwd.rename", new_label, 0)
    if not isinstance(data, dict):
        raise AgentPwdError("bad_output", "agent-pwd cred rename 返回格式异常")
    cached = _VERIFY_RESULTS.pop(label, None)
    if cached:
        _VERIFY_RESULTS[new_label] = cached
    return data


def _tags_arg(tags: list[str]) -> str:
    return ",".join(str(t).strip() for t in tags if str(t).strip())


async def _spawn_pty(args: list[str], action: str, label: str = "") -> dict:
    """启动无日志的隐藏输入 PTY；调用方负责构造已校验的 argv。"""
    from my_jarvis.terminal.manager import (
        TermSession,
        _winpty_process_cls,
        _WinPtyProcess,
    )

    sid = uuid.uuid4().hex[:12]
    argv = _argv(args)
    cwd = str(Path.home())
    if sys.platform == "win32":
        pty_cls = _winpty_process_cls()
        if pty_cls is None:
            raise AgentPwdError(
                "pty_unavailable", "Windows 需要 pywinpty 才能安全输入密码"
            )
        proc = _WinPtyProcess(
            pty_cls.spawn(argv, cwd=cwd, env=_env(), dimensions=(24, 120))
        )
        master = None
        mode = "winpty"
    else:
        import pty

        master, slave = pty.openpty()
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=cwd,
            env=_env(),
            start_new_session=True,
        )
        os.close(slave)
        mode = "pty"
    session = TermSession(
        sid=sid,
        argv=argv,
        cwd=cwd,
        master_fd=master,
        proc=proc,
        log_path=None,
        mode=mode,
    )
    session.manager = None  # 不注册到通用终端，不落终端日志

    async def _on_exit(s):
        _PTY_SESSIONS.pop(s.sid, None)
        store_audit("agent_pwd." + action, label, s.exit_code)

    session.on_exit = _on_exit
    _PTY_SESSIONS[sid] = session
    session.start()
    asyncio.create_task(_expire_session(sid))
    return {"sid": sid, "action": action, "vault": VAULT}


async def start_pty(
    action: str, cred_type: str = "", label: str = "", tags: list[str] | None = None
) -> dict:
    """启动无日志的隐藏输入 PTY：添加/修改走 cred add，解锁走 unlock。"""
    tags = tags or []
    if action == "unlock":
        args = ["unlock", "--duration", "30m"]
    elif action in ("add", "update"):
        validate_new_credential(cred_type, label, tags)
        args = ["cred", "add", cred_type, label, "--tags", _tags_arg(tags)]
    else:
        raise AgentPwdError("bad_action", "未知凭据操作")
    return await _spawn_pty(args, action, label)


async def start_verify_pty(label: str, cred_type: str, fields: list[str]) -> dict:
    """用 cred verify 启动验证 PTY；字段选择先经白名单校验。

    结果由服务端从 PTY 输出解析写入 _VERIFY_RESULTS，前端无需渲染终端。
    """
    await ensure_unlocked()
    args = build_verify_args(label, cred_type, fields)
    started = await _spawn_pty(args, "verify", label)
    session = get_pty(started["sid"])
    if session is not None:
        _attach_verify_capture(session, label)
    return started


async def _expire_session(sid: str) -> None:
    await asyncio.sleep(_PTY_TTL)
    session = _PTY_SESSIONS.get(sid)
    if session is not None and not session.exited:
        await session.kill()


def get_pty(sid: str):
    return _PTY_SESSIONS.get(sid)


def write_pty(sid: str, data: bytes) -> None:
    session = _PTY_SESSIONS.get(sid)
    if session is not None:
        session.write_input(data)


def store_audit(action: str, label: str, exit_code: int | None) -> None:
    """管理审计只记录动作/标签/退出码，不记录输入输出。"""
    try:
        from my_jarvis.gateway.app import store

        store.audit(
            "web",
            "agent-pwd-jarvis",
            action,
            {"label": label, "vault": VAULT},
            "allow",
            "user_initiated",
            exit_code=exit_code,
        )
    except Exception:
        log.warning("credential management audit failed", exc_info=True)


class _VerifyOutputCapture:
    """收集验证 PTY 的输出供结果解析；不记录输入，也不持久化输出。"""

    def __init__(self):
        self.text = ""

    async def send_json(self, message):
        if message.get("t") == "o":
            try:
                self.text += base64.b64decode(message.get("d") or "").decode(
                    "utf-8", errors="replace"
                )
            except Exception:  # noqa: BLE001, S110 — 解码失败的输出块直接丢弃，不影响会话
                pass


_VERIFY_MATCH_RE = re.compile(r'"match"\s*:\s*(true|false)')
_VERIFY_MESSAGE_RE = re.compile(r'"message"\s*:\s*"([^"]{0,200})"')


def _parse_verify_result(text: str) -> dict:
    """从 cred verify 的 PTY 输出解析结论；只保留状态与时间，不保留输出文本。"""
    checked_at = datetime.now().isoformat()
    m = _VERIFY_MATCH_RE.search(text)
    if m is not None:
        if m.group(1) == "true":
            return {"status": "valid", "checked_at": checked_at}
        return {
            "status": "invalid",
            "checked_at": checked_at,
            "message": "字段值与保险库不一致",
        }
    err = _VERIFY_MESSAGE_RE.search(text)
    return {
        "status": "failed",
        "checked_at": checked_at,
        "message": err.group(1) if err else "验证未完成",
    }


def _attach_verify_capture(session: Any, label: str) -> None:
    """给验证 PTY 附加输出捕获，进程退出时把结果写入 _VERIFY_RESULTS。"""
    capture = _VerifyOutputCapture()
    session.clients.add(capture)
    if session.exited:
        _VERIFY_RESULTS[label] = _parse_verify_result(capture.text)
        session.clients.discard(capture)
        return
    original_on_exit = session.on_exit

    async def _on_exit(s: Any) -> None:
        _VERIFY_RESULTS[label] = _parse_verify_result(capture.text)
        if original_on_exit is not None:
            await original_on_exit(s)

    session.on_exit = _on_exit


async def verify(label: str, cred_type: str) -> dict:
    """固定只读验证；不接受任意 SQL/命令。"""
    label = _validate_label(label)
    _validate_type(cred_type)
    await ensure_unlocked()
    if cred_type == "db":
        args = ["sql", "query", "--cred", label, "--", "SELECT 1"]
    elif cred_type == "redis":
        args = ["redis", "cmd", "--cred", label, "--", "DBSIZE"]
    elif cred_type == "ssh":
        args = ["ssh", "exec", "--cred", label, "--", "true"]
    else:
        result = {
            "status": "unsupported",
            "message": "该类型暂不支持有效性验证；web 需绑定登录脚本，envvar 仅能验证注入",
        }
        _VERIFY_RESULTS[label] = result
        return result
    started = asyncio.get_running_loop().time()
    try:
        await run_cli(args, timeout=20)
    except AgentPwdError as e:
        result = {
            "status": "invalid" if e.code == 40 else "failed",
            "error_code": e.code,
            "message": e.message[:200],
        }
        _VERIFY_RESULTS[label] = result
        store_audit("agent_pwd.verify", label, 1)
        raise
    result = {
        "status": "valid",
        "duration_ms": int((asyncio.get_running_loop().time() - started) * 1000),
        "checked_at": datetime.now().isoformat(),
    }
    _VERIFY_RESULTS[label] = result
    store_audit("agent_pwd.verify", label, 0)
    return result
