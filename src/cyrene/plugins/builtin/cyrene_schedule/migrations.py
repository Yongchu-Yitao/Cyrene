"""Idempotent database upgrades owned by the Schedule Plugin."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass

from .schema import SCHEDULE_SCHEMA


@dataclass(frozen=True, slots=True)
class _AddColumnMigration:
    table: str
    column: str
    definition: str

    @property
    def statement(self) -> str:
        return f"ALTER TABLE {self.table} ADD COLUMN {self.column} {self.definition}"


_COLUMN_MIGRATIONS = (
    _AddColumnMigration("scheduled_tasks", "permission_mode", "TEXT DEFAULT 'workspace_only'"),
    _AddColumnMigration("scheduled_tasks", "project_id", "TEXT DEFAULT 'default'"),
    _AddColumnMigration("scheduled_tasks", "schedule_timezone", "TEXT DEFAULT 'UTC'"),
    _AddColumnMigration("scheduled_tasks", "origin_session_id", "TEXT DEFAULT ''"),
    _AddColumnMigration("scheduled_tasks", "action_type", "TEXT DEFAULT 'agent_task'"),
    _AddColumnMigration("scheduled_tasks", "updated_at", "TEXT NOT NULL DEFAULT ''"),
    _AddColumnMigration(
        "scheduled_tasks", "definition_revision", "INTEGER NOT NULL DEFAULT 1"
    ),
    _AddColumnMigration(
        "scheduled_tasks", "schedule_revision", "INTEGER NOT NULL DEFAULT 1"
    ),
    _AddColumnMigration("scheduled_tasks", "lease_token", "TEXT"),
    _AddColumnMigration("scheduled_tasks", "lease_until", "TEXT"),
    _AddColumnMigration("scheduled_tasks", "current_run_id", "TEXT"),
    _AddColumnMigration("scheduled_tasks", "scheduled_for", "TEXT"),
    _AddColumnMigration("scheduled_tasks", "last_error", "TEXT"),
    _AddColumnMigration("task_run_logs", "run_id", "TEXT NOT NULL DEFAULT ''"),
    _AddColumnMigration("task_run_logs", "scheduled_for", "TEXT"),
    _AddColumnMigration("task_run_logs", "started_at", "TEXT"),
    _AddColumnMigration("task_run_logs", "completed_at", "TEXT"),
)

_POST_MIGRATION_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_project_id "
    "ON scheduled_tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_due_lease "
    "ON scheduled_tasks(status, next_run, lease_until)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_run_logs_run_id "
    "ON task_run_logs(task_id, run_id) WHERE run_id <> ''",
)

_INITIALIZED_SCHEDULE_LOCK = threading.Lock()
_INITIALIZED_SCHEDULE_DBS: set[tuple[str, int, int]] = set()


def _schedule_db_identity(db_path: str) -> tuple[str, int, int] | None:
    try:
        resolved = os.path.abspath(db_path)
        st = os.stat(resolved)
        return (resolved, st.st_dev, st.st_ino)
    except OSError:
        return None


_REQUIRED_INDEXES = frozenset({
    "idx_scheduled_tasks_project_id",
    "idx_scheduled_tasks_due_lease",
    "idx_task_run_logs_run_id",
})
_REQUIRED_COLUMNS_BY_TABLE = {
    "scheduled_tasks": frozenset(
        m.column for m in _COLUMN_MIGRATIONS if m.table == "scheduled_tasks"
    ),
    "task_run_logs": frozenset(
        m.column for m in _COLUMN_MIGRATIONS if m.table == "task_run_logs"
    ),
}


def _initialize_schedule_database_sync(db_path: str) -> None:
    identity = _schedule_db_identity(db_path)
    if identity is not None and identity in _INITIALIZED_SCHEDULE_DBS:
        return
    with closing(sqlite3.connect(db_path, timeout=30)) as database:
        database.execute("PRAGMA busy_timeout = 5000")
        database.execute("PRAGMA synchronous = NORMAL")
        database.execute("PRAGMA temp_store = MEMORY")
        existing_columns: dict[str, set[str]] = {
            table: {
                str(row[1])
                for row in database.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for table in ("scheduled_tasks", "task_run_logs")
        }
        existing_indexes = {
            str(row[0])
            for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND name IN ('idx_scheduled_tasks_project_id', "
                "'idx_scheduled_tasks_due_lease', 'idx_task_run_logs_run_id')"
            ).fetchall()
        }
        schema_ready = (
            all(
                cols and _REQUIRED_COLUMNS_BY_TABLE[table].issubset(cols)
                for table, cols in existing_columns.items()
            )
            and _REQUIRED_INDEXES.issubset(existing_indexes)
        )
        if not schema_ready:
            mode = database.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != "wal":
                database.execute("PRAGMA journal_mode = WAL")
            database.executescript(SCHEDULE_SCHEMA)
            existing_columns = {
                table: {
                    str(row[1])
                    for row in database.execute(f"PRAGMA table_info({table})").fetchall()
                }
                for table in ("scheduled_tasks", "task_run_logs")
            }
            for migration in _COLUMN_MIGRATIONS:
                if migration.column in existing_columns.get(migration.table, ()):
                    continue
                try:
                    database.execute(migration.statement)
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).lower():
                        raise
            for statement in _POST_MIGRATION_INDEXES:
                database.execute(statement)
            database.commit()
    identity = _schedule_db_identity(db_path)
    if identity is not None:
        with _INITIALIZED_SCHEDULE_LOCK:
            _INITIALIZED_SCHEDULE_DBS.add(identity)


async def initialize_schedule_database(db_path: str) -> None:
    """Create and upgrade Schedule tables only when the Plugin is active."""

    identity = _schedule_db_identity(db_path)
    if identity is not None and identity in _INITIALIZED_SCHEDULE_DBS:
        return
    await asyncio.to_thread(_initialize_schedule_database_sync, db_path)


__all__ = ["initialize_schedule_database"]
