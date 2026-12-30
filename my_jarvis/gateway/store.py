"""SQLite 存储：sessions / pending_actions / audit_log / candidate_templates / schedules / memories。"""
from __future__ import annotations

import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .protocol import Entrance, RiskLevel

_ASCII_WORD_RE = re.compile(r"[a-zA-Z0-9_./:-]{2,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_VALID_MEM_TYPES = ("profile", "semantic", "episodic", "procedural")


def _memory_tokens(text: str) -> str:
    """中英混合分词（零外部依赖）：ASCII 词 + CJK 二元组与单字，供 SQLite FTS5 索引与查询。"""
    raw = str(text or "").lower()
    toks: list[str] = []
    for w in _ASCII_WORD_RE.findall(raw):
        cleaned = re.sub(r"[^a-z0-9_]", " ", w).split()
        toks.extend(t for t in cleaned if len(t) >= 2)
    for run in _CJK_RUN_RE.findall(raw):
        if len(run) == 1:
            toks.append(run)
        else:
            for i in range(len(run) - 1):
                toks.append(run[i : i + 2])
            if len(run) <= 4:
                toks.extend(list(run))
    return " ".join(toks)


_LIKE_MAX_CHARS = 200


def _safe_like_pattern(q: str, *, max_len: int = _LIKE_MAX_CHARS) -> str:
    """构造安全的 SQLite LIKE 模式：截断长度并转义通配符，避免 LIKE pattern too complex。"""
    s = str(q or "").strip()[:max_len]
    s = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{s}%"


def _fts_query(query: str) -> str:
    """把用户查询转为安全的 FTS5 OR 表达式。"""
    raw = str(query or "")[:2000].lower().strip()
    if not raw:
        return ""
    toks: list[str] = []
    seen: set[str] = set()
    for w in _ASCII_WORD_RE.findall(raw):
        for part in re.sub(r"[^a-z0-9_]", " ", w).split():
            if len(part) >= 2 and part not in seen:
                seen.add(part)
                toks.append(part)
    for run in _CJK_RUN_RE.findall(raw):
        if len(run) == 1:
            if run not in seen:
                seen.add(run)
                toks.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in seen:
                    seen.add(bg)
                    toks.append(bg)
    if not toks:
        return ""
    return " OR ".join(f'"{t}"' for t in toks[:16])


def _infer_mem_type(key: str, category: str = "", mem_type: str = "") -> str:
    if mem_type in _VALID_MEM_TYPES:
        return mem_type
    low_k = (key or "").lower()
    cat = (category or "").lower()
    if low_k.startswith(("pref/", "profile/", "user/")) or cat in (
        "偏好",
        "身份",
        "称呼",
        "profile",
    ):
        return "profile"
    if low_k.startswith(("lesson/", "exp/", "pitfall/", "incident/")) or cat in (
        "经验",
        "教训",
        "踩坑",
        "episodic",
    ):
        return "episodic"
    if low_k.startswith(("proc/", "sop/", "how/")) or cat in (
        "流程",
        "步骤",
        "procedural",
    ):
        return "procedural"
    return "semantic"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, entrance TEXT, last_active_at TEXT,
  status TEXT DEFAULT 'active', created_at TEXT);
CREATE TABLE IF NOT EXISTS pending_actions (
  action_id TEXT PRIMARY KEY, session_id TEXT, entrance TEXT,
  tool_name TEXT, params_json TEXT, risk_level TEXT,
  summary TEXT, status TEXT DEFAULT 'pending',
  expires_at TEXT, decided_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, entrance TEXT,
  session_id TEXT, tool_name TEXT, params_json TEXT,
  decision TEXT, matched_rule TEXT, exit_code INTEGER,
  duration_ms INTEGER, msg_id TEXT);
CREATE TABLE IF NOT EXISTS llm_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,
  workspace_id TEXT DEFAULT '', entrance TEXT DEFAULT '',
  model TEXT DEFAULT '', input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0, cached_tokens INTEGER DEFAULT 0,
  total_tokens INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_llm_usage_ts ON llm_usage(ts DESC);
CREATE TABLE IF NOT EXISTS candidate_templates (
  id TEXT PRIMARY KEY, created_from_session TEXT, origin_tool TEXT,
  script_text TEXT, description TEXT, status TEXT DEFAULT 'candidate',
  promoted_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY, cron TEXT, target TEXT,
  push_entrance TEXT, enabled INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS workflow_runs (
  run_id TEXT PRIMARY KEY, workflow_id TEXT, description TEXT,
  status TEXT, mode TEXT, params_json TEXT, steps_json TEXT,
  error TEXT, started_at TEXT, finished_at TEXT);
CREATE INDEX IF NOT EXISTS idx_runs_wf ON workflow_runs(workflow_id, started_at DESC);
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, name TEXT, type TEXT, description TEXT,
  workdir TEXT, notes TEXT, pinned_skills TEXT,
  status TEXT DEFAULT 'active', entrance TEXT,
  message_count INTEGER DEFAULT 0, created_at TEXT, last_active_at TEXT);
CREATE INDEX IF NOT EXISTS idx_ws_type ON workspaces(type, last_active_at DESC);
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, value TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'global', workspace_id TEXT DEFAULT '',
  category TEXT DEFAULT '', pinned INTEGER DEFAULT 0,
  status TEXT DEFAULT 'active', expires_at TEXT, hits INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT, created_from TEXT DEFAULT '');
-- 同一 (scope, workspace, key) 只允许一条 active（archived 不占位，可被新记忆顶替）
CREATE UNIQUE INDEX IF NOT EXISTS ux_memories_active
  ON memories(scope, workspace_id, key) WHERE status='active';
CREATE INDEX IF NOT EXISTS idx_mem_prompt
  ON memories(status, pinned DESC, updated_at DESC);
CREATE TABLE IF NOT EXISTS agent_runs (
  run_id TEXT PRIMARY KEY, zone_id TEXT, agent TEXT, prompt TEXT,
  status TEXT DEFAULT 'running', exit_code INTEGER, duration_ms INTEGER,
  log_path TEXT, pid INTEGER, workdir TEXT, command_json TEXT,
  entrance TEXT, workspace_id TEXT, started_at TEXT, finished_at TEXT,
  kind TEXT DEFAULT 'task');
CREATE INDEX IF NOT EXISTS idx_agent_runs_zone ON agent_runs(zone_id, started_at DESC);
CREATE TABLE IF NOT EXISTS shortcut_runs (
  run_id TEXT PRIMARY KEY, shortcut_id TEXT, kind TEXT,
  params_json TEXT, status TEXT DEFAULT 'running',
  output TEXT, error TEXT, session TEXT,
  started_at TEXT, finished_at TEXT, duration_ms INTEGER);
CREATE INDEX IF NOT EXISTS idx_sc_runs ON shortcut_runs(shortcut_id, started_at DESC);
CREATE TABLE IF NOT EXISTS shortcut_chats (
  id INTEGER PRIMARY KEY AUTOINCREMENT, shortcut_id TEXT,
  role TEXT, text TEXT, ts TEXT);
