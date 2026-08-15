"""SQLite journal for Agent Lab sessions, messages, and tool decisions."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional


_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_session (
    uuid TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    context_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_message (
    uuid TEXT PRIMARY KEY,
    session_uuid TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
    content TEXT NOT NULL,
    tool_call_uuid TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(session_uuid, sequence),
    FOREIGN KEY(session_uuid) REFERENCES agent_session(uuid) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_message_session
    ON agent_message(session_uuid, sequence);
CREATE TABLE IF NOT EXISTS agent_tool_call (
    uuid TEXT PRIMARY KEY,
    session_uuid TEXT NOT NULL,
    message_uuid TEXT,
    name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    result_json TEXT,
    state TEXT NOT NULL,
    risk TEXT NOT NULL,
    requires_approval INTEGER NOT NULL,
    approval_reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    FOREIGN KEY(session_uuid) REFERENCES agent_session(uuid) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_tool_call_session
    ON agent_tool_call(session_uuid, created_at, uuid);
PRAGMA user_version = 1;
"""


def _loads(value: Optional[str], default: Any) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class AgentLabStore:
    """Single-process SQLite owner. The browser never accesses this file."""

    def __init__(self, path: str):
        self.path = str(Path(path).expanduser().resolve()) if path != ":memory:" else path
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def session_row(row: sqlite3.Row) -> Dict[str, Any]:
        result = dict(row)
        result["context"] = _loads(result.pop("context_json"), {})
        return result

    @staticmethod
    def message_row(row: sqlite3.Row) -> Dict[str, Any]:
        return dict(row)

    @staticmethod
    def tool_call_row(row: sqlite3.Row) -> Dict[str, Any]:
        result = dict(row)
        result["arguments"] = _loads(result.pop("arguments_json"), {})
        result["result"] = _loads(result.pop("result_json"), None)
        result["requires_approval"] = bool(result["requires_approval"])
        return result

    def create_session(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO agent_session(uuid,title,provider,model,status,context_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    values["uuid"], values["title"], values["provider"],
                    values["model"], values["status"],
                    json.dumps(values.get("context", {}), ensure_ascii=False),
                    values["created_at"], values["updated_at"],
                ),
            )
        return self.get_session(values["uuid"]) or values

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_session ORDER BY updated_at DESC, uuid DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [self.session_row(row) for row in rows]

    def get_session(self, session_uuid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_session WHERE uuid=?", (session_uuid,)
            ).fetchone()
        return self.session_row(row) if row is not None else None

    def update_session_context(
        self, session_uuid: str, context: Dict[str, Any], updated_at: str
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE agent_session SET context_json=?,updated_at=? WHERE uuid=?",
                (json.dumps(context, ensure_ascii=False), updated_at, session_uuid),
            )

    def append_message(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 AS sequence FROM agent_message WHERE session_uuid=?",
                (values["session_uuid"],),
            ).fetchone()
            sequence = int(row["sequence"])
            conn.execute(
                "INSERT INTO agent_message(uuid,session_uuid,sequence,role,content,tool_call_uuid,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    values["uuid"], values["session_uuid"], sequence,
                    values["role"], values.get("content", ""),
                    values.get("tool_call_uuid"), values["created_at"],
                ),
            )
            conn.execute(
                "UPDATE agent_session SET updated_at=? WHERE uuid=?",
                (values["created_at"], values["session_uuid"]),
            )
        return {**values, "sequence": sequence}

    def list_messages(self, session_uuid: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_message WHERE session_uuid=? ORDER BY sequence",
                (session_uuid,),
            ).fetchall()
        return [self.message_row(row) for row in rows]

    def create_tool_call(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO agent_tool_call(uuid,session_uuid,message_uuid,name,arguments_json,result_json,"
                "state,risk,requires_approval,approval_reason,created_at,resolved_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    values["uuid"], values["session_uuid"], values.get("message_uuid"),
                    values["name"], json.dumps(values.get("arguments", {}), ensure_ascii=False),
                    None if values.get("result") is None else json.dumps(values["result"], ensure_ascii=False),
                    values["state"], values["risk"], int(values["requires_approval"]),
                    values.get("approval_reason", ""), values["created_at"], values.get("resolved_at"),
                ),
            )
        return self.get_tool_call(values["uuid"]) or values

    def get_tool_call(self, tool_call_uuid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_tool_call WHERE uuid=?", (tool_call_uuid,)
            ).fetchone()
        return self.tool_call_row(row) if row is not None else None

    def list_tool_calls(self, session_uuid: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_tool_call WHERE session_uuid=? ORDER BY created_at,uuid",
                (session_uuid,),
            ).fetchall()
        return [self.tool_call_row(row) for row in rows]

    def resolve_tool_call(
        self,
        tool_call_uuid: str,
        *,
        state: str,
        result: Any,
        approval_reason: str,
        resolved_at: str,
    ) -> Optional[Dict[str, Any]]:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE agent_tool_call SET state=?,result_json=?,approval_reason=?,resolved_at=? "
                "WHERE uuid=? AND state='awaiting_approval'",
                (
                    state,
                    json.dumps(result, ensure_ascii=False),
                    approval_reason,
                    resolved_at,
                    tool_call_uuid,
                ),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_tool_call(tool_call_uuid)

    def claim_tool_call(
        self, tool_call_uuid: str, *, approval_reason: str
    ) -> Optional[Dict[str, Any]]:
        """Atomically move one pending approval to running before side effects."""

        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE agent_tool_call SET state='running',approval_reason=? "
                "WHERE uuid=? AND state='awaiting_approval'",
                (approval_reason, tool_call_uuid),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_tool_call(tool_call_uuid)

    def finish_tool_call(
        self,
        tool_call_uuid: str,
        *,
        state: str,
        result: Any,
        resolved_at: str,
    ) -> Optional[Dict[str, Any]]:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE agent_tool_call SET state=?,result_json=?,resolved_at=? "
                "WHERE uuid=? AND state='running'",
                (
                    state,
                    json.dumps(result, ensure_ascii=False),
                    resolved_at,
                    tool_call_uuid,
                ),
            )
            if cursor.rowcount != 1:
                return None
        return self.get_tool_call(tool_call_uuid)
