"""知识库：Git 仓库来源注册表（文件系统清单，不建索引）。

清单是 `KNOWLEDGE_DIR/repos.json`；克隆落在 `KNOWLEDGE_DIR/repos/<工程名>/`。
选 JSON 而非 SQLite 表：条目极少、单网关进程编辑、与 Store 的单连接解耦，
备份恢复只替换 jarvis.db 时注册表状态不丢。克隆目录明确不进备份。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from my_jarvis.gateway import paths
from my_jarvis.netpolicy import is_private_host
from my_jarvis.skills.gitops import validate_git_url

log = logging.getLogger("jarvis.knowledge")


class KnowledgeError(ValueError):
    pass


ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
DIR_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_REPOS = 20
MAX_REPO_BYTES = 500 * 1024 * 1024
MAX_REPO_FILES = 50_000
DEFAULT_SYNC_CRON = "0 */6 * * *"
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv"}


def knowledge_dir() -> Path:
    return paths.KNOWLEDGE_DIR


def repos_dir() -> Path:
    return paths.KNOWLEDGE_REPOS_DIR


def _manifest() -> Path:
    return knowledge_dir() / "repos.json"


def _ensure() -> None:
    knowledge_dir().mkdir(parents=True, exist_ok=True)
    repos_dir().mkdir(parents=True, exist_ok=True)


def validate_kb_url(url: object) -> str:
    """只接受公开 https / git 协议仓库地址；凭据、内网、本地路径与传输助手一律拒绝。"""
    text = validate_git_url(url)
    parts = urlsplit(text)
    if parts.scheme not in ("https", "git") or not parts.hostname:
        raise KnowledgeError("知识库只支持公开 https:// 或 git:// 仓库地址")
    if is_private_host(parts.hostname):
        raise KnowledgeError("知识库不接受内网或本机仓库地址")
    return text


def repo_name(url: str) -> str:
    """从仓库地址推导工程名（同时用作显示名与克隆目录名），不需要用户另填名称。"""
    parts = urlsplit(str(url or ""))
    tail = parts.path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    clean = re.sub(r"[^A-Za-z0-9._-]", "-", tail).strip(".-")[:64]
    clean = clean.strip(".-") or "repo"
    if not DIR_NAME_RE.match(clean) or ".." in clean:
        raise KnowledgeError("无法从仓库地址推导合法的工程名")
    return clean


def clone_dir(repo_id: str) -> Path:
    """按 id 查注册表，返回工程名目录；路径永不由模型提供。"""
    if not ID_RE.match(str(repo_id or "")):
        raise KnowledgeError("仓库 id 不合法")
    repo = get_repo(repo_id)
    if repo is None:
        raise KnowledgeError(f"知识库仓库不存在: {repo_id}")
    name = repo_name(str(repo.get("url") or ""))
    root = repos_dir().resolve()
    target = (root / name).resolve()
    if not target.is_relative_to(root) or target == root:
        raise KnowledgeError("仓库目录越出知识库根目录")
    return target


def kb_rel(root: Path, rel: str) -> Path:
    """校验仓库内相对路径（拒绝绝对路径、..、反斜杠与符号链接）。"""
    text = str(rel or "").strip()
    if not text or "\\" in text or text.startswith("-"):
        raise KnowledgeError("路径不合法")
    p = Path(text)
    if p.is_absolute() or ".." in p.parts:
        raise KnowledgeError("路径不合法")
    base = root.resolve()
    target = (base / p).resolve()
    if not target.is_relative_to(base) or target == base:
        raise KnowledgeError("路径越出仓库目录")
    for parent in target.parents:
        if parent == base:
            break
        if parent.is_symlink():
            raise KnowledgeError("路径包含符号链接")
    if target.is_symlink():
        raise KnowledgeError("路径包含符号链接")
    return target


def _now() -> str:
    return datetime.now().isoformat()


def load_repos() -> list[dict]:
    _ensure()
    path = _manifest()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("knowledge manifest unreadable; starting with an empty list")
        return []
    return data if isinstance(data, list) else []


def save_state(repos: list[dict]) -> None:
    """原子写：同目录临时文件 + replace，避免半截 JSON。"""
    _ensure()
    path = _manifest()
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(knowledge_dir()),
            prefix="repos-",
            suffix=".tmp",
            delete=False,
        ) as f:
            f.write(json.dumps(repos, ensure_ascii=False, indent=2))
            tmp = Path(f.name)
        tmp.replace(path)
    finally:
        if tmp and tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def update_state(repo_id: str, **fields: object) -> dict | None:
    repos = load_repos()
    for r in repos:
        if r.get("id") == repo_id:
            r.update(fields)
            save_state(repos)
            return r
    return None


def get_repo(repo_id: str) -> dict | None:
    for r in load_repos():
        if r.get("id") == repo_id:
            return r
    return None


def add_repo(url: str, ref: str = "") -> dict:
    """登记仓库：显示名从 URL 推导，用户不需要填名称。"""
    clean_url = validate_kb_url(url)
    clean_ref = str(ref or "").strip()
    if len(clean_ref) > 128:
        raise KnowledgeError("分支名过长")
    repos = load_repos()
    if len(repos) >= MAX_REPOS:
        raise KnowledgeError(f"最多登记 {MAX_REPOS} 个仓库")
    if any(r.get("url") == clean_url for r in repos):
        raise KnowledgeError("该仓库地址已登记")
    clean_name = repo_name(clean_url)
    if any(r.get("name") == clean_name for r in repos):
        raise KnowledgeError("同名工程已登记（克隆目录按工程名存放，请换一个仓库）")
    repo = {
        "id": f"kb-{uuid.uuid4().hex[:10]}",
        "name": clean_name,
        "url": clean_url,
        "ref": clean_ref,
        "created_at": _now(),
        "last_sync_at": "",
        "last_commit": "",
        "last_error": "",
        "sync_state": "idle",
        "status": "cloning",
        "index_state": "pending",
        "index_command": "",
        "index_error": "",
        "last_index_at": "",
        "file_count": 0,
        "size_bytes": 0,
    }
    repos.append(repo)
    save_state(repos)
    return repo


def update_repo(repo_id: str, ref: str = "") -> dict:
    """只允许改分支；URL 不可改，显示名始终由 URL 推导。"""
    repos = load_repos()
    for r in repos:
        if r.get("id") != repo_id:
            continue
        r["ref"] = str(ref or "").strip()[:128]
        r["name"] = repo_name(str(r.get("url") or ""))
        save_state(repos)
        return r
    raise KnowledgeError("仓库不存在")


def _rm_ro(func, path: str, _exc) -> None:
    """Windows 只读文件删除兜底（与 skills/market.py 同款）。"""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def delete_repo(repo_id: str) -> bool:
    repos = load_repos()
    hit = next((r for r in repos if r.get("id") == repo_id), None)
    if hit is None:
        return False
    target = clone_dir(repo_id)  # 必须在移除清单条目前解析目录
    save_state([r for r in repos if r.get("id") != repo_id])
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target, onerror=_rm_ro)
    return True


def repo_size(root: Path) -> tuple[int, int]:
    """返回 (文件数, 字节数)，跳过 .git 与常见缓存目录；超限抛错。"""
    files, size = 0, 0
    for p in root.rglob("*"):
        if any(part in _SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        files += 1
        size += p.stat().st_size
        if files > MAX_REPO_FILES or size > MAX_REPO_BYTES:
            raise KnowledgeError("仓库超过 500MB / 50000 文件上限，请更换仓库")
    return files, size


def recover() -> None:
    """重启恢复：清掉中断的 running 状态，标记缺失克隆；不在导入期联网。"""
    repos = load_repos()
    changed = False
    for r in repos:
        if r.get("sync_state") == "running":
            r["sync_state"] = "idle"
            r["status"] = "missing"
            r["last_error"] = "上次同步被中断，等待定时同步或手动同步"
            changed = True
        rid = str(r.get("id") or "")
        if not ID_RE.match(rid):
            continue
        try:
            missing = not (clone_dir(rid) / ".git").is_dir()
        except KnowledgeError:
            missing = True
        if missing:
            r["status"] = "missing"
            changed = True
    if changed:
        save_state(repos)
