"""开发区与编码代理档案注册器。

概念分工：
- 开发区 = 一个命名的代码目录 + 代理运行历史（devzones/<id>/manifest.yaml）
- 代理档案 = 怎么调用某个编码 CLI（agents/<name>.yaml，命令模板数组）

命令模板以**数组**存（不经 shell 拼接，没有注入面）；`{prompt}` 是唯一占位符。
用户目录的档案覆盖随包内置档案（与技能的 builtin/user 优先级同款）。
"""
from __future__ import annotations
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

_ZONE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
_AGENT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
RISK_LEVELS = ("readonly", "write", "destructive")


@dataclass
class ZoneDef:
    manifest: dict[str, Any]
    root: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.manifest["id"]

    @property
    def workdir(self) -> str:
        return self.manifest.get("workdir") or ""

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    def brief(self) -> dict:
        return {"id": self.id, "name": self.name, "workdir": self.workdir,
                "description": self.description,
                "created_at": self.manifest.get("created_at", "")}


@dataclass
class AgentProfile:
    manifest: dict[str, Any]
    path: Path
    builtin: bool

    @property
    def name(self) -> str:
        return self.manifest["name"]

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    @property
    def command(self) -> list[str]:
        return [str(a) for a in self.manifest.get("command") or []]

    @property
    def detect(self) -> str:
        return self.manifest.get("detect") or (self.command[0] if self.command else "")

    @property
    def timeout_min(self) -> int:
        return int(self.manifest.get("timeout_min") or 30)

    @property
    def risk(self) -> str:
        return self.manifest.get("risk") or "write"

    def installed(self) -> bool:
        return bool(self.detect) and shutil.which(self.detect) is not None

    def brief(self) -> dict:
        return {"name": self.name, "description": self.description,
                "command": self.command,
                "interactive": self.interactive_command,
                "detect": self.detect,
                "timeout_min": self.timeout_min, "risk": self.risk,
                "builtin": self.builtin, "installed": self.installed()}

    def expand(self, prompt: str) -> list[str]:
        return [a.replace("{prompt}", prompt) for a in self.command]

    @property
    def interactive_command(self) -> list[str]:
        """交互式调用形态。优先用显式声明的 interactive；缺省回落为
        去掉 {prompt} 参数（会留下 -p 等标志，可能不是交互形态——所以
        真正的交互式 CLI 都应显式声明）。"""
        ic = [str(a) for a in self.manifest.get("interactive") or []]
        if ic:
            return ic
        return [a for a in self.command if "{prompt}" not in a]


# ── 开发区 ──

def _zone_dirs() -> list[Path]:
    import my_jarvis.gateway.paths as paths
    return [paths.DEVZONES_DIR]


def load_zones() -> list[ZoneDef]:
    out = []
    for base in _zone_dirs():
        if not base.exists():
            continue
        for mf in sorted(base.glob("*/manifest.yaml")):
            try:
                m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(m, dict) or not m.get("id") or not m.get("workdir"):
                continue
            out.append(ZoneDef(manifest=m, root=mf.parent))
    return out


def get_zone(zid: str) -> ZoneDef | None:
    zid = str(zid or "").strip()
    return next((z for z in load_zones() if zid in (z.id, z.name)), None)


def validate_zone(data: dict) -> list[str]:
    errs: list[str] = []
    if not _ZONE_ID_RE.match(str(data.get("id") or "")):
        errs.append("id 须为 3-64 位小写字母/数字/连字符，且以字母或数字开头")
    if not (data.get("name") or "").strip():
        errs.append("name 必填")
    wd = str(data.get("workdir") or "")
    if not wd:
        errs.append("workdir 必填（代码仓库目录）")
    else:
        p = Path(wd).expanduser()
        if not p.is_absolute():
            p = Path.home() / wd
        if not p.is_dir():
            errs.append(f"workdir 不存在或不是目录: {wd}")
    return errs


