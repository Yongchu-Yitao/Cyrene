"""Run-scoped inbox for Workbench conversation agents.

The inbox decouples a model turn from slow tool execution.  Tools run in
background tasks and publish their terminal result into the inbox; the agent
waits on inbox events, so user guidance can be accepted while a tool is still
running. Tool lifecycle telemetry is written to a separate audit table so it
cannot interfere with queue priority or wakeups. This module is deliberately
scoped to Workbench conversations via a ContextVar.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import queue as thread_queue
import sqlite3
import threading
import time
from concurrent.futures import Future
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from cyrene.observability.trace import trace_span
from cyrene.localization import localized
from cyrene.workbench.persistence.schema import (
    connect as _pooled_connect,
    ensure_schema,
    sqlite_write_lock,
)
from .guidance_payloads import (
    acquire_shared_inbox_writer as _acquire_inbox_writer,
    guidance_interrupt,
    inbox_payload,
    interrupting_guidance as _interrupting_guidance,
    persist_inbox_event_async as _persist_inbox_event_async,
    release_shared_inbox_writer as _release_inbox_writer,
    update_inbox_status_async as _update_inbox_status_async,
)

logger = logging.getLogger(__name__)

ToolRunner = Callable[[], Awaitable[str]]
_MAX_PARALLEL_TOOL_CALLS = 8
_TELEMETRY_FLUSH_INTERVAL_SECONDS = 0.05
_TELEMETRY_BATCH_MAX = 64
_SQLITE_WRITE_BATCH_MAX = 128
_SQLITE_WRITE_BATCH_WAIT_SECONDS = 0.0002
_TELEMETRY_INSERT = """
    INSERT OR IGNORE INTO workbench_agent_run_events
    (event_id, session_id, run_id, round_id, batch_id, event_type,
     tool_call_id, tool_name, queue_length, duration_ms,
     tool_queue_wait_ms, tool_execution_ms, agent_wait_ms,
     result_wait_ms, result_queue_delay_ms,
     termination_reason, payload_json, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


@dataclass(frozen=True)
class _SQLiteRequest:
    operation: Callable[[sqlite3.Connection], Any]
    future: Future[Any]
    write: bool
    batchable: bool


_SQLITE_STOP = object()


class _InboxSQLiteWriter:
    """Own one SQLite connection and serialize short inbox transactions."""

    def __init__(self, db_path: str, session_id: str) -> None:
        self._db_path = str(Path(db_path).expanduser().resolve())
        self._queue: thread_queue.Queue[_SQLiteRequest | object] = thread_queue.Queue()
        self._pending: _SQLiteRequest | object | None = None
        self._closed = False
        self._lock = threading.Lock()
        self._ready: Future[None] = Future()
        self._thread = threading.Thread(
            target=self._run,
            name=f"workbench-inbox-sqlite-{session_id}",
            daemon=True,
        )
        self._thread.start()
        self._ready.result(timeout=5)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=5)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA temp_store = MEMORY")
        return connection

    @staticmethod
    def _settle(request: _SQLiteRequest, *, value: Any = None, error: BaseException | None = None) -> None:
        if request.future.done():
            return
        if error is not None:
            request.future.set_exception(error)
        else:
            request.future.set_result(value)

    def _execute(self, connection: sqlite3.Connection, batch: list[_SQLiteRequest]) -> None:
        results: list[Any] = []
        write = any(request.write for request in batch)
        lock = sqlite_write_lock(self._db_path) if write else None
        if lock is not None:
            lock.acquire()
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            for request in batch:
                results.append(request.operation(connection))
            if write:
                connection.execute("COMMIT")
        except BaseException as exc:
            if write:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
            for request in batch:
                self._settle(request, error=exc)
            return
        finally:
            if lock is not None:
                lock.release()
        for request, value in zip(batch, results):
            self._settle(request, value=value)

    def _next(self) -> _SQLiteRequest | object:
        if self._pending is not None:
            item, self._pending = self._pending, None
            return item
        return self._queue.get()

    def _run(self) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            self._ready.set_result(None)
            while True:
                item = self._next()
                if item is _SQLITE_STOP:
                    return
                request = item
                if not isinstance(request, _SQLiteRequest):
                    continue
                batch = [request]
                if request.write and request.batchable:
                    deadline = time.perf_counter() + _SQLITE_WRITE_BATCH_WAIT_SECONDS
                    while len(batch) < _SQLITE_WRITE_BATCH_MAX:
                        remaining = deadline - time.perf_counter()
                        if remaining <= 0:
                            break
                        try:
                            following = self._queue.get(timeout=remaining)
                        except thread_queue.Empty:
                            break
                        if following is _SQLITE_STOP or not (
                            isinstance(following, _SQLiteRequest)
                            and following.write
                            and following.batchable
                        ):
                            self._pending = following
                            break
                        batch.append(following)
                self._execute(connection, batch)
        except BaseException as exc:
            if not self._ready.done():
                self._ready.set_exception(exc)
            while True:
                try:
                    item = self._queue.get_nowait()
                except thread_queue.Empty:
                    break
                if isinstance(item, _SQLiteRequest):
                    self._settle(item, error=exc)
        finally:
            if connection is not None:
                connection.close()

    def submit(self, operation: Callable[[sqlite3.Connection], Any], *, write: bool = False, batchable: bool = False) -> Future[Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Workbench inbox SQLite writer is closed")
            future: Future[Any] = Future()
            self._queue.put(_SQLiteRequest(operation, future, write, batchable))
        return future

    def call(self, operation: Callable[[sqlite3.Connection], Any], *, write: bool = False, batchable: bool = False) -> Any:
        return self.submit(operation, write=write, batchable=batchable).result()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(_SQLITE_STOP)
        if self._thread is not threading.current_thread():
            self._thread.join()


class GuidanceAdmissionClosed(RuntimeError):
    """Raised when a run has crossed its final guidance boundary."""


@dataclass(frozen=True)
class _BatchCall:
    tool_call_id: str
    tool_name: str
    runner: ToolRunner
    read_only: bool = False
    resource_keys: tuple[str, ...] = ()
    requires_order: bool = True
    arguments: dict[str, Any] | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tool_result_is_error(result: Any) -> bool:
    """Detect structured tool failures that were returned instead of raised."""
    text = str(result or "").strip()
    if not text:
        return False
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        parsed = None
    if isinstance(parsed, dict):
        return str(parsed.get("status") or "").strip().lower() in {
            "error",
            "failed",
            "failure",
            "uncertain",
        }
    return text.lower().startswith(("error", "tool failed", "failed to", "failed:"))


class WorkbenchAgentInbox:
    """One reliable, session-isolated event inbox for a live chat run."""

    def __init__(self, session_id: str, db_path: str = "", *, run_id: str = "") -> None:
        self.session_id = str(session_id)
        self.run_id = str(run_id or f"run_{uuid4().hex}")
        self.db_path = str(db_path or "")
        self.round_id = ""
        self._queue: asyncio.PriorityQueue[tuple[int, int, dict[str, Any]]] = asyncio.PriorityQueue()
        self._sequence = 0
        self._guidance: list[dict[str, Any]] = []
        self._pending_tool_results: dict[str, dict[str, Any]] = {}
        self._guidance_signal = asyncio.Event()
        self._guidance_listener: Callable[[dict[str, Any]], None] | None = None
        # Guidance persistence and the agent's terminal check share this lock.
        # Exactly one side wins: either the durable guidance is queued before
        # the agent checks, or the agent seals admission and the HTTP request is
        # told to promote the text to a normal follow-up.
        self._guidance_admission_lock = asyncio.Lock()
        self._guidance_admission_open = True
        self._guidance_pending_count = 0
        self._tasks: set[asyncio.Task[Any]] = set()
        self._persistence_tasks: set[asyncio.Task[Any]] = set()
        self._live_events_persisting: set[str] = set()
        self._live_events_completed_early: set[str] = set()
        self._live_events_claimed_early: set[str] = set()
        self._live_dedupe_events: dict[str, dict[str, Any]] = {}
        self._termination_reason = ""
        self._telemetry_pending: list[tuple[Any, ...]] = []
        self._telemetry_flush_signal = asyncio.Event()
        self._telemetry_flush_lock = asyncio.Lock()
        self._telemetry_flush_task: asyncio.Task[None] | None = None
        self._db_writer: _InboxSQLiteWriter | None = None
        self._result_queued_at: dict[str, float] = {}
        self._tool_submitted_at: dict[str, float] = {}
        self._live_tool_states: dict[str, dict[str, Any]] = {}
        self._has_inbox_rows = False
        self._closed = False
        self._closing = False
        if self.db_path:
            ensure_schema(self.db_path)
            self._start_db_writer()
            self._recover_pending_guidance()

    def set_guidance_listener(
        self,
        listener: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        """Bind the cross-thread wake bridge used by the Guidance Plugin.

        Durable admission remains owned by this inbox.  The listener is only a
        process-local wake signal and is invoked while the admission lock is
        still held, after persistence and before ``put_guidance`` returns.
        """

        self._guidance_listener = listener
        if listener is not None and self._guidance_pending_count:
            listener({"type": "guidance_recovered", "interrupt": self._guidance_signal.is_set()})

    def _start_db_writer(self) -> None:
        if self.db_path and self._db_writer is None:
            _, self._db_writer = _acquire_inbox_writer(self.db_path, self.session_id, _InboxSQLiteWriter)

    def _db_call(
        self,
        operation: Callable[[sqlite3.Connection], Any],
        *,
        write: bool = False,
        batchable: bool = False,
    ) -> Any:
        writer = self._db_writer
        if writer is None:
            raise RuntimeError("Workbench inbox SQLite storage is not configured")
        return writer.call(operation, write=write, batchable=batchable)

    def configure_storage(self, db_path: str) -> None:
        """Attach durable storage and recover events from a worker thread.

        ``ChatRunManager`` deliberately constructs an inbox without a database
        path on the HTTP event loop, then calls this method through
        ``asyncio.to_thread`` before the agent starts.  Direct callers keep the
        existing eager-construction behavior.
        """
        if self.db_path:
            return
        self.db_path = str(db_path or "")
        if self.db_path:
            ensure_schema(self.db_path)
            self._start_db_writer()
            self._recover_pending_guidance()

    def _queue_length(self) -> int:
        return self._queue.qsize() + len(self._guidance) + len(self._pending_tool_results)

    def live_snapshot(self) -> dict[str, Any]:
        """Return the current in-memory state for the Workbench inspector.

        SQLite remains the durable source of truth, but tool results are put on
        the agent queue before their background INSERT completes.  Including a
        bounded live view here lets the Context tab show that event immediately
        instead of briefly displaying counters without the corresponding
        content.
        """
        events: list[dict[str, Any]] = []
        seen: set[str] = set()

        def append_event(event: dict[str, Any], status: str) -> None:
            event_id = str(event.get("event_id") or "")
            if not event_id or event_id in seen:
                return
            seen.add(event_id)
            payload = event.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            event_type = str(event.get("type") or "event")
            item: dict[str, Any] = {
                "eventId": event_id,
                "runId": str(event.get("run_id") or self.run_id),
                "roundId": str(event.get("round_id") or ""),
                "batchId": str(event.get("batch_id") or ""),
                "type": event_type,
                "status": status,
                "priority": int(event.get("priority") or 0),
                "createdAt": str(event.get("created_at") or ""),
            }
            if event_type == "guidance":
                item["preview"] = _preview(payload.get("text"))
                item["clientRequestId"] = str(
                    payload.get("client_request_id") or ""
                )
            elif event_type == "tool_result":
                item.update({
                    "toolCallId": str(payload.get("tool_call_id") or ""),
                    "toolName": str(payload.get("tool_name") or ""),
                    "preview": _preview(payload.get("result")),
                    "isError": bool(payload.get("is_error")),
                    "skipped": bool(payload.get("skipped")),
                })
            events.append(item)

        for _priority, _sequence, event in list(self._queue._queue):
            append_event(event, "queued")
        for event in self._guidance:
            append_event(event, "claimed")
        for event in self._pending_tool_results.values():
            append_event(event, "queued")
        events.sort(key=lambda item: str(item.get("createdAt") or ""), reverse=True)
        return {
            "queueDepth": self._queue_length(),
            "pendingGuidance": self._guidance_pending_count,
            "guidanceAdmissionOpen": self._guidance_admission_open,
            "activeTasks": sum(1 for task in self._tasks if not task.done()),
            "persistenceTasks": sum(
                1 for task in self._persistence_tasks if not task.done()
            ),
            "closed": self._closed,
            "events": events[:40],
            "tools": sorted(
                self._live_tool_states.values(),
                key=lambda item: str(item.get("updatedAt") or ""),
                reverse=True,
            )[:24],
        }

    def _set_live_tool_state(
        self,
        tool_call_id: str,
        tool_name: str,
        state: str,
        *,
        arguments: dict[str, Any] | None = None,
    ) -> None:
        previous = self._live_tool_states.get(str(tool_call_id)) or {}
        item: dict[str, Any] = {
            "toolCallId": str(tool_call_id),
            "toolName": str(tool_name),
            "state": str(state),
            "updatedAt": _now(),
        }
        visible_arguments = (
            arguments if arguments is not None else previous.get("arguments")
        )
        if isinstance(visible_arguments, dict):
            item["arguments"] = dict(visible_arguments)
        self._live_tool_states[str(tool_call_id)] = item

    def _telemetry_row(
        self,
        event_type: str,
        *,
        batch_id: str = "",
        tool_call_id: str = "",
        tool_name: str = "",
        duration_ms: float | None = None,
        tool_queue_wait_ms: float | None = None,
        tool_execution_ms: float | None = None,
        agent_wait_ms: float | None = None,
        result_wait_ms: float | None = None,
        result_queue_delay_ms: float | None = None,
        termination_reason: str = "",
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, ...]:
        """Materialize operational telemetry at the point where it occurs."""
        queue_length = self._queue_length()
        logger.info(
            "workbench_inbox event=%s session_id=%s run_id=%s round_id=%s "
            "batch_id=%s tool_call_id=%s tool_name=%s queue_length=%s duration_ms=%s "
            "tool_queue_wait_ms=%s tool_execution_ms=%s agent_wait_ms=%s "
            "result_wait_ms=%s result_queue_delay_ms=%s "
            "termination_reason=%s",
            event_type, self.session_id, self.run_id, self.round_id, batch_id,
            tool_call_id, tool_name, queue_length, duration_ms, tool_queue_wait_ms,
            tool_execution_ms, agent_wait_ms, result_wait_ms,
            result_queue_delay_ms, termination_reason,
        )
        return (
            f"trace_{uuid4().hex}", self.session_id, self.run_id,
            self.round_id, str(batch_id), str(event_type),
            str(tool_call_id), str(tool_name), queue_length, duration_ms,
            tool_queue_wait_ms, tool_execution_ms, agent_wait_ms,
            result_wait_ms, result_queue_delay_ms,
            str(termination_reason),
            "{}" if not payload else json.dumps(payload, ensure_ascii=False), _now(),
        )

    def _record_events(self, rows: list[tuple[Any, ...]]) -> None:
        """Persist one ordered telemetry batch in a single transaction."""
        if not self.db_path or not rows:
            return
        self._db_call(
            lambda conn: conn.executemany(_TELEMETRY_INSERT, rows),
            write=True,
            batchable=True,
        )

    def _persist(self, event: dict[str, Any], *, initial_status: str = "queued") -> bool | None:
        if not self.db_path:
            return True
        self._has_inbox_rows = True
        params = (
            event["event_id"], self.session_id, self.run_id, event.get("round_id", ""),
            event.get("batch_id", ""), event["type"], initial_status, int(event.get("priority", 0)),
            event.get("dedupe_key", ""), json.dumps(event.get("payload") or {}, ensure_ascii=False),
            event["created_at"], _now() if initial_status == "completed" else "",
        )
        try:
            return bool(self._db_call(
                lambda conn: conn.execute(
                    "INSERT OR IGNORE INTO workbench_agent_inbox "
                    "(event_id, session_id, run_id, round_id, batch_id, event_type, "
                    "status, priority, dedupe_key, payload_json, created_at, completed_at, termination_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')", params,
                ).rowcount > 0,
                write=True, batchable=True,
            ))
        except Exception:
            logger.exception("Failed to persist Workbench inbox event")
            return None

    def _existing_event_id(self, dedupe_key: str) -> str:
        if not self.db_path or not dedupe_key:
            return ""
        try:
            row = self._db_call(
                lambda conn: conn.execute(
                    "SELECT event_id FROM workbench_agent_inbox WHERE session_id=? AND dedupe_key=?",
                    (self.session_id, dedupe_key),
                ).fetchone()
            )
            return str(row[0]) if row else ""
        except Exception:
            logger.exception("Failed to resolve duplicate Workbench inbox event")
            return ""

    def _existing_event(self, dedupe_key: str) -> dict[str, Any] | None:
        """Load the durable event represented by an idempotency key.

        The in-memory dedupe map only spans one Python process.  HTTP retries
        can arrive after a restart, so guidance must consult SQLite before it
        is delivered to the live agent; otherwise ``INSERT OR IGNORE`` notices
        the duplicate only after the second copy has already reached the queue.
        """
        if not self.db_path or not dedupe_key:
            return None
        try:
            row = self._db_call(
                lambda conn: conn.execute(
                    """
                    SELECT event_id, run_id, round_id, batch_id, event_type,
                           priority, dedupe_key, payload_json, created_at
                    FROM workbench_agent_inbox
                    WHERE session_id=? AND dedupe_key=?
                    """,
                    (self.session_id, dedupe_key),
                ).fetchone()
            )
            if not row:
                return None
            try:
                payload = json.loads(str(row[7]) or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
            return {
                "event_id": str(row[0]),
                "session_id": self.session_id,
                "run_id": str(row[1] or ""),
                "round_id": str(row[2] or ""),
                "batch_id": str(row[3] or ""),
                "type": str(row[4] or "event"),
                "priority": int(row[5] or 0),
                "dedupe_key": str(row[6] or ""),
                "payload": payload if isinstance(payload, dict) else {},
                "created_at": str(row[8] or ""),
            }
        except Exception:
            logger.exception("Failed to load duplicate Workbench inbox event")
            return None

    def _complete(self, event_id: str) -> None:
        if not self.db_path:
            return
        try:
            self._db_call(
                lambda conn: conn.execute(
                    "UPDATE workbench_agent_inbox SET status='completed', completed_at=? "
                    "WHERE event_id=? AND session_id=?",
                    (_now(), str(event_id), self.session_id),
                ),
                write=True,
                batchable=True,
            )
        except Exception:
            logger.exception("Failed to acknowledge Workbench inbox event %s", event_id)

    def _claim(self, event_id: str) -> None:
        if not self.db_path:
            return
        try:
            self._db_call(
                lambda conn: conn.execute(
                    "UPDATE workbench_agent_inbox SET status='claimed' "
                    "WHERE event_id=? AND session_id=? AND status='queued'",
                    (str(event_id), self.session_id),
                ),
                write=True,
                batchable=True,
            )
        except Exception:
            logger.exception("Failed to claim Workbench inbox event %s", event_id)

    def _recover_pending_guidance(self) -> None:
        """Requeue guidance after a crash; discard orphaned tool results.

        Tool jobs themselves cannot survive a process restart, while user
        guidance remains valid and should be applied when this conversation is
        next resumed.
        """
        try:
            has_pending = self._db_call(
                lambda conn: conn.execute(
                    "SELECT 1 FROM workbench_agent_inbox WHERE session_id=? AND status IN ('queued','claimed') LIMIT 1",
                    (self.session_id,),
                ).fetchone() is not None,
                write=False,
            )
            if not has_pending:
                return
            self._has_inbox_rows = True

            def recover(conn: sqlite3.Connection) -> list[sqlite3.Row]:
                conn.execute(
                    "UPDATE workbench_agent_inbox SET status='failed', completed_at=?, "
                    "termination_reason='process_recovery' "
                    "WHERE session_id=? AND event_type='tool_result' AND status IN ('queued','claimed')",
                    (_now(), self.session_id),
                )
                rows = conn.execute(
                    "SELECT event_id, round_id, priority, dedupe_key, payload_json, created_at "
                    "FROM workbench_agent_inbox WHERE session_id=? AND event_type='guidance' "
                    "AND status IN ('queued','claimed') ORDER BY priority DESC, created_at",
                    (self.session_id,),
                ).fetchall()
                conn.execute(
                    "UPDATE workbench_agent_inbox SET status='queued', run_id=? WHERE session_id=? "
                    "AND event_type='guidance' AND status='claimed'",
                    (self.run_id, self.session_id),
                )
                conn.execute(
                    "UPDATE workbench_agent_inbox SET run_id=? WHERE session_id=? "
                    "AND event_type='guidance' AND status='queued'",
                    (self.run_id, self.session_id),
                )
                return rows
            rows = self._db_call(recover, write=True)
            for row in rows:
                event = {
                    "event_id": str(row[0]),
                    "session_id": self.session_id,
                    "round_id": str(row[1] or ""),
                    "type": "guidance",
                    "priority": int(row[2] or 0),
                    "dedupe_key": str(row[3] or ""),
                    "payload": json.loads(str(row[4]) or "{}"),
                    "created_at": str(row[5] or ""),
                }
                dedupe_key = str(event.get("dedupe_key") or "")
                if dedupe_key:
                    self._live_dedupe_events[dedupe_key] = event
                self._enqueue_nowait(event)
                if _interrupting_guidance(event["payload"]):
                    self._guidance_signal.set()
            if rows:
                self._guidance_pending_count += len(rows)
        except Exception:
            logger.exception("Failed to recover Workbench inbox for %s", self.session_id)

    def _queue_item(self, event: dict[str, Any]) -> tuple[int, int, dict[str, Any]]:
        self._sequence += 1
        # asyncio.PriorityQueue returns the smallest key first. Negating the
        # priority makes guidance (100) outrank normal tool results (0), while
        # the monotonic sequence preserves FIFO order inside one priority.
        return (-int(event.get("priority", 0)), self._sequence, event)

    def _enqueue_nowait(self, event: dict[str, Any]) -> None:
        self._queue.put_nowait(self._queue_item(event))

    def _complete_live_event(self, event_id: str) -> None:
        """Acknowledge a live event without racing its background INSERT."""
        if event_id in self._live_events_persisting:
            self._live_events_completed_early.add(event_id)
            return
        self._complete(event_id)

    def _claim_live_event(self, event_id: str) -> None:
        """Claim guidance without waiting for its background INSERT."""
        if event_id in self._live_events_persisting:
            self._live_events_claimed_early.add(event_id)
            return
        self._claim(event_id)

    def _schedule_live_event_persistence(self, event: dict[str, Any]) -> asyncio.Task[Any]:
        """Persist a live inbox event without putting SQLite in its wakeup path."""
        event_id, event_type = str(event["event_id"]), str(event.get("type") or "event")
        self._live_events_persisting.add(event_id)

        async def persist() -> None:
            durable_event_id = event_id
            try:
                completed_before = event_id in self._live_events_completed_early
                persisted = await _persist_inbox_event_async(
                    self, event, initial_status="completed" if completed_before else "queued",
                    now_fn=_now, logger=logger,
                )
                if persisted is False:
                    durable_event_id = await asyncio.to_thread(
                        self._existing_event_id, str(event.get("dedupe_key") or "")
                    ) or event_id
                    logger.info(
                        "Workbench inbox event already persisted; live event was still delivered "
                        "[session_id=%s event_type=%s event_id=%s durable_event_id=%s]",
                        self.session_id, event_type, event_id, durable_event_id,
                    )
                elif persisted is None:
                    logger.warning(
                        "Workbench inbox persistence failed after live delivery "
                        "[session_id=%s event_type=%s event_id=%s]",
                        self.session_id, event_type, event_id,
                    )
                if event_id in self._live_events_completed_early and persisted is not None and not (completed_before and persisted is True):
                    await _update_inbox_status_async(self, durable_event_id, "completed", "", _now)
                elif self._closed and persisted is not None and not completed_before:
                    await _update_inbox_status_async(self, durable_event_id, "cancelled", self._termination_reason or "completed", _now)
                elif event_id in self._live_events_claimed_early and persisted is not None and not completed_before:
                    await _update_inbox_status_async(self, durable_event_id, "claimed", "", _now)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Workbench inbox persistence failed after live delivery [session_id=%s event_type=%s event_id=%s]",
                    self.session_id, event_type, event_id,
                )
            finally:
                self._live_events_persisting.discard(event_id)
                self._live_events_completed_early.discard(event_id)
                self._live_events_claimed_early.discard(event_id)

        task = asyncio.create_task(persist())
        self._persistence_tasks.add(task)
        task.add_done_callback(self._persistence_tasks.discard)
        return task

    def _record_event_background(self, event_type: str, **kwargs: Any) -> None:
        """Queue ordered telemetry without putting SQLite on the result path."""
        if not self.db_path:
            return
        try:
            self._telemetry_pending.append(self._telemetry_row(event_type, **kwargs))
        except Exception:
            logger.exception("Failed to prepare Workbench inbox telemetry event")
            return
        if len(self._telemetry_pending) >= _TELEMETRY_BATCH_MAX:
            self._telemetry_flush_signal.set()
        task = self._telemetry_flush_task
        if task is not None and not task.done():
            return
        task = asyncio.create_task(self._telemetry_flush_loop())
        self._telemetry_flush_task = task
        self._persistence_tasks.add(task)

        def settled(done: asyncio.Task[None]) -> None:
            self._persistence_tasks.discard(done)
            if self._telemetry_flush_task is done:
                self._telemetry_flush_task = None

        task.add_done_callback(settled)

    async def _telemetry_flush_loop(self) -> None:
        while self._telemetry_pending:
            if len(self._telemetry_pending) < _TELEMETRY_BATCH_MAX:
                try:
                    await asyncio.wait_for(
                        self._telemetry_flush_signal.wait(),
                        timeout=_TELEMETRY_FLUSH_INTERVAL_SECONDS,
                    )
                except TimeoutError:
                    pass
            self._telemetry_flush_signal.clear()
            try:
                await self._flush_telemetry_batch()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Failed to persist Workbench inbox telemetry batch")
                return

    async def _flush_telemetry_batch(self) -> None:
        async with self._telemetry_flush_lock:
            if not self._telemetry_pending:
                return
            batch = self._telemetry_pending
            self._telemetry_pending = []
            try:
                await asyncio.to_thread(self._record_events, batch)
            except asyncio.CancelledError:
                self._telemetry_pending = [*batch, *self._telemetry_pending]
                raise
            except Exception:
                self._telemetry_pending = [*batch, *self._telemetry_pending]
                raise

    async def _flush_telemetry(self) -> None:
        """Drain telemetry at a terminal boundary without waiting for the timer."""
        task = self._telemetry_flush_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            self._telemetry_flush_signal.set()
            await asyncio.gather(task, return_exceptions=True)
        if not self._telemetry_pending:
            return
        try:
            await self._flush_telemetry_batch()
        except Exception:
            logger.exception("Failed to flush Workbench inbox telemetry at close")

    def _run_persistence_background(
        self, operation: Callable[..., Any], *args: Any
    ) -> None:
        task = asyncio.create_task(asyncio.to_thread(operation, *args))
        self._persistence_tasks.add(task)
        task.add_done_callback(self._persistence_tasks.discard)

    async def put(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        priority: int = 0,
        dedupe_key: str = "",
        round_id: str = "",
        batch_id: str = "",
    ) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("Workbench agent inbox is closed")
        dedupe_key = str(dedupe_key or "")
        if dedupe_key and dedupe_key in self._live_dedupe_events:
            existing = self._live_dedupe_events[dedupe_key]
            return {**existing, "duplicate": True}

        # Guidance is an accepted user command, not disposable telemetry.  Its
        # recoverable copy must exist before the running agent can act on it.
        # This also makes idempotency survive process restarts: a completed row
        # still wins over a retried client request id and is never re-enqueued.
        if event_type == "guidance" and dedupe_key and self.db_path:
            existing = await asyncio.to_thread(self._existing_event, dedupe_key)
            if existing is not None:
                self._live_dedupe_events[dedupe_key] = existing
                return {**existing, "duplicate": True}
        event = {
            "event_id": f"evt_{uuid4().hex}",
            "session_id": self.session_id,
            "round_id": str(round_id or self.round_id),
            "run_id": self.run_id,
            "batch_id": str(batch_id or ""),
            "type": str(event_type),
            "payload": dict(payload or {}),
            "priority": int(priority),
            "dedupe_key": dedupe_key,
            "created_at": _now(),
        }
        if event_type == "tool_result":
            # The live agent must be woken before optional durability work.
            # Tool jobs cannot be resumed after a crash, so a slow or unavailable
            # SQLite connection must not strand an already-completed tool call.
            if dedupe_key:
                self._live_dedupe_events[dedupe_key] = event
            self._enqueue_nowait(event)
            self._schedule_live_event_persistence(event)
            return event

        persisted = await asyncio.to_thread(self._persist, event)
        if persisted is False:
            # A concurrent request/process may have inserted the idempotency key
            # after the preflight read. Return that durable event without ever
            # delivering this second copy.
            if dedupe_key:
                existing = await asyncio.to_thread(self._existing_event, dedupe_key)
                if existing is not None:
                    self._live_dedupe_events[dedupe_key] = existing
                    return {**existing, "duplicate": True}
            raise RuntimeError("Failed to persist Workbench inbox event")
        if persisted is None:
            raise RuntimeError("Failed to persist Workbench inbox event")
        if dedupe_key:
            self._live_dedupe_events[dedupe_key] = event
        if event_type == "guidance":
            self._guidance_pending_count += 1
            if _interrupting_guidance(event["payload"]):
                self._guidance_signal.set()
        await self._queue.put(self._queue_item(event))
        return event

    async def put_guidance(
        self,
        text: str,
        *,
        client_request_id: str = "",
        public_message_id: str = "",
        public_created_at: str = "",
        agent_originated: bool = False,
        origin_session_id: str = "",
        agent_message_kind: str = "",
        attachments: list[dict[str, Any]] | None = None,
        viewer_selections: list[dict[str, Any]] | None = None,
        public_viewer_selections: list[dict[str, Any]] | None = None,
        delivery_mode: str = "",
        generation: int = 0,
        spoken_watermark: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        dedupe_key = f"guidance:{client_request_id}" if client_request_id else ""
        async with self._guidance_admission_lock:
            if self._closed or self._closing or not self._guidance_admission_open:
                # Preserve idempotency for an acknowledgement whose response was
                # lost just before the run sealed its admission window.
                existing = self._live_dedupe_events.get(dedupe_key) if dedupe_key else None
                if existing is None and dedupe_key and self.db_path:
                    existing = await asyncio.to_thread(self._existing_event, dedupe_key)
                if existing is not None:
                    return {**existing, "duplicate": True}
                raise GuidanceAdmissionClosed(
                    "Workbench agent inbox is no longer accepting guidance"
                )
            guidance_payload: dict[str, Any] = {
                "text": str(text).strip(),
                "client_request_id": str(client_request_id),
                "public_message_id": str(public_message_id),
                "public_created_at": str(public_created_at),
                "agent_originated": bool(agent_originated),
                "origin_session_id": str(origin_session_id),
                "agent_message_kind": str(agent_message_kind),
                "attachments": attachments or [],
            }
            if viewer_selections:
                guidance_payload["viewer_selections"] = list(viewer_selections)
            if public_viewer_selections:
                guidance_payload["public_viewer_selections"] = list(public_viewer_selections)
            if delivery_mode:
                guidance_payload["delivery_mode"] = str(delivery_mode).strip().lower()
            if generation:
                guidance_payload["generation"] = int(generation)
            if isinstance(spoken_watermark, dict) and spoken_watermark:
                guidance_payload["spoken_watermark"] = dict(spoken_watermark)
            event = await self.put(
                "guidance",
                guidance_payload,
                priority=100,
                dedupe_key=dedupe_key,
            )
            if not event.get("duplicate") and self._guidance_listener is not None:
                self._guidance_listener(event)
        if not event.get("duplicate"):
            self._record_event_background(
                "guidance_queued",
                payload={"event_id": event["event_id"], "client_request_id": client_request_id},
            )
        return event

    def promote_guidance_to_preempt(
        self,
        event_id: str,
        *,
        generation: int = 0,
        spoken_watermark: dict[str, Any] | None = None,
    ) -> bool:
        """Upgrade a queued non-interrupting guidance item to immediate preemption."""
        target_id = str(event_id or "").strip()
        if not target_id or self._closed or self._closing:
            return False
        matched: dict[str, Any] | None = None
        for _priority, _seq, candidate in list(self._queue._queue):
            if str(candidate.get("event_id") or "") == target_id:
                matched = candidate
                break
        if matched is None:
            for candidate in self._guidance:
                if str(candidate.get("event_id") or "") == target_id:
                    matched = candidate
                    break
        if matched is None:
            return False
        payload = matched.setdefault("payload", {})
        if isinstance(payload, dict):
            payload["delivery_mode"] = "preempt"
            if generation:
                payload["generation"] = int(generation)
            if isinstance(spoken_watermark, dict) and spoken_watermark:
                payload["spoken_watermark"] = dict(spoken_watermark)
        self._guidance_signal.set()
        if self._guidance_listener is not None:
            self._guidance_listener({"type": "guidance_promoted", "event_id": target_id, "payload": payload})
        return True

    async def wait_for_guidance(self) -> bool:
        """Wake a model wait as soon as durable user guidance is available."""
        while True:
            if self._guidance_signal.is_set():
                return self.has_guidance_nowait()
            if self._closed or self._closing or not self._guidance_admission_open:
                return False
            await self._guidance_signal.wait()

    async def collect_guidance_or_seal(self) -> list[dict[str, Any]]:
        """Atomically collect pending guidance or close the admission window.

        A concurrent ``put_guidance`` holds the same lock across its durable
        INSERT and live enqueue, so an accepted command can never land after an
        empty terminal check.
        """
        async with self._guidance_admission_lock:
            events = self.collect_guidance_nowait()
            if not events:
                self._guidance_admission_open = False
            return events

    async def _run_tool(
        self,
        tool_call_id: str,
        tool_name: str,
        runner: ToolRunner,
        *,
        batch_id: str,
    ) -> None:
        started = time.perf_counter()
        submitted_at = self._tool_submitted_at.pop(tool_call_id, started)
        tool_span = trace_span(
            "tool",
            tool_name,
            span_id=tool_call_id,
            attributes={
                "batch_id": batch_id,
                "queue_wait_ms": (started - submitted_at) * 1000,
            },
        ).start()
        self._set_live_tool_state(tool_call_id, tool_name, "running")
        self._record_event_background(
            "tool_started", batch_id=batch_id, tool_call_id=tool_call_id,
            tool_name=tool_name,
            tool_queue_wait_ms=(started - submitted_at) * 1000,
        )
        try:
            result = await runner()
            payload = {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "result": str(result),
                "is_error": _tool_result_is_error(result),
            }
        except asyncio.CancelledError:
            payload = {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "result": localized(
                    "The tool was cancelled because the chat run was interrupted.",
                    "聊天运行被中断，工具已取消。",
                ),
                "is_error": True,
            }
            duration_ms = (time.perf_counter() - started) * 1000
            event = await self.put(
                "tool_result", payload, batch_id=batch_id,
                dedupe_key=f"tool-result:{tool_call_id}"
            )
            self._set_live_tool_state(tool_call_id, tool_name, "ready")
            self._result_queued_at[tool_call_id] = time.perf_counter()
            self._record_event_background(
                "tool_result_queued", batch_id=batch_id,
                tool_call_id=tool_call_id, tool_name=tool_name,
                duration_ms=duration_ms, tool_execution_ms=duration_ms,
                payload={"event_id": event["event_id"], "cancelled": True},
            )
            tool_span.set_attribute("result_chars", len(payload["result"]))
            await tool_span.finish(status="cancelled")
            raise
        except Exception:
            logger.exception("Workbench tool %s failed", tool_name)
            payload = {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "result": localized(
                    "The tool failed.",
                    "工具执行失败。",
                ),
                "is_error": True,
            }
        duration_ms = (time.perf_counter() - started) * 1000
        event = await self.put(
            "tool_result", payload, batch_id=batch_id,
            dedupe_key=f"tool-result:{tool_call_id}"
        )
        self._set_live_tool_state(tool_call_id, tool_name, "ready")
        self._result_queued_at[tool_call_id] = time.perf_counter()
        self._record_event_background(
            "tool_result_queued", batch_id=batch_id,
            tool_call_id=tool_call_id, tool_name=tool_name,
            duration_ms=duration_ms, tool_execution_ms=duration_ms,
            payload={"event_id": event["event_id"], "is_error": payload["is_error"]},
        )
        tool_span.set_attribute("result_chars", len(payload["result"]))
        await tool_span.finish(status="error" if payload["is_error"] else "ok")

    def submit_tool(
        self,
        tool_call_id: str,
        tool_name: str,
        runner: ToolRunner,
        *,
        batch_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        if self._closed:
            raise RuntimeError("Workbench agent inbox is closed")
        batch_id = str(batch_id or f"batch_{uuid4().hex}")
        self._tool_submitted_at[tool_call_id] = time.perf_counter()
        visible_arguments = (
            metadata.get("arguments") if isinstance(metadata, dict) else None
        )
        self._set_live_tool_state(
            tool_call_id,
            tool_name,
            "queued",
            arguments=visible_arguments if isinstance(visible_arguments, dict) else None,
        )
        self._record_event_background(
            "tool_submitted", batch_id=batch_id, tool_call_id=tool_call_id,
            tool_name=tool_name, payload=dict(metadata or {}),
        )
        task = asyncio.create_task(
            self._run_tool(tool_call_id, tool_name, runner, batch_id=batch_id)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return batch_id

    @staticmethod
    def _normalize_batch_call(raw: tuple[Any, ...]) -> _BatchCall:
        if len(raw) not in {3, 4}:
            raise ValueError("tool batch calls must contain 3 items plus optional metadata")
        tool_call_id, tool_name, runner = raw[:3]
        metadata = raw[3] if len(raw) == 4 and isinstance(raw[3], dict) else {}
        read_only = bool(metadata.get("read_only"))
        resource_keys = tuple(
            str(key) for key in (metadata.get("resource_keys") or ()) if str(key)
        )
        return _BatchCall(
            tool_call_id=str(tool_call_id),
            tool_name=str(tool_name),
            runner=runner,
            read_only=read_only,
            resource_keys=resource_keys,
            requires_order=bool(
                metadata.get("requires_order", True)
                or (not read_only and not resource_keys)
            ),
            arguments=(
                dict(metadata.get("arguments"))
                if isinstance(metadata.get("arguments"), dict)
                else None
            ),
        )

    @staticmethod
    def _resource_keys_overlap(left: str, right: str) -> bool:
        if left == right:
            return True
        if left.endswith(":*") and right.startswith(left[:-1]):
            return True
        if right.endswith(":*") and left.startswith(right[:-1]):
            return True
        if not left.startswith("fs:") or not right.startswith("fs:"):
            return False
        left_path = left[3:]
        right_path = right[3:]
        if "workspace" in {left_path, right_path}:
            return True
        try:
            left_obj = Path(left_path)
            right_obj = Path(right_path)
            return left_obj == right_obj or left_obj in right_obj.parents or right_obj in left_obj.parents
        except Exception:
            return False

    @classmethod
    def _calls_conflict(cls, left: _BatchCall, right: _BatchCall) -> bool:
        if left.requires_order or right.requires_order:
            return True
        if left.read_only and right.read_only:
            return False
        return any(
            cls._resource_keys_overlap(left_key, right_key)
            for left_key in left.resource_keys
            for right_key in right.resource_keys
        )

    async def _queue_skipped_call(self, call: _BatchCall, batch_id: str) -> None:
        submitted_at = self._tool_submitted_at.pop(
            call.tool_call_id, time.perf_counter()
        )
        skipped_at = time.perf_counter()
        event = await self.put(
            "tool_result",
            {
                "tool_call_id": call.tool_call_id,
                "tool_name": call.tool_name,
                "result": localized(
                    "Skipped before execution because new user guidance superseded this tool-call batch.",
                    "新的用户指导已取代此工具调用批次，因此该工具在执行前被跳过。",
                ),
                "is_error": False,
                "skipped": True,
            },
            batch_id=batch_id,
            dedupe_key=f"tool-result:{call.tool_call_id}",
        )
        self._set_live_tool_state(call.tool_call_id, call.tool_name, "ready")
        self._result_queued_at[call.tool_call_id] = time.perf_counter()
        self._record_event_background(
            "tool_result_queued", batch_id=batch_id,
            tool_call_id=call.tool_call_id, tool_name=call.tool_name,
            duration_ms=0.0,
            tool_queue_wait_ms=(skipped_at - submitted_at) * 1000,
            tool_execution_ms=0.0,
            payload={"event_id": event["event_id"], "skipped": True},
        )

    def submit_tool_batch(
        self,
        calls: list[tuple[Any, ...]],
        *,
        batch_id: str = "",
    ) -> str:
        """Run non-conflicting calls concurrently while preserving barriers."""
        if self._closed:
            raise RuntimeError(localized(
                "The Workbench Agent inbox is closed.",
                "Workbench Agent 收件箱已关闭。",
            ))
        batch_id = str(batch_id or f"batch_{uuid4().hex}")
        normalized = [self._normalize_batch_call(call) for call in calls]
        for call in normalized:
            self._tool_submitted_at[call.tool_call_id] = time.perf_counter()
            self._set_live_tool_state(
                call.tool_call_id,
                call.tool_name,
                "queued",
                arguments=call.arguments,
            )
            self._record_event_background(
                "tool_submitted", batch_id=batch_id,
                tool_call_id=call.tool_call_id, tool_name=call.tool_name,
                payload={
                    "read_only": call.read_only,
                    "resource_keys": list(call.resource_keys),
                    "requires_order": call.requires_order,
                },
            )

        async def run_batch() -> None:
            pending = list(normalized)
            running: dict[asyncio.Task[Any], _BatchCall] = {}
            try:
                while pending or running:
                    if self._guidance_signal.is_set() and pending:
                        skipped, pending = pending, []
                        for call in skipped:
                            await self._queue_skipped_call(call, batch_id)

                    launched = False
                    for call in list(pending):
                        if len(running) >= _MAX_PARALLEL_TOOL_CALLS:
                            break
                        index = pending.index(call)
                        earlier_pending = pending[:index]
                        if any(item.requires_order for item in earlier_pending):
                            break
                        if call.requires_order:
                            if index == 0 and not running:
                                pending.remove(call)
                                task = asyncio.create_task(self._run_tool(
                                    call.tool_call_id, call.tool_name, call.runner,
                                    batch_id=batch_id,
                                ))
                                running[task] = call
                                launched = True
                            break
                        if any(self._calls_conflict(call, item) for item in running.values()):
                            continue
                        if any(self._calls_conflict(call, item) for item in earlier_pending):
                            continue
                        pending.remove(call)
                        task = asyncio.create_task(self._run_tool(
                            call.tool_call_id, call.tool_name, call.runner,
                            batch_id=batch_id,
                        ))
                        running[task] = call
                        launched = True

                    if launched:
                        continue
                    if not running and pending:
                        # Conservative deadlock escape; the first pending call
                        # has no predecessor and is always safe to start alone.
                        call = pending.pop(0)
                        task = asyncio.create_task(self._run_tool(
                            call.tool_call_id, call.tool_name, call.runner,
                            batch_id=batch_id,
                        ))
                        running[task] = call

                    if running:
                        guidance_wait = (
                            asyncio.create_task(self._guidance_signal.wait())
                            if pending and not self._guidance_signal.is_set()
                            else None
                        )
                        waitables = [*running]
                        if guidance_wait is not None:
                            waitables.append(guidance_wait)
                        done, _ = await asyncio.wait(
                            waitables,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if guidance_wait is not None and guidance_wait not in done:
                            guidance_wait.cancel()
                            await asyncio.gather(guidance_wait, return_exceptions=True)
                        for task in done:
                            if guidance_wait is not None and task is guidance_wait:
                                continue
                            running.pop(task, None)
                            await task
            finally:
                for task in running:
                    if not task.done():
                        task.cancel()
                if running:
                    await asyncio.gather(*running, return_exceptions=True)

        task = asyncio.create_task(run_batch())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return batch_id

    async def wait_for_tool_result(self, tool_call_id: str) -> str:
        """Wait for one result while retaining guidance for the next model turn."""
        wait_started = time.perf_counter()
        consume_span = trace_span(
            "tool_consume",
            "wait_for_tool_result",
            span_id=f"{tool_call_id}.consume",
        ).start()
        while True:
            event = self._pending_tool_results.pop(tool_call_id, None)
            if event is None:
                _priority, _sequence, event = await self._queue.get()
            event_type = str(event.get("type") or "")
            if event_type == "guidance":
                self._guidance.append(event)
                self._claim_live_event(str(event["event_id"]))
                self._record_event_background(
                    "guidance_claimed", payload={"event_id": event["event_id"]}
                )
                continue
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if event_type == "tool_result" and str(payload.get("tool_call_id") or "") == tool_call_id:
                self._complete_live_event(str(event["event_id"]))
                self._set_live_tool_state(
                    tool_call_id, str(payload.get("tool_name") or ""), "consumed"
                )
                queued_at = self._result_queued_at.pop(tool_call_id, None)
                queue_delay_ms = (
                    (time.perf_counter() - queued_at) * 1000 if queued_at is not None else None
                )
                self._record_event_background(
                    "tool_result_consumed",
                    batch_id=str(event.get("batch_id") or ""),
                    tool_call_id=tool_call_id,
                    tool_name=str(payload.get("tool_name") or ""),
                    duration_ms=(time.perf_counter() - wait_started) * 1000,
                    agent_wait_ms=(time.perf_counter() - wait_started) * 1000,
                    result_wait_ms=(time.perf_counter() - wait_started) * 1000,
                    result_queue_delay_ms=queue_delay_ms,
                    payload={
                        "event_id": event["event_id"],
                        "result_queue_delay_ms": queue_delay_ms,
                    },
                )
                consume_span.set_attribute(
                    "result_queue_delay_ms", queue_delay_ms
                )
                await consume_span.finish()
                return str(payload.get("result") or "")
            if event_type == "tool_result":
                unexpected_id = str(payload.get("tool_call_id") or "")
                if unexpected_id:
                    self._pending_tool_results[unexpected_id] = event
                    continue
            # Retain future event types rather than acknowledging or dropping.
            await self._queue.put(self._queue_item(event))
            await asyncio.sleep(0)

    async def wait_for_active_tools(self) -> None:
        """Wait for already-submitted tool work without cancelling or starting work.

        A terminal model response must not discard a tool that is already queued
        or running. Batch tasks remain active until
        all of their child tool runners finish, so waiting on this set covers
        both single calls and concurrent batches.
        """
        while True:
            active = [task for task in self._tasks if not task.done()]
            if not active:
                return
            await asyncio.gather(*active, return_exceptions=True)

    def collect_guidance_nowait(self) -> list[dict[str, Any]]:
        while True:
            try:
                _priority, _sequence, event = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if str(event.get("type") or "") == "guidance":
                self._guidance.append(event)
                self._claim_live_event(str(event["event_id"]))
                self._record_event_background(
                    "guidance_claimed", payload={"event_id": event["event_id"]}
                )
            else:
                self._enqueue_nowait(event)
                break
        items, self._guidance = self._guidance, []
        return items

    def has_guidance_nowait(self) -> bool:
        """Collect queued guidance without consuming the retained messages."""
        while True:
            try:
                _priority, _sequence, event = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if str(event.get("type") or "") == "guidance":
                self._guidance.append(event)
                self._claim_live_event(str(event["event_id"]))
                self._record_event_background(
                    "guidance_claimed", payload={"event_id": event["event_id"]}
                )
            else:
                self._enqueue_nowait(event)
                break
        return bool(self._guidance)

    def acknowledge(self, events: list[dict[str, Any]]) -> None:
        for event in events:
            self._complete_live_event(str(event.get("event_id") or ""))
            if str(event.get("type") or "") == "guidance":
                self._guidance_pending_count = max(0, self._guidance_pending_count - 1)
                self._record_event_background(
                    "guidance_applied", payload={"event_id": event.get("event_id", "")}
                )
        if self._guidance_pending_count == 0:
            self._guidance_signal.clear()

    def _cancel_pending(self, termination_reason: str) -> None:
        if not self.db_path:
            return
        try:
            self._db_call(
                lambda conn: conn.execute(
                    "UPDATE workbench_agent_inbox SET status='cancelled', completed_at=?, "
                    "termination_reason=? WHERE session_id=? AND run_id=? "
                    "AND status IN ('queued','claimed')",
                    (_now(), termination_reason, self.session_id, self.run_id),
                ),
                write=True,
                batchable=True,
            )
        except Exception:
            logger.exception("Failed to clean pending Workbench inbox events")

    def _cancel_event(self, event_id: str, termination_reason: str) -> None:
        if not self.db_path:
            return
        try:
            self._db_call(
                lambda conn: conn.execute(
                    "UPDATE workbench_agent_inbox SET status='cancelled', completed_at=?, "
                    "termination_reason=? WHERE event_id=? AND session_id=? "
                    "AND status IN ('queued','claimed')",
                    (_now(), termination_reason, str(event_id), self.session_id),
                ),
                write=True,
                batchable=True,
            )
        except Exception:
            logger.exception("Failed to clean Workbench inbox event %s", event_id)

    async def close(self, *, termination_reason: str = "completed") -> None:
        async with self._guidance_admission_lock:
            if self._closed or self._closing:
                return
            self._closing = True
            self._guidance_admission_open = False
        self._termination_reason = str(termination_reason or "completed")
        tasks = list(self._tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=2.0)
            if done:
                await asyncio.gather(*done, return_exceptions=True)
            # A third-party/MCP tool may suppress cancellation. Do not let one
            # such tool prevent the Workbench chat run from settling forever.
            for task in pending:
                task.cancel()
            if pending:
                cancelled, _still_pending = await asyncio.wait(pending, timeout=0.1)
                if cancelled:
                    await asyncio.gather(*cancelled, return_exceptions=True)
        self._tasks.clear()
        self._closed = True
        self._closing = False
        if self._has_inbox_rows:
            self._run_persistence_background(self._cancel_pending, self._termination_reason)
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._guidance.clear()
        self._pending_tool_results.clear()
        for item in self._live_tool_states.values():
            if str(item.get("state") or "") in {"queued", "running", "ready"}:
                item["state"] = "cancelled"
                item["updatedAt"] = _now()
        self._guidance_pending_count = 0
        self._guidance_signal.clear()
        self._guidance_listener = None
        self._record_event_background(
            "run_terminated", termination_reason=self._termination_reason
        )
        await self._flush_telemetry()
        persistence = [
            task for task in self._persistence_tasks
            if task is not asyncio.current_task() and not task.done()
        ]
        if persistence:
            done, pending = await asyncio.wait(persistence, timeout=2.0)
            if done:
                await asyncio.gather(*done, return_exceptions=True)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        writer, self._db_writer = self._db_writer, None
        if writer is not None:
            await asyncio.to_thread(_release_inbox_writer, writer)


class WorkbenchGuidanceChannel:
    """Loop-neutral bridge between Workbench admission and a Session Plugin.

    ``WorkbenchAgentInbox`` stays on the Workbench owner loop because it owns
    SQLite persistence and admission ordering.  The plugin Agent advances on a
    dedicated asyncio loop in another thread.  This bridge forwards only wake
    signals across that boundary and marshals every inbox mutation back to its
    owner loop.
    """

    def __init__(self, inbox: WorkbenchAgentInbox) -> None:
        self._inbox = inbox
        self._lock = threading.RLock()
        self._owner_loop: asyncio.AbstractEventLoop | None = None
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Future[bool]]] = set()
        self._requeued: list[dict[str, Any]] = []
        self._revision = 0
        self._notified = False
        self._interrupt_pending = False
        self._closed = False
        inbox.set_guidance_listener(self.notify)

    def bind_owner_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        target = loop
        if target is None:
            try:
                target = asyncio.get_running_loop()
            except RuntimeError:
                target = None
        if target is None:
            return
        with self._lock:
            if self._owner_loop is None or self._owner_loop.is_closed():
                self._owner_loop = target

    @staticmethod
    def _resolve_waiter(future: asyncio.Future[bool], value: bool) -> None:
        if not future.done():
            future.set_result(value)

    def _wake(self, value: bool) -> None:
        with self._lock:
            waiters = tuple(self._waiters)
            self._waiters.clear()
        for loop, future in waiters:
            if loop.is_closed():
                continue
            loop.call_soon_threadsafe(self._resolve_waiter, future, value)

    def notify(self, _event: dict[str, Any] | None = None) -> None:
        interrupt = guidance_interrupt(_event)
        with self._lock:
            if self._closed:
                return
            self._revision += 1
            self._notified = True
            self._interrupt_pending = self._interrupt_pending or interrupt
        if interrupt:
            self._wake(True)

    @property
    def has_pending(self) -> bool:
        with self._lock:
            return bool(self._notified or self._requeued)

    async def wait(self) -> bool:
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._interrupt_pending:
                return True
            if self._closed:
                return False
            future: asyncio.Future[bool] = loop.create_future()
            waiter = (loop, future)
            self._waiters.add(waiter)
        try:
            return await future
        finally:
            with self._lock:
                self._waiters.discard(waiter)

    async def _on_owner(self, callback: Callable[[], Any]) -> Any:
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        with self._lock:
            owner = self._owner_loop
        if owner is None:
            if current is None:
                raise RuntimeError("Workbench guidance channel has no owner loop")
            self.bind_owner_loop(current)
            owner = current
        if current is owner:
            value = callback()
            return await value if inspect.isawaitable(value) else value

        async def invoke() -> Any:
            value = callback()
            return await value if inspect.isawaitable(value) else value

        future = asyncio.run_coroutine_threadsafe(invoke(), owner)
        return await asyncio.wrap_future(future)

    @staticmethod
    def _dedupe(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for event in events:
            event_id = str(event.get("event_id") or "")
            key = event_id or f"anonymous:{id(event)}"
            if key in seen:
                continue
            seen.add(key)
            result.append(event)
        return result

    async def collect(self) -> list[dict[str, Any]]:
        with self._lock:
            revision = self._revision
            requeued, self._requeued = self._requeued, []
        events = list(requeued)
        events.extend(await self._on_owner(self._inbox.collect_guidance_nowait))
        with self._lock:
            if self._revision == revision and not self._requeued:
                self._notified = False
                self._interrupt_pending = False
        return self._dedupe(events)

    async def collect_or_seal(self) -> list[dict[str, Any]]:
        with self._lock:
            revision = self._revision
            requeued, self._requeued = self._requeued, []
        events = list(requeued)
        events.extend(await self._on_owner(self._inbox.collect_guidance_or_seal))
        with self._lock:
            if events:
                if self._revision == revision and not self._requeued:
                    self._notified = False
                    self._interrupt_pending = False
            else:
                self._closed = True
                self._notified = False
                self._interrupt_pending = False
        if not events:
            self._wake(False)
        return self._dedupe(events)

    def requeue(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        with self._lock:
            self._requeued = self._dedupe([*events, *self._requeued])
            self._revision += 1
            self._notified = True
            interrupt = any(_interrupting_guidance(event.get("payload") or {}) for event in events)
            self._interrupt_pending = self._interrupt_pending or interrupt
        if interrupt:
            self._wake(True)

    async def acknowledge(self, events: list[dict[str, Any]]) -> None:
        if events:
            await self._on_owner(lambda: self._inbox.acknowledge(events))

    async def promote_to_preempt(
        self,
        event_id: str,
        *,
        generation: int = 0,
        spoken_watermark: dict[str, Any] | None = None,
    ) -> bool:
        """Upgrade a queued boundary guidance item on the owner loop and wake waiters."""
        promoted = bool(
            await self._on_owner(
                lambda: self._inbox.promote_guidance_to_preempt(
                    event_id,
                    generation=generation,
                    spoken_watermark=spoken_watermark,
                )
            )
        )
        if promoted:
            with self._lock:
                if not self._closed:
                    self._revision += 1
                    self._notified = True
                    self._interrupt_pending = True
            self._wake(True)
        return promoted

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._notified = False
        self._wake(False)


def _preview(value: Any, limit: int = 600) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def read_workbench_inbox_snapshot(
    db_path: str,
    session_id: str,
    *,
    run_id: str = "",
    limit: int = 40,
) -> dict[str, Any]:
    """Read one conversation's latest inbox run for the diagnostic UI.

    This is deliberately read-only and safe to call via ``asyncio.to_thread``.
    Payloads are reduced to short user/tool previews so a large tool result
    cannot bloat the sidebar response.
    """
    session_id = str(session_id or "")
    selected_run_id = str(run_id or "")
    empty = {
        "sessionId": session_id,
        "runId": selected_run_id,
        "counts": {
            "queued": 0,
            "claimed": 0,
            "completed": 0,
            "failed": 0,
            "cancelled": 0,
            "total": 0,
        },
        "events": [],
        "tools": [],
        "updatedAt": "",
    }
    if not db_path or not session_id:
        return empty
    path = Path(db_path).expanduser().resolve()
    if not path.exists():
        return empty
    try:
        with closing(_pooled_connect(str(path), busy_timeout_ms=5000)) as conn:
            if not selected_run_id:
                row = conn.execute(
                    """
                    SELECT run_id FROM (
                        SELECT run_id, created_at FROM workbench_agent_inbox
                        WHERE session_id=? AND run_id<>''
                        UNION ALL
                        SELECT run_id, created_at FROM workbench_agent_run_events
                        WHERE session_id=? AND run_id<>''
                    ) ORDER BY created_at DESC LIMIT 1
                    """,
                    (session_id, session_id),
                ).fetchone()
                selected_run_id = str(row[0]) if row else ""

            where = "session_id=?"
            params: list[Any] = [session_id]
            if selected_run_id:
                where += " AND run_id=?"
                params.append(selected_run_id)

            counts = dict(empty["counts"])
            for status, count in conn.execute(
                f"SELECT status, COUNT(*) FROM workbench_agent_inbox WHERE {where} GROUP BY status",
                params,
            ).fetchall():
                key = str(status or "")
                if key:
                    counts[key] = int(count or 0)
            counts["total"] = sum(
                int(value or 0) for key, value in counts.items() if key != "total"
            )

            rows = conn.execute(
                f"""
                SELECT event_id, run_id, round_id, batch_id, event_type, status,
                       priority, payload_json, created_at, completed_at,
                       termination_reason
                FROM workbench_agent_inbox WHERE {where}
                ORDER BY created_at DESC LIMIT ?
                """,
                [*params, max(1, min(int(limit or 40), 100))],
            ).fetchall()
            events: list[dict[str, Any]] = []
            for row in rows:
                payload = inbox_payload(row[7])
                event_type = str(row[4] or "event")
                item: dict[str, Any] = {
                    "eventId": str(row[0]),
                    "runId": str(row[1] or ""),
                    "roundId": str(row[2] or ""),
                    "batchId": str(row[3] or ""),
                    "type": event_type,
                    "status": str(row[5] or ""),
                    "priority": int(row[6] or 0),
                    "createdAt": str(row[8] or ""),
                    "completedAt": str(row[9] or ""),
                    "terminationReason": str(row[10] or ""),
                }
                if event_type == "guidance":
                    item["preview"] = _preview(payload.get("text"))
                    item["clientRequestId"] = str(
                        payload.get("client_request_id") or ""
                    )
                elif event_type == "tool_result":
                    item.update({
                        "toolCallId": str(payload.get("tool_call_id") or ""),
                        "toolName": str(payload.get("tool_name") or ""),
                        "preview": _preview(payload.get("result")),
                        "isError": bool(payload.get("is_error")),
                        "skipped": bool(payload.get("skipped")),
                    })
                events.append(item)

            trace_rows = conn.execute(
                f"""
                SELECT event_type, tool_call_id, tool_name, created_at
                FROM workbench_agent_run_events
                WHERE {where} AND tool_call_id<>''
                ORDER BY created_at
                """,
                params,
            ).fetchall()
            tool_states: dict[str, dict[str, Any]] = {}
            state_map = {
                "tool_submitted": "queued",
                "tool_started": "running",
                "tool_result_queued": "ready",
                "tool_result_consumed": "consumed",
            }
            for event_type, tool_call_id, tool_name, created_at in trace_rows:
                call_id = str(tool_call_id or "")
                if not call_id:
                    continue
                tool_states[call_id] = {
                    "toolCallId": call_id,
                    "toolName": str(tool_name or ""),
                    "state": state_map.get(str(event_type or ""), str(event_type or "")),
                    "updatedAt": str(created_at or ""),
                }
            tools = sorted(
                tool_states.values(), key=lambda item: item["updatedAt"], reverse=True
            )[:24]
            timestamps = [
                str(item.get("completedAt") or item.get("createdAt") or "")
                for item in events
            ] + [str(item.get("updatedAt") or "") for item in tools]
            return {
                "sessionId": session_id,
                "runId": selected_run_id,
                "counts": counts,
                "events": events,
                "tools": tools,
                "updatedAt": max((stamp for stamp in timestamps if stamp), default=""),
            }
    except sqlite3.OperationalError as exc:
        # Older/empty databases may not have the inspector tables yet.
        if "no such table" not in str(exc).lower():
            logger.exception("Failed to inspect Workbench inbox for %s", session_id)
        return empty
    except Exception:
        logger.exception("Failed to inspect Workbench inbox for %s", session_id)
        return empty


def read_workbench_guidance_records(db_path: str) -> list[dict[str, Any]]:
    """Return guidance rows carrying enough metadata to repair the transcript."""
    from cyrene.workbench.chat.chat_attachment_service import public_chat_attachment

    if not db_path:
        return []
    path = Path(db_path).expanduser().resolve()
    if not path.exists():
        return []
    try:
        with closing(_pooled_connect(str(path), busy_timeout_ms=5000)) as conn:
            rows = conn.execute(
                """
                SELECT session_id, event_id, run_id, payload_json, created_at
                FROM workbench_agent_inbox
                WHERE event_type='guidance'
                  AND payload_json LIKE '%public_message_id%'
                ORDER BY created_at
                """
            ).fetchall()
        records: list[dict[str, Any]] = []
        for session_id, event_id, run_id, payload_json, created_at in rows:
            payload = inbox_payload(payload_json)
            message_id = str(payload.get("public_message_id") or "").strip()
            text = str(payload.get("text") or "").strip()
            if not message_id or not (text or payload.get("attachments") or payload.get("viewer_selections")):
                continue
            record = {
                "sessionId": str(session_id or ""),
                "eventId": str(event_id or ""),
                "runId": str(run_id or ""),
                "messageId": message_id,
                "clientRequestId": str(payload.get("client_request_id") or ""),
                "content": text,
                "agentOriginated": payload.get("agent_originated") is True,
                "originSessionId": str(payload.get("origin_session_id") or ""),
                "agentMessageKind": str(payload.get("agent_message_kind") or ""),
                "attachments": [
                    public_chat_attachment(item) for item in payload.get("attachments", [])
                ],
                "createdAt": str(payload.get("public_created_at") or created_at or ""),
            }
            if payload.get("public_viewer_selections"):
                record["viewerSelections"] = list(payload["public_viewer_selections"])
            records.append(record)
        return records
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            logger.exception("Failed to read Workbench guidance records")
        return []
    except Exception:
        logger.exception("Failed to read Workbench guidance records")
        return []


_workbench_agent_inbox: ContextVar[WorkbenchAgentInbox | None] = ContextVar(
    "_workbench_agent_inbox", default=None
)


def current_workbench_inbox() -> WorkbenchAgentInbox | None:
    return _workbench_agent_inbox.get()


__all__ = [
    "GuidanceAdmissionClosed",
    "WorkbenchAgentInbox",
    "WorkbenchGuidanceChannel",
    "_workbench_agent_inbox",
    "current_workbench_inbox",
    "read_workbench_guidance_records",
    "read_workbench_inbox_snapshot",
]
