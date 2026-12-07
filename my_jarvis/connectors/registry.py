"""连接器注册器：一个连接器 = 一个 MCP Server 注册项。

连接器回答"接到哪个外部系统"：凭据、登录态、传输方式都在这一层，
它暴露的工具由对方 MCP server 决定（my-jarvis 作为 MCP 客户端）。

落盘形态 connectors/<id>.yaml：
  kind: connector
  id / name / description
  transport: stdio | sse | http
  stdio: {command, args, cwd, env}        # transport=stdio
  url / headers                            # transport=sse|http
  credentials: [API_TOKEN, COOKIE]         # 敏感值名；值存 keyring，YAML 不落明文
  credential_target: env | header          # 凭据注入位置
  tool_filter: {allow: [], block: []}
  timeout: 10
  status: active | disabled

凭据取值：keyring.get_password("my-jarvis", "connector/<id>/<NAME>")
（与企微凭据同机制，见 entrances/wecom.py:12）。对外返回的结构体
只报 has_value，永不携带凭据本体。
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from my_jarvis.netpolicy import plain_http_problem

TRANSPORTS = ("stdio", "sse", "http")
STATUSES = ("active", "disabled")
CRED_TARGETS = ("env", "header")
KEYRING_SERVICE = "my-jarvis"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")


def cred_ref(connector_id: str, name: str) -> str:
    """凭据在 keyring 中的 key（service 固定为 my-jarvis）。"""
    return f"connector/{connector_id}/{name}"


def read_credential(connector_id: str, name: str) -> str | None:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, cred_ref(connector_id, name)) or None
    except Exception:  # noqa: BLE001  # 无钥匙串后端（CI/容器）
        return None


def write_credential(connector_id: str, name: str, value: str) -> None:
    import keyring
    keyring.set_password(KEYRING_SERVICE, cred_ref(connector_id, name), value)


def delete_credential(connector_id: str, name: str) -> None:
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, cred_ref(connector_id, name))
    except Exception:  # noqa: BLE001  # 本就不存在
        pass


@dataclass
class ConnectorDef:
    manifest: dict[str, Any]
    path: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.manifest["id"]

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    @property
    def transport(self) -> str:
        return self.manifest.get("transport") or "stdio"

    @property
    def stdio(self) -> dict:
        return self.manifest.get("stdio") or {}

    @property
    def url(self) -> str:
        return self.manifest.get("url") or ""

    @property
    def headers(self) -> dict:
        return self.manifest.get("headers") or {}

    @property
    def credentials(self) -> list[str]:
        creds = self.manifest.get("credentials") or []
        if isinstance(creds, dict):     # 兼容 {NAME: ref} 写法
            return list(creds)
        return [str(c) for c in creds]

    @property
    def credential_target(self) -> str:
        return self.manifest.get("credential_target") or "env"

    @property
    def tool_filter(self) -> dict:
        return self.manifest.get("tool_filter") or {}

    @property
    def timeout(self) -> float:
        return float(self.manifest.get("timeout") or 10)

    @property
    def status(self) -> str:
        return self.manifest.get("status", "active")

    def is_active(self) -> bool:
        return self.status == "active"

    def resolved_credentials(self) -> dict[str, str]:
        """解引用 keyring（仅连接时调用；结果不入日志、不出 API）。"""
        out = {}
        for n in self.credentials:
            v = read_credential(self.id, n)
            if v:
                out[n] = v
        return out

    def brief(self) -> dict:
        """对外视图：凭据只报有无，不报内容。"""
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "transport": self.transport, "stdio": self.stdio, "url": self.url,
            "headers": self.headers, "credential_target": self.credential_target,
            "credentials": [{"name": n, "has_value": read_credential(self.id, n) is not None}
                            for n in self.credentials],
            "tool_filter": self.tool_filter, "timeout": self.timeout,
            "status": self.status,
        }


def _dir() -> Path:
    import my_jarvis.gateway.paths as paths
    return paths.CONNECTORS_DIR


def load_connectors() -> list[ConnectorDef]:
    base = _dir()
    if not base.exists():
        return []
    out = []
    for f in sorted(base.glob("*.yaml")):
        try:
            m = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        if not isinstance(m, dict) or m.get("kind") not in (None, "connector"):
            continue
        m.setdefault("id", f.stem)
        m.setdefault("kind", "connector")
        out.append(ConnectorDef(manifest=m, path=f))
    return out


def get_connector(cid: str) -> ConnectorDef | None:
    return next((c for c in load_connectors() if c.id == cid), None)


def validate_connector(data: dict) -> list[str]:
    errs: list[str] = []
    if not _ID_RE.match(str(data.get("id") or "")):
        errs.append("id 须为 3-64 位小写字母/数字/连字符，且以字母或数字开头")
    if not (data.get("name") or "").strip():
        errs.append("name 必填")
    transport = data.get("transport") or "stdio"
    if transport not in TRANSPORTS:
        errs.append(f"transport 须为 {'/'.join(TRANSPORTS)}")
    elif transport == "stdio":
        stdio = data.get("stdio")
        if not isinstance(stdio, dict) or not (stdio.get("command") or "").strip():
            errs.append("stdio.command 必填（启动 MCP server 的可执行程序）")
        elif stdio.get("args") is not None and not isinstance(stdio["args"], list):
            errs.append("stdio.args 须为数组")
        elif stdio.get("env") is not None and not isinstance(stdio["env"], dict):
            errs.append("stdio.env 须为对象")
    else:
        url = str(data.get("url") or "")
        # SSE / Streamable HTTP 端点：连接器凭据会注入请求头——公网主机的明文 http 等于
        # 明文外发凭据与工具参数，只放行本机/内网的 http 与任意 https
        problem = plain_http_problem(url)
        if problem:
            errs.append(f"url 不合法：{problem}")
    if data.get("credential_target") and data["credential_target"] not in CRED_TARGETS:
        errs.append(f"credential_target 须为 {'/'.join(CRED_TARGETS)}")
    creds = data.get("credentials")
    if creds is not None:
        if not isinstance(creds, (list, dict)):
            errs.append("credentials 须为名称数组")
        else:
            for n in (list(creds) if isinstance(creds, dict) else creds):
                if not _NAME_RE.match(str(n)):
                    errs.append(f"凭据名 {n!r} 非法（字母开头，字母数字下划线连字符）")
    tf = data.get("tool_filter")
    if tf is not None:
        if not isinstance(tf, dict):
            errs.append("tool_filter 须为对象 {allow, block}")
        else:
            for k in ("allow", "block"):
                if tf.get(k) is not None and not isinstance(tf[k], list):
                    errs.append(f"tool_filter.{k} 须为数组")
    if data.get("status") and data["status"] not in STATUSES:
        errs.append(f"status 须为 {'/'.join(STATUSES)}")
    return errs


def _executable_exists(cmd: str) -> bool:
    import shutil
    from pathlib import Path
    if not cmd:
        return False
    return shutil.which(cmd) is not None or Path(cmd).expanduser().is_file()


def normalize_stdio(stdio: dict) -> dict:
    """宽容归一：整行命令可拆、~ 可展开。

    用户心智里"命令"是一整行（`npx -y pkg ~/Documents`），而 spawn 要的是
    可执行程序 + 参数数组。这里把整行拆开（除非整串本身是个存在的可执行
    文件——带空格的路径也算），并把 args/cwd 里的 `~` 展开成绝对路径
    （spawn 不走 shell，不展开的话 server 收到的是字面 `~/...`）。
    """
    import shlex
    command = str(stdio.get("command") or "").strip()
    args = [str(a) for a in (stdio.get("args") or [])]
    if command and " " in command and not _executable_exists(command):
        try:
            parts = shlex.split(command)
        except ValueError:            # 引号不配对等——交给 spawn 报错
            parts = [command]
        if len(parts) > 1:
            command, args = parts[0], parts[1:] + args
    out = {"command": command,
           "args": [str(Path(a).expanduser()) if a.startswith("~") else a for a in args],
           "cwd": str(stdio.get("cwd") or "") or "",
           "env": dict(stdio.get("env") or {})}
    if out["cwd"].startswith("~"):
        out["cwd"] = str(Path(out["cwd"]).expanduser())
    if out["command"].startswith("~"):
        out["command"] = str(Path(out["command"]).expanduser())
    return out


def write_connector(cid: str, data: dict) -> ConnectorDef:
    base = _dir()
    base.mkdir(parents=True, exist_ok=True)
    transport = data.get("transport") or "stdio"
    manifest: dict[str, Any] = {
        "id": cid,
        "kind": "connector",
        "name": data.get("name") or cid,
        "description": data.get("description", ""),
        "transport": transport,
        "credentials": [str(n) for n in (list(data.get("credentials") or [])
                                         if not isinstance(data.get("credentials"), dict)
                                         else list(data["credentials"]))],
        "credential_target": data.get("credential_target") or "env",
        "tool_filter": data.get("tool_filter") or {},
        "timeout": float(data.get("timeout") or 10),
        "status": data.get("status", "active"),
    }
    if transport == "stdio":
        manifest["stdio"] = normalize_stdio(data.get("stdio") or {})
    else:
        manifest["url"] = data.get("url", "")
        manifest["headers"] = dict(data.get("headers") or {})
    (base / f"{cid}.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return get_connector(cid) or ConnectorDef(manifest, base / f"{cid}.yaml")


def create_connector(data: dict) -> ConnectorDef:
    cid = str(data.get("id") or "")
    errs = validate_connector(data)
    if errs:
        raise ValueError("; ".join(errs))
    if get_connector(cid) is not None:
        raise ValueError(f"连接器 {cid} 已存在")
    return write_connector(cid, data)


def update_connector(cid: str, data: dict) -> ConnectorDef | None:
    c = get_connector(cid)
    if c is None:
        return None
    merged = {**c.manifest, **{k: v for k, v in data.items() if v is not None}, "id": cid}
    errs = validate_connector(merged)
    if errs:
        raise ValueError("; ".join(errs))
    return write_connector(cid, merged)


def set_connector_status(cid: str, status: str) -> ConnectorDef | None:
    if status not in STATUSES:
        raise ValueError(f"invalid status: {status}")
    return update_connector(cid, {"status": status})


def delete_connector(cid: str) -> bool:
    c = get_connector(cid)
    if c is None:
        return False
    for n in c.credentials:
        delete_credential(cid, n)
    c.path.unlink()
    return True
