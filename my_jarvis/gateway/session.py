"""Agent 会话管理：gateway session_id → Agents SDK SQLiteSession（跨轮对话记忆）。

单库 agent_sessions.db，按 session_id 分表键存储；进程内缓存避免重复实例。
"""
from __future__ import annotations

import re
from pathlib import Path

from agents import SQLiteSession

from my_jarvis.gateway.paths import DATA_DIR

AGENT_SESSIONS_DB = DATA_DIR / "agent_sessions.db"


def sanitize_session_id(session_id: str) -> str:
    """会话 id 规整为安全字符集（WS 客户端可传任意值，作为表键需收紧）。"""
    sid = re.sub(r"[^A-Za-z0-9_.-]", "-", session_id).strip("-. ") or "session"
    if len(sid) > 64:
        import hashlib
        sid = f"{sid[:48]}-{hashlib.md5(session_id.encode()).hexdigest()[:12]}"
    return sid


class SessionManager:
    def __init__(self, db_path: Path | str = AGENT_SESSIONS_DB):
        self.db_path = str(db_path)
        self._cache: dict[str, SQLiteSession] = {}

    def get(self, session_id: str) -> SQLiteSession:
        sid = sanitize_session_id(session_id)
        if sid not in self._cache:
            self._cache[sid] = SQLiteSession(sid, self.db_path)
        return self._cache[sid]
