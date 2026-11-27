"""SQLite 存储：sessions / pending_actions / audit_log / candidate_templates / schedules。"""
from __future__ import annotations
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
import uuid

from .protocol import Entrance, RiskLevel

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
"""


class Store:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """轻量迁移：v1.1 candidate_templates 增加 steps/params/kind 列。"""
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(candidate_templates)")}
        for col, ddl in (("params_json", "TEXT"), ("steps_json", "TEXT"), ("kind", "TEXT DEFAULT 'script'")):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE candidate_templates ADD COLUMN {col} {ddl}")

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
        """approve / reject；超时的由 expire_sweep 流转。"""
        row = self.conn.execute("SELECT * FROM pending_actions WHERE action_id=?", (action_id,)).fetchone()
        if not row or row["status"] != "pending":
            return dict(row) if row else None
        status = "executing" if decision == "approve" else "rejected"
        self.conn.execute("UPDATE pending_actions SET status=?, decided_at=? WHERE action_id=?",
                          (status, datetime.now().isoformat(), action_id))
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM pending_actions WHERE action_id=?", (action_id,)).fetchone()
        return dict(row)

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
              duration_ms: Optional[int] = None, msg_id: str = "") -> int:
        """写入审计行，返回行 id（供执行结果回填）。"""
        cur = self.conn.execute(
            "INSERT INTO audit_log (ts, entrance, session_id, tool_name, params_json,"
            " decision, matched_rule, exit_code, duration_ms, msg_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (datetime.now().isoformat(), entrance, session_id, tool_name, _json(params),
             decision, matched_rule, exit_code, duration_ms, msg_id))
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

    # ── candidates ──
    def add_candidate(self, origin_tool: str, script_text: str, description: str,
                      created_from_session: str = "", steps: list | None = None,
                      params: dict | None = None, kind: str = "script") -> str:
        cid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO candidate_templates "
            "(id, created_from_session, origin_tool, script_text, description, status,"
            " promoted_at, created_at, params_json, steps_json, kind) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, created_from_session, origin_tool, script_text, description, "candidate",
             None, datetime.now().isoformat(),
             _json(params or {}), _json(steps or []), kind))
        self.conn.commit()
        return cid

    def candidates(self, status: Optional[str] = None) -> list[dict]:
        if status:
            rows = self.conn.execute("SELECT * FROM candidate_templates WHERE status=?", (status,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM candidate_templates").fetchall()
        return [self._candidate_row(r) for r in rows]

    def candidate(self, cid: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        return self._candidate_row(row) if row else None

    @staticmethod
    def _candidate_row(row) -> dict:
        import json as _jsonlib
        d = dict(row)
        for k in ("params_json", "steps_json"):
            try:
                d[k] = _jsonlib.loads(d.get(k) or ("{}" if k == "params_json" else "[]"))
            except Exception:
                d[k] = {} if k == "params_json" else []
        return d

    def promote_candidate(self, cid: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        if not row:
            return None
        self.conn.execute("UPDATE candidate_templates SET status='active', promoted_at=? WHERE id=?",
                          (datetime.now().isoformat(), cid))
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM candidate_templates WHERE id=?", (cid,)).fetchone()
        return self._candidate_row(row)

    def delete_candidate(self, cid: str) -> bool:
        cur = self.conn.execute("DELETE FROM candidate_templates WHERE id=? AND status!='active'",
                                (cid,))
        self.conn.commit()
        return cur.rowcount > 0

    # ── 工作流运行历史 ──
    def create_run(self, record: dict) -> None:
        self.conn.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, description, status, mode,"
            " params_json, steps_json, error, started_at, finished_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (record["run_id"], record["workflow_id"], record.get("description", ""),
             record["status"], record["mode"], _json(record.get("params", {})),
             _json(record.get("steps", [])), record.get("error"),
             record.get("started_at"), record.get("finished_at")))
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
            " error, started_at, finished_at FROM workflow_runs WHERE workflow_id=?"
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


def _json(o: Any) -> str:
    import json
    return json.dumps(o, ensure_ascii=False, default=str)
