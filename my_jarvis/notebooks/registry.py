"""笔记本注册器：资料来源（NotebookLM 式）与生成物（PPT / HTML PPT / 思维导图）的落盘。

- 一个笔记本 = `notebooks/<id>/`：manifest.yaml + sources/*.md + artifacts/*
- 资料来源是纯文本（粘贴或上传 .md/.txt），生成时整包喂给模型
- 生成物在 manifest.artifacts 登记：{id, kind, title, file, created_at}
- id 全部服务端生成（uuid 截断），文件名不含用户输入——没有路径拼接面

与 devzones 注册器同款做法：yaml 读写 utf-8、pathlib、每次读盘不缓存
（文件小，量级是个位数笔记本 × 十几条来源）。
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SOURCE_MAX_CHARS = 200_000
NOTEBOOK_MAX_SOURCES = 50
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
GENERATE_KINDS = ("ppt", "html_ppt")


class NotebookError(ValueError):
    """笔记本操作不合法（API 转 400）。"""


def _now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@dataclass
class Notebook:
    manifest: dict[str, Any]
    root: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.id

    @property
    def sources_dir(self) -> Path:
        return self.root / "sources"

    @property
    def artifacts_dir(self) -> Path:
        return self.root / "artifacts"

    def brief(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.manifest.get("description", ""),
            "sources": len(self.manifest.get("sources") or []),
            "artifacts": len(self.manifest.get("artifacts") or []),
            "created_at": self.manifest.get("created_at", ""),
        }

    def detail(self) -> dict:
        out = self.brief()
        out["sources"] = [
            {k: s.get(k) for k in ("id", "title", "chars", "via", "created_at")}
            for s in self.manifest.get("sources") or []
        ]
        out["artifacts"] = list(self.manifest.get("artifacts") or [])
        return out

    def _save(self) -> None:
        (self.root / "manifest.yaml").write_text(
            yaml.safe_dump(self.manifest, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )


    def add_source(self, title: str, text: str, via: str = "text") -> dict:
        """登记一条来源。via = text（粘贴）/ upload（文件）/ link（网页抓取）。"""
        title = (title or "").strip() or "未命名来源"
        text = (text or "").rstrip()
        if not text.strip():
            raise NotebookError("来源内容不能为空")
        sources = self.manifest.setdefault("sources", [])
        if len(sources) >= NOTEBOOK_MAX_SOURCES:
            raise NotebookError(f"来源最多 {NOTEBOOK_MAX_SOURCES} 条")
        text = text[:SOURCE_MAX_CHARS]
        sid = _new_id("src")
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        (self.sources_dir / f"{sid}.md").write_text(text, encoding="utf-8")
        entry = {
            "id": sid,
            "title": title[:120],
            "file": f"sources/{sid}.md",
            "chars": len(text),
            "via": via if via in ("text", "upload", "link") else "text",
            "created_at": _now(),
        }
        sources.append(entry)
        self._save()
        return entry

    def source_text(self, sid: str) -> tuple[dict, str] | None:
        for s in self.manifest.get("sources") or []:
            if s["id"] == sid:
                p = self.sources_dir / f"{sid}.md"
                if not p.is_file():
                    return None
                return s, p.read_text(encoding="utf-8")
        return None

    def remove_source(self, sid: str) -> bool:
        sources = self.manifest.get("sources") or []
        remaining = [s for s in sources if s["id"] != sid]
        if len(remaining) == len(sources):
            return False
        (self.sources_dir / f"{sid}.md").unlink(missing_ok=True)
        self.manifest["sources"] = remaining
        self._save()
        return True

    def all_source_text(self) -> str:
        """生成用：全部来源拼成一段带标题的文本（单篇截断，控制总长）。"""
        parts: list[str] = []
        for s in self.manifest.get("sources") or []:
            p = self.sources_dir / f"{s['id']}.md"
            if not p.is_file():
                continue
            body = p.read_text(encoding="utf-8")[:12000]
            parts.append(f"【来源：{s['title']}】\n{body}")
        return "\n\n".join(parts)


    def add_artifact(
        self, kind: str, title: str, filename: str, extra: dict | None = None
    ) -> dict:
        entry = {
            "id": _new_id("art"),
            "kind": kind,
            "title": (title or "").strip()[:120] or kind,
            "file": filename,
            "created_at": _now(),
        }
        if extra:
            entry.update(extra)
        self.manifest.setdefault("artifacts", []).append(entry)
        self._save()
        return entry

    def artifact_path(self, aid: str) -> Path | None:
        for a in self.manifest.get("artifacts") or []:
            if a["id"] == aid:
                p = (self.artifacts_dir / a["file"]).resolve()
                if self.artifacts_dir.resolve() not in p.parents:
                    return None
                return p if p.is_file() else None
        return None

    def artifact_entry(self, aid: str) -> dict | None:
        return next(
            (a for a in self.manifest.get("artifacts") or [] if a["id"] == aid), None
        )

    def update_artifact(self, aid: str, **fields) -> dict | None:
        """更新登记项白名单字段（title/pages/job）——后台任务完成/失败时回写。"""
        entry = self.artifact_entry(aid)
        if entry is None:
            return None
        for k, v in fields.items():
            if k == "title":
                entry["title"] = (str(v or "").strip()[:120] or entry["title"])
            elif k in ("pages", "job"):
                entry[k] = v
        self._save()
        return entry

    def delete_artifact(self, aid: str) -> dict:
        """删除一个产物及其文件／界面聊天；模型历史与后台任务由调用方清理。"""
        entry = self.artifact_entry(aid)
        if entry is None:
            raise NotebookError("产物不存在")

        root = self.artifacts_dir.resolve()
        target = (self.artifacts_dir / str(entry.get("file") or "")).resolve()
        if root not in target.parents:
            raise NotebookError("产物文件路径非法")
        for path in (target, target.with_suffix(".meta.json")):
            if path.exists():
                path.unlink()

        key = str(entry.get("session") or "")
        chat_path = self.artifact_chat_path(key) if key else None
        if key and chat_path is None:
            raise NotebookError("产物会话标识非法")
        if chat_path is not None:
            chat_path.unlink(missing_ok=True)

        self.manifest["artifacts"] = [
            item
            for item in self.manifest.get("artifacts") or []
            if item.get("id") != aid
        ]
        self._save()
        return entry


    def artifact_chat_path(self, key: str) -> Path | None:
        """产物会话落盘文件；key 须为安全 id（nbart-xxxx，防路径拼接）。"""
        if not ID_RE.match(str(key or "")):
            return None
        return self.root / "sessions" / f"{key}.json"

    def artifact_chat(self, key: str) -> list[dict]:
        p = self.artifact_chat_path(key)
        if p is None or not p.is_file():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
        return data.get("messages") if isinstance(data, dict) else []

    def append_artifact_chat(self, key: str, role: str, text: str) -> dict:
        msg = {"role": role, "text": str(text or "")[:100_000], "ts": _now()}
        p = self.artifact_chat_path(key)
        if p is None:
            raise NotebookError("非法的会话标识")
        messages = self.artifact_chat(key)
        messages.append(msg)
        messages = messages[-200:]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"messages": messages}, ensure_ascii=False), encoding="utf-8"
        )
        return msg


    _CHAT_MAX = 200

    @property
    def _chat_file(self) -> Path:
        return self.root / "chat.json"

    def chat_history(self) -> list[dict]:
        p = self._chat_file
        if not p.is_file():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
        return data.get("messages") if isinstance(data, dict) else []

    def append_chat(self, role: str, text: str) -> dict:
        msg = {"role": role, "text": str(text or "")[:100_000], "ts": _now()}
        messages = self.chat_history()
        messages.append(msg)
        if len(messages) > self._CHAT_MAX:
            messages = messages[-self._CHAT_MAX :]
        self._chat_file.write_text(
            json.dumps({"messages": messages}, ensure_ascii=False), encoding="utf-8"
        )
        return msg

    def clear_chat(self) -> None:
        self._chat_file.unlink(missing_ok=True)


def _nb_dirs() -> list[Path]:
    from my_jarvis.gateway import paths

    return [paths.NOTEBOOKS_DIR]


def _load(root: Path) -> Notebook | None:
    mf = root / "manifest.yaml"
    if not mf.is_file():
        return None
    try:
        m = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(m, dict) or not m.get("id"):
        return None
    return Notebook(manifest=m, root=root)


def load_notebooks() -> list[Notebook]:
    out = []
    for base in _nb_dirs():
        if not base.is_dir():
            continue
        for root in sorted(base.iterdir()):
            if root.is_dir():
                nb = _load(root)
                if nb:
                    out.append(nb)
    return out


def get_notebook(nid: str) -> Notebook | None:
    nid = str(nid or "").strip()
    if not ID_RE.match(nid):
        return None
    from my_jarvis.gateway import paths

    return _load(paths.NOTEBOOKS_DIR / nid)


def create_notebook(name: str, description: str = "") -> Notebook:
    name = (name or "").strip()
    if not name:
        raise NotebookError("笔记本名称必填")
    from my_jarvis.gateway import paths

    nid = _new_id("nb")
    root = paths.NOTEBOOKS_DIR / nid
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": nid,
        "kind": "notebook",
        "name": name[:120],
        "description": (description or "").strip()[:500],
        "created_at": _now(),
        "sources": [],
        "artifacts": [],
    }
    nb = Notebook(manifest=manifest, root=root)
    nb._save()
    return nb


def update_notebook(nid: str, name: str, description: str) -> Notebook | None:
    nb = get_notebook(nid)
    if nb is None:
        return None
    if name is not None and name.strip():
        nb.manifest["name"] = name.strip()[:120]
    if description is not None:
        nb.manifest["description"] = (description or "").strip()[:500]
    nb._save()
    return nb


def delete_notebook(nid: str) -> bool:
    import shutil as _sh

    from my_jarvis.gateway import paths

    nb = get_notebook(nid)
    if nb is None or nb.root.parent != paths.NOTEBOOKS_DIR:
        return False
    _sh.rmtree(nb.root)
    return True
