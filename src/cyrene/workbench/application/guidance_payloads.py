"""Shared guidance payload parsing, wakeup policy and transcript provenance."""

from __future__ import annotations

import asyncio
import atexit
from collections import OrderedDict
import json
import os
from pathlib import Path
import threading
from typing import Any, Callable

from cyrene.workbench.persistence.schema import is_default_sqlite_connect


_INBOX_INSERT_SQL = (
    "INSERT OR IGNORE INTO workbench_agent_inbox "
    "(event_id, session_id, run_id, round_id, batch_id, event_type, "
    "status, priority, dedupe_key, payload_json, created_at, "
    "completed_at, termination_reason) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')"
)


async def persist_inbox_event_async(
    inbox: Any, event: dict[str, Any], *, initial_status: str, now_fn: Callable[[], str], logger: Any,
) -> bool | None:
    if not inbox.db_path:
        return True
    inbox._has_inbox_rows = True
    completed_at = now_fn() if initial_status == "completed" else ""
    params = (
        event["event_id"], inbox.session_id, inbox.run_id,
        event.get("round_id", ""), event.get("batch_id", ""),
        event["type"], initial_status, int(event.get("priority", 0)),
        event.get("dedupe_key", ""),
        json.dumps(event.get("payload") or {}, ensure_ascii=False),
        event["created_at"], completed_at,
    )
    try:
        writer = inbox._db_writer
        if writer is None:
            raise RuntimeError("Workbench inbox SQLite storage is not configured")
        return bool(await asyncio.wrap_future(writer.submit(
            lambda conn: conn.execute(_INBOX_INSERT_SQL, params).rowcount > 0,
            write=True, batchable=True,
        )))
    except Exception:
        logger.exception("Failed to persist Workbench inbox event")
        return None


async def update_inbox_status_async(
    inbox: Any, event_id: str, status: str, reason: str, now_fn: Callable[[], str],
) -> None:
    if not inbox.db_path:
        return
    if status == "completed":
        sql = (
            "UPDATE workbench_agent_inbox SET status='completed', completed_at=? "
            "WHERE event_id=? AND session_id=?"
        )
        params: tuple[Any, ...] = (now_fn(), str(event_id), inbox.session_id)
    elif status == "cancelled":
        sql = (
            "UPDATE workbench_agent_inbox SET status='cancelled', completed_at=?, "
            "termination_reason=? WHERE event_id=? AND session_id=? AND status IN ('queued','claimed')"
        )
        params = (now_fn(), reason, str(event_id), inbox.session_id)
    else:
        sql = (
            "UPDATE workbench_agent_inbox SET status='claimed' "
            "WHERE event_id=? AND session_id=? AND status='queued'"
        )
        params = (str(event_id), inbox.session_id)

    def _op(conn: Any) -> Any:
        return conn.execute(sql, params)

    writer = inbox._db_writer
    if writer is None:
        raise RuntimeError("Workbench inbox SQLite storage is not configured")
    await asyncio.wrap_future(writer.submit(_op, write=True, batchable=True))


_SHARED_WRITERS_LOCK = threading.Lock()
_SHARED_WRITERS: dict[str, tuple[Any, int, tuple[int, int] | None]] = {}
_IDLE_WRITERS: OrderedDict[str, tuple[Any, threading.Timer | None]] = OrderedDict()
_MAX_IDLE_WRITERS = 4
_IDLE_WRITER_TTL_SECONDS = 30.0


def _file_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _expire_idle_writer(key: str, writer: Any) -> None:
    to_close: Any = None
    with _SHARED_WRITERS_LOCK:
        idle = _IDLE_WRITERS.get(key)
        if idle is not None and idle[0] is writer:
            _IDLE_WRITERS.pop(key, None)
            entry = _SHARED_WRITERS.get(key)
            if entry is not None and entry[0] is writer and entry[1] <= 0:
                _SHARED_WRITERS.pop(key, None)
                to_close = writer
    if to_close is not None:
        to_close.close()


def acquire_shared_inbox_writer(
    db_path: str,
    session_id: str,
    factory: Callable[[str, str], Any],
) -> tuple[str, Any]:
    key = str(Path(db_path).expanduser().resolve())
    identity = _file_identity(key)
    allow_idle_reuse = is_default_sqlite_connect()
    stale: Any = None
    with _SHARED_WRITERS_LOCK:
        entry = _SHARED_WRITERS.get(key)
        if entry is not None and not entry[0]._closed:
            writer, refs, saved_id = entry
            if (
                (refs > 0 or allow_idle_reuse)
                and (saved_id is None or identity is None or saved_id == identity)
            ):
                idle = _IDLE_WRITERS.pop(key, None)
                if idle is not None and idle[1] is not None:
                    idle[1].cancel()
                _SHARED_WRITERS[key] = (writer, refs + 1, identity or saved_id)
                return key, writer
            if refs <= 0:
                _SHARED_WRITERS.pop(key, None)
                idle = _IDLE_WRITERS.pop(key, None)
                if idle is not None and idle[1] is not None:
                    idle[1].cancel()
                stale = writer
        writer = factory(key, session_id)
        _SHARED_WRITERS[key] = (writer, 1, _file_identity(key))
    if stale is not None:
        stale.close()
    return key, writer


