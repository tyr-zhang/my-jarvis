"""技能 git 仓库安装与更新：从仓库创建技能、检测上游更新、按来源更新。

frontmatter 溯源字段：
  git_url:   仓库地址
  git_ref:   分支/标签（默认 HEAD）
  git_path:  仓库内技能子目录（可选，缺省自动定位最深仅一层含 SKILL.md 的目录）
  git_commit: 安装时的提交 SHA（更新检测基准）
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from my_jarvis.netpolicy import plain_http_problem

log = logging.getLogger("jarvis.skills.git")

_TRACE_KEYS = ("git_url", "git_ref", "git_path", "git_commit")
_SCP_LIKE = re.compile(r"^[\w.-]+@[\w.-]+:/?[^\s]*$")  # git@host:owner/repo
_GIT_SCHEMES = ("https", "http", "ssh", "git", "git+ssh", "file")


def validate_git_url(url: object) -> str:
    """git 远端地址校验；返回规范化后的地址，不合法抛 ValueError。

    允许：http(s)/ssh/git/file 协议 URL、`git@host:path` 形式、本机已存在的仓库路径。
    拒绝：以 `-` 开头（git 会把它当选项——`--upload-pack=<cmd>` 就是执行本地
    命令）、`ext::` 等传输助手、带空白/控制字符的输入、公网主机的明文 http。
    """
    text = str(url or "").strip()
    if not text:
        raise ValueError("仓库地址为空")
    if len(text) > 2048 or any(ch.isspace() or ord(ch) < 32 for ch in text):
        raise ValueError("仓库地址不能含空白或控制字符")
    if text.startswith("-"):
        raise ValueError("仓库地址不能以 - 开头（会被 git 当作命令行选项）")
    helper = re.match(r"^([A-Za-z0-9+.-]+)::", text)
    if helper:
        raise ValueError(f"不支持 git 传输助手 {helper.group(1)}::")
    if "://" in text:
        parts = urlsplit(text)
        if parts.scheme not in _GIT_SCHEMES:
            raise ValueError(f"仓库地址协议须为 {'/'.join(_GIT_SCHEMES)}://")
        if parts.scheme in ("http", "https"):
            # 公网主机的明文 http 会明文外发嵌入的凭据
            problem = plain_http_problem(text)
            if problem:
                raise ValueError(f"仓库地址不合法：{problem}")
    elif _SCP_LIKE.match(text):
        pass
    elif Path(text).expanduser().exists():
        pass  # 本机仓库路径
    else:
        raise ValueError(
            "仓库地址须为 https://… 、git@host:path 形式，或本机已存在的仓库路径"
        )
    return text


def _git(*args: str, cwd: str | None = None, timeout: int = 300) -> str:
    r = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if r.returncode != 0:
        raise ValueError((r.stderr or r.stdout or "git 命令失败").strip()[:400])
    return r.stdout.strip()


def _clone(url: str, ref: str | None, dest: Path) -> None:
    args = ["clone", "--depth", "1", "--quiet"]
    if ref:
        args += ["--branch", ref]
    args += [validate_git_url(url), str(dest)]
    _git(*args)


def _locate_skill_dir(repo: Path, sub: str | None) -> Path:
    """定位技能目录：显式 sub > 仓库根 > 唯一顶层目录 > 最浅的 SKILL.md 所在目录。"""
    if sub:
        d = (repo / sub).resolve()
        if not d.is_relative_to(repo.resolve()):  # git_path 不能把安装源指到仓库之外
            raise ValueError(f"仓库内路径 {sub} 越出仓库目录")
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
        # 不跟随符号链接：恶意仓库里放 `payload -> /etc/passwd`，跟随复制就会把
        # 仓库之外的文件内容带进技能目录（随后可经附件接口读出）
        if not f.is_file() or f.is_symlink() or ".git" in f.parts:
            continue
        rel = f.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target, follow_symlinks=False)


def install_from_git(
    url: str,
    ref: str | None = None,
    path: str | None = None,
    name: str | None = None,
    force: bool = False,
) -> dict:
    """从 git 仓库安装技能包（整包含附件），返回 {name, commit, files}。"""
    from my_jarvis.gateway import paths
    from my_jarvis.skills.registry import (
        get_skill,
        parse_skill_md,
        render_skill_md,
        validate_skill_doc,
    )

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        _clone(url, ref, repo)
        commit = _git("-C", str(repo), "rev-parse", "HEAD")
        skill_dir = _locate_skill_dir(repo, path)
        fm, body = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        skill_name = name or str(fm.get("name") or skill_dir.name)
        data = {
            "name": skill_name,
            "description": str(fm.get("description", "")),
            "triggers": [str(t) for t in (fm.get("triggers") or [])],
            "status": str(fm.get("status", "active")),
            "body": body,
        }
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
        (target / "SKILL.md").write_text(
            render_skill_md(
                {
                    **fm,
                    "name": skill_name,
                    "description": data["description"],
                    "triggers": data["triggers"],
                    "status": data["status"],
                    "git_url": url,
                    "git_ref": ref or "",
                    "git_path": path or "",
                    "git_commit": commit,
                },
                body,
            ),
            encoding="utf-8",
        )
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
        url = validate_git_url(url)
        out = _git("ls-remote", url, ref, timeout=60)
    except (ValueError, subprocess.TimeoutExpired, OSError) as e:
        return {"tracked": True, "has_update": False, "error": str(e)[:300]}
    latest = ""
    for line in out.splitlines():
        sha, _, r = line.partition("\t")
        # ls-remote 报的是完整引用名（refs/heads/main），与分支名/标签名逐一比对
        if r in (ref, f"refs/heads/{ref}", f"refs/tags/{ref}") or (
            ref == "HEAD" and r.startswith("HEAD")
        ):
            latest = sha
            break
    if not latest:
        return {"tracked": True, "has_update": False, "error": f"远端无引用 {ref}"}
    current = tr.get("git_commit") or ""
    return {
        "tracked": True,
        "has_update": latest != current,
        "current": current[:12],
        "latest": latest[:12],
        "ref": ref,
    }


def update_from_git(name: str) -> dict:
    """按记录来源重装（覆盖本地修改）。"""
    tr = _trace(name)
    if not tr.get("git_url"):
        raise ValueError(f"技能 {name} 非 git 来源，无法从上游更新")
    return install_from_git(
        tr["git_url"],
        ref=tr.get("git_ref") or None,
        path=tr.get("git_path") or None,
        name=name,
        force=True,
    )
