"""Thread-local SQLite connection reuse for platform & plugin repositories."""

from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
import os
import sqlite3
import threading
import weakref
from pathlib import Path
from typing import Any

_REAL_SQLITE_CONNECT = sqlite3.connect
_MAX_POOLED_CONNECTIONS_PER_THREAD = 16
_WRITE_LOCKS_GUARD = threading.Lock()
_WRITE_LOCKS: weakref.WeakValueDictionary[str, threading.RLock] = weakref.WeakValueDictionary()


def sqlite_write_lock(db_path: str | Path) -> threading.RLock:
    """Return one process-local RLock per SQLite database file without leaks or clears."""
    key = str(Path(db_path).expanduser().resolve())
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _WRITE_LOCKS[key] = lock
        return lock


class _PoolSlot:
    __slots__ = ("conn", "identity", "busy_timeout_ms", "foreign_keys")

    def __init__(
        self,
        conn: sqlite3.Connection,
        identity: tuple[int, int] | None,
        busy_timeout_ms: int,
        foreign_keys: bool,
    ) -> None:
        self.conn = conn
        self.identity = identity
        self.busy_timeout_ms = busy_timeout_ms
        self.foreign_keys = foreign_keys


_THREAD_LOCAL = threading.local()
_ALL_POOLS_LOCK = threading.Lock()
_ALL_POOLS: list[
    tuple[threading.Lock, dict[str, _PoolSlot], set[str]]
] = []


def _stat_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _thread_pool() -> tuple[threading.Lock, dict[str, _PoolSlot], set[str]]:
    entry = getattr(_THREAD_LOCAL, "pool", None)
    if entry is None:
        entry = (threading.Lock(), {}, set())
        _THREAD_LOCAL.pool = entry
        with _ALL_POOLS_LOCK:
            _ALL_POOLS.append(entry)

        def _cleanup(ref=weakref.ref(threading.current_thread()), target=entry) -> None:
            del ref
            lock, pool, _checked_out = target
            with lock:
                slots = list(pool.values())
                pool.clear()
            for slot in slots:
                try:
                    slot.conn.close()
                except Exception:
                    pass

        register_thread_exit = getattr(threading, "_register_atexit", None)
        if callable(register_thread_exit):
            register_thread_exit(_cleanup)
    return entry


def close_all_pooled_connections() -> None:
    """Close every cached SQLite connection held in thread-local pools."""
    with _ALL_POOLS_LOCK:
        pools = list(_ALL_POOLS)
    for lock, pool, checked_out in pools:
        with lock:
            slots = [slot for key, slot in list(pool.items()) if key not in checked_out]
            for key in list(pool):
                if key not in checked_out:
                    pool.pop(key, None)
        for slot in slots:
            try:
                slot.conn.close()
            except Exception:
                pass


atexit.register(close_all_pooled_connections)


def _open_connection(
    path: str,
    *,
    timeout: float,
    busy_timeout_ms: int,
    foreign_keys: bool,
    isolation_level: str | None = "",
) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path,
        timeout=timeout,
        check_same_thread=False,
        isolation_level=isolation_level,
    )
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -8000")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def pooled_connection(
    db_path: str | Path,
    *,
    timeout: float = 30.0,
    busy_timeout_ms: int = 5000,
    row_factory: Any = None,
    foreign_keys: bool = False,
    write: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Yield a reusable SQLite connection configured with safe runtime PRAGMAs.

    Bypass pooling if sqlite3.connect was monkeypatched or inside nested re-entry.
    """
    resolved = str(Path(db_path).expanduser().resolve())
    identity = _stat_identity(resolved)
    if sqlite3.connect is not _REAL_SQLITE_CONNECT or identity is None:
        conn = sqlite3.connect(str(db_path), timeout=timeout)
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -8000")
        if foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")
        if row_factory is not None:
            conn.row_factory = row_factory
        try:
            if write:
                with conn:
                    yield conn
            else:
                yield conn
        finally:
            conn.close()
        return

    pool_lock, pool, checked_out = _thread_pool()
    if resolved in checked_out:
        conn = _open_connection(
            resolved,
            timeout=timeout,
            busy_timeout_ms=busy_timeout_ms,
            foreign_keys=foreign_keys,
        )
        if row_factory is not None:
            conn.row_factory = row_factory
        try:
            if write:
                with conn:
                    yield conn
            else:
                yield conn
        finally:
            conn.close()
        return

    stale: sqlite3.Connection | None = None
    slot: _PoolSlot | None = None
    with pool_lock:
        existing = pool.pop(resolved, None)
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
        conn = _open_connection(
            resolved,
            timeout=timeout,
            busy_timeout_ms=busy_timeout_ms,
            foreign_keys=foreign_keys,
        )
        slot = _PoolSlot(conn, identity, int(busy_timeout_ms), bool(foreign_keys))
    else:
        if slot.busy_timeout_ms != int(busy_timeout_ms):
            slot.conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
            slot.busy_timeout_ms = int(busy_timeout_ms)
        if slot.foreign_keys != bool(foreign_keys):
            slot.conn.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
            slot.foreign_keys = bool(foreign_keys)

    conn = slot.conn
    conn.row_factory = row_factory
    checked_out.add(resolved)
    healthy = True
    try:
        if write:
            with conn:
                yield conn
        else:
            yield conn
    except BaseException:
        healthy = False
        try:
            if conn.in_transaction:
                conn.rollback()
        except Exception:
            pass
        raise
    finally:
        checked_out.discard(resolved)
        if healthy:
            try:
                if conn.in_transaction:
                    conn.rollback()
                conn.row_factory = None
            except Exception:
                healthy = False
        if not healthy:
            try:
                conn.close()
            except Exception:
                pass
        else:
            current_identity = _stat_identity(resolved)
            if current_identity != slot.identity:
                try:
                    conn.close()
                except Exception:
                    pass
            else:
                evicted: list[_PoolSlot] = []
                with pool_lock:
                    pool[resolved] = slot
                    while len(pool) > _MAX_POOLED_CONNECTIONS_PER_THREAD:
                        first_key = next(iter(pool))
                        evicted.append(pool.pop(first_key))
                for old in evicted:
                    try:
                        old.conn.close()
                    except Exception:
                        pass
