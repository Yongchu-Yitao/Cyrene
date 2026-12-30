"""SQLite durable ledger for duplex sessions, task generations, inputs, and deliveries."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from .models import DeliveryItem, TaskLedgerEntry

ACTIVE_TASK_STATUSES = frozenset({
    "accepted",
    "running",
    "holding",
    "waiting_clarification",
    "waiting_permission",
    "cancelling",
})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DuplexStore:
    """Persistent WAL SQLite store for cyrene_duplex state."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._generation_cache: dict[str, int] = {}
        self._init_schema()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA temp_store = MEMORY")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as db:
            mode = db.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != "wal":
                db.execute("PRAGMA journal_mode = WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS duplex_sessions (
                    session_id TEXT PRIMARY KEY,
                    session_generation INTEGER NOT NULL DEFAULT 1,
                    floor_state TEXT NOT NULL DEFAULT 'idle',
                    active_utterance_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS duplex_tasks (
                    task_id TEXT PRIMARY KEY,
                    owner_session_id TEXT NOT NULL,
                    origin_context_id TEXT NOT NULL DEFAULT '',
                    task_generation INTEGER NOT NULL DEFAULT 1,
                    latest_run_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'accepted',
                    last_milestone TEXT NOT NULL DEFAULT '',
                    last_reported_at REAL NOT NULL DEFAULT 0,
                    superseded_reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_duplex_tasks_owner
                    ON duplex_tasks(owner_session_id, status);
                CREATE TABLE IF NOT EXISTS duplex_inputs (
                    client_request_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    session_generation INTEGER NOT NULL,
                    modality TEXT NOT NULL,
                    content TEXT NOT NULL,
                    watermark_json TEXT NOT NULL DEFAULT '{}',
                    decision TEXT NOT NULL DEFAULT 'pending',
                    status TEXT NOT NULL DEFAULT 'admitted',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_duplex_inputs_session
                    ON duplex_inputs(session_id, created_at);
                CREATE TABLE IF NOT EXISTS duplex_deliveries (
                    event_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    task_generation INTEGER NOT NULL,
                    priority INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    delivered_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_duplex_deliveries_session_state
                    ON duplex_deliveries(session_id, state, priority, created_at);
                CREATE TABLE IF NOT EXISTS duplex_side_exchanges (
                    side_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    request_text TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    synced_to_main INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_duplex_side_session
                    ON duplex_side_exchanges(session_id, created_at);
                """
            )
            cols = {
                str(row[1])
                for row in db.execute("PRAGMA table_info(duplex_side_exchanges)").fetchall()
            }
            if "synced_to_main" not in cols:
                # Mark pre-existing historical rows as already synced (1) so upgrades never
                # replay ancient side chats into the next main turn; new inserts write 0 explicitly.
                db.execute(
                    "ALTER TABLE duplex_side_exchanges ADD COLUMN synced_to_main INTEGER NOT NULL DEFAULT 1"
                )

    def get_generation(self, session_id: str) -> int:
        cached = self._generation_cache.get(session_id)
        if cached is not None:
            return cached
        return int(self.get_or_create_session(session_id)["session_generation"])

    def get_or_create_session(self, session_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM duplex_sessions WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                now = _utc_now()
                db.execute(
                    "INSERT OR IGNORE INTO duplex_sessions(session_id, session_generation, floor_state, active_utterance_id, updated_at) "
                    "VALUES (?, 1, 'idle', '', ?)",
                    (session_id, now),
                )
                row = db.execute("SELECT * FROM duplex_sessions WHERE session_id=?", (session_id,)).fetchone()
            data = dict(row)
            self._generation_cache[session_id] = int(data["session_generation"])
            return data

    def bump_generation(self, session_id: str) -> int:
        now = _utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO duplex_sessions(session_id, session_generation, floor_state, active_utterance_id, updated_at) "
                "VALUES (?, 1, 'idle', '', ?)",
                (session_id, now),
            )
            db.execute(
                "UPDATE duplex_sessions SET session_generation = session_generation + 1, updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            row = db.execute("SELECT session_generation FROM duplex_sessions WHERE session_id=?", (session_id,)).fetchone()
            gen = int(row[0])
            self._generation_cache[session_id] = gen
            return gen

    def set_floor_state(self, session_id: str, floor_state: str, *, active_utterance_id: str | None = None) -> None:
        now = _utc_now()
        with self.connect() as db:
            if active_utterance_id is None:
                cur = db.execute(
                    "UPDATE duplex_sessions SET floor_state=?, updated_at=? WHERE session_id=?",
                    (floor_state, now, session_id),
                )
                if cur.rowcount == 0:
                    db.execute(
                        "INSERT OR IGNORE INTO duplex_sessions(session_id, session_generation, floor_state, active_utterance_id, updated_at) "
                        "VALUES (?, 1, ?, '', ?)",
                        (session_id, floor_state, now),
                    )
                    self._generation_cache.setdefault(session_id, 1)
            else:
                cur = db.execute(
                    "UPDATE duplex_sessions SET floor_state=?, active_utterance_id=?, updated_at=? WHERE session_id=?",
                    (floor_state, active_utterance_id, now, session_id),
                )
                if cur.rowcount == 0:
                    db.execute(
                        "INSERT OR IGNORE INTO duplex_sessions(session_id, session_generation, floor_state, active_utterance_id, updated_at) "
                        "VALUES (?, 1, ?, ?, ?)",
                        (session_id, floor_state, active_utterance_id, now),
                    )
                    self._generation_cache.setdefault(session_id, 1)

    def upsert_task(
        self,
        *,
        task_id: str,
        owner_session_id: str,
        origin_context_id: str = "",
        title: str = "",
        status: str = "accepted",
        latest_run_id: str = "",
        last_milestone: str = "",
        bump_generation: bool = False,
    ) -> TaskLedgerEntry:
        now = _utc_now()
        with self.connect() as db:
            existing = db.execute("SELECT * FROM duplex_tasks WHERE task_id=?", (task_id,)).fetchone()
            if existing is None:
                db.execute(
                    "INSERT INTO duplex_tasks(task_id, owner_session_id, origin_context_id, task_generation, "
                    "latest_run_id, title, status, last_milestone, last_reported_at, superseded_reason, updated_at) "
                    "VALUES (?, ?, ?, 1, ?, ?, ?, ?, 0, '', ?)",
                    (task_id, owner_session_id, origin_context_id, latest_run_id, title, status, last_milestone, now),
                )
            else:
                next_gen = int(existing["task_generation"]) + (1 if bump_generation else 0)
                db.execute(
                    "UPDATE duplex_tasks SET origin_context_id=?, task_generation=?, latest_run_id=?, "
                    "title=?, status=?, last_milestone=?, updated_at=? WHERE task_id=?",
                    (
                        origin_context_id or existing["origin_context_id"],
                        next_gen,
                        latest_run_id or existing["latest_run_id"],
                        title or existing["title"],
                        status,
                        last_milestone if last_milestone else existing["last_milestone"],
                        now,
                        task_id,
                    ),
                )
            row = db.execute("SELECT * FROM duplex_tasks WHERE task_id=?", (task_id,)).fetchone()
            return self._task_from_row(row)

    def supersede_task(self, task_id: str, *, reason: str = "user_pivot") -> TaskLedgerEntry | None:
        """Atomically erect a generation fence on a task before async stop settles."""
        now = _utc_now()
        with self.connect() as db:
            existing = db.execute("SELECT * FROM duplex_tasks WHERE task_id=?", (task_id,)).fetchone()
            if existing is None:
                return None
            next_gen = int(existing["task_generation"]) + 1
            db.execute(
                "UPDATE duplex_tasks SET task_generation=?, status='superseded', superseded_reason=?, updated_at=? "
                "WHERE task_id=?",
                (next_gen, reason, now, task_id),
            )
            db.execute(
                "UPDATE duplex_deliveries SET state='discarded_stale' WHERE task_id=? AND task_generation < ? AND state='pending'",
                (task_id, next_gen),
            )
            row = db.execute("SELECT * FROM duplex_tasks WHERE task_id=?", (task_id,)).fetchone()
            return self._task_from_row(row)

    def get_task(self, task_id: str) -> TaskLedgerEntry | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM duplex_tasks WHERE task_id=?", (task_id,)).fetchone()
            return self._task_from_row(row) if row is not None else None

    def list_tasks(self, owner_session_id: str, *, active_only: bool = False) -> list[TaskLedgerEntry]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM duplex_tasks WHERE owner_session_id=? ORDER BY updated_at DESC",
                (owner_session_id,),
            ).fetchall()
        entries = [self._task_from_row(row) for row in rows]
        if active_only:
            return [entry for entry in entries if entry.status in ACTIVE_TASK_STATUSES]
        return entries

    def record_input(
        self,
        *,
        client_request_id: str,
        session_id: str,
        session_generation: int,
        modality: str,
        content: str,
        watermark: dict[str, Any] | None = None,
        status: str = "admitted",
    ) -> tuple[bool, dict[str, Any]]:
        now = _utc_now()
        with self.connect() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO duplex_inputs(client_request_id, session_id, session_generation, modality, "
                "content, watermark_json, decision, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    client_request_id,
                    session_id,
                    int(session_generation),
                    modality,
                    content,
                    json.dumps(watermark or {}, ensure_ascii=False),
                    status,
                    now,
                ),
            ).rowcount > 0
            row = db.execute(
                "SELECT * FROM duplex_inputs WHERE client_request_id=?",
                (client_request_id,),
            ).fetchone()
            return inserted, dict(row)

    def update_input_decision(self, client_request_id: str, *, decision: str, status: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE duplex_inputs SET decision=?, status=? WHERE client_request_id=?",
                (decision, status, client_request_id),
            )

    def enqueue_delivery(
        self,
        *,
        event_id: str,
        session_id: str,
        task_id: str,
        task_generation: int,
        priority: int,
        payload: dict[str, Any],
        state: str = "pending",
    ) -> tuple[bool, DeliveryItem]:
        now = _utc_now()
        with self.connect() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO duplex_deliveries(event_id, session_id, task_id, task_generation, priority, "
                "payload_json, state, created_at, delivered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '')",
                (
                    event_id,
                    session_id,
                    task_id,
                    int(task_generation),
                    int(priority),
                    json.dumps(payload, ensure_ascii=False),
                    state,
                    now,
                ),
            ).rowcount > 0
            row = db.execute("SELECT * FROM duplex_deliveries WHERE event_id=?", (event_id,)).fetchone()
            return inserted, self._delivery_from_row(row)

    def pending_deliveries(self, session_id: str) -> list[DeliveryItem]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM duplex_deliveries WHERE session_id=? AND state='pending' "
                "ORDER BY priority ASC, created_at ASC",
                (session_id,),
            ).fetchall()
        return [self._delivery_from_row(row) for row in rows]

    def mark_deliveries_state(self, event_ids: list[str], state: str) -> None:
        if not event_ids:
            return
        delivered_at = _utc_now() if state == "delivered" else ""
        with self.connect() as db:
            for event_id in event_ids:
                db.execute(
                    "UPDATE duplex_deliveries SET state=?, delivered_at=? WHERE event_id=?",
                    (state, delivered_at, event_id),
                )

    def record_side_exchange(
        self,
        *,
        side_id: str,
        session_id: str,
        generation: int,
        request_text: str,
        reply_text: str,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO duplex_side_exchanges("
                "side_id, session_id, generation, request_text, reply_text, synced_to_main, created_at"
                ") VALUES (?, ?, ?, ?, ?, 0, ?)",
                (side_id, session_id, int(generation), request_text, reply_text, now),
            )
            row = db.execute("SELECT * FROM duplex_side_exchanges WHERE side_id=?", (side_id,)).fetchone()
            return dict(row)

    def list_side_exchanges(self, session_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM duplex_side_exchanges WHERE session_id=? ORDER BY created_at DESC LIMIT ?",
                (session_id, max(1, int(limit))),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def list_unsynced_side_exchanges(self, session_id: str, *, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM duplex_side_exchanges WHERE session_id=? AND synced_to_main=0 "
                "ORDER BY created_at DESC LIMIT ?",
                (session_id, max(1, int(limit))),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def mark_side_exchanges_synced(self, side_ids: list[str]) -> None:
        if not side_ids:
            return
        with self.connect() as db:
            for side_id in side_ids:
                db.execute(
                    "UPDATE duplex_side_exchanges SET synced_to_main=1 WHERE side_id=?",
                    (str(side_id),),
                )

    def snapshot(self, session_id: str) -> dict[str, Any]:
        session = self.get_or_create_session(session_id)
        return {
            "session": session,
            "tasks": [entry.as_dict() for entry in self.list_tasks(session_id)],
            "pending_deliveries": [item.as_dict() for item in self.pending_deliveries(session_id)],
            "side_exchanges": self.list_side_exchanges(session_id, limit=10),
        }

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> TaskLedgerEntry:
        return TaskLedgerEntry(
            task_id=str(row["task_id"]),
            owner_session_id=str(row["owner_session_id"]),
            origin_context_id=str(row["origin_context_id"]),
            task_generation=int(row["task_generation"]),
            latest_run_id=str(row["latest_run_id"]),
            title=str(row["title"]),
            status=str(row["status"]),
            last_milestone=str(row["last_milestone"]),
            last_reported_at=float(row["last_reported_at"]),
            superseded_reason=str(row["superseded_reason"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _delivery_from_row(row: sqlite3.Row) -> DeliveryItem:
        try:
            payload = json.loads(str(row["payload_json"] or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = {}
        return DeliveryItem(
            event_id=str(row["event_id"]),
            session_id=str(row["session_id"]),
            task_id=str(row["task_id"]),
            task_generation=int(row["task_generation"]),
            priority=int(row["priority"]),
            payload=payload if isinstance(payload, dict) else {},
            state=str(row["state"]),
            created_at=str(row["created_at"]),
            delivered_at=str(row["delivered_at"]),
        )
