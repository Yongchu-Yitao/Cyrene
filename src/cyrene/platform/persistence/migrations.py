"""Idempotent runtime-database migrations.

Schema creation and compatibility upgrades are kept separate from repository
queries so opening the database has one explicit migration boundary.
"""

from __future__ import annotations

import asyncio
from contextlib import closing
import sqlite3


def _initialize_sync(db_path: str, schema_sql: str) -> None:
    with closing(sqlite3.connect(db_path, timeout=30)) as db:
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        db.executescript(schema_sql)
        db.commit()


async def initialize_runtime_database(db_path: str, schema_sql: str) -> None:
    """Create the current schema and apply upgrades for existing databases."""
    await asyncio.to_thread(_initialize_sync, db_path, schema_sql)
