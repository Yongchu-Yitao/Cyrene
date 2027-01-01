"""Bounded process-wide SQLite connection reuse for platform & plugin repositories."""

from __future__ import annotations

import atexit
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
import os
import sqlite3
import threading
import time
import weakref
from pathlib import Path
from typing import Any

_REAL_SQLITE_CONNECT = sqlite3.connect
_MAX_CONNS_PER_DB = 6
_MAX_POOLED_DBS = 24
_IDLE_TTL_SECONDS = 60.0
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
    __slots__ = ("conn", "identity", "busy_timeout_ms", "foreign_keys", "last_used")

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
        self.last_used = time.monotonic()


_POOLS_LOCK = threading.Lock()
_POOLS: OrderedDict[str, list[_PoolSlot]] = OrderedDict()


def _stat_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _close_slots(slots: list[_PoolSlot]) -> None:
    for slot in slots:
        try:
            slot.conn.close()
        except Exception:
            pass


def close_all_pooled_connections() -> None:
    """Close every idle SQLite connection held in the shared pool."""
    to_close: list[_PoolSlot] = []
    with _POOLS_LOCK:
        while _POOLS:
            _key, slots = _POOLS.popitem(last=False)
            to_close.extend(slots)
    _close_slots(to_close)


def trim_pooled_connections(
    *,
    idle_seconds: float = _IDLE_TTL_SECONDS,
    keep_per_db: int = 1,
) -> int:
    """Close expired idle connections and shrink SQLite caches on kept ones."""
    now = time.monotonic()
    to_close: list[_PoolSlot] = []
    to_shrink: list[_PoolSlot] = []
    with _POOLS_LOCK:
        empty_keys: list[str] = []
        for key, slots in _POOLS.items():
            # Slots are LIFO: most recently used at the tail.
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
                _POOLS[key] = kept
            else:
                empty_keys.append(key)
        for key in empty_keys:
            _POOLS.pop(key, None)
        # Pop kept slots temporarily to run PRAGMA shrink_memory outside lock,
        # or shrink right away on idle slots since none are checked out while
        # popped. To avoid holding the lock during SQLite calls, borrow-and-return:
        for key, slots in list(_POOLS.items()):
            if slots:
                borrowed = slots[:]
                slots.clear()
                to_shrink.extend((key, s) for s in borrowed)  # type: ignore[arg-type]
    _close_slots(to_close)
    reinsert: list[tuple[str, _PoolSlot]] = []
    failed: list[_PoolSlot] = []
    for item in to_shrink:
        key, slot = item  # type: ignore[misc]
        try:
            slot.conn.execute("PRAGMA shrink_memory")
            reinsert.append((key, slot))
        except Exception:
            failed.append(slot)
    _close_slots(failed)
    overflow: list[_PoolSlot] = []
    if reinsert:
        with _POOLS_LOCK:
            for key, slot in reinsert:
                bucket = _POOLS.setdefault(key, [])
                if len(bucket) < _MAX_CONNS_PER_DB:
                    bucket.append(slot)
                else:
                    overflow.append(slot)
    _close_slots(overflow)
    return len(to_close)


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
    conn.execute("PRAGMA cache_size = -2000")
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

    Bypass pooling if sqlite3.connect was monkeypatched or the DB file is absent.
    """
    resolved = str(Path(db_path).expanduser().resolve())
    identity = _stat_identity(resolved)
    if sqlite3.connect is not _REAL_SQLITE_CONNECT or identity is None:
        conn = sqlite3.connect(str(db_path), timeout=timeout)
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -2000")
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

    now = time.monotonic()
    stale: list[_PoolSlot] = []
    slot: _PoolSlot | None = None
    with _POOLS_LOCK:
        bucket = _POOLS.get(resolved)
        if bucket:
            _POOLS.move_to_end(resolved)
            while bucket:
                candidate = bucket.pop()
                if candidate.identity == identity and (now - candidate.last_used) <= _IDLE_TTL_SECONDS:
                    slot = candidate
                    break
                stale.append(candidate)
            if not bucket:
                _POOLS.pop(resolved, None)
    if stale:
        _close_slots(stale)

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
                slot.last_used = time.monotonic()
                evicted: list[_PoolSlot] = []
                with _POOLS_LOCK:
                    bucket = _POOLS.get(resolved)
                    if bucket is None:
                        bucket = []
                        _POOLS[resolved] = bucket
                    else:
                        _POOLS.move_to_end(resolved)
                    if len(bucket) < _MAX_CONNS_PER_DB:
                        bucket.append(slot)
                    else:
                        evicted.append(slot)
                    while len(_POOLS) > _MAX_POOLED_DBS:
                        _old_key, old_bucket = _POOLS.popitem(last=False)
                        evicted.extend(old_bucket)
                if evicted:
                    _close_slots(evicted)