def release_shared_inbox_writer(writer: Any) -> None:
    to_close: list[Any] = []
    allow_idle = is_default_sqlite_connect()
    with _SHARED_WRITERS_LOCK:
        key = writer._db_path
        entry = _SHARED_WRITERS.get(key)
        if entry is not None and entry[0] is writer:
            _, refs, saved_id = entry
            next_refs = refs - 1
            if next_refs <= 0:
                if not allow_idle:
                    _SHARED_WRITERS.pop(key, None)
                    prev_idle = _IDLE_WRITERS.pop(key, None)
                    if prev_idle is not None and prev_idle[1] is not None:
                        prev_idle[1].cancel()
                    to_close.append(writer)
                else:
                    _SHARED_WRITERS[key] = (writer, 0, saved_id)
                    timer = threading.Timer(
                        _IDLE_WRITER_TTL_SECONDS,
                        _expire_idle_writer,
                        args=(key, writer),
                    )
                    timer.daemon = True
                    timer.start()
                    prev_idle = _IDLE_WRITERS.pop(key, None)
                    if prev_idle is not None and prev_idle[1] is not None:
                        prev_idle[1].cancel()
                    _IDLE_WRITERS[key] = (writer, timer)
                    while len(_IDLE_WRITERS) > _MAX_IDLE_WRITERS:
                        old_key, (old_writer, old_timer) = _IDLE_WRITERS.popitem(last=False)
                        if old_timer is not None:
                            old_timer.cancel()
                        old_entry = _SHARED_WRITERS.get(old_key)
                        if old_entry is not None and old_entry[0] is old_writer and old_entry[1] <= 0:
                            _SHARED_WRITERS.pop(old_key, None)
                            to_close.append(old_writer)
            else:
                _SHARED_WRITERS[key] = (writer, next_refs, saved_id)
        else:
            to_close.append(writer)
    for target in to_close:
        target.close()


def close_idle_inbox_writers() -> None:
    to_close: list[Any] = []
    with _SHARED_WRITERS_LOCK:
        while _IDLE_WRITERS:
            key, (writer, timer) = _IDLE_WRITERS.popitem(last=False)
            if timer is not None:
                timer.cancel()
            entry = _SHARED_WRITERS.get(key)
            if entry is not None and entry[0] is writer and entry[1] <= 0:
                _SHARED_WRITERS.pop(key, None)
                to_close.append(writer)
    for target in to_close:
        try:
            target.close()
        except Exception:
            pass


atexit.register(close_idle_inbox_writers)


NON_INTERRUPTING_AGENT_MESSAGE_KINDS = frozenset({
    "task_notification",
    "boost_group_event",
    "boost_worker_message",
    "duplex_task_amend",
})


def interrupting_guidance(payload: dict[str, Any]) -> bool:
    # Explicit delivery_mode takes precedence for full-duplex steering:
    # "boundary" waits for a safe model/tool boundary; "preempt" interrupts now.
    mode = str(payload.get("delivery_mode") or "").strip().lower()
    if mode == "boundary":
        return False
    if mode == "preempt":
        return True
    # Status notifications and Boost coordination messages wait for a normal
    # processing boundary so in-flight model generation is not cancelled.
    # Direct user guidance and explicit non-Boost task updates still steer immediately.
    return not (
        payload.get("agent_originated")
        and payload.get("agent_message_kind") in NON_INTERRUPTING_AGENT_MESSAGE_KINDS
    )


def guidance_interrupt(event: dict[str, Any] | None) -> bool:
    event = event or {}
    if event.get("type") == "guidance_recovered":
        return bool(event["interrupt"])
    if event.get("type") == "guidance_promoted":
        return True
    return interrupting_guidance(event.get("payload") or {})


def inbox_payload(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(str(raw) or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def guidance_message_provenance(record: dict[str, Any]) -> dict[str, Any]:
    provenance = ({"agentOriginated": True,
                   "originSessionId": str(record.get("originSessionId") or ""),
                   "agentMessageKind": str(record.get("agentMessageKind") or "")}
                  if record.get("agentOriginated") else {})
    if record.get("attachments"):
        provenance["attachments"] = record["attachments"]
    if record.get("viewerSelections"):
        provenance["viewerSelections"] = record["viewerSelections"]
    return provenance
