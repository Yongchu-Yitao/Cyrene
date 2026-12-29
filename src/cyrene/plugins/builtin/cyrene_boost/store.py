"""Durable SQLite storage for Boost task groups, DAG state, constraints, and command-group messages."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from cyrene.platform.persistence.sqlite_pool import pooled_connection


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _enable_wal(path: Path) -> None:
    conn = sqlite3.connect(str(path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    finally:
        conn.close()


class BoostStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _enable_wal(self.path)
        self._init_schema()

    @contextmanager
    def _conn(self, *, write: bool = True):
        with pooled_connection(
            self.path,
            timeout=30.0,
            busy_timeout_ms=5000,
            row_factory=sqlite3.Row,
            foreign_keys=True,
            write=write,
        ) as conn:
            yield conn

    def _init_schema(self) -> None:
        with self._conn(write=True) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS boost_groups (
                    group_id TEXT PRIMARY KEY,
                    owner_session_id TEXT NOT NULL,
                    trigger_run_id TEXT NOT NULL DEFAULT '',
                    owner_kind TEXT NOT NULL DEFAULT 'chat',
                    project_id TEXT NOT NULL DEFAULT '',
                    workspace_path TEXT NOT NULL DEFAULT '',
                    work_device_json TEXT NOT NULL DEFAULT '{}',
                    permission_mode TEXT NOT NULL DEFAULT 'auto',
                    reasoning_effort TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    contract TEXT NOT NULL DEFAULT '',
                    self_work_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'running',
                    requested_concurrency INTEGER NOT NULL DEFAULT 0,
                    effective_concurrency INTEGER NOT NULL DEFAULT 4,
                    delivery_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    delivered_at TEXT NOT NULL DEFAULT '',
                    ended_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_boost_groups_owner
                    ON boost_groups(owner_session_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS boost_tasks (
                    task_id TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL REFERENCES boost_groups(group_id) ON DELETE CASCADE,
                    task_key TEXT NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'general',
                    is_self_work INTEGER NOT NULL DEFAULT 0,
                    session_id TEXT NOT NULL DEFAULT '',
                    goal TEXT NOT NULL DEFAULT '',
                    files_json TEXT NOT NULL DEFAULT '[]',
                    deliverable TEXT NOT NULL DEFAULT '',
                    criteria TEXT NOT NULL DEFAULT '',
                    depends_on_json TEXT NOT NULL DEFAULT '[]',
                    brief TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'waiting_deps',
                    latest_summary TEXT NOT NULL DEFAULT '',
                    preview_json TEXT NOT NULL DEFAULT '{}',
                    pending_question_json TEXT NOT NULL DEFAULT '{}',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    ask_count INTEGER NOT NULL DEFAULT 0,
                    constraint_version_applied INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(group_id, task_key)
                );
                CREATE INDEX IF NOT EXISTS idx_boost_tasks_group
                    ON boost_tasks(group_id, position ASC);
                CREATE INDEX IF NOT EXISTS idx_boost_tasks_session
                    ON boost_tasks(session_id);

                CREATE TABLE IF NOT EXISTS boost_messages (
                    message_id TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL REFERENCES boost_groups(group_id) ON DELETE CASCADE,
                    seq INTEGER NOT NULL,
                    sender_kind TEXT NOT NULL,
                    sender_key TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    msg_kind TEXT NOT NULL DEFAULT 'instruction',
                    target_keys_json TEXT NOT NULL DEFAULT '[]',
                    content TEXT NOT NULL DEFAULT '',
                    receipt_text TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_boost_messages_group
                    ON boost_messages(group_id, seq ASC);

                CREATE TABLE IF NOT EXISTS boost_constraints (
                    group_id TEXT NOT NULL REFERENCES boost_groups(group_id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    updated_by TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(group_id, version)
                );

                CREATE TABLE IF NOT EXISTS boost_receipts (
                    receipt_key TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS boost_pending_wakeups (
                    request_id TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL REFERENCES boost_groups(group_id) ON DELETE CASCADE,
                    message TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 1,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_boost_wakeups_group
                    ON boost_pending_wakeups(group_id, created_at ASC);
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(boost_groups)").fetchall()}
            if "ended_at" not in cols:
                conn.execute("ALTER TABLE boost_groups ADD COLUMN ended_at TEXT NOT NULL DEFAULT ''")
            if "allow_external_agents" not in cols:
                conn.execute("ALTER TABLE boost_groups ADD COLUMN allow_external_agents INTEGER NOT NULL DEFAULT 0")
            if "commander_executor_id" not in cols:
                conn.execute("ALTER TABLE boost_groups ADD COLUMN commander_executor_id TEXT NOT NULL DEFAULT 'cyrene'")
            task_cols = {row[1] for row in conn.execute("PRAGMA table_info(boost_tasks)").fetchall()}
            for col_name, col_def in (
                ("executor_id", "TEXT NOT NULL DEFAULT 'cyrene'"),
                ("executor_name", "TEXT NOT NULL DEFAULT 'Cyrene'"),
                ("agent_binding_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("worktree_path", "TEXT NOT NULL DEFAULT ''"),
                ("branch_name", "TEXT NOT NULL DEFAULT ''"),
                ("base_commit", "TEXT NOT NULL DEFAULT ''"),
                ("inspect_worktree_of", "TEXT NOT NULL DEFAULT ''"),
                ("permission_policy", "TEXT NOT NULL DEFAULT ''"),
                ("merge_status", "TEXT NOT NULL DEFAULT ''"),
                ("merge_commit", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in task_cols:
                    conn.execute(f"ALTER TABLE boost_tasks ADD COLUMN {col_name} {col_def}")

    def replay_receipt(self, key: str, fingerprint: str) -> dict[str, Any] | None:
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT fingerprint, response_json FROM boost_receipts WHERE receipt_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            if row["fingerprint"] != fingerprint:
                raise ValueError("Idempotency key reused with different arguments")
            return _json_loads(row["response_json"], {})

    def save_receipt(self, key: str, fingerprint: str, response: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO boost_receipts(receipt_key, fingerprint, response_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (key, fingerprint, _json_dumps(response), utc_now_iso()),
            )

    def create_group(self, group: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO boost_groups(
                    group_id, owner_session_id, trigger_run_id, owner_kind, project_id,
                    workspace_path, work_device_json, permission_mode, reasoning_effort,
                    title, contract, self_work_json, status, requested_concurrency,
                    effective_concurrency, delivery_summary, created_at, updated_at, delivered_at,
                    allow_external_agents, commander_executor_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    group["group_id"],
                    group["owner_session_id"],
                    group.get("trigger_run_id", ""),
                    group.get("owner_kind", "chat"),
                    group.get("project_id", ""),
                    group.get("workspace_path", ""),
                    _json_dumps(group.get("work_device") or {}),
                    group.get("permission_mode", "auto"),
                    group.get("reasoning_effort", ""),
                    group["title"],
                    group.get("contract", ""),
                    _json_dumps(group.get("self_work") or {}),
                    group.get("status", "running"),
                    int(group.get("requested_concurrency", 0) or 0),
                    int(group.get("effective_concurrency", 4) or 4),
                    group.get("delivery_summary", ""),
                    now,
                    now,
                    "",
                    1 if group.get("allow_external_agents") else 0,
                    str(group.get("commander_executor_id") or "cyrene"),
                ),
            )
            for idx, task in enumerate(tasks):
                conn.execute(
                    """
                    INSERT INTO boost_tasks(
                        task_id, group_id, task_key, position, name, role, is_self_work,
                        session_id, goal, files_json, deliverable, criteria, depends_on_json,
                        brief, status, latest_summary, preview_json, pending_question_json,
                        usage_json, error, retry_count, ask_count, constraint_version_applied,
                        created_at, updated_at,
                        executor_id, executor_name, agent_binding_json, worktree_path,
                        branch_name, base_commit, inspect_worktree_of, permission_policy,
                        merge_status, merge_commit
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task["task_id"],
                        group["group_id"],
                        task["task_key"],
                        idx,
                        task["name"],
                        task.get("role", "general"),
                        1 if task.get("is_self_work") else 0,
                        task.get("session_id", ""),
                        task.get("goal", ""),
                        _json_dumps(task.get("files") or []),
                        task.get("deliverable", ""),
                        task.get("criteria", ""),
                        _json_dumps(task.get("depends_on") or []),
                        task.get("brief", ""),
                        task.get("status", "waiting_deps"),
                        task.get("latest_summary", ""),
                        _json_dumps(task.get("preview") or {}),
                        _json_dumps(task.get("pending_question") or {}),
                        _json_dumps(task.get("usage") or {}),
                        task.get("error", ""),
                        int(task.get("retry_count", 0) or 0),
                        int(task.get("ask_count", 0) or 0),
                        int(task.get("constraint_version_applied", 0) or 0),
                        now,
                        now,
                        str(task.get("executor_id") or "cyrene"),
                        str(task.get("executor_name") or "Cyrene"),
                        _json_dumps(task.get("agent_binding") or {}),
                        str(task.get("worktree_path") or ""),
                        str(task.get("branch_name") or ""),
                        str(task.get("base_commit") or ""),
                        str(task.get("inspect_worktree_of") or ""),
                        str(task.get("permission_policy") or ""),
                        str(task.get("merge_status") or ""),
                        str(task.get("merge_commit") or ""),
                    ),
                )
        return self.get_group_snapshot(group["group_id"]) or {}

    def add_task(self, group_id: str, task: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS max_pos FROM boost_tasks WHERE group_id = ?",
                (group_id,),
            ).fetchone()
            pos = int(row["max_pos"]) + 1 if row else 0
            conn.execute(
                """
                INSERT INTO boost_tasks(
                    task_id, group_id, task_key, position, name, role, is_self_work,
                    session_id, goal, files_json, deliverable, criteria, depends_on_json,
                    brief, status, latest_summary, preview_json, pending_question_json,
                    usage_json, error, retry_count, ask_count, constraint_version_applied,
                    created_at, updated_at,
                    executor_id, executor_name, agent_binding_json, worktree_path,
                    branch_name, base_commit, inspect_worktree_of, permission_policy,
                    merge_status, merge_commit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task["task_id"],
                    group_id,
                    task["task_key"],
                    pos,
                    task["name"],
                    task.get("role", "general"),
                    1 if task.get("is_self_work") else 0,
                    task.get("session_id", ""),
                    task.get("goal", ""),
                    _json_dumps(task.get("files") or []),
                    task.get("deliverable", ""),
                    task.get("criteria", ""),
                    _json_dumps(task.get("depends_on") or []),
                    task.get("brief", ""),
                    task.get("status", "waiting_deps"),
                    task.get("latest_summary", ""),
                    _json_dumps(task.get("preview") or {}),
                    _json_dumps(task.get("pending_question") or {}),
                    _json_dumps(task.get("usage") or {}),
                    task.get("error", ""),
                    0,
                    0,
                    int(task.get("constraint_version_applied", 0) or 0),
                    now,
                    now,
                    str(task.get("executor_id") or "cyrene"),
                    str(task.get("executor_name") or "Cyrene"),
                    _json_dumps(task.get("agent_binding") or {}),
                    str(task.get("worktree_path") or ""),
                    str(task.get("branch_name") or ""),
                    str(task.get("base_commit") or ""),
                    str(task.get("inspect_worktree_of") or ""),
                    str(task.get("permission_policy") or ""),
                    str(task.get("merge_status") or ""),
                    str(task.get("merge_commit") or ""),
                ),
            )
            conn.execute("UPDATE boost_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))
        return self.get_task(group_id, task["task_key"]) or {}

    def update_group(self, group_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now_iso()
        mapping = {
            "work_device": ("work_device_json", _json_dumps),
            "self_work": ("self_work_json", _json_dumps),
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k in mapping:
                col, fn = mapping[k]
                cols.append(f"{col} = ?")
                vals.append(fn(v))
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        vals.append(group_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE boost_groups SET {', '.join(cols)} WHERE group_id = ?", vals)

    def update_task(self, group_id: str, task_key: str, **fields: Any) -> None:
        if not fields:
            return
        now = utc_now_iso()
        fields["updated_at"] = now
        json_map = {
            "files": "files_json",
            "depends_on": "depends_on_json",
            "preview": "preview_json",
            "pending_question": "pending_question_json",
            "usage": "usage_json",
            "agent_binding": "agent_binding_json",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k in json_map:
                cols.append(f"{json_map[k]} = ?")
                vals.append(_json_dumps(v))
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        vals.extend([group_id, task_key])
        with self._conn() as conn:
            conn.execute(
                f"UPDATE boost_tasks SET {', '.join(cols)} WHERE group_id = ? AND task_key = ?",
                vals,
            )
            conn.execute("UPDATE boost_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))

    def append_message(
        self,
        group_id: str,
        *,
        message_id: str,
        sender_kind: str,
        sender_key: str = "",
        sender_name: str = "",
        msg_kind: str = "instruction",
        target_keys: list[str] | None = None,
        content: str = "",
        receipt_text: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM boost_messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            if existing is not None:
                return self._message_dict(existing)
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM boost_messages WHERE group_id = ?",
                (group_id,),
            ).fetchone()
            seq = int(row["max_seq"]) + 1 if row else 1
            conn.execute(
                """
                INSERT INTO boost_messages(
                    message_id, group_id, seq, sender_kind, sender_key, sender_name,
                    msg_kind, target_keys_json, content, receipt_text, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    group_id,
                    seq,
                    sender_kind,
                    sender_key,
                    sender_name,
                    msg_kind,
                    _json_dumps(target_keys or []),
                    content,
                    receipt_text,
                    _json_dumps(metadata or {}),
                    now,
                ),
            )
            conn.execute("UPDATE boost_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))
            inserted = conn.execute(
                "SELECT * FROM boost_messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            return self._message_dict(inserted)

    def add_constraint(self, group_id: str, text: str, *, updated_by: str = "user") -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM boost_constraints WHERE group_id = ?",
                (group_id,),
            ).fetchone()
            version = int(row["max_ver"]) + 1 if row else 1
            conn.execute(
                """
                INSERT INTO boost_constraints(group_id, version, text, updated_by, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (group_id, version, text, updated_by, now),
            )
            conn.execute("UPDATE boost_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))
        return {"group_id": group_id, "version": version, "text": text, "updated_by": updated_by, "created_at": now}

    def latest_constraint(self, group_id: str) -> dict[str, Any] | None:
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM boost_constraints WHERE group_id = ? ORDER BY version DESC LIMIT 1",
                (group_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_group(self, group_id: str) -> dict[str, Any] | None:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT * FROM boost_groups WHERE group_id = ?", (group_id,)).fetchone()
            return self._group_dict(row) if row is not None else None

    def get_task(self, group_id: str, task_key: str) -> dict[str, Any] | None:
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM boost_tasks WHERE group_id = ? AND task_key = ?",
                (group_id, task_key),
            ).fetchone()
            return self._task_dict(row) if row is not None else None

    def find_task_by_session(self, session_id: str) -> dict[str, Any] | None:
        if not session_id:
            return None
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM boost_tasks WHERE session_id = ? LIMIT 1",
                (session_id,),
            ).fetchone()
            return self._task_dict(row) if row is not None else None

    def save_pending_wakeup(self, group_id: str, request_id: str, message: str, error: str = "") -> None:
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT attempts FROM boost_pending_wakeups WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if row is not None:
                conn.execute(
                    """
                    UPDATE boost_pending_wakeups
                    SET attempts = ?, last_error = ?, updated_at = ?
                    WHERE request_id = ?
                    """,
                    (int(row["attempts"] or 0) + 1, str(error or "")[:500], now, request_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO boost_pending_wakeups(
                        request_id, group_id, message, attempts, last_error, created_at, updated_at
                    ) VALUES (?, ?, ?, 1, ?, ?, ?)
                    """,
                    (request_id, group_id, message, str(error or "")[:500], now, now),
                )

    def list_pending_wakeups(self, group_id: str) -> list[dict[str, Any]]:
        with self._conn(write=False) as conn:
            rows = conn.execute(
                """
                SELECT request_id, group_id, message, attempts, last_error, created_at, updated_at
                FROM boost_pending_wakeups
                WHERE group_id = ?
                ORDER BY created_at ASC
                """,
                (group_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_pending_wakeup(self, request_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM boost_pending_wakeups WHERE request_id = ?", (request_id,))

    def delete_group(self, group_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM boost_groups WHERE group_id = ?", (group_id,))

    def delete_groups_for_owner(self, owner_session_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM boost_groups WHERE owner_session_id = ?",
                (owner_session_id,),
            )
            return int(cur.rowcount or 0)

    def active_group_ids(self) -> list[str]:
        with self._conn(write=False) as conn:
            return [row[0] for row in conn.execute(
                "SELECT group_id FROM boost_groups WHERE status IN ('running','blocked')"
            )]

    def list_groups_for_owner(
        self,
        owner_session_id: str,
        *,
        active_only: bool = False,
        include_messages: bool = True,
    ) -> list[dict[str, Any]]:
        with self._conn(write=False) as conn:
            if active_only:
                rows = conn.execute(
                    """
                    SELECT group_id FROM boost_groups
                    WHERE owner_session_id = ? AND status IN ('running', 'blocked')
                    ORDER BY created_at DESC
                    """,
                    (owner_session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT group_id FROM boost_groups
                    WHERE owner_session_id = ?
                    ORDER BY created_at DESC
                    """,
                    (owner_session_id,),
                ).fetchall()
        snapshots = []
        for row in rows:
            snap = self.get_group_snapshot(row["group_id"], include_messages=include_messages)
            if snap is not None:
                snapshots.append(snap)
        return snapshots

    def get_group_snapshot(self, group_id: str, *, include_messages: bool = True) -> dict[str, Any] | None:
        with self._conn(write=False) as conn:
            g_row = conn.execute("SELECT * FROM boost_groups WHERE group_id = ?", (group_id,)).fetchone()
            if g_row is None:
                return None
            t_rows = conn.execute(
                "SELECT * FROM boost_tasks WHERE group_id = ? ORDER BY position ASC",
                (group_id,),
            ).fetchall()
            m_rows = (
                conn.execute(
                    "SELECT * FROM boost_messages WHERE group_id = ? ORDER BY seq ASC",
                    (group_id,),
                ).fetchall()
                if include_messages
                else []
            )
            c_rows = conn.execute(
                "SELECT * FROM boost_constraints WHERE group_id = ? ORDER BY version DESC",
                (group_id,),
            ).fetchall()
        group = self._group_dict(g_row)
        group["tasks"] = [self._task_dict(r) for r in t_rows]
        if include_messages:
            group["messages"] = [self._message_dict(r) for r in m_rows]
        group["constraints"] = [dict(r) for r in c_rows]
        group["active_constraint"] = group["constraints"][0] if group["constraints"] else None
        return group

    @staticmethod
    def _group_dict(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "group_id": row["group_id"],
            "owner_session_id": row["owner_session_id"],
            "trigger_run_id": row["trigger_run_id"],
            "owner_kind": row["owner_kind"],
            "project_id": row["project_id"],
            "workspace_path": row["workspace_path"],
            "work_device": _json_loads(row["work_device_json"], {}),
            "permission_mode": row["permission_mode"],
            "reasoning_effort": row["reasoning_effort"],
            "title": row["title"],
            "contract": row["contract"],
            "self_work": _json_loads(row["self_work_json"], {}),
            "status": row["status"],
            "requested_concurrency": int(row["requested_concurrency"] or 0),
            "effective_concurrency": int(row["effective_concurrency"] or 4),
            "delivery_summary": row["delivery_summary"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "delivered_at": row["delivered_at"],
            "ended_at": row["ended_at"] if "ended_at" in keys else "",
            "allow_external_agents": bool(row["allow_external_agents"]) if "allow_external_agents" in keys else False,
            "commander_executor_id": row["commander_executor_id"] if "commander_executor_id" in keys else "cyrene",
        }

    @staticmethod
    def _task_dict(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "task_id": row["task_id"],
            "group_id": row["group_id"],
            "task_key": row["task_key"],
            "position": int(row["position"]),
            "name": row["name"],
            "role": row["role"],
            "is_self_work": bool(row["is_self_work"]),
            "session_id": row["session_id"],
            "goal": row["goal"],
            "files": _json_loads(row["files_json"], []),
            "deliverable": row["deliverable"],
            "criteria": row["criteria"],
            "depends_on": _json_loads(row["depends_on_json"], []),
            "brief": row["brief"],
            "status": row["status"],
            "latest_summary": row["latest_summary"],
            "preview": _json_loads(row["preview_json"], {}),
            "pending_question": _json_loads(row["pending_question_json"], {}),
            "usage": _json_loads(row["usage_json"], {}),
            "error": row["error"],
            "retry_count": int(row["retry_count"] or 0),
            "ask_count": int(row["ask_count"] or 0),
            "constraint_version_applied": int(row["constraint_version_applied"] or 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "executor_id": row["executor_id"] if "executor_id" in keys else "cyrene",
            "executor_name": row["executor_name"] if "executor_name" in keys else "Cyrene",
            "agent_binding": _json_loads(row["agent_binding_json"], {}) if "agent_binding_json" in keys else {},
            "worktree_path": row["worktree_path"] if "worktree_path" in keys else "",
            "branch_name": row["branch_name"] if "branch_name" in keys else "",
            "base_commit": row["base_commit"] if "base_commit" in keys else "",
            "inspect_worktree_of": row["inspect_worktree_of"] if "inspect_worktree_of" in keys else "",
            "permission_policy": row["permission_policy"] if "permission_policy" in keys else "",
            "merge_status": row["merge_status"] if "merge_status" in keys else "",
            "merge_commit": row["merge_commit"] if "merge_commit" in keys else "",
        }

    @staticmethod
    def _message_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "message_id": row["message_id"],
            "group_id": row["group_id"],
            "seq": int(row["seq"]),
            "sender_kind": row["sender_kind"],
            "sender_key": row["sender_key"],
            "sender_name": row["sender_name"],
            "msg_kind": row["msg_kind"],
            "target_keys": _json_loads(row["target_keys_json"], []),
            "content": row["content"],
            "receipt_text": row["receipt_text"],
            "metadata": _json_loads(row["metadata_json"], {}),
            "created_at": row["created_at"],
        }
