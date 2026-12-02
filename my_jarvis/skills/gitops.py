"""技能 git 仓库安装与更新：从仓库创建技能、检测上游更新、按来源更新。

frontmatter 溯源字段：
  git_url:   仓库地址
  git_ref:   分支/标签（默认 HEAD）
  git_path:  仓库内技能子目录（可选，缺省自动定位最深仅一层含 SKILL.md 的目录）
  git_commit: 安装时的提交 SHA（更新检测基准）
"""
from __future__ import annotations
import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("jarvis.skills.git")

_TRACE_KEYS = ("git_url", "git_ref", "git_path", "git_commit")


def _git(*args: str, cwd: str | None = None, timeout: int = 300) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       timeout=timeout)
    if r.returncode != 0:
        raise ValueError((r.stderr or r.stdout or "git 命令失败").strip()[:400])
    return r.stdout.strip()


def _clone(url: str, ref: str | None, dest: Path) -> None:
    args = ["clone", "--depth", "1", "--quiet"]
    if ref:
        args += ["--branch", ref]
    args += [url, str(dest)]
    _git(*args)


def _locate_skill_dir(repo: Path, sub: str | None) -> Path:
    """定位技能目录：显式 sub > 仓库根 > 唯一顶层目录 > 最浅的 SKILL.md 所在目录。"""
    if sub:
        d = repo / sub
        if (d / "SKILL.md").exists():
            return d
        raise ValueError(f"仓库内路径 {sub} 下没有 SKILL.md")
    if (repo / "SKILL.md").exists():
        return repo
    tops = [p for p in repo.iterdir() if p.is_dir() and p.name != ".git"]
    if len(tops) == 1 and (tops[0] / "SKILL.md").exists():
        return tops[0]
    cands = sorted(repo.rglob("SKILL.md"), key=lambda m: len(m.parts))
    cands = [c for c in cands if ".git" not in c.parts]
    if not cands:
        raise ValueError("仓库中未找到 SKILL.md")
    if len(cands) > 1:
        rel = ", ".join(str(c.parent.relative_to(repo)) for c in cands[:5])
        raise ValueError(f"仓库含多个技能，请指定路径（git_path）。候选: {rel}")
    return cands[0].parent


def _copy_bundle(src: Path, dst: Path) -> None:
    for f in src.rglob("*"):
        if not f.is_file() or ".git" in f.parts:
            continue
        rel = f.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)


def install_from_git(url: str, ref: str | None = None, path: str | None = None,
                     name: str | None = None, force: bool = False) -> dict:
    """从 git 仓库安装技能包（整包含附件），返回 {name, commit, files}。"""
    import my_jarvis.gateway.paths as paths
    from my_jarvis.skills.registry import (get_skill, parse_skill_md, render_skill_md,
                                            validate_skill_doc)

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        _clone(url, ref, repo)
        commit = _git("-C", str(repo), "rev-parse", "HEAD")
        skill_dir = _locate_skill_dir(repo, path)
        fm, body = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        skill_name = name or str(fm.get("name") or skill_dir.name)
        data = {"name": skill_name,
                "description": str(fm.get("description", "")),
                "triggers": [str(t) for t in (fm.get("triggers") or [])],
                "status": str(fm.get("status", "active")),
                "body": body}
        errs = validate_skill_doc(data)
        if errs:
            raise ValueError("; ".join(errs))

        existing = get_skill(skill_name)
        if existing and existing.root.parent == paths.SKILLS_DIR and not force:
            raise ValueError(f"技能 {skill_name} 已存在（更新请用「检查更新/更新」）")

        # 覆盖式安装：先清旧包再写（保证删除的文件不残留）
        target = paths.SKILLS_DIR / skill_name
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        _copy_bundle(skill_dir, target)
        (target / "SKILL.md").write_text(render_skill_md(
            {**fm, "name": skill_name, "description": data["description"],
             "triggers": data["triggers"], "status": data["status"],
             "git_url": url, "git_ref": ref or "", "git_path": path or "",
             "git_commit": commit}, body), encoding="utf-8")
    log.info("skill %s installed from git %s@%s", skill_name, url, commit[:8])
    from my_jarvis.skills.registry import get_skill as _get
    s = _get(skill_name)
    return {"name": skill_name, "commit": commit, "files": s.files if s else []}


def _trace(name: str) -> dict:
    from my_jarvis.skills.registry import get_skill, parse_skill_md
    s = get_skill(name)
    if s is None:
        raise ValueError(f"技能 {name} 不存在")
    fm, _ = parse_skill_md((s.root / "SKILL.md").read_text(encoding="utf-8"))
    return {k: fm.get(k) for k in _TRACE_KEYS}


def check_update(name: str) -> dict:
    """检测上游更新：比较远端 HEAD SHA 与安装时记录的 commit。"""
    tr = _trace(name)
    url = tr.get("git_url")
    if not url:
        return {"tracked": False, "has_update": False, "detail": "该技能非 git 来源"}
    ref = tr.get("git_ref") or "HEAD"
    try:
        out = _git("ls-remote", url, ref, timeout=60)
    except Exception as e:  # noqa: BLE001
        return {"tracked": True, "has_update": False, "error": str(e)[:300]}
    latest = ""
    for line in out.splitlines():
        sha, _, r = line.partition("\t")
        if r == ref or (ref == "HEAD" and r.startswith("HEAD")):
            latest = sha
            break
    if not latest:
        return {"tracked": True, "has_update": False, "error": f"远端无引用 {ref}"}
    current = tr.get("git_commit") or ""
    return {"tracked": True, "has_update": latest != current,
            "current": current[:12], "latest": latest[:12], "ref": ref}


def update_from_git(name: str) -> dict:
    """按记录来源重装（覆盖本地修改）。"""
    tr = _trace(name)
    if not tr.get("git_url"):
        raise ValueError(f"技能 {name} 非 git 来源，无法从上游更新")
    return install_from_git(tr["git_url"], ref=tr.get("git_ref") or None,
                            path=tr.get("git_path") or None, name=name, force=True)
