"""Workbench SQLite schema and connection lifecycle."""

from __future__ import annotations

import atexit
from collections import OrderedDict
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workbench_state (
    key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workbench_chats (
    chat_id TEXT PRIMARY KEY,
    ordinal INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workbench_chats_ordinal
    ON workbench_chats(ordinal);
CREATE INDEX IF NOT EXISTS idx_workbench_chats_parent_side
    ON workbench_chats(json_extract(payload_json, '$.parentChatId'))
    WHERE json_extract(payload_json, '$.kind') = 'side-chat';
CREATE TABLE IF NOT EXISTS workbench_chat_messages (
    chat_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    message_id TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    PRIMARY KEY(chat_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_workbench_chat_messages_id
    ON workbench_chat_messages(chat_id, message_id);
CREATE INDEX IF NOT EXISTS idx_chat_recent_user ON workbench_chat_messages(chat_id,ordinal)
    WHERE json_extract(payload_json,'$.role')='user';
CREATE INDEX IF NOT EXISTS idx_chat_recent_dialogue ON workbench_chat_messages(chat_id,ordinal)
    WHERE json_extract(payload_json,'$.role') IN ('user','assistant')
    AND (json_extract(payload_json,'$.role')='user' OR
         (json_type(payload_json,'$.activityCard') IS NOT 'true' AND json_type(payload_json,'$.notificationCard') IS NOT 'true'));
CREATE TABLE IF NOT EXISTS workbench_conversation_commit_outbox (
    event_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    turn_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'running', 'completed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_workbench_commit_outbox_chat_order
    ON workbench_conversation_commit_outbox(chat_id, created_at, event_id);
CREATE INDEX IF NOT EXISTS idx_workbench_commit_outbox_pending
    ON workbench_conversation_commit_outbox(status, created_at, event_id);
CREATE TABLE IF NOT EXISTS workbench_chat_change_sets (
    change_set_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    diff_chars INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workbench_chat_change_sets_chat
    ON workbench_chat_change_sets(chat_id, completed_at DESC);
CREATE TABLE IF NOT EXISTS workbench_chat_change_files (
    change_set_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    diff_text TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(change_set_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_workbench_chat_change_files_path
    ON workbench_chat_change_files(change_set_id, path);
"""

_INBOX_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS workbench_agent_inbox (
        event_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        round_id TEXT NOT NULL DEFAULT '',
        event_type TEXT NOT NULL,
        status TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 0,
        dedupe_key TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        completed_at TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL DEFAULT '',
        batch_id TEXT NOT NULL DEFAULT '',
        termination_reason TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workbench_agent_run_events (
        event_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        round_id TEXT NOT NULL DEFAULT '',
        batch_id TEXT NOT NULL DEFAULT '',
        event_type TEXT NOT NULL,
        tool_call_id TEXT NOT NULL DEFAULT '',
        tool_name TEXT NOT NULL DEFAULT '',
        queue_length INTEGER NOT NULL DEFAULT 0,
        duration_ms REAL,
        tool_queue_wait_ms REAL,
        tool_execution_ms REAL,
        agent_wait_ms REAL,
        result_wait_ms REAL,
        result_queue_delay_ms REAL,
        termination_reason TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
)

_INBOX_INDEXES = (
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_workbench_agent_inbox_dedupe
       ON workbench_agent_inbox(session_id, dedupe_key) WHERE dedupe_key <> ''""",
    """CREATE INDEX IF NOT EXISTS idx_workbench_agent_inbox_pending
       ON workbench_agent_inbox(session_id, status, priority, created_at)""",
    """CREATE INDEX IF NOT EXISTS idx_workbench_agent_inbox_completed
       ON workbench_agent_inbox(status, completed_at)""",
    """CREATE INDEX IF NOT EXISTS idx_workbench_agent_run_events_run
       ON workbench_agent_run_events(session_id, run_id, created_at)""",
    """CREATE INDEX IF NOT EXISTS idx_workbench_agent_run_events_created
       ON workbench_agent_run_events(created_at)""",
)

_INBOX_COLUMNS = (
    ("run_id", "TEXT NOT NULL DEFAULT ''"),
    ("batch_id", "TEXT NOT NULL DEFAULT ''"),
    ("termination_reason", "TEXT NOT NULL DEFAULT ''"),
)

_RUN_EVENT_COLUMNS = (
    ("tool_queue_wait_ms", "REAL"),
    ("tool_execution_ms", "REAL"),
    ("agent_wait_ms", "REAL"),
    ("result_wait_ms", "REAL"),
    ("result_queue_delay_ms", "REAL"),
)

_INBOX_DURABLE_RETENTION_DAYS = 30
_AGENT_RUN_EVENTS_RETENTION_DAYS = 7

_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY: set[str] = set()
_SCHEMA_RAW_PATHS: dict[str, str] = {}

_REAL_SQLITE_CONNECT = sqlite3.connect
_POOL_MAX_PER_DB = 6
_POOL_MAX_DBS = 16
_POOL_IDLE_TTL_SECONDS = 60.0
_SHARED_POOLS_LOCK = threading.Lock()
_SHARED_POOLS: OrderedDict[str, list["_PoolSlot"]] = OrderedDict()


class _PoolSlot:
    __slots__ = ("conn", "identity", "busy_timeout_ms", "last_used")

    def __init__(self, conn: sqlite3.Connection, identity: tuple[int, int], busy_timeout_ms: int) -> None:
        self.conn = conn
        self.identity = identity
        self.busy_timeout_ms = busy_timeout_ms
        self.last_used = time.monotonic()


def _close_pool_slots(slots: list[_PoolSlot]) -> None:
    for slot in slots:
        try:
            slot.conn.close()
        except Exception:
            pass


class _PooledSQLiteConnection:
    """Thin proxy returning a shared WAL connection to its bounded pool on close()."""

    __slots__ = (
        "_conn",
        "_key",
        "_slot",
        "_pooled",
        "_closed",
        "_dirty_authorizer",
        "_dirty_trace",
    )

    def __init__(
        self,
        slot: _PoolSlot,
        key: str,
        *,
        pooled: bool,
    ) -> None:
        self._conn = slot.conn
        self._slot = slot
        self._key = key
        self._pooled = pooled
        self._closed = False
        self._dirty_authorizer = False
        self._dirty_trace = False

    def __enter__(self) -> "_PooledSQLiteConnection":
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        return self._conn.__exit__(exc_type, exc, tb)

    @property
    def row_factory(self) -> Any:
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        self._conn.row_factory = value

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._conn.execute(*args, **kwargs)

    def executemany(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._conn.executemany(*args, **kwargs)

    def executescript(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._conn.executescript(*args, **kwargs)

    def cursor(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._conn.cursor(*args, **kwargs)

    def commit(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        self._conn.commit()

    def rollback(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        self._conn.rollback()

    def set_authorizer(self, callback: Any) -> None:
        self._dirty_authorizer = callback is not None
        self._conn.set_authorizer(callback)

    def set_trace_callback(self, callback: Any) -> None:
        self._dirty_trace = callback is not None
        self._conn.set_trace_callback(callback)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        conn = self._conn
        if not self._pooled:
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            if conn.in_transaction:
                conn.rollback()
            if self._dirty_authorizer:
                conn.set_authorizer(None)
            if self._dirty_trace:
                conn.set_trace_callback(None)
            if conn.row_factory is not None:
                conn.row_factory = None
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return
        if _stat_identity(self._key) != self._slot.identity:
            try:
                conn.close()
            except Exception:
                pass
            return
        self._slot.last_used = time.monotonic()
        evicted: list[_PoolSlot] = []
        with _SHARED_POOLS_LOCK:
            bucket = _SHARED_POOLS.get(self._key)
            if bucket is None:
                bucket = []
                _SHARED_POOLS[self._key] = bucket
            else:
                _SHARED_POOLS.move_to_end(self._key)
            if len(bucket) < _POOL_MAX_PER_DB:
                bucket.append(self._slot)
            else:
                evicted.append(self._slot)
            while len(_SHARED_POOLS) > _POOL_MAX_DBS:
                _old_key, old_bucket = _SHARED_POOLS.popitem(last=False)
                evicted.extend(old_bucket)
        if evicted:
            _close_pool_slots(evicted)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def close_pooled_connections(db_path: str | Path | None = None) -> None:
    target = str(Path(db_path).expanduser().resolve()) if db_path else ""
    to_close: list[_PoolSlot] = []
    with _SHARED_POOLS_LOCK:
        if target:
            to_close.extend(_SHARED_POOLS.pop(target, ()))
        else:
            while _SHARED_POOLS:
                _key, bucket = _SHARED_POOLS.popitem(last=False)
                to_close.extend(bucket)
    _close_pool_slots(to_close)


def trim_pooled_connections(
    *,
    idle_seconds: float = _POOL_IDLE_TTL_SECONDS,
    keep_per_db: int = 1,
) -> int:
    """Close idle workbench SQLite connections and shrink page caches on kept ones."""
    now = time.monotonic()
    to_close: list[_PoolSlot] = []
    borrowed: list[tuple[str, _PoolSlot]] = []
    with _SHARED_POOLS_LOCK:
        empty_keys: list[str] = []
        for key, slots in _SHARED_POOLS.items():
            kept: list[_PoolSlot] = []
            for idx, slot in enumerate(slots):
                from_tail = len(slots) - 1 - idx
                if from_tail < keep_per_db and (now - slot.last_used) < max(idle_seconds * 5.0, 300.0):
                    kept.append(slot)
                elif (now - slot.last_used) >= idle_seconds:
                    to_close.append(slot)
                else:
                    kept.append(slot)
            if kept:
                for slot in kept:
                    borrowed.append((key, slot))
                slots.clear()
            else:
                empty_keys.append(key)
        for key in empty_keys:
            _SHARED_POOLS.pop(key, None)
    _close_pool_slots(to_close)
    reinsert: list[tuple[str, _PoolSlot]] = []
    failed: list[_PoolSlot] = []
    for key, slot in borrowed:
        try:
            slot.conn.execute("PRAGMA shrink_memory")
            reinsert.append((key, slot))
        except Exception:
            failed.append(slot)
    _close_pool_slots(failed)
    overflow: list[_PoolSlot] = []
    if reinsert:
        with _SHARED_POOLS_LOCK:
            for key, slot in reinsert:
                bucket = _SHARED_POOLS.setdefault(key, [])
                if len(bucket) < _POOL_MAX_PER_DB:
                    bucket.append(slot)
                else:
                    overflow.append(slot)
    _close_pool_slots(overflow)
    return len(to_close)


close_all_pools = close_pooled_connections
atexit.register(close_pooled_connections)


def sqlite_write_lock(db_path: str | Path) -> threading.RLock:
    """Return one process-local RLock per SQLite database file to prevent BUSY retries."""
    from cyrene.platform.persistence.sqlite_pool import sqlite_write_lock as _platform_write_lock

    return _platform_write_lock(db_path)


def _add_missing_columns(
    conn: sqlite3.Connection,
    table: str,
    definitions: tuple[tuple[str, str], ...],
) -> None:
    columns = {
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")
    }
    for name, definition in definitions:
        if name not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _ensure_inbox_schema(conn: sqlite3.Connection) -> None:
    for statement in _INBOX_TABLES:
        conn.execute(statement)
    _add_missing_columns(conn, "workbench_agent_inbox", _INBOX_COLUMNS)
    _add_missing_columns(conn, "workbench_agent_run_events", _RUN_EVENT_COLUMNS)
    for statement in _INBOX_INDEXES:
        conn.execute(statement)

    cutoff = (
        datetime.now(timezone.utc)
        - timedelta(days=_INBOX_DURABLE_RETENTION_DAYS)
    ).isoformat()
    conn.execute(
        """
        DELETE FROM workbench_agent_inbox
        WHERE status IN ('completed', 'failed', 'cancelled')
          AND completed_at GLOB '????-??-*'
          AND completed_at < ?
        """,
        (cutoff,),
    )
    run_events_cutoff = (
        datetime.now(timezone.utc)
        - timedelta(days=_AGENT_RUN_EVENTS_RETENTION_DAYS)
    ).isoformat()
    conn.execute(
        """
        DELETE FROM workbench_agent_run_events
        WHERE created_at GLOB '????-??-*' AND created_at < ?
        """,
        (run_events_cutoff,),
    )


_SCHEMA_IDENTITIES: dict[str, tuple[int, int]] = {}


def _stat_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _ensure_schema_key(db_path: str | Path) -> tuple[str, tuple[int, int] | None]:
    raw_key = str(db_path)
    cached_path = _SCHEMA_RAW_PATHS.get(raw_key)
    if cached_path is not None and cached_path in _SCHEMA_READY:
        identity = _stat_identity(cached_path)
        if identity is not None and _SCHEMA_IDENTITIES.get(cached_path) == identity:
            return cached_path, identity
    path = Path(db_path).expanduser().resolve()
    cache_key = str(path)
    if cache_key in _SCHEMA_READY:
        identity = _stat_identity(cache_key)
        if identity is not None and _SCHEMA_IDENTITIES.get(cache_key) == identity:
            _SCHEMA_RAW_PATHS[raw_key] = cache_key
            return cache_key, identity
    path.parent.mkdir(parents=True, exist_ok=True)
    with _SCHEMA_LOCK:
        if cache_key in _SCHEMA_READY:
            identity = _stat_identity(cache_key)
            if identity is not None and _SCHEMA_IDENTITIES.get(cache_key) == identity:
                _SCHEMA_RAW_PATHS[raw_key] = cache_key
                return cache_key, identity
        for attempt, delay in enumerate((0.0, 0.05, 0.1, 0.2, 0.4, 0.8)):
            if delay:
                time.sleep(delay)
            try:
                raw_conn = sqlite3.connect(path, timeout=5)
                try:
                    with raw_conn as conn:
                        conn.execute("PRAGMA busy_timeout = 5000")
                        if conn.execute("PRAGMA page_count").fetchone()[0] == 0:
                            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
                        conn.execute("PRAGMA journal_mode = WAL")
                        conn.execute("PRAGMA synchronous = NORMAL")
                        conn.execute("PRAGMA journal_size_limit = 67108864")
                        # Include BEGIN in the script: sqlite3.executescript()
                        # otherwise commits a pending transaction before running.
                        # IMMEDIATE serializes schema inspection and ALTER TABLE
                        # across both threads and processes.
                        conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
                        chat_columns = {
                            str(row[1])
                            for row in conn.execute("PRAGMA table_info(workbench_chats)")
                        }
                        if "summary_json" not in chat_columns:
                            conn.execute(
                                "ALTER TABLE workbench_chats "
                                "ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}'"
                            )
                        conn.execute(
                            "CREATE INDEX IF NOT EXISTS idx_workbench_chats_parent_side "
                            "ON workbench_chats(json_extract(payload_json, '$.parentChatId')) "
                            "WHERE json_extract(payload_json, '$.kind') = 'side-chat'"
                        )
                        _ensure_inbox_schema(conn)
                        conn.execute(
                            "UPDATE workbench_conversation_commit_outbox "
                            "SET status = 'pending' WHERE status = 'running'"
                        )
                        outbox_cutoff = (
                            datetime.now(timezone.utc)
                            - timedelta(days=_INBOX_DURABLE_RETENTION_DAYS)
                        ).isoformat()
                        conn.execute(
                            "DELETE FROM workbench_conversation_commit_outbox "
                            "WHERE status = 'completed' AND completed_at < ?",
                            (outbox_cutoff,),
                        )
                        conn.commit()
                        if (
                            conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
                            and conn.execute("PRAGMA freelist_count").fetchone()[0] > 1024
                        ):
                            conn.execute("PRAGMA incremental_vacuum(4096)")
                finally:
                    raw_conn.close()
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 5:
                    raise
        identity = _stat_identity(cache_key)
        _SCHEMA_READY.add(cache_key)
        _SCHEMA_RAW_PATHS[raw_key] = cache_key
        if identity is not None:
            _SCHEMA_IDENTITIES[cache_key] = identity
        return cache_key, identity


def ensure_schema(db_path: str | Path) -> None:
    _ensure_schema_key(db_path)


def _open_raw_connection(path: str, busy_timeout_ms: int) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path,
        timeout=max(1.0, busy_timeout_ms / 1000.0),
        check_same_thread=False,
    )
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -4000")
    conn.execute("PRAGMA mmap_size = 33554432")
    conn.execute("PRAGMA journal_size_limit = 67108864")
    return conn


def _connect(db_path: str | Path, *, busy_timeout_ms: int = 30000) -> Any:
    cache_key, identity = _ensure_schema_key(db_path)
    if sqlite3.connect is not _REAL_SQLITE_CONNECT or identity is None:
        conn = sqlite3.connect(str(db_path), timeout=max(1.0, busy_timeout_ms / 1000.0))
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        return conn
    now = time.monotonic()
    stale: list[_PoolSlot] = []
    slot: _PoolSlot | None = None
    with _SHARED_POOLS_LOCK:
        bucket = _SHARED_POOLS.get(cache_key)
        if bucket:
            _SHARED_POOLS.move_to_end(cache_key)
            while bucket:
                candidate = bucket.pop()
                if candidate.identity == identity and (now - candidate.last_used) <= _POOL_IDLE_TTL_SECONDS:
                    slot = candidate
                    break
                stale.append(candidate)
            if not bucket:
                _SHARED_POOLS.pop(cache_key, None)
    if stale:
        _close_pool_slots(stale)
    if slot is None:
        slot = _PoolSlot(_open_raw_connection(cache_key, busy_timeout_ms), identity, busy_timeout_ms)
    elif slot.busy_timeout_ms != busy_timeout_ms:
        slot.conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        slot.busy_timeout_ms = busy_timeout_ms
    return _PooledSQLiteConnection(slot, cache_key, pooled=True)


REAL_SQLITE_CONNECT = _REAL_SQLITE_CONNECT
SCHEMA_READY = _SCHEMA_READY
connect = _connect


def is_default_sqlite_connect() -> bool:
    """Return True when sqlite3.connect has not been monkeypatched."""
    return sqlite3.connect is _REAL_SQLITE_CONNECT
