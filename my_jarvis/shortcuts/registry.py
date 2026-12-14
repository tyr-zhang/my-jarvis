"""快捷指令注册器：用户存下来的、带参数、可一句话唤起的**脚本**。

与既有概念的分工：
- 技能   = 方法论文档（教 agent 怎么做），不执行
- 工作流 = 多节点编排 SOP（节点图 + 人工闸门）
- 快捷指令 = 单个脚本（一步到位），按「一级/二级」分类归档

落盘形态（脚本本体与元数据分离，便于录制产物直接落地）：
  shortcuts/<id>/
    manifest.yaml
      kind: shortcut
      id / name / description
      category / subcategory          # 一级预置（CATEGORIES）+ 二级自由
      script: {kind, file, risk, timeout}
      params: {name: {type, default, required, description}}
      status: active|disabled
      recorded_from: manual|browser|ui
    script.sh | script.js | script.py | script.applescript

脚本文本在执行前按 {{params.x}} 插值（文本类）；python 类通过 JARVIS_PARAMS
环境变量接收参数 JSON（避免把参数拼进源码）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

CATEGORIES = ("办公", "文件", "系统", "网页", "开发", "其他")
SCRIPT_KINDS = ("shell", "applescript", "jxa", "python", "playwright", "prompt")
RISK_LEVELS = ("readonly", "write", "destructive", "network")
STATUSES = ("active", "disabled")
RECORDED_FROM = ("manual", "browser", "ui")

_EXT = {
    "shell": ".sh",
    "applescript": ".applescript",
    "jxa": ".js",
    "python": ".py",
    "playwright": ".sh",
    "prompt": ".md",
}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")


@dataclass
class ShortcutDef:
    manifest: dict[str, Any]
    root: Path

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
    def category(self) -> str:
        return self.manifest.get("category") or "其他"

    @property
    def subcategory(self) -> str:
        return self.manifest.get("subcategory") or ""

    @property
    def script(self) -> dict:
        return self.manifest.get("script") or {}

    @property
    def script_kind(self) -> str:
        return self.script.get("kind") or "shell"

    @property
    def risk(self) -> str:
        # prompt 类型：派发本身无直接副作用（agent 的工具调用各自过权限引擎），
        # 缺省 readonly；manifest 显式声明的等级优先
        return self.script.get("risk") or (
            "readonly" if self.script_kind == "prompt" else "write"
        )

    @property
    def timeout(self) -> int:
        return int(self.script.get("timeout") or 120)

    @property
    def params(self) -> dict:
        return self.manifest.get("params") or {}

    @property
    def status(self) -> str:
        return self.manifest.get("status", "active")

    @property
    def recorded_from(self) -> str:
        return self.manifest.get("recorded_from", "manual")

    @property
    def script_path(self) -> Path:
        """脚本本体路径。manifest 可被手工编辑，故钉在 root 内——
        `file: ../../x` 这类相对路径不得逃出快捷指令目录。"""
        name = self.script.get("file") or f"script{_EXT.get(self.script_kind, '.sh')}"
        p = (self.root / name).resolve()
        if p == self.root.resolve() or self.root.resolve() not in p.parents:
            return self.root / f"script{_EXT.get(self.script_kind, '.sh')}"
        return p

    def is_active(self) -> bool:
        return self.status == "active"

    def script_text(self) -> str:
        p = self.script_path
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def fill_defaults(self, given: dict) -> dict:
        merged = {}
        for name, spec in self.params.items():
            if name in given:
                merged[name] = given[name]
            elif isinstance(spec, dict) and "default" in spec:
                merged[name] = spec["default"]
        return merged

    def missing_required(self, given: dict) -> list[str]:
        return [
            n
            for n, s in self.params.items()
            if isinstance(s, dict)
            and s.get("required")
            and n not in given
            and "default" not in s
        ]


def _source_dirs() -> list[Path]:
    import my_jarvis.gateway.paths as paths

    builtin = Path(__file__).parent.parent.parent / "shortcuts"
    return [paths.SHORTCUTS_DIR, builtin]


_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def safe_script_file(name: object, kind: str | None = None) -> str:
    """脚本文件名只允许是目录内的单个普通文件名。

    `Path` 对绝对路径会丢掉前半段、对 `../` 会向上走：`script.file` 来自请求体
    与可手工编辑的 manifest，不校验就能把文件写到快捷指令目录之外（包括
    permissions.yaml）。不合法时回落到该语言的默认文件名。
    """
    text = str(name or "")
    default = f"script{_EXT.get(kind or 'shell', '.sh')}"
    if not text or not _FILE_RE.fullmatch(text) or text in (".", ".."):
        return default
    return text


def _from_dir(root: Path) -> ShortcutDef | None:
    mf = root / "manifest.yaml"
    if not mf.exists():
        return None
    try:
        m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    except Exception:
        return None
    if not isinstance(m, dict) or m.get("kind") not in (None, "shortcut"):
        return None
    m.setdefault("id", root.name)
    m.setdefault("kind", "shortcut")
    return ShortcutDef(manifest=m, root=root)


def load_shortcuts() -> list[ShortcutDef]:
    out, seen = [], set()
    for base in _source_dirs():
        if not base.exists():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            s = _from_dir(d)
            if s and s.id not in seen:
                seen.add(s.id)
                out.append(s)
    return out


def get_shortcut(sc_id: str) -> ShortcutDef | None:
    return next((s for s in load_shortcuts() if s.id == sc_id), None)


def category_tree() -> list[dict]:
    """一级/二级分类树（含计数），供控制台左侧导航。一级始终给全预置项。"""
    items = load_shortcuts()
    tree = []
    for cat in CATEGORIES:
        subs: dict[str, int] = {}
        for s in items:
            if s.category != cat:
                continue
            subs[s.subcategory] = subs.get(s.subcategory, 0) + 1
        tree.append(
            {
                "category": cat,
                "count": sum(subs.values()),
                "subcategories": [
                    {"name": k, "count": v} for k, v in sorted(subs.items())
                ],
            }
        )
    return tree


def validate_shortcut(data: dict) -> list[str]:
    errs: list[str] = []
    if not _ID_RE.match(str(data.get("id") or "")):
        errs.append("id 须为 3-64 位小写字母/数字/连字符，且以字母或数字开头")
    if not (data.get("name") or "").strip():
        errs.append("name 必填（给用户看的名字）")
    if not (data.get("description") or "").strip():
        errs.append("description 必填（一句话说明用途，供 agent 命中匹配）")
    if data.get("category") and data["category"] not in CATEGORIES:
        errs.append(f"category 须为 {'/'.join(CATEGORIES)}")
    if len(str(data.get("subcategory") or "")) > 32:
        errs.append("subcategory 不超过 32 字")
    script = data.get("script")
    if not isinstance(script, dict):
        errs.append("script 须为对象 {kind, risk, timeout}")
    else:
        if script.get("kind") not in SCRIPT_KINDS:
            errs.append(f"script.kind 须为 {'/'.join(SCRIPT_KINDS)}")
        if script.get("risk") and script["risk"] not in RISK_LEVELS:
            errs.append(f"script.risk 须为 {'/'.join(RISK_LEVELS)}")
        if script.get("file") and safe_script_file(script["file"]) != script["file"]:
            errs.append("script.file 须为快捷指令目录内的普通文件名（不含路径分隔符）")
    if not (data.get("script_text") or "").strip():
        errs.append("脚本内容必填")
    if data.get("status") and data["status"] not in STATUSES:
        errs.append(f"status 须为 {'/'.join(STATUSES)}")
    params = data.get("params")
    if params is not None and not isinstance(params, dict):
        errs.append("params 须为对象")
    browser = data.get("browser")
    if browser is not None:
        from my_jarvis.browser_sessions import (
            BrowserSessionError,
            normalize_browser_config,
        )
        try:
            normalize_browser_config(browser)
        except BrowserSessionError as e:
            errs.append(str(e))
    # 登录引用组合：业务失败且输出命中 login_when → 自动执行 login 快捷指令后重试
    login = str(data.get("login") or "").strip()
    if login:
        if not _ID_RE.match(login):
            errs.append("login 须为合法快捷指令 id（3-64 位小写字母/数字/连字符）")
        elif login == str(data.get("id") or ""):
            errs.append("login 不能引用自身（防递归）")
        retries = data.get("login_retries")
        if retries is not None and (
            not isinstance(retries, int) or isinstance(retries, bool)
            or retries < 0 or retries > 5
        ):
            errs.append("login_retries 须为 0-5 的整数")
        when = data.get("login_when")
        if when is not None and (
            not isinstance(when, str) or len(when) > 200
        ):
            errs.append("login_when 须为不超过 200 字的正则")
    return errs


def write_shortcut(sc_id: str, data: dict) -> ShortcutDef:
    """落盘 manifest + 脚本本体。data 需含 script_text。"""
    import my_jarvis.gateway.paths as paths

    if not _ID_RE.match(str(sc_id or "")):
        raise ValueError("快捷指令 id 非法")
    root = paths.SHORTCUTS_DIR / sc_id
    root.mkdir(parents=True, exist_ok=True)

    script_in = dict(data.get("script") or {})
    kind = script_in.get("kind") or "shell"
    fname = safe_script_file(script_in.get("file"), kind)
    (root / fname).write_text(data.get("script_text") or "", encoding="utf-8")

    manifest = {
        "id": sc_id,
        "kind": "shortcut",
        "version": int(data.get("version", 1)),
        "name": data.get("name") or sc_id,
        "description": data.get("description", ""),
        "category": data.get("category") or "其他",
        "subcategory": data.get("subcategory") or "",
        "script": {
            "kind": kind,
            "file": fname,
            "risk": script_in.get("risk") or "write",
            "timeout": int(script_in.get("timeout") or 120),
        },
        "params": data.get("params") or {},
        "status": data.get("status", "active"),
        "recorded_from": data.get("recorded_from", "manual"),
    }
    # 登录引用组合（可选字段：仅配置了才落 manifest）
    if str(data.get("login") or "").strip():
        manifest["login"] = str(data["login"]).strip()
        if data.get("login_when"):
            manifest["login_when"] = str(data["login_when"])
        manifest["login_retries"] = int(data.get("login_retries", 1))
    if data.get("browser") is not None:
        from my_jarvis.browser_sessions import normalize_browser_config
        manifest["browser"] = normalize_browser_config(data["browser"])
    (root / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return get_shortcut(sc_id) or ShortcutDef(manifest, root)


def create_shortcut(data: dict) -> ShortcutDef:
    sc_id = str(data.get("id") or "")
    errs = validate_shortcut(data)
    if errs:
        raise ValueError("; ".join(errs))
    if get_shortcut(sc_id) is not None:
        raise ValueError(f"快捷指令 {sc_id} 已存在")
    return write_shortcut(sc_id, data)


def update_shortcut(sc_id: str, data: dict) -> ShortcutDef | None:
    s = get_shortcut(sc_id)
    if s is None:
        return None
    script = {
        **s.script,
        **{k: v for k, v in (data.get("script") or {}).items() if v is not None},
    }
    if (data.get("script") or {}).get("kind") and data["script"][
        "kind"
    ] != s.script_kind:
        script.pop("file", None)
    if (
        script.get("file")
        and safe_script_file(script["file"], script.get("kind")) != script["file"]
    ):
        script.pop("file", None)
    merged = {
        "id": sc_id,
        "version": int(s.manifest.get("version", 1)) + 1,
        "name": data.get("name", s.name),
        "description": data.get("description", s.description),
        "category": data.get("category", s.category),
        "subcategory": data.get("subcategory", s.subcategory),
        "script": script,
        "params": data.get("params") if data.get("params") is not None else s.params,
        "status": data.get("status", s.status),
        "recorded_from": s.recorded_from,
        # 登录引用：UI 传空串 = 清除；不传 = 维持原值
        "login": data.get("login")
        if data.get("login") is not None
        else s.manifest.get("login"),
        "login_when": data.get("login_when")
        if data.get("login_when") is not None
        else s.manifest.get("login_when"),
        "login_retries": data.get("login_retries")
        if data.get("login_retries") is not None
        else s.manifest.get("login_retries"),
        "script_text": (
            data.get("script_text")
            if data.get("script_text") is not None
            else s.script_text()
        ),
    }
    errs = validate_shortcut(merged)
    if errs:
        raise ValueError("; ".join(errs))
    old_file = s.script_path
    out = write_shortcut(sc_id, merged)
    if old_file.exists() and old_file != out.script_path:
        old_file.unlink()
        out = get_shortcut(sc_id) or out
    return out


def set_shortcut_status(sc_id: str, status: str) -> ShortcutDef | None:
    """启用/禁用。内置（随包）快捷指令先拷贝用户副本再改（同 skills 的做法）。"""
    if status not in STATUSES:
        raise ValueError(f"invalid status: {status}")
    s = get_shortcut(sc_id)
    if s is None:
        return None
    import shutil

    import my_jarvis.gateway.paths as paths

    if s.root.parent != paths.SHORTCUTS_DIR:
        target = paths.SHORTCUTS_DIR / sc_id
        target.mkdir(parents=True, exist_ok=True)
        for f in s.root.iterdir():
            if f.is_file():
                shutil.copy2(f, target / f.name)
        s = _from_dir(target) or s
    merged = {**s.manifest, "status": status}
    (s.root / "manifest.yaml").write_text(
        yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return get_shortcut(sc_id)


def delete_shortcut(sc_id: str) -> bool:
    """删除用户目录下的快捷指令（内置不可删，只能禁用）。"""
    import shutil

    import my_jarvis.gateway.paths as paths

    s = get_shortcut(sc_id)
    if s is None or s.root.parent != paths.SHORTCUTS_DIR:
        return False
    shutil.rmtree(s.root)
    return True


EXPORT_FORMAT = "jarvis-shortcuts"
EXPORT_VERSION = 1


def export_shortcuts(ids: list[str] | None = None) -> dict:
    """导出为可搬运的 JSON 载荷（ids=None 全量；否则只导指定 id）。

    每条 = manifest 全字段 + 脚本正文（script_text）。内置（随包）快捷指令
    也在清单里，导入端会把它们写成用户目录的用户副本（同禁用内置的拷贝做法）。
    """
    items = load_shortcuts()
    if ids is not None:
        wanted = {str(i) for i in ids}
        items = [s for s in items if s.id in wanted]
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "shortcuts": [{**s.manifest, "script_text": s.script_text()} for s in items],
    }


def import_shortcuts(items: list, mode: str = "skip") -> dict:
    """把导出载荷里的条目写入用户目录（write_shortcut 只落 SHORTCUTS_DIR）。

    mode: skip——同 id 已存在则跳过；overwrite——覆盖。
    逐条校验（validate_shortcut），单条失败不阻断其余；返回四类清单。
    """
    if mode not in ("skip", "overwrite"):
        raise ValueError("mode 须为 skip/overwrite")
    created: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []
    failed: list[dict] = []
    for raw in items:
        if not isinstance(raw, dict):
            failed.append({"id": "", "error": "条目须为对象"})
            continue
        data = dict(raw)
        sc_id = str(data.get("id") or "")
        errs = validate_shortcut(data)
        if errs:
            failed.append({"id": sc_id, "error": "; ".join(errs)})
            continue
        try:
            exists = get_shortcut(sc_id) is not None
            if exists and mode == "skip":
                skipped.append(sc_id)
                continue
            write_shortcut(sc_id, data)
            (updated if exists else created).append(sc_id)
        except Exception as e:  # noqa: BLE001
            failed.append({"id": sc_id, "error": str(e)})
    return {"created": created, "updated": updated,
            "skipped": skipped, "failed": failed}


def shortcut_prompt_section() -> str:
    """系统提示词注入：active 快捷指令清单，按一级/二级分类分组。"""
    active = [s for s in load_shortcuts() if s.is_active()]
    if not active:
        return ""
    groups: dict[str, list[ShortcutDef]] = {}
    for s in active:
        key = s.category + (" / " + s.subcategory if s.subcategory else "")
        groups.setdefault(key, []).append(s)
    lines = []
    for key in sorted(groups):
        lines.append(f"【{key}】")
        for s in groups[key]:
            ps = ", ".join(s.params) or "无"
            lines.append(f"- {s.id}（{s.name}）: {s.description}（参数: {ps}）")
    return (
        "\n[已注册快捷指令——命中即把 id 与参数（params_json）交给 execute_shortcuts]\n"
        + "\n".join(lines)
    )