def write_zone(zid: str, data: dict) -> ZoneDef:
    import my_jarvis.gateway.paths as paths
    root = paths.DEVZONES_DIR / zid
    (root / "runs").mkdir(parents=True, exist_ok=True)
    manifest = {"id": zid, "kind": "devzone",
                "name": data.get("name") or zid,
                "workdir": str(Path(data.get("workdir", "")).expanduser()),
                "description": data.get("description", ""),
                "created_at": data.get("created_at") or __import__("time").strftime("%Y-%m-%dT%H:%M:%S")}
    (root / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return get_zone(zid) or ZoneDef(manifest, root)


def create_zone(data: dict) -> ZoneDef:
    zid = str(data.get("id") or "")
    errs = validate_zone(data)
    if errs:
        raise ValueError("; ".join(errs))
    if get_zone(zid) is not None:
        raise ValueError(f"开发区 {zid} 已存在")
    return write_zone(zid, data)


def update_zone(zid: str, data: dict) -> ZoneDef | None:
    z = get_zone(zid)
    if z is None:
        return None
    merged = {**z.manifest, **{k: v for k, v in data.items() if v is not None}}
    errs = validate_zone(merged)
    if errs:
        raise ValueError("; ".join(errs))
    return write_zone(zid, merged)


def delete_zone(zid: str) -> bool:
    import shutil as _sh
    import my_jarvis.gateway.paths as paths
    z = get_zone(zid)
    if z is None or z.root.parent != paths.DEVZONES_DIR:
        return False
    _sh.rmtree(z.root)
    return True


# ── 代理档案 ──

def _builtin_agents_dir() -> Path:
    return Path(__file__).parent.parent.parent / "config" / "agents"


def _agent_dirs() -> list[Path]:
    """加载顺序：先 builtin 后 user——同名的后者覆盖前者。"""
    import my_jarvis.gateway.paths as paths
    return [_builtin_agents_dir(), paths.AGENTS_DIR]


def load_profiles() -> list[AgentProfile]:
    by_name: dict[str, AgentProfile] = {}
    for base in _agent_dirs():
        if not base.exists():
            continue
        for f in sorted(base.glob("*.yaml")):
            try:
                m = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(m, dict) or not m.get("name") or not m.get("command"):
                continue
            by_name[str(m["name"])] = AgentProfile(
                manifest=m, path=f, builtin=base != _agent_dirs()[1])
    return list(by_name.values())


def get_profile(name: str) -> AgentProfile | None:
    name = str(name or "").strip()
    return next((a for a in load_profiles() if a.name == name), None)


def validate_profile(data: dict) -> list[str]:
    errs: list[str] = []
    if not _AGENT_NAME_RE.match(str(data.get("name") or "")):
        errs.append("name 须为 2-64 位小写字母/数字/连字符")
    cmd = data.get("command")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) and a for a in cmd):
        errs.append("command 须为非空字符串数组")
    else:
        if not any("{prompt}" in a for a in cmd):
            errs.append("command 须含 {prompt} 占位符")
    if data.get("risk") and data["risk"] not in RISK_LEVELS:
        errs.append(f"risk 须为 {'/'.join(RISK_LEVELS)}")
    ic = data.get("interactive")
    if ic:                            # 空/缺省 = 未声明（回落去 {prompt} 形态）
        if not isinstance(ic, list) or not all(isinstance(a, str) and a for a in ic):
            errs.append("interactive 须为非空字符串数组")
    if data.get("timeout_min") is not None:
        try:
            if int(data["timeout_min"]) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errs.append("timeout_min 须为正整数（分钟）")
    return errs


def write_profile(name: str, data: dict) -> AgentProfile:
    """写入用户目录（覆盖同名内置档案的显示，内置文件不动）。"""
    import my_jarvis.gateway.paths as paths
    paths.AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {"name": name,
                "description": data.get("description", ""),
                "command": [str(a) for a in data.get("command") or []],
                "detect": data.get("detect") or "",
                "timeout_min": int(data.get("timeout_min") or 30),
                "risk": data.get("risk") or "write"}
    if data.get("interactive"):
        manifest["interactive"] = [str(a) for a in data["interactive"]]
    p = paths.AGENTS_DIR / f"{name}.yaml"
    p.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return AgentProfile(manifest, p, builtin=False)


def save_profile(data: dict) -> AgentProfile:
    name = str(data.get("name") or "")
    errs = validate_profile(data)
    if errs:
        raise ValueError("; ".join(errs))
    return write_profile(name, data)