CREATE INDEX IF NOT EXISTS idx_sc_chats ON shortcut_chats(shortcut_id, id DESC);
CREATE TABLE IF NOT EXISTS schedule_runs (
  run_id TEXT PRIMARY KEY, schedule_id TEXT, status TEXT,
  summary TEXT, started_at TEXT, finished_at TEXT);
CREATE INDEX IF NOT EXISTS idx_sched_runs ON schedule_runs(schedule_id, started_at DESC);
CREATE TABLE IF NOT EXISTS chat_msgs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT, role TEXT,
  text TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_chat_ws ON chat_msgs(workspace_id, id);
CREATE TABLE IF NOT EXISTS bots (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, title TEXT DEFAULT '',
  description TEXT DEFAULT '', greeting TEXT DEFAULT '',
  avatar_emoji TEXT DEFAULT '🤖', avatar_color TEXT DEFAULT '',
  avatar_image TEXT DEFAULT '',
  model_id TEXT DEFAULT '',
  is_primary INTEGER DEFAULT 0,
  status TEXT DEFAULT 'active',
  created_at TEXT, updated_at TEXT, last_active_at TEXT);
CREATE INDEX IF NOT EXISTS idx_bots_name ON bots(name);
CREATE TABLE IF NOT EXISTS channel_msgs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT, userid TEXT,
  chatid TEXT, text TEXT, accepted INTEGER DEFAULT 0, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_chan_msgs ON channel_msgs(channel, id);
"""

# jarvis-core 目标闭环状态（Task / Step / Checkpoint / Event），与 chat_msgs 分离
_CORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS core_tasks (
  id TEXT PRIMARY KEY, workspace_id TEXT, goal TEXT, status TEXT,
  goal_json TEXT, plan_json TEXT, attempts INTEGER DEFAULT 0,
  max_attempts INTEGER DEFAULT 3, last_error TEXT,
  created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS idx_core_tasks_ws ON core_tasks(workspace_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS core_steps (
  id TEXT PRIMARY KEY, task_id TEXT, seq INTEGER, title TEXT, capability TEXT,
  status TEXT, step_json TEXT, observation_json TEXT, error TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS idx_core_steps_task ON core_steps(task_id, seq);
CREATE TABLE IF NOT EXISTS core_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, event_type TEXT,
  payload_json TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_core_events_task ON core_events(task_id, id);
CREATE TABLE IF NOT EXISTS core_checkpoints (
  task_id TEXT PRIMARY KEY, state_json TEXT, created_at TEXT);
"""


