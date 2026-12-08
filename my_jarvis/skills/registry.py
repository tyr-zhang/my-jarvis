"""技能注册器：Claude Code Skill 形态——SKILL.md 指引文档。

技能 = 方法论（教 agent 怎么做一类事），不是可执行单元：
  skills/<name>/SKILL.md
    ---
    name: <name>
    description: 何时使用本技能的一句话（命中提示）
    triggers: [触发说法…]          # 可选
    status: active                 # 可选（默认 active）
    ---
    # markdown 正文：操作步骤/注意事项/参数约定，可引用 bundle 内脚本与参考资料

agent 通过 use_skill(name) 工具按需加载正文，随后用常规工具（受权限引擎管控）照做。
可执行的固化操作一律走工作流（含单步 inline）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

EXEC_TYPES = (
    "shell",
    "applescript",
    "jxa",
    "browser",
    "playwright",
)  # 兼容导出（workflow inline 用）
RISK_LEVELS = ("readonly", "write", "destructive", "network")
_DOC_EXTS = {".md", ".txt", ".sh", ".py", ".json", ".yaml", ".csv"}


def safe_skill_name(name: object) -> bool:
    """技能名会直接拼进技能目录路径（SKILLS_DIR / name）。

    市场安装的技能名来自仓库 SKILL.md 的 frontmatter——`../../evil` 之类的名字
    不拦，就会把 SKILL.md 写到技能目录之外。这里只拦路径语义（分隔符、`..`、
    前导点/横线、控制字符），不苛求命名风格，兼容社区技能包。
    """
    text = name if isinstance(name, str) else ""
    return (
        bool(text)
        and Path(text).name == text
        and text not in (".", "..")
        and not text.startswith((".", "-"))
        and len(text) <= 128
        and not any(ch in "/\\:" or ord(ch) < 32 for ch in text)
    )


@dataclass
class SkillDoc:
    root: Path
    name: str
    description: str = ""
    body: str = ""
    triggers: list[str] = field(default_factory=list)
    status: str = "active"
    files: list[str] = field(default_factory=list)  # bundle 内附件（相对路径）
    # 溯源（frontmatter 透出给 API/UI）：市场来源 / git 来源 / 本地已手改
    market_source: str = ""
    git_url: str = ""
    local_modified: bool = False

    def is_active(self) -> bool:
        return self.status == "active"

    @property
    def manifest(self) -> dict:  # 供统一视图 duck-type
        return {
            "id": self.name,
            "kind": "skill",
            "description": self.description,
            "status": self.status,
            "trigger_examples": self.triggers,
            "params": {},
        }

    @property
    def id(self) -> str:
        return self.name

    @property
    def kind(self) -> str:
        return "skill"

    @property
    def steps(self) -> list:
        return []

    @property
    def params(self) -> dict:
        return {}

    @property
    def trigger_examples(self) -> list:
        return self.triggers


def parse_skill_md(text: str) -> tuple[dict, str]:
    """SKILL.md → (frontmatter dict, 正文)。无 frontmatter 时返回空 dict。"""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                fm = yaml.safe_load(parts[1]) or {}
            except Exception:
                fm = {}
            return fm if isinstance(fm, dict) else {}, parts[2].lstrip("\n")
    return {}, text


def render_skill_md(fm: dict, body: str) -> str:
    return (
        "---\n"
        + yaml.safe_dump(
            {k: v for k, v in fm.items() if v not in (None, [], "")},
            allow_unicode=True,
            sort_keys=False,
        )
        + "---\n\n"
        + body.strip()
        + "\n"
    )


def _skill_from_dir(root: Path) -> SkillDoc | None:
    md = root / "SKILL.md"
    if not md.exists():
        return None
    fm, body = parse_skill_md(md.read_text(encoding="utf-8"))
    name = str(fm.get("name") or root.name)
    files = sorted(
        str(f.relative_to(root))
        for f in root.rglob("*")
        if f.is_file() and f.name != "SKILL.md"
    )
    return SkillDoc(
        root=root,
        name=name,
        description=str(fm.get("description", "")),
        body=body,
        triggers=[str(t) for t in (fm.get("triggers") or [])],
        status=str(fm.get("status", "active")),
        files=files,
        market_source=str(fm.get("market_source") or ""),
        git_url=str(fm.get("git_url") or ""),
        local_modified=fm.get("local_modified") in (True, "true", "True"),
    )


def _source_dirs() -> list[Path]:
    import my_jarvis.gateway.paths as paths

    builtin = Path(__file__).parent.parent.parent / "skills"  # 随包分发的示例技能
    return [paths.SKILLS_DIR, builtin]


def load_skills() -> list[SkillDoc]:
    out, seen = [], set()
    for base in _source_dirs():
        if not base.exists():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            s = _skill_from_dir(d)
            if s and s.name not in seen:
                seen.add(s.name)
                out.append(s)
    return out


def get_skill(name: str) -> SkillDoc | None:
    return next((s for s in load_skills() if s.name == name), None)


def validate_skill_doc(data: dict) -> list[str]:
    errs = []
    if not data.get("name") or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{2,63}", data.get("name", "")
    ):
        errs.append("name 须为 3-64 位小写字母/数字/连字符")
    if not data.get("description"):
        errs.append("description 必填（一句话说明何时使用，供命中匹配）")
    if not (data.get("body") or "").strip():
        errs.append("正文（markdown 方法论）必填")
    if data.get("status") and data["status"] not in ("active", "disabled", "candidate"):
        errs.append("status 须为 active|disabled|candidate")
    return errs


def write_skill_doc(name: str, data: dict) -> SkillDoc:
    import my_jarvis.gateway.paths as paths

    if not safe_skill_name(name):
        raise ValueError(f"技能名不合法: {name!r}")
    root = paths.SKILLS_DIR / name
    root.mkdir(parents=True, exist_ok=True)
    fm = {
        "name": name,
        "description": data.get("description", ""),
        "triggers": data.get("triggers") or [],
        "status": data.get("status", "active"),
    }
    (root / "SKILL.md").write_text(
        render_skill_md(fm, data.get("body", "")), encoding="utf-8"
    )
    return get_skill(name) or SkillDoc(root=root, name=name)


def update_skill_doc(name: str, data: dict) -> SkillDoc | None:
    s = get_skill(name)
    if s is None:
        return None
    # 保留未知 frontmatter 键（market_source 等溯源信息不在编辑表单里）
    fm, _ = parse_skill_md((s.root / "SKILL.md").read_text(encoding="utf-8"))
    extra = {
        k: v
        for k, v in (fm or {}).items()
        if k not in ("name", "description", "triggers", "status")
    }
    merged = {
        "name": name,
        "description": data.get("description", s.description),
        "triggers": data.get("triggers", s.triggers),
        "status": data.get("status", s.status),
        "body": data.get("body", s.body),
    }
    errs = validate_skill_doc(merged)
    if errs:
        raise ValueError("; ".join(errs))
    doc = write_skill_doc(name, merged)
    if extra:  # 追加回溯源键
        from my_jarvis.skills.registry import parse_skill_md as _p

        _fm, body = _p((doc.root / "SKILL.md").read_text(encoding="utf-8"))
        (doc.root / "SKILL.md").write_text(
            render_skill_md({**_fm, **extra}, body), encoding="utf-8"
        )
        doc = get_skill(name) or doc
    return doc


def set_skill_status(name: str, status: str) -> SkillDoc | None:
    if status not in ("active", "disabled"):
        raise ValueError(f"invalid status: {status}")
    s = get_skill(name)
    if s is None:
        return None
    import shutil

    import my_jarvis.gateway.paths as paths

    if s.root.parent != paths.SKILLS_DIR:  # 内置：拷贝副本到用户目录后改状态
        target = paths.SKILLS_DIR / name
        target.mkdir(parents=True, exist_ok=True)
        for f in s.root.iterdir():
            if f.is_file():
                shutil.copy2(f, target / f.name)
        s = _skill_from_dir(target) or s
    (s.root / "SKILL.md").write_text(
        render_skill_md(
            {
                "name": s.name,
                "description": s.description,
                "triggers": s.triggers,
                "status": status,
            },
            s.body,
        ),
        encoding="utf-8",
    )
    return get_skill(name)


def delete_skill_doc(name: str) -> bool:
    import shutil

    import my_jarvis.gateway.paths as paths

    s = get_skill(name)
    if s is None or s.root.parent != paths.SKILLS_DIR:
        return False
    shutil.rmtree(s.root)
    return True


def skill_prompt_section(dispatch: bool = False) -> str:
    """系统提示词注入：可用技能清单。

    dispatch=True 给调度方（自己没有 use_skill，把技能名交给 execute_skill）看；
    缺省给持有 use_skill 的 agent 看：相关任务先取方法论再执行。
    """
    active = [s for s in load_skills() if s.is_active()]
    if not active:
        return ""
    lines = "\n".join(f"- {s.name}: {s.description}" for s in active)
    if dispatch:
        return (
            "\n[可用技能（方法论文档）——任务与某个技能相关时，把技能名作为 skill_name "
            "交给 execute_skill]\n" + lines
        )
    return (
        '\n[可用技能（方法论文档）——任务相关时先调用 use_skill("<name>") 获取指引，'
        "再用常规工具按指引执行]\n" + lines
    )


def read_skill_file(name: str, rel_path: str) -> str | None:
    """读取技能 bundle 内附件（use_skill 返回清单后 agent 可 cat）。"""
    s = get_skill(name)
    if s is None:
        return None
    try:
        root = s.root.resolve()
        f = (s.root / str(rel_path)).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    # 解析后的真实路径必须落在技能目录内——字符串前缀比较会被 `<技能名>-evil/…` 绕过
    if (
        not f.is_relative_to(root)
        or f.suffix.lower() not in _DOC_EXTS
        or not f.is_file()
    ):
        return None  # 越界或非文本类型拒绝
    if f.stat().st_size > 512 * 1024:
        return "（附件超过 512KB，过大不直接返回；请用 run_command 分段读取）"
    return f.read_text(encoding="utf-8", errors="replace")
