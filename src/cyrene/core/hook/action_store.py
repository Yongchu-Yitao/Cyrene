"""Durable per-conversation Hook outputs outside the observed context tree."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import suppress
from pathlib import Path


class HookActionStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._conn_ino: int | None = None
        self._table_exists: bool | None = None
        self._table_check_version: int | None = None
        self._known_empty_version: int | None = None

    def _close_conn_locked(self) -> None:
        conn = self._conn
        self._conn = None
        self._conn_ino = None
        self._table_exists = None
        self._table_check_version = None
        self._known_empty_version = None
        if conn is not None:
            with suppress(Exception):
                conn.close()

    def close(self) -> None:
        with self._lock:
            self._close_conn_locked()

    def __del__(self) -> None:
        conn = getattr(self, "_conn", None)
        if conn is not None:
            with suppress(Exception):
                conn.close()

    def _connection_locked(self, *, create: bool = False) -> sqlite3.Connection | None:
        try:
            st = os.stat(self.path)
            ino: int | None = st.st_ino
        except FileNotFoundError:
            if not create:
                self._close_conn_locked()
                return None
            ino = None
        if self._conn is not None:
            if ino is not None and ino == self._conn_ino:
                return self._conn
            self._close_conn_locked()
        conn = sqlite3.connect(
            str(self.path),
            timeout=15,
            check_same_thread=False,
            isolation_level=None,
        )
        conn.execute("PRAGMA busy_timeout = 15000")
        if create:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        self._conn = conn
        try:
            self._conn_ino = os.stat(self.path).st_ino
        except OSError:
            self._conn_ino = None
        return conn

    def _data_version_locked(self, db: sqlite3.Connection) -> int:
        return int(db.execute("PRAGMA data_version").fetchone()[0])

    def _has_table_locked(self, db: sqlite3.Connection, version: int) -> bool:
        if self._table_exists is True:
            return True
        if self._table_exists is False and self._table_check_version == version:
            return False
        exists = (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='user_hook_actions'"
            ).fetchone()
            is not None
        )
        self._table_exists = exists
        self._table_check_version = version
        return exists

    def record(self, entries):
        if not entries:
            return []
        with self._lock:
            db = self._connection_locked(create=True)
            assert db is not None
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """CREATE TABLE IF NOT EXISTS user_hook_actions (
                    id TEXT PRIMARY KEY, target TEXT NOT NULL, body TEXT NOT NULL,
                    run TEXT NOT NULL, time TEXT NOT NULL, consumer TEXT)"""
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_hook_actions_target_consumer "
                    "ON user_hook_actions(target, consumer)"
                )
                fresh = []
                for key, target, body, run, time in entries:
                    row = db.execute(
                        "INSERT OR IGNORE INTO user_hook_actions VALUES(?,?,?,?,?,NULL)",
                        (key, target, json.dumps(body, ensure_ascii=False), run, time),
                    )
                    if row.rowcount:
                        fresh.append((key, target, body, run, time))
                db.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.OperationalError):
                    db.execute("ROLLBACK")
                raise
            self._table_exists = True
            self._known_empty_version = None
            return fresh

    def take(self, target, consumer):
        with self._lock:
            db = self._connection_locked(create=False)
            if db is None:
                return []
            version = self._data_version_locked(db)
            if not self._has_table_locked(db, version):
                return []
            if self._known_empty_version == version:
                return [
                    json.loads(row[0])
                    for row in db.execute(
                        "SELECT body FROM user_hook_actions "
                        "WHERE target=? AND consumer=? ORDER BY rowid",
                        (target, consumer),
                    )
                ]
            has_unconsumed = (
                db.execute(
                    "SELECT 1 FROM user_hook_actions WHERE consumer IS NULL LIMIT 1"
                ).fetchone()
                is not None
            )
            if not has_unconsumed:
                self._known_empty_version = version
                return [
                    json.loads(row[0])
                    for row in db.execute(
                        "SELECT body FROM user_hook_actions "
                        "WHERE target=? AND consumer=? ORDER BY rowid",
                        (target, consumer),
                    )
                ]
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "UPDATE user_hook_actions SET consumer=? WHERE target=? AND consumer IS NULL",
                    (consumer, target),
                )
                rows = db.execute(
                    "SELECT body FROM user_hook_actions WHERE target=? AND consumer=? ORDER BY rowid",
                    (target, consumer),
                ).fetchall()
                db.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.OperationalError):
                    db.execute("ROLLBACK")
                raise
            self._known_empty_version = None
            return [json.loads(row[0]) for row in rows]

    def messages(self, *, run_id=None):
        with self._lock:
            db = self._connection_locked(create=False)
            if db is None:
                return []
            version = self._data_version_locked(db)
            if not self._has_table_locked(db, version):
                return []
            selection = "SELECT id,run,time,body FROM user_hook_actions WHERE target='message'"
            if run_id is not None:
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_hook_messages_run "
                    "ON user_hook_actions(run) WHERE target='message'"
                )
                selection += " AND run=?"
            rows = db.execute(
                selection + " ORDER BY rowid", () if run_id is None else (run_id,)
            ).fetchall()
            return [(key, run, time, json.loads(body)) for key, run, time, body in rows]