class Store:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.executescript(_CORE_SCHEMA)
        # 旧库迁移：agent_runs 补 kind 列（幂等；列已存在则跳过）
        try:
            self.conn.execute(
                "ALTER TABLE agent_runs ADD COLUMN kind TEXT DEFAULT 'task'"
            )
            self.conn.commit()
        except Exception:
            pass
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """轻量迁移：按需补列（历史库原地升级）。"""
        def add_cols(table: str, cols: list[tuple[str, str]]) -> None:
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in cols:
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

        add_cols("workspaces", [("auto_compact", "INTEGER DEFAULT 0"),
                                ("bot_id", "TEXT DEFAULT ''"),
                                ("members_json", "TEXT DEFAULT '[]'"),
                                ("muted_json", "TEXT DEFAULT '[]'"),
                                ("auto_relay", "INTEGER DEFAULT 1"),
                                ("max_rounds", "INTEGER DEFAULT 6"),
                                ("discussion_mode", "TEXT DEFAULT 'smart'")])
        add_cols("bots", [("avatar_image", "TEXT DEFAULT ''"),
                          ("is_primary", "INTEGER DEFAULT 0")])
        add_cols("candidate_templates", [
            ("params_json", "TEXT"), ("steps_json", "TEXT"),
            ("kind", "TEXT DEFAULT 'script'"),
            ("payload_json", "TEXT"), ("source_json", "TEXT"),
            ("validation_json", "TEXT"), ("content_hash", "TEXT DEFAULT ''"),
            ("published_ref", "TEXT DEFAULT ''"), ("updated_at", "TEXT"),
        ])
        add_cols("schedules", [("kind", "TEXT"), ("payload_json", "TEXT"), ("name", "TEXT"),
                               ("last_run_at", "TEXT"), ("last_status", "TEXT")])
        add_cols("workflow_runs", [("workspace_id", "TEXT"), ("trigger", "TEXT")])
        add_cols("audit_log", [("workspace_id", "TEXT")])
        add_cols("memories", [
            ("mem_type", "TEXT DEFAULT 'semantic'"),
            ("confidence", "REAL DEFAULT 1.0"),
            ("last_accessed_at", "TEXT DEFAULT ''"),
        ])
        self._migrate_legacy_schedules()
        self._migrate_memory_json()
        self._init_memory_fts()

    def _init_memory_fts(self) -> None:
        """初始化 memories_fts 全文索引（SQLite FTS5，支持中英混合检索）。"""
        self._fts_enabled = False
        try:
            self.conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts "
                "USING fts5(memory_id UNINDEXED, tokens)"
            )
            self._fts_enabled = True
        except Exception:  # noqa: BLE001
            return
        # 存量记忆补齐索引（幂等）
        indexed = {
            int(r[0])
            for r in self.conn.execute("SELECT memory_id FROM memories_fts").fetchall()
        }
        rows = self.conn.execute(
            "SELECT id, key, value, category FROM memories WHERE status='active'"
        ).fetchall()
        to_add = [
            (r["id"], _memory_tokens(f"{r['key']} {r['category']} {r['value']}"))
            for r in rows
            if int(r["id"]) not in indexed
        ]
        if to_add:
            self.conn.executemany(
                "INSERT INTO memories_fts (memory_id, tokens) VALUES (?, ?)", to_add
            )

    def _sync_memory_fts(
        self, mid: int, key: str, value: str, category: str = "", status: str = "active"
    ) -> None:
        if not getattr(self, "_fts_enabled", False):
            return
        self.conn.execute("DELETE FROM memories_fts WHERE memory_id=?", (mid,))
        if status == "active":
            self.conn.execute(
                "INSERT INTO memories_fts (memory_id, tokens) VALUES (?, ?)",
                (mid, _memory_tokens(f"{key} {category} {value}")),
            )

    def _delete_memory_fts(self, ids: list[int]) -> None:
        if not getattr(self, "_fts_enabled", False) or not ids:
            return
        self.conn.executemany(
            "DELETE FROM memories_fts WHERE memory_id=?", [(i,) for i in ids]
        )

    def _migrate_memory_json(self) -> None:
        """旧版全局 memory.json → memories 表（一次性；导入后改名 .bak）。"""
        import json as _json

        import my_jarvis.gateway.paths as paths
        src = paths.DATA_DIR / "memory.json"
        if not src.exists():
            return
        try:
            data = _json.loads(src.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(data, dict):
            data = {}
        count = self.conn.execute(
            "SELECT COUNT(*) c FROM memories").fetchone()["c"]
        if count == 0 and data:
            now = datetime.now().isoformat()
            for k, v in data.items():
                self.conn.execute(
                    "INSERT INTO memories (key, value, scope, workspace_id,"
                    " status, created_at, updated_at, created_from)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (str(k), str(v), "global", "", "active", now, now, "migrated"))
            self.conn.commit()
        src.rename(src.with_name("memory.json.bak"))

    def _migrate_legacy_schedules(self) -> None:
        """v2 target 字符串 → v3 kind/payload（幂等）。"""
        rows = self.conn.execute(
            "SELECT id, target FROM schedules WHERE kind IS NULL").fetchall()
        for r in rows:
            t = r["target"] or ""
            if t.startswith("workflow:"):
                kind, payload = "workflow", {"workflow": t[len("workflow:"):]}
            elif t.startswith("agent:"):
                kind, payload = "llm", {"prompt": t[len("agent:"):]}
            else:
                kind, payload = "llm", {"prompt": t}
            self.conn.execute(
                "UPDATE schedules SET kind=?, payload_json=?, name=?"
                " WHERE id=?", (kind, _json(payload), r["id"], r["id"]))
        if rows:
            self.conn.commit()

    def create_workspace(self, name: str, ws_type: str = "ephemeral", description: str = "",
                         workdir: str = "", notes: str = "", pinned_skills: list | None = None,
                         entrance: str = "web", ws_id: str | None = None,
                         auto_compact: int = 0) -> dict:
        wid = ws_id or f"{'proj' if ws_type == 'project' else 'tmp'}-{uuid.uuid4().hex[:8]}"
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO workspaces (id, name, type, description, workdir, notes,"
            " pinned_skills, status, entrance, message_count, created_at,"
            " last_active_at, auto_compact)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (wid, name, ws_type, description, workdir, notes,
             _json(pinned_skills or []), "active", entrance, 0, now, now,
             int(bool(auto_compact))))
        self.conn.commit()
        return self.workspace(wid)

    def workspace(self, ws_id: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM workspaces WHERE id=?", (ws_id,)).fetchone()
        return self._ws_row(row) if row else None

    def list_workspaces(self, ws_type: Optional[str] = None,
                        status: str = "active") -> list[dict]:
        sql = "SELECT * FROM workspaces WHERE status=?"
        args: list = [status]
        if ws_type:
            sql += " AND type=?"
            args.append(ws_type)
        sql += " ORDER BY last_active_at DESC"
        return [self._ws_row(r) for r in self.conn.execute(sql, args).fetchall()]

    def update_workspace(self, ws_id: str, **fields) -> Optional[dict]:
        allowed = {"name", "description", "workdir", "notes", "pinned_skills",
                   "status", "type", "auto_compact", "members", "muted",
                   "auto_relay", "max_rounds", "discussion_mode"}
        sets, args = [], []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            col = {"members": "members_json", "muted": "muted_json"}.get(k, k)
            sets.append(f"{col}=?")
            args.append(_json(v) if k in ("members", "muted", "pinned_skills") else v)
        if not sets:
            return self.workspace(ws_id)
        args.append(ws_id)
        cur = self.conn.execute(f"UPDATE workspaces SET {', '.join(sets)} WHERE id=?", args)
        self.conn.commit()
        return self.workspace(ws_id) if cur.rowcount else None

    def touch_workspace(self, ws_id: str) -> None:
        self.conn.execute(
            "UPDATE workspaces SET last_active_at=?, message_count=message_count+1"
            " WHERE id=?", (datetime.now().isoformat(), ws_id))
        self.conn.commit()

    def delete_workspace(self, ws_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM workspaces WHERE id=?", (ws_id,))
        mem_ids = [
            int(r["id"])
            for r in self.conn.execute(
                "SELECT id FROM memories WHERE scope='workspace' AND workspace_id=?",
                (ws_id,),
            ).fetchall()
        ]
        self.conn.execute(
            "DELETE FROM memories WHERE scope='workspace' AND workspace_id=?",
            (ws_id,))
        self._delete_memory_fts(mem_ids)
        self.conn.execute("DELETE FROM chat_msgs WHERE workspace_id=?", (ws_id,))
        self.conn.execute(
            "DELETE FROM candidate_templates WHERE created_from_session=? AND status!='active'",
            (ws_id,))
        self.conn.commit()
        return cur.rowcount > 0

    _CHAT_KEEP = 500

    def log_chat(self, workspace_id: str, role: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO chat_msgs (workspace_id, role, text, created_at)"
            " VALUES (?,?,?,?)",
            (workspace_id, role, text, datetime.now().isoformat()))
        self.conn.execute(
            "DELETE FROM chat_msgs WHERE workspace_id=? AND id < "
            "(SELECT MIN(id) FROM (SELECT id FROM chat_msgs"
            " WHERE workspace_id=? ORDER BY id DESC LIMIT ?))",
            (workspace_id, workspace_id, self._CHAT_KEEP))
        self.conn.commit()

    def chat_history(self, workspace_id: str, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, role, text, created_at FROM chat_msgs"
            " WHERE workspace_id=? ORDER BY id DESC LIMIT ?",
            (workspace_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    _CHAN_KEEP = 500

    def log_channel_msg(self, channel: str, userid: str, chatid: str,
                        text: str, accepted: bool) -> None:
        self.conn.execute(
            "INSERT INTO channel_msgs (channel, userid, chatid, text, accepted, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (channel, userid, chatid, text, 1 if accepted else 0,
             datetime.now().isoformat()))
        self.conn.execute(
            "DELETE FROM channel_msgs WHERE channel=? AND id < "
            "(SELECT MIN(id) FROM (SELECT id FROM channel_msgs"
            " WHERE channel=? ORDER BY id DESC LIMIT ?))",
            (channel, channel, self._CHAN_KEEP))
        self.conn.commit()

    def channel_msgs(self, channel: str, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT userid, chatid, text, accepted, created_at FROM channel_msgs"
            " WHERE channel=? ORDER BY id DESC LIMIT ?",
            (channel, limit)).fetchall()
        return [dict(r) for r in rows]

    def default_workspace(self, entrance: str) -> dict:
        """入口默认临时工作区（CLI/企微等无显式工作区时使用）。"""
        wid = f"tmp-default-{entrance}"
        ws = self.workspace(wid)
        if ws is None:
            ws = self.create_workspace(f"{entrance} 临时会话", "ephemeral",
                                        description="入口默认会话（自动创建）",
                                        entrance=entrance, ws_id=wid)
        return ws

    # ── bots（机器人）：角色化实体 + 专属会话 + scope='bot' 记忆 ──
    def create_bot(self, name: str, title: str = "", description: str = "",
                   greeting: str = "", avatar_emoji: str = "🤖",
                   avatar_color: str = "", model_id: str = "",
                   status: str = "active", is_primary: int = 0) -> dict:
        """创建 Bot 并一并建好其专属会话（workspace，id 与 Bot id 相同）。

        model_id 指向配置页 models.items 的 id；留空 = 跟随默认模型。
        """
        bid = f"bot-{uuid.uuid4().hex[:8]}"
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO bots (id, name, title, description, greeting,"
            " avatar_emoji, avatar_color, avatar_image, model_id, is_primary,"
            " status, created_at, updated_at, last_active_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (bid, name, title, description, greeting, avatar_emoji, avatar_color,
             "", model_id, int(bool(is_primary)), status, now, now, now))
        self.conn.execute(
            "INSERT INTO workspaces (id, name, type, description, workdir, notes,"
            " pinned_skills, status, entrance, message_count, created_at,"
            " last_active_at, auto_compact, bot_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (bid, name, "bot", description, "", "", _json([]), "active", "web",
             0, now, now, 0, bid))
        self.conn.commit()
        return self.bot(bid) or {}

    def bot(self, bot_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()
        return self._bot_row(row) if row else None

    def get_bot_by_name(self, name: str, exclude_id: str = "") -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM bots WHERE name=? AND id<>?", (name, exclude_id)).fetchone()
        return self._bot_row(row) if row else None

    def list_bots(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM bots"
        args: list = []
        if status:
            sql += " WHERE status=?"
            args.append(status)
        sql += " ORDER BY last_active_at DESC, created_at DESC"
        return [self._bot_row(r) for r in self.conn.execute(sql, args).fetchall()]

    def update_bot(self, bot_id: str, **fields) -> dict | None:
        allowed = {"name", "title", "description", "greeting", "avatar_emoji",
                   "avatar_color", "avatar_image", "model_id", "status",
                   "is_primary"}
        sets, args = [], []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            sets.append(f"{k}=?")
            args.append(v)
        if sets:
            sets.append("updated_at=?")
            args.append(datetime.now().isoformat())
            args.append(bot_id)
            cur = self.conn.execute(f"UPDATE bots SET {', '.join(sets)} WHERE id=?", args)
            if not cur.rowcount:
                return None
        bot = self.bot(bot_id)
        if bot is not None and "name" in fields and fields["name"]:
            self.conn.execute(
                "UPDATE workspaces SET name=? WHERE id=? AND type='bot'",
                (fields["name"], bot_id))
        self.conn.commit()
        return bot

    def touch_bot(self, bot_id: str) -> None:
        self.conn.execute(
            "UPDATE bots SET last_active_at=? WHERE id=?",
            (datetime.now().isoformat(), bot_id))
        self.conn.commit()

    def delete_bot(self, bot_id: str) -> bool:
        """删除 Bot：级联删除其专属会话（chat_msgs）与 scope='bot' 记忆。"""
        cur = self.conn.execute("DELETE FROM bots WHERE id=?", (bot_id,))
        self.conn.execute("DELETE FROM chat_msgs WHERE workspace_id=?", (bot_id,))
        self.conn.execute(
            "DELETE FROM workspaces WHERE id=? AND type='bot'", (bot_id,))
        self.conn.execute(
            "DELETE FROM memories WHERE scope='bot' AND workspace_id=?", (bot_id,))
        self.conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _bot_row(row) -> dict:
        return dict(row)

    # ── Bot 专属记忆（scope='bot'，workspace_id=bot id）──
    def memories_for_bot(self, bot_id: str, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE status='active' AND scope='bot'"
            " AND workspace_id=?"
            " ORDER BY pinned DESC, updated_at DESC LIMIT ?", (bot_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def search_bot_memories(self, bot_id: str, q: str, limit: int = 8) -> list[dict]:
        pat = _safe_like_pattern(q)
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE status='active' AND scope='bot'"
            " AND workspace_id=?"
            " AND (key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
            " ORDER BY pinned DESC, hits DESC, updated_at DESC LIMIT ?",
            (bot_id, pat, pat, pat, limit)).fetchall()
        return [dict(r) for r in rows]

    def sweep_ephemeral(self, retention_days: int = 30) -> list[str]:
        """清理空闲超期的临时会话（项目永不自动清理）。返回被删 id。"""
        cutoff = (datetime.now() - timedelta(days=max(1, retention_days))).isoformat()
        rows = self.conn.execute(
            "SELECT id FROM workspaces WHERE type='ephemeral' AND last_active_at < ?"
            " AND id NOT LIKE 'tmp-default-%'", (cutoff,)).fetchall()
        ids = [r["id"] for r in rows]
        for wid in ids:
            self.conn.execute("DELETE FROM workspaces WHERE id=?", (wid,))
            self.conn.execute("DELETE FROM chat_msgs WHERE workspace_id=?", (wid,))
        if ids:
            self.conn.commit()
        return ids

    @staticmethod
    def _ws_row(row) -> dict:
        import json as _jsonlib
        d = dict(row)
        try:
            d["pinned_skills"] = _jsonlib.loads(d.get("pinned_skills") or "[]")
        except Exception:  # noqa: BLE001
            d["pinned_skills"] = []
        for src, dst in (("members_json", "members"), ("muted_json", "muted")):
            try:
                d[dst] = _jsonlib.loads(d.pop(src) or "[]")
            except Exception:  # noqa: BLE001
                d[dst] = []
        return d

    # ── sessions ──
    def get_or_create_session(self, session_id: Optional[str], entrance: Entrance) -> str:
        if session_id:
            row = self.conn.execute("SELECT id FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row:
                self.conn.execute("UPDATE sessions SET last_active_at=? WHERE id=?",
                                  (datetime.now().isoformat(), session_id))
                self.conn.commit()
                return session_id
        sid = session_id or f"{entrance.value}-{uuid.uuid4().hex[:8]}"
        now = datetime.now().isoformat()
        self.conn.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?)",
                          (sid, entrance.value, now, "active", now))
        self.conn.commit()
        return sid

    # ── pending actions ──
    def add_pending(self, session_id: str, entrance: Entrance, tool_name: str,
                    params: dict, risk: RiskLevel, summary: str, timeout_min: int) -> str:
        aid = uuid.uuid4().hex
        now = datetime.now()
        exp = (now + timedelta(minutes=timeout_min)).isoformat()
        self.conn.execute(
            "INSERT INTO pending_actions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (aid, session_id, entrance.value, tool_name,
             _json(params), risk.value, summary, "pending", exp, None, now.isoformat()))
        self.conn.commit()
        return aid

    def decide(self, action_id: str, decision: str) -> Optional[dict]:
        """approve / reject：只在动作仍为 pending 且未过期时生效（条件更新）。

        返回该行并附 `applied` 标记（action 不存在返回 None）。已决/已过期的
        调用返回 applied=False——调用方不得据此再发通知或做扩展授予（会话/运行
        豁免、「始终允许」规则），否则一条从未执行的调用也能学出永久放行规则。
        """
        now = datetime.now()
        status = "executing" if decision == "approve" else "rejected"
        cur = self.conn.execute(
            "UPDATE pending_actions SET status=?, decided_at=? "
            "WHERE action_id=? AND status='pending' AND expires_at > ?",
            (status, now.isoformat(), action_id, now.isoformat()))
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM pending_actions WHERE action_id=?",
                                (action_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["applied"] = cur.rowcount == 1
        return out

    def finish(self, action_id: str, ok: bool) -> None:
        self.conn.execute("UPDATE pending_actions SET status=? WHERE action_id=?",
                          ("done" if ok else "rejected", action_id))
        self.conn.commit()

    def expire_sweep(self) -> list[str]:
        """过期 pending → rejected；返回被流转的 action_id（供 confirmbus 唤醒等待者）。"""
        now = datetime.now().isoformat()
        rows = self.conn.execute(
            "SELECT action_id FROM pending_actions "
            "WHERE status='pending' AND expires_at < ?", (now,)).fetchall()
        ids = [r["action_id"] for r in rows]
        if ids:
            self.conn.execute(
                "UPDATE pending_actions SET status='rejected', decided_at=? "
                "WHERE status='pending' AND expires_at < ?", (now, now))
            self.conn.commit()
        return ids

    def pending_list(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM pending_actions WHERE status='pending' ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    # ── audit ──
    def audit(self, entrance: str, session_id: str, tool_name: str, params: dict,
              decision: str, matched_rule: str, exit_code: Optional[int] = None,
              duration_ms: Optional[int] = None, msg_id: str = "",
              workspace_id: str = "") -> int:
        """写入审计行，返回行 id（供执行结果回填）。"""
        cur = self.conn.execute(
            "INSERT INTO audit_log (ts, entrance, session_id, tool_name, params_json,"
            " decision, matched_rule, exit_code, duration_ms, msg_id, workspace_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (datetime.now().isoformat(), entrance, session_id, tool_name, _json(params),
             decision, matched_rule, exit_code, duration_ms, msg_id, workspace_id))
        self.conn.commit()
        return cur.lastrowid

    def audit_set_result(self, row_id: int, exit_code: int, duration_ms: int) -> None:
        """工具执行完成后回填 exit_code / duration（审计行由 guard 预先写入）。"""
        if row_id is None:
            return
        self.conn.execute(
            "UPDATE audit_log SET exit_code=?, duration_ms=? WHERE id=?",
            (exit_code, duration_ms, row_id))
        self.conn.commit()

    def audit_max_id(self) -> int:
        """当前审计行最大 id（后台任务用它作进度基线：只看基线之后的新行）。"""
        row = self.conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS m FROM audit_log").fetchone()
        return int(row["m"])

    # ── candidates ──
    def add_candidate(self, origin_tool: str, script_text: str, description: str,
                      created_from_session: str = "", steps: list | None = None,
                      params: dict | None = None, kind: str = "script",
                      payload: dict | None = None, source: dict | None = None,
                      validation: dict | None = None, content_hash: str = "") -> str:
        cid = uuid.uuid4().hex
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO candidate_templates "
            "(id, created_from_session, origin_tool, script_text, description, status,"
            " promoted_at, created_at, params_json, steps_json, kind, payload_json,"
            " source_json, validation_json, content_hash, published_ref, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, created_from_session, origin_tool, script_text, description, "candidate",
             None, now, _json(params or {}), _json(steps or []), kind,
             _json(payload or {}), _json(source or {}), _json(validation or {}),
             content_hash, "", now))
        self.conn.commit()
        return cid

    def candidates(self, status: str | None = None,
                   session_id: str | None = None) -> list[dict]:
        conds, args = [], []
        if status:
            conds.append("status=?")
            args.append(status)
        if session_id:
            conds.append("created_from_session=?")
            args.append(session_id)
        sql = "SELECT * FROM candidate_templates"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC"
        rows = self.conn.execute(sql, args).fetchall()
        return [self._candidate_row(r) for r in rows]

    def candidate(self, cid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        return self._candidate_row(row) if row else None

    def candidate_by_hash(self, session_id: str, kind: str, content_hash: str) -> dict | None:
        if not content_hash:
            return None
        row = self.conn.execute(
            "SELECT * FROM candidate_templates WHERE created_from_session=? AND kind=?"
            " AND content_hash=? AND status='candidate' ORDER BY created_at DESC LIMIT 1",
            (session_id, kind, content_hash)).fetchone()
        return self._candidate_row(row) if row else None

    @staticmethod
    def _candidate_row(row) -> dict:
        import json as _jsonlib
        d = dict(row)
        defaults = {
            "params_json": {}, "steps_json": [], "payload_json": {},
            "source_json": {}, "validation_json": {},
        }
        for k, default in defaults.items():
            try:
                d[k] = _jsonlib.loads(d.get(k) or _jsonlib.dumps(default))
            except (TypeError, ValueError):
                d[k] = default
        return d

    def update_candidate_draft(self, cid: str, description: str, payload: dict,
                               script_text: str, params: dict, steps: list,
                               validation: dict, content_hash: str = "") -> dict | None:
        self.conn.execute(
            "UPDATE candidate_templates SET description=?, payload_json=?, script_text=?,"
            " params_json=?, steps_json=?, validation_json=?, content_hash=?, updated_at=?"
            " WHERE id=? AND status='candidate'",
            (description, _json(payload), script_text, _json(params), _json(steps),
             _json(validation), content_hash, datetime.now().isoformat(), cid))
        self.conn.commit()
        return self.candidate(cid)

    def set_candidate_validation(self, cid: str, validation: dict) -> dict | None:
        self.conn.execute(
            "UPDATE candidate_templates SET validation_json=?, updated_at=?"
            " WHERE id=? AND status='candidate'",
            (_json(validation), datetime.now().isoformat(), cid))
        self.conn.commit()
        return self.candidate(cid)

    def promote_candidate(self, cid: str, published_ref: str = "") -> dict | None:
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        if not row:
            return None
        self.conn.execute(
            "UPDATE candidate_templates SET status='active', promoted_at=?, published_ref=?,"
            " updated_at=? WHERE id=? AND status='candidate'",
            (datetime.now().isoformat(), published_ref, datetime.now().isoformat(), cid))
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        return self._candidate_row(row)

    def delete_candidate(self, cid: str) -> bool:
        cur = self.conn.execute("DELETE FROM candidate_templates WHERE id=? AND status!='active'",
                                (cid,))
        self.conn.commit()
        return cur.rowcount > 0

    def create_run(self, record: dict) -> None:
        self.conn.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, description, status, mode,"
            " params_json, steps_json, error, started_at, finished_at, workspace_id, trigger)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["run_id"], record["workflow_id"], record.get("description", ""),
             record["status"], record["mode"], _json(record.get("params", {})),
             _json(record.get("steps", [])), record.get("error"),
             record.get("started_at"), record.get("finished_at"),
             record.get("workspace_id", ""), record.get("trigger", "manual")))
        self.conn.commit()

    def finish_run(self, record: dict) -> None:
        self.conn.execute(
            "UPDATE workflow_runs SET status=?, steps_json=?, error=?, finished_at=?"
            " WHERE run_id=?",
            (record["status"], _json(record.get("steps", [])), record.get("error"),
             record.get("finished_at"), record["run_id"]))
        self.conn.commit()

    def list_runs(self, workflow_id: str, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT run_id, workflow_id, description, status, mode, params_json,"
            " error, started_at, finished_at, trigger, workspace_id"
            " FROM workflow_runs WHERE workflow_id=?"
            " ORDER BY started_at DESC LIMIT ?", (workflow_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM workflow_runs WHERE run_id=?",
                                (run_id,)).fetchone()
        if not row:
            return None
        import json as _jsonlib
        d = dict(row)
        for k in ("params_json", "steps_json"):
            try:
                d[k] = _jsonlib.loads(d.get(k) or ("{}" if k == "params_json" else "[]"))
            except Exception:
                d[k] = {} if k == "params_json" else []
        return d


    def list_memories(self, workspace_id: str | None = None, scope: str | None = None,
                      status: str = "active", q: str | None = None,
                      category: str | None = None) -> list[dict]:
        """管理面列表：按作用域/状态/关键词过滤，置顶优先、按更新时间倒序。"""
        conds, args = ["status=?"], [status]
        if scope == "global":
            conds.append("scope='global'")
        elif scope == "workspace":
            if workspace_id is None:
                conds.append("scope='workspace'")
            else:
                conds.append("scope='workspace' AND workspace_id=?")
                args.append(workspace_id)
        if q:
            pat = _safe_like_pattern(q)
            conds.append(
                "(key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
            )
            args += [pat] * 3
        if category:
            conds.append("category=?")
            args.append(category)
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE {' AND '.join(conds)}"
            " ORDER BY pinned DESC, updated_at DESC", args).fetchall()
        return [dict(r) for r in rows]

    def get_memory(self, mid: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM memories WHERE id=?",
                                (mid,)).fetchone()
        return dict(row) if row else None

    def upsert_memory(self, key: str, value: str, scope: str = "global",
                      workspace_id: str = "", category: str = "",
                      created_from: str = "", mem_type: str = "",
                      confidence: float | None = None) -> tuple[int, bool]:
        """同 (scope, workspace, key) 的 active 记忆：命中即更新（保 created_at），
        否则新建。返回 (id, 是否新建)。归档的同键记忆不挡路（可被顶替）。"""
        now = datetime.now().isoformat()
        resolved_type = _infer_mem_type(key, category, mem_type)
        conf = max(0.0, min(1.0, float(confidence))) if confidence is not None else 1.0
        row = self.conn.execute(
            "SELECT id, mem_type, confidence FROM memories"
            " WHERE scope=? AND workspace_id=? AND key=? AND status='active'",
            (scope, workspace_id, key)).fetchone()
        if row:
            keep_type = mem_type if mem_type in _VALID_MEM_TYPES else (row["mem_type"] or resolved_type)
            keep_conf = conf if confidence is not None else (row["confidence"] if row["confidence"] is not None else 1.0)
            self.conn.execute(
                "UPDATE memories SET value=?, category=?, mem_type=?, confidence=?,"
                " updated_at=? WHERE id=?",
                (value, category, keep_type, keep_conf, now, row["id"]))
            self._sync_memory_fts(int(row["id"]), key, value, category, "active")
            self.conn.commit()
            return row["id"], False
        cur = self.conn.execute(
            "INSERT INTO memories (key, value, scope, workspace_id, category,"
            " mem_type, confidence, status, created_at, updated_at, created_from)"
            " VALUES (?,?,?,?,?,?,?,'active',?,?,?)",
            (key, value, scope, workspace_id, category, resolved_type, conf,
             now, now, created_from))
        mid = int(cur.lastrowid)
        self._sync_memory_fts(mid, key, value, category, "active")
        self.conn.commit()
        return mid, True

    def update_memory(self, mid: int, **fields) -> dict | None:
        row = self.get_memory(mid)
        if row is None:
            return None
        allowed = {}
        for k in ("key", "value", "category", "pinned", "status", "expires_at",
                  "mem_type", "confidence"):
            if k in fields and fields[k] is not None:
                allowed[k] = fields[k]
        if "key" in allowed or "status" in allowed:
            scope, ws = row["scope"], row["workspace_id"]
            new_key = allowed.get("key", row["key"])
            new_status = allowed.get("status", row["status"])
            clash = self.conn.execute(
                "SELECT id FROM memories WHERE scope=? AND workspace_id=? AND key=?"
                " AND status=? AND id<>?", (scope, ws, new_key, new_status, mid)).fetchone()
            if clash:
                raise ValueError(f"同键 {new_key!r} 的 {new_status} 记忆已存在 (id={clash['id']})")
        if allowed:
            allowed["updated_at"] = datetime.now().isoformat()
            sets = ", ".join(f"{k}=?" for k in allowed)
            self.conn.execute(f"UPDATE memories SET {sets} WHERE id=?",
                              (*allowed.values(), mid))
            updated = self.get_memory(mid)
            if updated is not None:
                self._sync_memory_fts(
                    mid, updated["key"], updated["value"],
                    updated.get("category") or "", updated.get("status") or "active")
            self.conn.commit()
            return updated
        return self.get_memory(mid)

    def delete_memory(self, mid: int) -> bool:
        cur = self.conn.execute("DELETE FROM memories WHERE id=?", (mid,))
        self._delete_memory_fts([mid])
        self.conn.commit()
        return cur.rowcount > 0

    def _score_memory_row(self, row: dict, lexical: float, now: datetime) -> float:
        """综合排序：词法相关性(BM25/匹配) + 时间衰减 + 访问频次 + 置信度 + 置顶。"""
        ts_str = row.get("last_accessed_at") or row.get("updated_at") or row.get("created_at") or ""
        age_days = 0.0
        if ts_str:
            try:
                age_days = max(0.0, (now - datetime.fromisoformat(ts_str)).total_seconds() / 86400.0)
            except ValueError:
                age_days = 30.0
        recency = 1.0 / (1.0 + age_days / 30.0)
        freq = min(int(row.get("hits") or 0), 20) / 20.0
        conf = float(row.get("confidence") if row.get("confidence") is not None else 1.0)
        pin = 1.0 if row.get("pinned") else 0.0
        return lexical * 0.55 + recency * 0.20 + freq * 0.10 + conf * 0.10 + pin * 0.05

    def search_memories(self, q: str, workspace_id: str = "", limit: int = 8) -> list[dict]:
        """agent 混合检索：FTS5 BM25（支持中英多词/模糊）+ 子串兜底 + 综合重排。"""
        query = str(q or "").strip()
        if not query:
            return []
        candidates: dict[int, tuple[dict, float]] = {}

        # 1. FTS5 BM25 召回
        fts_expr = _fts_query(query)
        if getattr(self, "_fts_enabled", False) and fts_expr:
            try:
                fts_rows = self.conn.execute(
                    "SELECT m.*, bm25(memories_fts) AS rank"
                    " FROM memories_fts f JOIN memories m ON m.id = f.memory_id"
                    " WHERE memories_fts MATCH ? AND m.status='active'"
                    " AND (m.scope='global' OR (m.scope='workspace' AND m.workspace_id=?))"
                    " ORDER BY rank LIMIT ?",
                    (fts_expr, workspace_id, max(limit * 4, 24)),
                ).fetchall()
                for r in fts_rows:
                    d = dict(r)
                    raw_rank = float(d.pop("rank", 0.0))
                    # SQLite bm25 越小（越负）相关性越高，归一到 (0, 1]
                    lex = 1.0 / (1.0 + max(0.0, raw_rank + 10.0) / 10.0) if raw_rank < 0 else 1.0 / (1.0 + raw_rank)
                    candidates[int(d["id"])] = (d, lex)
            except sqlite3.Error:
                # FTS5 查询语法异常时回退到下方的子串兜底
                candidates.clear()

        # 2. 精确子串兜底（兼容特殊符号/路径/单字；超长文档提示词如 HTML PPT 生成任务跳过整段 LIKE，
        #    并转义 %/_，避免触发 SQLite "LIKE or GLOB pattern too complex"）
        if len(query) <= _LIKE_MAX_CHARS:
            pat = _safe_like_pattern(query)
            try:
                like_rows = self.conn.execute(
                    "SELECT * FROM memories WHERE status='active' AND"
                    " (scope='global' OR (scope='workspace' AND workspace_id=?))"
                    " AND (key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\'"
                    " OR category LIKE ? ESCAPE '\\')"
                    " ORDER BY pinned DESC, hits DESC, updated_at DESC LIMIT ?",
                    (workspace_id, pat, pat, pat, max(limit * 2, 16)),
                ).fetchall()
            except sqlite3.Error:
                like_rows = []
            for r in like_rows:
                d = dict(r)
                mid = int(d["id"])
                prev_lex = candidates[mid][1] if mid in candidates else 0.0
                # 精确子串命中给予较高词法分
                candidates[mid] = (d, max(prev_lex, 0.95))

        if not candidates:
            return []
        now = datetime.now()
        ranked = sorted(
            candidates.values(),
            key=lambda pair: self._score_memory_row(pair[0], pair[1], now),
            reverse=True,
        )
        return [row for row, _score in ranked[:limit]]

    def recall_memories(
        self, query: str, workspace_id: str = "", limit: int = 8
    ) -> list[dict]:
        """按当前轮用户意图自动召回相关记忆（供提示词按需注入）。"""
        return self.search_memories(query, workspace_id=workspace_id, limit=limit)

    def memories_by_type(
        self,
        workspace_id: str = "",
        mem_types: tuple[str, ...] = ("profile",),
        limit: int = 20,
    ) -> list[dict]:
        """按 mem_type 取记忆（如常驻注入的 profile 层 + pinned）。"""
        marks = ",".join("?" * len(mem_types))
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE status='active'"
            f" AND (scope='global' OR (scope='workspace' AND workspace_id=?))"
            f" AND (pinned=1 OR mem_type IN ({marks}))"
            f" ORDER BY pinned DESC, updated_at DESC LIMIT ?",
            (workspace_id, *mem_types, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def memory_hits(self, ids: list[int]) -> None:
        if not ids:
            return
        now = datetime.now().isoformat()
        self.conn.executemany(
            "UPDATE memories SET hits=hits+1, last_accessed_at=? WHERE id=?",
            [(now, i) for i in ids])
        self.conn.commit()

    def memories_for_prompt(self, workspace_id: str = "", limit: int = 100) -> list[dict]:
        """注入集合：pinned 优先，其后按更新时间；global 与该 workspace 的 active。"""
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE status='active' AND"
            " (scope='global' OR (scope='workspace' AND workspace_id=?))"
            " ORDER BY pinned DESC, updated_at DESC LIMIT ?",
            (workspace_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def count_memories(self, status: str = "active",
                       workspace_id: str | None = None) -> int:
        """条数。workspace_id 给定时返回"注入候选"（global + 该工作区）的条数，
        供预算截断的省略提示计算；缺省统计全部。"""
        if workspace_id is None:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM memories WHERE status=?", (status,)).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM memories WHERE status=? AND"
                " (scope='global' OR (scope='workspace' AND workspace_id=?))",
                (status, workspace_id)).fetchone()
        return row["c"]

    def expire_memories(self) -> int:
        """到期的 active 记忆 → archived（sweep 调用，返回条数）。"""
        now = datetime.now().isoformat()
        expired_ids = [
            int(r["id"])
            for r in self.conn.execute(
                "SELECT id FROM memories WHERE status='active'"
                " AND expires_at IS NOT NULL AND expires_at < ?",
                (now,),
            ).fetchall()
        ]
        cur = self.conn.execute(
            "UPDATE memories SET status='archived' WHERE status='active'"
            " AND expires_at IS NOT NULL AND expires_at < ?", (now,))
        self._delete_memory_fts(expired_ids)
        self.conn.commit()
        return cur.rowcount


    def create_agent_run(self, record: dict) -> None:
        self.conn.execute(
            "INSERT INTO agent_runs (run_id, zone_id, agent, prompt, status,"
            " log_path, pid, workdir, command_json, entrance, workspace_id,"
            " started_at, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["run_id"], record["zone_id"], record["agent"],
             record["prompt"], "running", record["log_path"], record.get("pid"),
             record["workdir"], _json(record.get("command") or []),
             record.get("entrance") or "", record.get("workspace_id") or "",
             record["started_at"], record.get("kind") or "task"))
        self.conn.commit()

    def finish_agent_run(self, run_id: str, status: str, exit_code: int | None,
                         duration_ms: int) -> bool:
        cur = self.conn.execute(
            "UPDATE agent_runs SET status=?, exit_code=?, duration_ms=?,"
            " finished_at=? WHERE run_id=? AND status='running'",
            (status, exit_code, duration_ms, datetime.now().isoformat(), run_id))
        self.conn.commit()
        return cur.rowcount > 0

    def get_agent_run(self, run_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM agent_runs WHERE run_id=?",
                                (run_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            import json as _jsonlib
            d["command"] = _jsonlib.loads(d.pop("command_json") or "[]")
        except Exception:  # noqa: BLE001
            d["command"] = []
        return d

    def create_shortcut_run(self, record: dict) -> None:
        self.conn.execute(
            "INSERT INTO shortcut_runs (run_id, shortcut_id, kind, params_json,"
            " status, session, started_at) VALUES (?,?,?,?,?,?,?)",
            (record["run_id"], record["shortcut_id"], record.get("kind"),
             record.get("params_json") or "{}", "running",
             record.get("session") or "", record.get("started_at")))
        self.conn.commit()

    def finish_shortcut_run(self, run_id: str, status: str, output: str,
                            error: str = "", duration_ms: int = 0) -> None:
        self.conn.execute(
            "UPDATE shortcut_runs SET status=?, output=?, error=?,"
            " finished_at=?, duration_ms=? WHERE run_id=?",
            (status, output, error,
             time.strftime("%Y-%m-%dT%H:%M:%S"), duration_ms, run_id))
        self.conn.commit()

    def list_shortcut_runs(self, shortcut_id: str,
                           limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM shortcut_runs WHERE shortcut_id=?"
            " ORDER BY started_at DESC LIMIT ?",
            (shortcut_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def get_shortcut_run(self, run_id: str) -> dict | None:
        """按 run_id 取单条执行记录（AI 修复验证要复用失败那次的参数）。"""
        row = self.conn.execute(
            "SELECT * FROM shortcut_runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def clear_shortcut_runs(self, shortcut_id: str) -> int:
        """清空该快捷指令的执行记录。返回删除的行数。

        只清列表数据：失败现场目录（shortcut_failures/<run_id>/，AI 修复的
        输入）与修复会话保留在盘上，不随记录清空删除。
        """
        cur = self.conn.execute(
            "DELETE FROM shortcut_runs WHERE shortcut_id=?", (shortcut_id,))
        self.conn.commit()
        return cur.rowcount

    def append_shortcut_chat(self, shortcut_id: str, role: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO shortcut_chats (shortcut_id, role, text, ts)"
            " VALUES (?,?,?,?)",
            (shortcut_id, role, text,
             time.strftime("%Y-%m-%dT%H:%M:%S")))
        self.conn.commit()

    def list_shortcut_chat(self, shortcut_id: str,
                           limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT role, text, ts FROM shortcut_chats WHERE shortcut_id=?"
            " ORDER BY id ASC LIMIT ?",
            (shortcut_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def clear_shortcut_chat(self, shortcut_id: str) -> int:
        """清空快捷指令对话记录，返回删除条数。"""
        cur = self.conn.execute(
            "DELETE FROM shortcut_chats WHERE shortcut_id=?", (shortcut_id,))
        self.conn.commit()
        return cur.rowcount

    def list_agent_runs(self, zone_id: str | None = None,
                        limit: int = 50) -> list[dict]:
        if zone_id:
            rows = self.conn.execute(
                "SELECT * FROM agent_runs WHERE zone_id=?"
                " ORDER BY started_at DESC LIMIT ?", (zone_id, limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT ?",
                (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                import json as _jsonlib
                d["command"] = _jsonlib.loads(d.pop("command_json") or "[]")
            except Exception:  # noqa: BLE001
                d["command"] = []
            out.append(d)
        return out

    def running_agent_runs(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM agent_runs WHERE status='running'").fetchall()
        return [self.get_agent_run(r["run_id"]) for r in rows]


    def add_schedule_run(self, record: dict) -> None:
        self.conn.execute(
            "INSERT INTO schedule_runs (run_id, schedule_id, status, summary,"
            " started_at, finished_at) VALUES (?,?,?,?,?,?)",
            (record["run_id"], record["schedule_id"], record["status"],
             record.get("summary", "")[:2000], record["started_at"],
             record.get("finished_at")))
        self.conn.commit()

    def list_schedule_runs(self, schedule_id: str, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM schedule_runs WHERE schedule_id=?"
            " ORDER BY started_at DESC LIMIT ?", (schedule_id, limit)).fetchall()
        return [dict(r) for r in rows]


    def core_task_create(self, task_id: str, workspace_id: str, goal: str,
                         goal_json: str, plan_json: str = "{}",
                         max_attempts: int = 3) -> None:
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO core_tasks (id, workspace_id, goal, status, goal_json,"
            " plan_json, attempts, max_attempts, last_error, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, workspace_id, goal, "PLANNING", goal_json, plan_json,
             0, max_attempts, "", now, now))
        self.conn.commit()

    def core_task_get(self, task_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM core_tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def core_task_open(self, workspace_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM core_tasks WHERE workspace_id=? AND status NOT IN"
            " ('COMPLETED','FAILED','CANCELLED') ORDER BY updated_at DESC LIMIT 1",
            (workspace_id,)).fetchone()
        return dict(row) if row else None

    def core_task_update(self, task_id: str, **fields) -> None:
        allowed = {"status", "goal_json", "plan_json", "attempts",
                   "max_attempts", "last_error", "goal"}
        cols = [k for k in fields if k in allowed]
        if not cols:
            return
        sets = ", ".join(f"{k}=?" for k in cols) + ", updated_at=?"
        self.conn.execute(
            f"UPDATE core_tasks SET {sets} WHERE id=?",
            (*[fields[k] for k in cols], datetime.now().isoformat(), task_id))
        self.conn.commit()

    def core_step_save(self, task_id: str, seq: int, step: dict) -> None:
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT OR REPLACE INTO core_steps (id, task_id, seq, title, capability,"
            " status, step_json, observation_json, error, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (step.get("id") or f"{task_id}:{seq}", task_id, seq,
             step.get("title", ""), step.get("capability", ""),
             step.get("status", "pending"), _json(step),
             _json(step.get("observation", {})), step.get("error", ""), now))
        self.conn.commit()

    def core_steps(self, task_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM core_steps WHERE task_id=? ORDER BY seq", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def core_event(self, task_id: str, event_type: str, payload: dict) -> None:
        self.conn.execute(
            "INSERT INTO core_events (task_id, event_type, payload_json, created_at)"
            " VALUES (?,?,?,?)",
            (task_id, event_type, _json(payload), datetime.now().isoformat()))
        self.conn.commit()

    def core_events(self, task_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM core_events WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def core_checkpoint_save(self, task_id: str, state: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO core_checkpoints (task_id, state_json, created_at)"
            " VALUES (?,?,?)", (task_id, _json(state), datetime.now().isoformat()))
        self.conn.commit()

    def core_checkpoint_get(self, task_id: str) -> dict | None:
        import json
        row = self.conn.execute(
            "SELECT * FROM core_checkpoints WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row["state_json"]) if row else None

    def record_llm_usage(
        self,
        *,
        workspace_id: str = "",
        entrance: str = "",
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        tot = int(total_tokens or (int(input_tokens or 0) + int(output_tokens or 0)))
        self.conn.execute(
            "INSERT INTO llm_usage (ts, workspace_id, entrance, model, "
            "input_tokens, output_tokens, cached_tokens, total_tokens) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                datetime.now().isoformat(),
                str(workspace_id or ""),
                str(entrance or ""),
                str(model or ""),
                int(input_tokens or 0),
                int(output_tokens or 0),
                int(cached_tokens or 0),
                tot,
            ),
        )
        self.conn.commit()

    def llm_usage_summary(self, days: int = 14) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) AS inp, "
            "COALESCE(SUM(output_tokens), 0) AS outp, "
            "COALESCE(SUM(cached_tokens), 0) AS cached, "
            "COALESCE(SUM(total_tokens), 0) AS tot, "
            "COUNT(*) AS calls FROM llm_usage"
        ).fetchone()
        inp = int(row["inp"] or 0)
        cached = int(row["cached"] or 0)
        by_model = [
            dict(r)
            for r in self.conn.execute(
                "SELECT COALESCE(model, 'unknown') AS model, COUNT(*) AS calls, "
                "SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
                "SUM(cached_tokens) AS cached_tokens, SUM(total_tokens) AS total_tokens "
                "FROM llm_usage GROUP BY model ORDER BY total_tokens DESC LIMIT 10"
            ).fetchall()
        ]
        by_day = [
            dict(r)
            for r in self.conn.execute(
                "SELECT substr(ts, 1, 10) AS day, COUNT(*) AS calls, "
                "SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
                "SUM(cached_tokens) AS cached_tokens, SUM(total_tokens) AS total_tokens "
                "FROM llm_usage WHERE ts IS NOT NULL "
                "GROUP BY substr(ts, 1, 10) ORDER BY day DESC LIMIT ?",
                (max(1, int(days or 14)),),
            ).fetchall()
        ]
        by_day.reverse()
        return {
            "calls": int(row["calls"] or 0),
            "input_tokens": inp,
            "output_tokens": int(row["outp"] or 0),
            "cached_tokens": cached,
            "total_tokens": int(row["tot"] or 0),
            "cache_hit_rate": round(cached / inp, 4) if inp > 0 else 0.0,
            "by_model": by_model,
            "by_day": by_day,
        }


def _json(o: Any) -> str:
    import json
    return json.dumps(o, ensure_ascii=False, default=str)
