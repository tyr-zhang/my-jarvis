"""技能市场：多源（builtin / git / local）浏览、安装、更新。

源配置在 jarvis.yaml skill_market.sources；安装 = 拷贝到用户技能目录
（用户目录同名优先，加载器已保证）；git 源缓存在 ~/.my-jarvis/market/<name>/。
"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from my_jarvis.skills.gitops import validate_git_url
from my_jarvis.skills.registry import (SkillDoc, load_skills, parse_skill_md,
                                       render_skill_md, safe_skill_name, write_skill_doc)

log = logging.getLogger("jarvis.market")

SOURCE_TYPES = ("builtin", "git", "local")
MARKET_CACHE = None  # 延迟初始化（JARVIS_HOME）

# 内置精选源：恒在、无需配置；精选技能随网关启动自动预装到用户技能目录（见 seed_curated_skills）。
CURATED_SOURCES = (
    {"name": "anthropic-skills", "type": "git",
     "url": "https://github.com/anthropics/skills"},
    {"name": "agent-browser", "type": "git",
     "url": "https://github.com/vercel-labs/agent-browser"},
    {"name": "diagram-design", "type": "git",
     "url": "https://github.com/cathrynlavery/diagram-design"},
)
CURATED_SKILLS = {
    "anthropic-skills": ("pptx", "pdf", "xlsx", "docx", "frontend-design"),
    "agent-browser": ("agent-browser",),
    "diagram-design": ("diagram-design",),
}


def _market_cache() -> Path:
    """市场缓存目录。MARKET_CACHE 仅作测试覆盖点；缺省每次随 DATA_DIR 即时取值
    （进程内 DATA_DIR 可能被测试 reload 改变，一次性缓存会指向旧目录）。"""
    if MARKET_CACHE is not None:
        return MARKET_CACHE
    import my_jarvis.gateway.paths as paths
    return paths.DATA_DIR / "market"


def _cfg() -> dict:
    # 工具层不能反向 import gateway.app（-m 启动会造出第二套 CFG 单例）；
    # 走带 mtime 缓存的配置读取，PUT /api/config 落盘后即时生效。
    from my_jarvis.gateway.sysconfig import skill_market_cfg
    return skill_market_cfg()


def _valid_source_name(name: object) -> bool:
    """源名会作为 market 缓存目录名：拒绝路径分隔符与穿越，防止 clone 到别处/误删。"""
    return (isinstance(name, str) and bool(name.strip()) and name not in (".", "..")
            and not any(c in name for c in ("/", "\\", ":", "\0"))
            and Path(name).name == name)


def market_sources() -> list[dict]:
    """builtin（包内仍有示例技能时）+ 内置精选源（恒在）+ 配置源，同名先到先得。

    配置里与精选源同名的条目被跳过——旧版模板写错的 anthropic-skills URL 由此天然中和。
    """
    out, seen = [], set()
    pkg = Path(__file__).parent.parent.parent / "skills"
    if pkg.is_dir() and any(pkg.rglob("SKILL.md")):
        out.append({"name": "builtin", "type": "builtin", "enabled": True,
                    "detail": "随包分发的示例技能", "curated": True})
        seen.add("builtin")
    for s in CURATED_SOURCES:
        seen.add(s["name"])
        out.append({**s, "enabled": True, "curated": True, "detail": "内置精选源"})
    for s in _cfg().get("sources") or []:
        if (not isinstance(s, dict) or s.get("type") not in SOURCE_TYPES
                or not _valid_source_name(s.get("name")) or s.get("name") in seen):
            continue
        seen.add(s.get("name"))
        out.append({**s, "enabled": bool(s.get("enabled", True))})
    return out


def _source_dir(src: dict) -> Path | None:
    """源对应的本地目录（builtin=包内；local=配置路径；git=缓存目录）。"""
    t, name = src.get("type"), src.get("name")
    if t == "builtin":
        return Path(__file__).parent.parent.parent / "skills"
    if t == "local":
        p = Path(str(src.get("path", ""))).expanduser()
        return p if p.is_dir() else None
    if t == "git":
        if not _valid_source_name(name):
            return None
        d = _market_cache() / name
        return d if d.is_dir() else None
    return None


async def refresh_source(source_name: str) -> dict:
    """刷新 git 源（首次克隆 / 之后 pull）。返回 {ok, detail}。

    git 子进程在线程里跑：最长 300s 的超时不能阻塞网关事件循环（WS/心跳/其它请求）。
    """
    src = next((s for s in market_sources() if s["name"] == source_name), None)
    if src is None:
        return {"ok": False, "detail": f"源 {source_name} 不存在"}
    if src["type"] != "git":
        return {"ok": False, "detail": f"源 {source_name} 是 {src['type']} 类型，无需刷新"}
    url = str(src.get("url") or "")
    if not url:
        return {"ok": False, "detail": "git 源缺少 url"}
    if not _valid_source_name(source_name):
        return {"ok": False, "detail": "源名非法（不能含路径分隔符）"}
    try:
        # 以 - 开头会被 git 当作选项（--upload-pack=<cmd> 即执行本地命令）；传输助手同理
        url = validate_git_url(url)
    except ValueError as e:
        return {"ok": False, "detail": f"git 源地址不合法：{e}"}
    cache = _market_cache() / source_name
    cache.parent.mkdir(parents=True, exist_ok=True)
    is_repo = (cache / ".git").is_dir()
    if cache.exists() and not is_repo:
        # 上次克隆中断留下的空目录/半成品：不清理就永远走 pull，报 "not a git repository"
        log.warning("market cache %s is not a git repo, removing before clone", cache)
        if cache.is_symlink():
            cache.unlink()
        else:
            shutil.rmtree(cache)
    # core.autocrlf=false：缓存工作树保持上游字节原样，指纹比对不被 Windows 换行改写干扰
    cmd = (["git", "-C", str(cache), "-c", "core.autocrlf=false", "pull", "--ff-only"] if is_repo else
           ["git", "-c", "core.autocrlf=false", "clone", "--depth", "1", url, str(cache)])
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # 私有仓库不弹凭据提示
    try:
        r = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, encoding="utf-8",
            errors="replace", timeout=300, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "git 操作超时（300s）"}
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "git 失败").strip()[:300]
        return {"ok": False,
                "detail": (f"同步 {source_name} 失败（{url}）：{err}；"
                           "请检查仓库地址、SSH key/凭据与项目权限")}
    n = len(scan_dir(cache))
    log.info("market source %s refreshed: %d skills", source_name, n)
    detail = f"已同步，{n} 个技能"
    if n == 0:
        detail += "（未发现 SKILL.md；技能包需含 SKILL.md 且目录层级 ≤4）"
    return {"ok": True, "detail": detail}


def _refetch(s: SkillDoc) -> SkillDoc:
    """重读磁盘（附件拷贝后刷新 files 快照）。"""
    from my_jarvis.skills.registry import get_skill
    return get_skill(s.name) or s


def scan_dir(d: Path) -> list[SkillDoc]:
    """扫描市场目录下的技能包：rglob SKILL.md（浅层优先，支持 skills/<name>/SKILL.md
    等嵌套布局；跳过 .git；深度 ≤4 层防误扫）。"""
    from my_jarvis.skills.registry import _skill_from_dir
    out, seen = [], set()
    if not d or not d.exists():
        return out
    for md in sorted(d.rglob("SKILL.md"), key=lambda m: len(m.parts)):
        rel = md.relative_to(d)
        if len(rel.parts) > 4 or any(part == ".git" for part in rel.parts[:-1]):
            continue
        s = _skill_from_dir(md.parent)
        if s and s.name not in seen:
            seen.add(s.name)
            out.append(s)
    return out


@dataclass
class MarketEntry:
    skill: SkillDoc
    source: dict
    installed: bool
    updatable: bool = False


# 指纹不参与安装器注入/溯源键：market_source/local_modified 为溯源，status 由安装器强制 active
_FP_STRIP_KEYS = ("market_source", "local_modified", "status")


def _bundle_fingerprint(root: Path) -> str:
    """技能包指纹：SKILL.md（frontmatter 去溯源键 + 正文）+ 其余文件 relpath(POSIX)+内容。

    文本文件统一 CRLF→LF 再哈希（Windows autocrlf/编辑器差异不误报）；二进制原样。
    """
    import hashlib

    fm, body = parse_skill_md((root / "SKILL.md").read_text(encoding="utf-8"))
    for k in _FP_STRIP_KEYS:
        fm.pop(k, None)
    h = hashlib.sha256()
    h.update(render_skill_md(fm, body).encode("utf-8"))
    for f in sorted(p for p in root.rglob("*")
                    if p.is_file() and p.name != "SKILL.md" and ".git" not in p.parts):
        h.update(f.relative_to(root).as_posix().encode("utf-8"))
        data = f.read_bytes()
        if b"\x00" not in data:  # 无 NUL 视为文本：换行归一
            data = data.replace(b"\r\n", b"\n")
        h.update(data)
    return h.hexdigest()


def scan_market() -> list[MarketEntry]:
    """全源扫描（git 源仅读缓存，不主动联网）；已安装技能比对指纹得出 updatable。"""
    docs = {s.name: s for s in load_skills()}
    entries = []
    for src in market_sources():
        if not src.get("enabled", True):
            continue
        d = _source_dir(src)
        for s in scan_dir(d):
            installed = s.name in docs
            updatable = False
            if installed:
                try:
                    updatable = (_bundle_fingerprint(docs[s.name].root)
                                 != _bundle_fingerprint(s.root))
                except OSError:  # 文件读取失败（权限/竞争）不误报
                    updatable = False
            entries.append(MarketEntry(
                skill=s, source={"name": src["name"], "type": src["type"]},
                installed=installed, updatable=updatable))
    return entries


def _rm_ro(func, path: str, _exc) -> None:
    """rmtree onerror 回调：Windows 只读文件先去掉只读位再删（POSIX 上无害）。"""
    os.chmod(path, 0o700)
    func(path)


def install_from_market(name: str, source_name: str, force: bool = False) -> SkillDoc:
    """安装：市场源目录 → 用户技能目录（frontmatter 追加 market_source 溯源，
    上游 license/allowed-tools/metadata 等键原样保留）。"""
    import my_jarvis.gateway.paths as paths

    src = next((s for s in market_sources() if s["name"] == source_name), None)
    if src is None:
        raise ValueError(f"源 {source_name} 不存在")
    if not safe_skill_name(name):
        # name 来自仓库 SKILL.md 的 frontmatter，会拼进技能目录路径
        raise ValueError(f"技能名不合法: {name!r}")
    d = _source_dir(src)
    market_skill = next((s for s in scan_dir(d) if s.name == name), None)
    if market_skill is None:
        raise ValueError(f"市场源 {source_name} 中没有技能 {name}")
    existing = next((s for s in load_skills() if s.name == name), None)
    if existing and not force and existing.root.parent == paths.SKILLS_DIR:
        raise ValueError(f"技能 {name} 已安装（用户目录），如需覆盖请用更新/force")

    # 覆盖前清空旧 bundle：上游删掉的文件不残留；Windows 只读旧文件不再卡 copy2
    target = paths.SKILLS_DIR / name
    if target.exists():
        shutil.rmtree(target, onerror=_rm_ro)

    data = {"name": name, "description": market_skill.description,
            "triggers": market_skill.triggers, "status": "active",
            "body": market_skill.body}
    s = write_skill_doc(name, data)
    # 拷贝 bundle 附件（保留完整技能包）；不跟随符号链接——仓库里放
    # `payload -> /etc/passwd`，跟随复制就会把目录外的文件带进技能包
    for f in market_skill.files:
        src_f = market_skill.root / f
        if src_f.is_symlink() or not src_f.is_file():
            continue
        dst = s.root / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_f, dst, follow_symlinks=False)
    # frontmatter：保留上游原始键，只追加市场溯源（重写会丢 license/metadata 等）
    from my_jarvis.skills.registry import parse_skill_md, render_skill_md
    raw = (market_skill.root / "SKILL.md").read_text(encoding="utf-8")
    fm, body = parse_skill_md(raw)
    fm.update({"name": name, "status": "active", "market_source": source_name})
    if not str(fm.get("description") or ""):
        fm["description"] = market_skill.description
    if not fm.get("triggers"):
        fm["triggers"] = list(market_skill.triggers)
    (s.root / "SKILL.md").write_text(render_skill_md(fm, body), encoding="utf-8")
    s = _refetch(s)
    log.info("skill %s installed from market:%s", name, source_name)
    return s


def update_installed(name: str) -> SkillDoc:
    """更新：按 frontmatter market_source 溯源重装。"""
    from my_jarvis.skills.registry import get_skill, parse_skill_md
    s = get_skill(name)
    if s is None:
        raise ValueError(f"技能 {name} 不存在")
    text = (s.root / "SKILL.md").read_text(encoding="utf-8")
    fm, _ = parse_skill_md(text)
    origin = fm.get("market_source")
    if not origin:
        raise ValueError(f"技能 {name} 非市场安装，无来源可更新")
    return install_from_market(name, str(origin), force=True)


def uninstall(name: str) -> bool:
    """卸载：删除用户目录技能包。"""
    from my_jarvis.skills.registry import delete_skill_doc
    return delete_skill_doc(name)


# ── 精选技能启动预装（seed）──

def _seed_marker() -> Path:
    return _market_cache() / "seeded.json"


def _seeded_set() -> set[str]:
    try:
        data = json.loads(_seed_marker().read_text(encoding="utf-8"))
        return {str(x) for x in data.get("seeded", [])} if isinstance(data, dict) else set()
    except (OSError, ValueError):
        return set()


def _mark_seeded(name: str) -> None:
    p = _seed_marker()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"seeded": sorted(_seeded_set() | {name})}, ensure_ascii=False),
        encoding="utf-8",
    )


def _seed_disabled() -> bool:
    """播种开关：测试进程绝不联网；e2e 子进程显式关闭；用户可在配置关掉。"""
    if "pytest" in sys.modules:  # TestClient lifespan 跑在 pytest 进程内
        return True
    if os.environ.get("JARVIS_NO_SEED"):
        return True
    return not bool(_cfg().get("seed_on_start", True))


async def seed_curated_skills() -> None:
    """网关启动时把精选技能安装到用户技能目录。

    语义：marker 记录「已预装过」——用户卸载过的绝不装回；已存在同名技能
    （哪怕手动装的）直接记完成；刷新/安装失败不标记，下次启动重试；
    已有源缓存不主动 pull（启动快、离线可用缓存补装），更新走市场显式刷新。
    """
    if _seed_disabled():
        return
    done = _seeded_set()
    try:
        for source_name, skills in CURATED_SKILLS.items():
            cache = _market_cache() / source_name
            if not (cache / ".git").is_dir():
                r = await refresh_source(source_name)
                if not r.get("ok"):
                    log.warning("seed: refresh %s failed: %s（下次启动重试）",
                                source_name, r.get("detail"))
                    continue
            from my_jarvis.skills.registry import get_skill
            for skill in skills:
                if skill in done:
                    continue
                if get_skill(skill) is not None:
                    _mark_seeded(skill)
                    done.add(skill)
                    continue
                try:
                    install_from_market(skill, source_name)
                    _mark_seeded(skill)  # 逐个落盘：中断后不重装已成功项
                    done.add(skill)
                    log.info("seeded curated skill %s (from %s)", skill, source_name)
                except Exception as e:  # noqa: BLE001
                    log.warning("seed: install %s failed: %s（下次启动重试）", skill, e)
    except Exception:
        log.warning("curated skill seed aborted", exc_info=True)


# ── 自定义上传（zip 技能包）──

MAX_ZIP_SIZE = 20 * 1024 * 1024   # 解压总量上限 20MB
MAX_ZIP_FILES = 100


def _safe_extract(zip_path: Path, dest: Path) -> list[str]:
    """安全解压：拒绝绝对路径/../、symlink 条目、超限文件数与总量。"""
    import zipfile
    total = 0
    names = []
    with zipfile.ZipFile(zip_path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError(f"zip 内文件过多（>{MAX_ZIP_FILES}）")
        for i in infos:
            n = i.filename
            if n.startswith("/") or ".." in Path(n).parts or n.startswith("~"):
                raise ValueError(f"非法路径条目: {n}")
            # symlink 检测（unix 模式位）
            mode = (i.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"拒绝符号链接条目: {n}")
            total += i.file_size
            if total > MAX_ZIP_SIZE:
                raise ValueError(f"解压总量超限（>{MAX_ZIP_SIZE // 1024 // 1024}MB）")
            names.append(n)
        z.extractall(dest)
    return names


def install_from_zip(zip_path: Path, force: bool = False) -> SkillDoc:
    """安装 zip 技能包：根（或唯一顶层目录）须含 SKILL.md。"""
    import tempfile
    from my_jarvis.skills.registry import validate_skill_doc, write_skill_doc, parse_skill_md
    import my_jarvis.gateway.paths as paths

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _safe_extract(zip_path, root)
        # 定位 SKILL.md：根目录或唯一顶层目录
        candidates = [root] if (root / "SKILL.md").exists() else \
            [d for d in root.iterdir() if d.is_dir() and (d / "SKILL.md").exists()]
        if len(candidates) != 1:
            raise ValueError("zip 根目录（或唯一顶层目录）必须恰好包含一个 SKILL.md")
        skill_dir = candidates[0]
        fm, body = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        name = str(fm.get("name") or skill_dir.name)
        data = {"name": name, "description": str(fm.get("description", "")),
                "triggers": [str(t) for t in (fm.get("triggers") or [])],
                "status": str(fm.get("status", "active")),
                "body": body}
        errs = validate_skill_doc(data)
        if errs:
            raise ValueError("; ".join(errs))
        s = write_skill_doc(name, data)
        # 拷贝 bundle 附件
        for f in sorted(skill_dir.rglob("*")):
            if f.is_file() and f.name != "SKILL.md":
                rel = f.relative_to(skill_dir)
                dst = s.root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
        s = _refetch(s)
        log.info("skill %s installed from zip upload", name)
        return s


def add_bundle_file(name: str, rel_path: str, content: bytes) -> str:
    """向技能包添加/替换附件文件（防穿越）。"""
    from my_jarvis.skills.registry import get_skill
    import my_jarvis.gateway.paths as paths
    s = get_skill(name)
    if s is None:
        raise ValueError(f"技能 {name} 不存在")
    if s.root.parent != paths.SKILLS_DIR:
        raise ValueError("仅用户目录技能可添加附件（内置请先安装副本）")
    p = _safe_rel(rel_path, s.root)
    if len(content) > MAX_ZIP_SIZE:
        raise ValueError("附件过大")
    dst = s.root / p
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(content)
    return str(p)


def remove_bundle_file(name: str, rel_path: str) -> bool:
    """删除技能包附件（防穿越，不可删 SKILL.md）。"""
    from my_jarvis.skills.registry import get_skill
    s = get_skill(name)
    if s is None:
        raise ValueError(f"技能 {name} 不存在")
    p = _safe_rel(rel_path, s.root)
    if p.name == "SKILL.md" or len(p.parts) == 0:
        raise ValueError("非法附件路径")
    f = s.root / p
    if f.exists() and f.is_file():
        f.unlink()
        return True
    return False


# ── 技能文件读/写（编辑器内管理包内文件）──

EDIT_EXTS = {".md", ".txt", ".sh", ".py", ".js", ".ts", ".json", ".yaml", ".yml",
             ".toml", ".ini", ".cfg", ".csv", ".html", ".css", ".sql"}
EDIT_MAX_BYTES = 512 * 1024


def _skill_root(name: str, allow_builtin: bool = False) -> Path:
    from my_jarvis.skills.registry import get_skill
    import my_jarvis.gateway.paths as paths
    s = get_skill(name)
    if s is None:
        raise ValueError(f"技能 {name} 不存在")
    if not allow_builtin and s.root.parent != paths.SKILLS_DIR:
        raise ValueError("内置技能只读；请先「另存为副本」或在市场安装后再编辑")
    return s.root


def _safe_rel(rel: str, root: Path | None = None) -> Path:
    """技能包内的相对路径：不接受绝对路径与 `..`；给了 root 时还要求解析后的
    真实路径仍在技能目录内（包内的符号链接不能把读写带到目录之外）。"""
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.name:
        raise ValueError("非法文件路径")
    if root is not None and not (root / p).resolve().is_relative_to(root.resolve()):
        raise ValueError("非法文件路径")
    return p


def read_skill_file_content(name: str, rel: str) -> dict:
    """读取技能包内文件：文本返回 content；二进制返回 base64（前端提示不可编辑）。"""
    import base64
    root = _skill_root(name, allow_builtin=True)
    f = root / _safe_rel(rel, root)
    if not f.exists() or not f.is_file():
        raise ValueError(f"文件不存在: {rel}")
    raw = f.read_bytes()
    editable = f.suffix.lower() in EDIT_EXTS and len(raw) <= EDIT_MAX_BYTES
    out = {"path": rel, "size": len(raw), "editable": editable,
           "is_skill_md": rel == "SKILL.md"}
    if editable:
        try:
            out["content"] = raw.decode("utf-8")
        except UnicodeDecodeError:
            out["editable"] = False
            out["content"] = base64.b64encode(raw).decode()
    else:
        out["content"] = base64.b64encode(raw).decode()
    return out


def write_skill_file_content(name: str, rel: str, content: str) -> dict:
    """写入技能包内文本文件（新建或修改）。SKILL.md 需符合 frontmatter 结构。"""
    from my_jarvis.skills.registry import (get_skill, parse_skill_md, render_skill_md,
                                           validate_skill_doc)
    root = _skill_root(name)
    f = root / _safe_rel(rel, root)
    if f.suffix.lower() not in EDIT_EXTS and f.name != "SKILL.md":
        raise ValueError(f"不支持编辑的类型: {f.suffix}（支持 {', '.join(sorted(EDIT_EXTS))}）")
    data = content.encode("utf-8")
    if len(data) > EDIT_MAX_BYTES:
        raise ValueError(f"文件过大（上限 {EDIT_MAX_BYTES // 1024}KB）")
    if f.name == "SKILL.md":
        fm, body = parse_skill_md(content)
        s = get_skill(name)
        errs = validate_skill_doc({"name": fm.get("name") or name,
                                   "description": fm.get("description", ""),
                                   "body": body})
        if errs:
            raise ValueError("SKILL.md 结构不合法: " + "; ".join(errs))
        # 保留既有溯源键（git_url 等）
        old_fm, _ = parse_skill_md((root / "SKILL.md").read_text(encoding="utf-8") or "")
        merged = {**old_fm, **fm}
        content = render_skill_md(merged, body)
        data = content.encode("utf-8")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    log.info("skill %s file written: %s (%d bytes)", name, rel, len(data))
    return {"path": rel, "size": len(data)}


def mark_skill_dirty(name: str) -> None:
    """手工修改后标记本地已改（相对仓库版本），供 UI 提示。"""
    from my_jarvis.skills.registry import parse_skill_md, render_skill_md
    root = _skill_root(name)
    md = root / "SKILL.md"
    fm, body = parse_skill_md(md.read_text(encoding="utf-8"))
    if fm.get("git_url"):
        fm["local_modified"] = True
        md.write_text(render_skill_md(fm, body), encoding="utf-8")
