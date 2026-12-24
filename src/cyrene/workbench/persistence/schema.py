"""Workbench SQLite schema and connection lifecycle."""

from __future__ import annotations

import atexit
from collections import OrderedDict
import os
import sqlite3
import threading
import time
import weakref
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
_WRITE_LOCKS_GUARD = threading.Lock()
_WRITE_LOCKS: dict[str, threading.RLock] = {}

_SCHEMA_READY: set[str] = set()
_SCHEMA_RAW_PATHS: dict[str, str] = {}

_REAL_SQLITE_CONNECT = sqlite3.connect
_POOL_MAX_PER_THREAD = 8
_POOL_LOCAL = threading.local()
_ALL_POOLS_LOCK = threading.Lock()


class _PoolSlot:
    __slots__ = ("conn", "identity", "busy_timeout_ms")

    def __init__(self, conn: sqlite3.Connection, identity: tuple[int, int], busy_timeout_ms: int) -> None:
        self.conn = conn
        self.identity = identity
        self.busy_timeout_ms = busy_timeout_ms


def _drain_pool_dict(
    pool_lock: threading.Lock,
    pool: OrderedDict[str, _PoolSlot],
    target: str = "",
) -> None:
    to_close: list[sqlite3.Connection] = []
    with pool_lock:
        if target:
            slot = pool.pop(target, None)
            if slot is not None:
                to_close.append(slot.conn)
        else:
            while pool:
                _k, slot = pool.popitem(last=False)
                to_close.append(slot.conn)
    for conn in to_close:
        try:
            conn.close()
        except Exception:
            pass


class _ThreadPoolHolder:
    """Per-thread SQLite pool state; auto-closes connections when the owning thread exits."""

    __slots__ = ("lock", "pool", "checked_out", "_finalizer", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pool: OrderedDict[str, _PoolSlot] = OrderedDict()
        self.checked_out: set[str] = set()
        # Capture only (lock, pool), never self, so GC collects this holder on thread exit.
        self._finalizer = weakref.finalize(self, _drain_pool_dict, self.lock, self.pool)


_ALL_POOLS: weakref.WeakSet[_ThreadPoolHolder] = weakref.WeakSet()


class _PooledSQLiteConnection:
    """Thin proxy returning a thread-local WAL connection to its pool on close()."""

    __slots__ = (
        "_conn",
        "_key",
        "_slot",
        "_pool_lock",
        "_pool",
        "_checked_out",
        "_pooled",
        "_closed",
        "_dirty_authorizer",
        "_dirty_trace",
    )

    def __init__(
        self,
        slot: _PoolSlot,
        key: str,
        pool_lock: threading.Lock,
        pool: OrderedDict[str, _PoolSlot],
        checked_out: set[str],
        *,
        pooled: bool,
    ) -> None:
        self._conn = slot.conn
        self._slot = slot
        self._key = key
        self._pool_lock = pool_lock
        self._pool = pool
        self._checked_out = checked_out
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
        self._checked_out.discard(self._key)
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
        evicted: sqlite3.Connection | None = None
        with self._pool_lock:
            existing = self._pool.pop(self._key, None)
            if existing is not None and existing.conn is not conn:
                try:
                    existing.conn.close()
                except Exception:
                    pass
            self._pool[self._key] = self._slot
            if len(self._pool) > _POOL_MAX_PER_THREAD:
                _old_key, old_slot = self._pool.popitem(last=False)
                evicted = old_slot.conn
        if evicted is not None:
            try:
                evicted.close()
            except Exception:
                pass

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def _thread_pool() -> tuple[threading.Lock, OrderedDict[str, _PoolSlot], set[str]]:
    holder = getattr(_POOL_LOCAL, "holder", None)
    if holder is None:
        holder = _ThreadPoolHolder()
        _POOL_LOCAL.holder = holder
        with _ALL_POOLS_LOCK:
            _ALL_POOLS.add(holder)
    return holder.lock, holder.pool, holder.checked_out


def close_pooled_connections(db_path: str | Path | None = None) -> None:
    target = str(Path(db_path).expanduser().resolve()) if db_path else ""
    with _ALL_POOLS_LOCK:
        holders = list(_ALL_POOLS)
    for holder in holders:
        _drain_pool_dict(holder.lock, holder.pool, target)


close_all_pools = close_pooled_connections
atexit.register(close_pooled_connections)


def sqlite_write_lock(db_path: str | Path) -> threading.RLock:
    """Return one process-local RLock per SQLite database file to prevent BUSY retries."""
    raw = str(db_path)
    key = _SCHEMA_RAW_PATHS.get(raw)
    if key is None:
        key = str(Path(db_path).expanduser().resolve())
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(key)
        if lock is None:
            if len(_WRITE_LOCKS) >= 256:
                _WRITE_LOCKS.clear()
            lock = threading.RLock()
            _WRITE_LOCKS[key] = lock
        return lock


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
                with sqlite3.connect(path, timeout=5) as conn:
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
    conn.execute("PRAGMA cache_size = -16000")
    conn.execute("PRAGMA mmap_size = 268435456")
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
    pool_lock, pool, checked_out = _thread_pool()
    if cache_key not in checked_out:
        stale: sqlite3.Connection | None = None
        slot: _PoolSlot | None = None
        with pool_lock:
            existing = pool.pop(cache_key, None)
            if existing is not None:
                if existing.identity == identity:
                    slot = existing
                else:
                    stale = existing.conn
        if stale is not None:
            try:
                stale.close()
            except Exception:
                pass
        if slot is None:
            slot = _PoolSlot(_open_raw_connection(cache_key, busy_timeout_ms), identity, busy_timeout_ms)
        elif slot.busy_timeout_ms != busy_timeout_ms:
            slot.conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
            slot.busy_timeout_ms = busy_timeout_ms
        checked_out.add(cache_key)
        return _PooledSQLiteConnection(
            slot, cache_key, pool_lock, pool, checked_out, pooled=True,
        )
    slot = _PoolSlot(_open_raw_connection(cache_key, busy_timeout_ms), identity, busy_timeout_ms)
    return _PooledSQLiteConnection(
        slot, cache_key, pool_lock, pool, checked_out, pooled=False,
    )


REAL_SQLITE_CONNECT = _REAL_SQLITE_CONNECT
SCHEMA_READY = _SCHEMA_READY
connect = _connect


def is_default_sqlite_connect() -> bool:
    """Return True when sqlite3.connect has not been monkeypatched."""
    return sqlite3.connect is _REAL_SQLITE_CONNECT
