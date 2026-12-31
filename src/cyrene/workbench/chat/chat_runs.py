"""Process-level registry of in-flight Workbench *conversation* runs.

The normal Workbench chat path used to run the agent **inside** the HTTP
streaming request (``asyncio.create_task(_run())`` whose ``finally`` called
``task.cancel()``). The moment the client disconnected — a network blip, the
laptop sleeping, a closed tab, a server restart — the generator's ``finally``
fired and cancelled the agent before it could persist its reply. The exchange
was lost, while tool side effects (written files, etc.) were half-applied.

This module decouples the run from the request through a process-owned
background ``asyncio.Task`` registry scoped to the conversation path:

* The agent runs as a **background task owned by the registry**, not the
  request. When the HTTP request ends, the task is *not* cancelled.
* The run **always finalizes** (persists the assistant reply to SQLite) when the agent completes, whether or not a client
  is still attached.
* Each run keeps an **append-only event log / ring buffer** so a reconnecting
  client can replay the events it missed while disconnected (``ack`` /
  ``intermediate_message`` / ``reasoning_*`` / ``reply_start`` /
  ``reply_delta`` / ``reply_done`` / ``run_finalizing`` / ``awaiting_user`` /
  ``saved`` / ``error``) and then join the live stream.

The Agent ContextTree is the durable model-run checkpoint. The transport replay
buffer is additionally projected to SQLite, while the public result is written
to the Workbench chat document. Run-scoped inbox events are also stored in
SQLite, so accepted guidance remains session-isolated and idempotent.
"""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from contextlib import closing
import json
import logging
import os
import sqlite3
import threading
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, Callable
from uuid import uuid4

from cyrene.localization import localized
from cyrene.model.status import model_status_message, register_model_status_persister
from cyrene.observability.trace import trace_span
from cyrene.platform.run_coordinator import RunCoordinator, RunLease, run_coordinator_for
from cyrene.platform.task_lifecycle import cancel_and_wait, wait_for_tasks
from cyrene.workbench.application.usage_events import (
    accepts_usage_event as _accepts_usage_event,
    publish_usage_event as _publish_usage_event,
)
from cyrene.workbench.chat.chat_application import (
    merge_chat_messages_chronologically,
    utc_now_iso,
)
from cyrene.workbench.chat.chat_repository import ChatRepository
from cyrene.workbench.chat.run_timeline import RunTimeline, SerializedEventDict as _SerializedEventDict, event_byte_size as _event_byte_size, serialize_event_json as _serialize_event_json
from cyrene.workbench.persistence.schema import REAL_SQLITE_CONNECT as _SCHEMA_REAL_SQLITE_CONNECT, connect as _schema_connect, sqlite_write_lock

logger = logging.getLogger(__name__)

# How long an attached stream waits for a change before re-checking whether the
# run has finished. Small enough that termination is snappy, large enough that an
# idle attached client is not a busy-loop.
_STREAM_POLL_SECONDS = 1.0
# Shared replay history is bounded by count and serialized size. A subscriber
# behind the retained cursor receives the authoritative timeline snapshot.
_MAX_BUFFER_EVENTS = 6000
_MAX_BUFFER_BYTES = 8 * 1024 * 1024
# Keep a finished run in the registry this long so a client that reconnects just
# after completion can still replay the terminal events (``saved`` etc.) before
# falling back to a transcript re-pull.
_RETENTION_SECONDS = 45.0
# On graceful shutdown, wait up to this long for in-flight runs to finalize
# before cancelling them (so a planned restart still persists replies).
_SHUTDOWN_GRACE_SECONDS = 20.0
_DURABLE_RETENTION_DAYS = 7
_MAX_RETAINED_RUNS_PER_CHAT = 50
_MAX_RETAINED_ERROR_RUNS_PER_CHAT = 20
_DELETE_CHUNK_SIZE = 500
_DURABLE_EVENT_BATCH_INTERVAL_SECONDS = 2.0
_DURABLE_EVENT_BATCH_MAX = 512
_DURABLE_EVENT_BUSY_TIMEOUT_SECONDS = 1.0
_LIVE_CHECKPOINT_BATCH_INTERVAL_SECONDS = 0.5
_COMPLETED_RUN_RETAINED_EVENTS = 16
_TERMINAL_COMPACT_TYPES = frozenset({"saved", "error", "interrupted", "awaiting_user"})
_LAST_ONLY_COMPACT_TYPES = frozenset({"plan", "plan_progress", "workspace_changes", "reply_done", "message.completed"})
DURABLE_EVENT_PREFIX = b"CYE1"
_COMPRESS_EVENT_MIN_BYTES = 512
_BATCHABLE_DURABLE_EVENT_TYPES = frozenset({
    "reasoning_start",
    "reasoning_delta",
    "reasoning_done",
    "reasoning.started",
    "reasoning.delta",
    "reasoning.completed",
    "reply_start",
    "reply_delta",
    "message.started",
    "message.delta",
    "tool.started",
    "tool.updated",
    "tool.completed",
    "tool_call_started",
    "tool_call_progress",
    "tool_call_finished",
    "tool_call_result",
    "permission.reviewed",
    "usage.updated",
    "artifact.created",
    "artifact.updated",
    "chat_timing",
    "llm_call",
    "session.updated",
    "run.started",
    "guidance_applied",
    "answer.accepted",
})

_LIVE_CHECKPOINT_FLUSH_EVENTS = frozenset({
    "reply_done",
    "message.completed",
    "intermediate_message",
    "run_finalizing",
    "saved",
    "error",
    "run.failed",
    "interrupted",
    "run.cancelled",
    "awaiting_user",
})

# Event types that suppress the synthesized reply (the agent already streamed a
# real reply). Mirrors the legacy generator's ``startswith("reply_")`` check.
_REPLY_EVENT_PREFIX = "reply_"

# A runner is the per-send coroutine supplied by the route layer. It runs the
# agent, finalizes, and publishes terminal events via ``run.publish``.
Runner = Callable[["ChatRun"], Awaitable[None]]
Settler = Callable[["ChatRun"], Awaitable[None]]


def _ndjson_line(payload: dict[str, Any]) -> str:
    return _serialize_event_json(payload) + "\n"


def _attach_run_storage(store: ChatRunEventStore | None, db_path: str, run: ChatRun) -> None:
    if store is not None:
        try:
            store.create(run)
            run._event_store = store
        except Exception:
            logger.exception("Failed to attach durable event log for run %s; continuing with in-memory replay", run.run_id)
    if db_path:
        run.inbox.configure_storage(db_path)


_DUPLEX_OBSERVED_EVENTS = frozenset({
    "reply_start",
    "reply_delta",
    "reply_done",
    "saved",
    "error",
    "interrupted",
    "awaiting_user",
    "guidance_applied",
    "tool.started",
    "tool_call_started",
    "tool.completed",
    "tool_call_finished",
    "tool_call_result",
})


def _extract_duplex_tool_name(event: dict[str, Any]) -> str:
    for key in ("tool", "tool_name", "toolName", "name"):
        val = event.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            nested = val.get("name") or val.get("tool")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    payload = event.get("payload")
    if isinstance(payload, dict):
        for key in ("tool", "tool_name", "toolName", "name"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _notify_duplex_stream_observer(
    chat_id: str,
    run_id: str,
    event_type: str,
    event: dict[str, Any],
) -> None:
    """Mirror personal assistant stream, tool, and guidance events into cyrene_duplex."""
    if chat_id != "assistant_global":
        return
    try:
        from cyrene.core.plugin import application_plugin_service

        duplex = application_plugin_service("duplex")
        if duplex is None:
            return
        if event_type == "reply_start":
            source_id = str(event.get("sourceId") or f"utt_{run_id}")
            duplex.on_main_stream_started(chat_id, utterance_id=source_id, run_id=run_id)
        elif event_type == "reply_delta":
            delta = str(event.get("delta") or event.get("content") or "")
            if delta:
                duplex.on_main_stream_delta(
                    chat_id,
                    delta,
                    utterance_id=str(event.get("sourceId") or f"utt_{run_id}"),
                    run_id=run_id,
                )
        elif event_type in {"tool.started", "tool_call_started"}:
            hook = getattr(duplex, "on_main_tool_started", None)
            if callable(hook):
                hook(chat_id, _extract_duplex_tool_name(event), run_id=run_id)
        elif event_type in {"tool.completed", "tool_call_finished", "tool_call_result"}:
            hook = getattr(duplex, "on_main_tool_finished", None)
            if callable(hook):
                hook(chat_id, _extract_duplex_tool_name(event), run_id=run_id)
        elif event_type == "guidance_applied":
            hook = getattr(duplex, "on_guidance_applied", None)
            if callable(hook):
                hook(chat_id, run_id=run_id)
        elif event_type in {"reply_done", "saved", "error", "interrupted", "awaiting_user"}:
            final_text = ""
            if event_type == "reply_done":
                final_text = str(event.get("response") or event.get("content") or "")
            elif event_type == "saved":
                messages = event.get("assistantMessages")
                if isinstance(messages, list):
                    final_text = "\n".join(
                        str(item.get("content") or "").strip()
                        for item in messages
                        if isinstance(item, dict)
                        and item.get("role") == "assistant"
                        and str(item.get("content") or "").strip()
                        and not item.get("activityCard")
                    )
            is_terminal = event_type in {"saved", "error", "interrupted", "awaiting_user"}
            # Tool-only LLM responses emit reply_done with empty content and without intermediate=True;
            # never let a mid-run reply_done tear down run-level work/side-conversation state.
            is_intermediate = event_type == "reply_done" and (
                bool(event.get("intermediate")) or not final_text.strip()
            )
            is_cancelled = event_type in {"error", "interrupted"}
            try:
                duplex.on_main_stream_finished(
                    chat_id,
                    run_id=run_id,
                    final_text=final_text,
                    intermediate=is_intermediate,
                    run_terminal=is_terminal,
                    cancelled=is_cancelled,
                )
            except TypeError:
                duplex.on_main_stream_finished(chat_id, run_id=run_id, final_text=final_text)
    except Exception:
        logger.debug("Duplex stream observer skipped for %s", chat_id, exc_info=True)


_LLM_CALL_HEAVY_REPLAY_FIELDS = frozenset({"messages", "tools", "context_trace"})


def _replay_event_payload(event: dict[str, Any], event_type: str) -> dict[str, Any]:
    if event_type != "llm_call" or not any(k in event for k in _LLM_CALL_HEAVY_REPLAY_FIELDS):
        return event
    return {k: v for k, v in event.items() if k not in _LLM_CALL_HEAVY_REPLAY_FIELDS}


def _encode_durable_event(event: dict[str, Any]) -> str | memoryview:
    """Encode one event without changing its cursor or replay payload."""
    text = _serialize_event_json(event)
    if len(text) < _COMPRESS_EVENT_MIN_BYTES and text.isascii():
        return text
    raw = text.encode("utf-8")
    if len(raw) < _COMPRESS_EVENT_MIN_BYTES:
        return text
    compressed = zlib.compress(raw, level=1)
    if len(compressed) + len(DURABLE_EVENT_PREFIX) >= len(raw):
        return text
    return sqlite3.Binary(DURABLE_EVENT_PREFIX + compressed)


def _decode_durable_event_with_size(value: Any) -> tuple[dict[str, Any], int]:
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        if value.startswith(DURABLE_EVENT_PREFIX):
            value = zlib.decompress(value[len(DURABLE_EVENT_PREFIX):])
        byte_size = len(value) + 1
        text = value.decode("utf-8")
    else:
        text = str(value)
        byte_size = (len(text) if text.isascii() else len(text.encode("utf-8"))) + 1
    decoded = json.loads(text)
    if not isinstance(decoded, dict):
        raise ValueError("durable chat event must be a JSON object")
    return decoded, byte_size


def _decode_durable_event(value: Any) -> dict[str, Any]:
    return _decode_durable_event_with_size(value)[0]


def _trim_durable_events(
    conn: sqlite3.Connection,
    run_id: str,
    last_seq: int,
    *,
    keep: int | None = None,
) -> None:
    """Match the live ring buffer: retain ack plus the newest events."""
    limit = _MAX_BUFFER_EVENTS if keep is None else max(2, int(keep))
    cutoff = int(last_seq) - (limit - 1)
    if cutoff < 2:
        return
    rows = conn.execute(
        "SELECT seq, event_json FROM workbench_chat_run_events WHERE run_id = ? AND seq <= ? ORDER BY seq",
        (str(run_id), cutoff),
    ).fetchall()
    if any(int(row["seq"]) > 1 for row in rows):
        baseline = RunTimeline(str(run_id))
        ack: dict[str, Any] | None = None
        for row in rows:
            item = _decode_durable_event(row["event_json"])
            if int(row["seq"]) == 1:
                ack = item
            patch = item.get("timeline")
            if isinstance(patch, dict) and patch.get("version") in {1, 2}:
                baseline.ingest(patch)
            else:
                baseline.apply(item)
        if ack is not None:
            ack = {**ack, "timeline": baseline.snapshot()}
            conn.execute(
                "UPDATE workbench_chat_run_events SET event_json = ? WHERE run_id = ? AND seq = 1",
                (_encode_durable_event(ack), str(run_id)),
            )
    conn.execute(
        "UPDATE workbench_chat_runs SET replay_base_seq = MAX(replay_base_seq, ?) WHERE run_id = ?",
        (cutoff, str(run_id)),
    )
    conn.execute(
        """
        DELETE FROM workbench_chat_run_events
        WHERE run_id = ? AND seq > 1 AND seq <= ?
        """,
        (str(run_id), cutoff),
    )


_EVENT_STORE_SCHEMA_LOCK = threading.Lock()
_EVENT_STORE_SCHEMA_READY: dict[str, tuple[int, int]] = {}


def _stat_file_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _compact_finalized_run_events(conn: sqlite3.Connection, run: "ChatRun", now_iso: str) -> None:
    """Collapse completed-run streaming deltas into ack snapshot + tail markers."""
    if run.seq <= _COMPLETED_RUN_RETAINED_EVENTS or not run.events:
        return
    noop_patch = {
        "version": 2,
        "runId": run.run_id,
        "revision": run.timeline.revision,
        "status": run.timeline.status,
        "messages": [],
        "removedMessageIds": [],
    }
    last_by_type: dict[str, dict[str, Any]] = {}
    terminal: list[dict[str, Any]] = []
    for event in run.events[1:]:
        etype = str(event.get("type") or "")
        if etype in _TERMINAL_COMPACT_TYPES:
            terminal.append(event)
        elif etype in _LAST_ONLY_COMPACT_TYPES:
            last_by_type[etype] = event
    kept = sorted(
        {int(ev.get("_seq") or 0): ev for ev in (*last_by_type.values(), *terminal)}.values(),
        key=lambda ev: int(ev.get("_seq") or 0),
    )
    ack = {**run.events[0], "timeline": run.timeline.snapshot()}
    conn.execute("DELETE FROM workbench_chat_run_events WHERE run_id = ? AND seq > 1", (run.run_id,))
    conn.execute(
        "INSERT OR REPLACE INTO workbench_chat_run_events(run_id, seq, event_json, created_at) VALUES (?, 1, ?, ?)",
        (run.run_id, _encode_durable_event(ack), now_iso),
    )
    if kept:
        conn.executemany(
            "INSERT OR REPLACE INTO workbench_chat_run_events(run_id, seq, event_json, created_at) VALUES (?, ?, ?, ?)",
            [(run.run_id, int(ev.get("_seq") or 0), _encode_durable_event({**ev, "timeline": noop_patch}), now_iso) for ev in kept],
        )
    conn.execute(
        "UPDATE workbench_chat_runs SET replay_base_seq = MAX(replay_base_seq, ?) WHERE run_id = ?",
        (int(run.seq), run.run_id),
    )


def _delete_run_ids(conn: sqlite3.Connection, run_ids: list[str]) -> None:
    for i in range(0, len(run_ids), _DELETE_CHUNK_SIZE):
        batch = [(rid,) for rid in run_ids[i : i + _DELETE_CHUNK_SIZE]]
        conn.executemany("DELETE FROM workbench_chat_run_events WHERE run_id = ?", batch)
        conn.executemany("DELETE FROM workbench_chat_runs WHERE run_id = ?", batch)


def _prune_excess_chat_runs(conn: sqlite3.Connection, chat_id: str, *, status: str | None = None, keep: int) -> None:
    sql = "SELECT run_id FROM workbench_chat_runs WHERE chat_id = ? AND completed_at != ''"
    params: list[Any] = [chat_id]
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY created_at DESC LIMIT -1 OFFSET ?"
    params.append(keep)
    stale = [str(r["run_id"]) for r in conn.execute(sql, params).fetchall()]
    if stale:
        _delete_run_ids(conn, stale)


class ChatRunEventStore:
    """SQLite-backed run metadata and cursor-addressable event history."""

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path or "")
        self._resolved_path = (
            str(Path(self.db_path).expanduser().resolve()) if self.db_path else ""
        )
        self._lock = sqlite_write_lock(self.db_path) if self.db_path else threading.RLock()
        self._replay_base_seq: dict[str, int] = {}
        if self.db_path:
            self._initialize()

    def close(self) -> None:
        with self._lock:
            self._replay_base_seq.clear()

    def _connect(self) -> Any:
        # Run events are a replay projection, not part of the Agent result.
        # Keep lock waits bounded so an unrelated runtime writer cannot stall
        # an otherwise completed conversation. Failed batches remain queued in
        # memory and are retried at the next flush/finalize boundary.
        conn = _schema_connect(
            self.db_path,
            busy_timeout_ms=int(_DURABLE_EVENT_BUSY_TIMEOUT_SECONDS * 1000),
        )
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        identity = _stat_file_identity(self._resolved_path) if self._resolved_path else None
        if (
            identity is not None
            and sqlite3.connect is _SCHEMA_REAL_SQLITE_CONNECT
            and _EVENT_STORE_SCHEMA_READY.get(self._resolved_path) == identity
        ):
            return
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workbench_chat_runs (
                    run_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT '',
                    termination_reason TEXT NOT NULL DEFAULT '',
                    outcome_kind TEXT NOT NULL DEFAULT '',
                    last_seq INTEGER NOT NULL DEFAULT 0,
                    replay_base_seq INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_workbench_chat_runs_chat
                    ON workbench_chat_runs(chat_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_workbench_chat_runs_completed
                    ON workbench_chat_runs(completed_at) WHERE completed_at != '';
                CREATE TABLE IF NOT EXISTS workbench_chat_run_events (
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, seq),
                    FOREIGN KEY(run_id) REFERENCES workbench_chat_runs(run_id)
                        ON DELETE CASCADE
                );
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(workbench_chat_runs)")}
            if "replay_base_seq" not in columns:
                conn.execute("ALTER TABLE workbench_chat_runs ADD COLUMN replay_base_seq INTEGER NOT NULL DEFAULT 1")
            cutoff = (datetime.now(timezone.utc) - timedelta(days=_DURABLE_RETENTION_DAYS)).isoformat()
            expired = [str(row["run_id"]) for row in conn.execute(
                "SELECT run_id FROM workbench_chat_runs WHERE completed_at != '' AND completed_at < ?",
                (cutoff,),
            ).fetchall()]
            if expired:
                _delete_run_ids(conn, expired)
            for row in conn.execute(
                "SELECT chat_id FROM workbench_chat_runs WHERE completed_at != '' GROUP BY chat_id HAVING COUNT(*) > ?",
                (_MAX_RETAINED_ERROR_RUNS_PER_CHAT,),
            ).fetchall():
                cid = str(row["chat_id"])
                _prune_excess_chat_runs(conn, cid, status="error", keep=_MAX_RETAINED_ERROR_RUNS_PER_CHAT)
                _prune_excess_chat_runs(conn, cid, keep=_MAX_RETAINED_RUNS_PER_CHAT)
            for row in conn.execute(
                "SELECT run_id, last_seq FROM workbench_chat_runs WHERE completed_at = '' AND (last_seq - replay_base_seq) >= ?",
                (_MAX_BUFFER_EVENTS,),
            ).fetchall():
                _trim_durable_events(conn, str(row["run_id"]), int(row["last_seq"]))
            for row in conn.execute(
                "SELECT run_id, last_seq FROM workbench_chat_runs WHERE completed_at != '' AND (last_seq - replay_base_seq) >= ? LIMIT 200",
                (_COMPLETED_RUN_RETAINED_EVENTS,),
            ).fetchall():
                _trim_durable_events(conn, str(row["run_id"]), int(row["last_seq"]), keep=_COMPLETED_RUN_RETAINED_EVENTS)
        fresh_identity = _stat_file_identity(self._resolved_path) if self._resolved_path else None
        if fresh_identity is not None:
            with _EVENT_STORE_SCHEMA_LOCK:
                if len(_EVENT_STORE_SCHEMA_READY) >= 256:
                    _EVENT_STORE_SCHEMA_READY.clear()
                _EVENT_STORE_SCHEMA_READY[self._resolved_path] = fresh_identity

    def create(self, run: "ChatRun") -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO workbench_chat_runs(
                    run_id, chat_id, status, created_at, last_seq
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.chat_id,
                    run.status,
                    run.created_at,
                    run.seq,
                ),
            )
            for event in run.events:
                self._append_locked(conn, run.run_id, event)
            if len(self._replay_base_seq) >= 256:
                self._replay_base_seq.clear()
            self._replay_base_seq[str(run.run_id)] = 1

    def append(self, run_id: str, event: dict[str, Any]) -> None:
        self.append_many(run_id, [event])

    def append_many(
        self,
        run_id: str,
        events: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    ) -> None:
        """Persist a cursor-preserving event batch in one transaction."""
        if not events:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        rid = str(run_id)
        prepared = [
            (rid, int(event.get("_seq") or 0), _encode_durable_event(event), now_iso)
            for event in events
        ]
        with self._lock, closing(self._connect()) as conn, conn:
            base_seq = self._replay_base_seq.get(rid)
            if base_seq is None:
                base = conn.execute(
                    "SELECT replay_base_seq FROM workbench_chat_runs WHERE run_id = ?",
                    (rid,),
                ).fetchone()
                base_seq = int(base[0]) if base else 1
                self._replay_base_seq[rid] = base_seq
            rows = [row for row in prepared if row[1] > base_seq]
            if not rows:
                return
            conn.executemany(
                """
                INSERT OR REPLACE INTO workbench_chat_run_events(
                    run_id, seq, event_json, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                rows,
            )
            last_seq = max(row[1] for row in rows)
            conn.execute(
                """
                UPDATE workbench_chat_runs
                SET last_seq = CASE WHEN last_seq < ? THEN ? ELSE last_seq END
                WHERE run_id = ?
                """,
                (last_seq, last_seq, rid),
            )
            hysteresis = 1024 if _MAX_BUFFER_EVENTS > 64 else 0
            if last_seq >= _MAX_BUFFER_EVENTS and (last_seq - base_seq) >= (_MAX_BUFFER_EVENTS + hysteresis):
                _trim_durable_events(conn, rid, last_seq)
                self._replay_base_seq[rid] = max(base_seq, int(last_seq) - (_MAX_BUFFER_EVENTS - 1))

    @staticmethod
    def _append_locked(
        conn: sqlite3.Connection,
        run_id: str,
        event: dict[str, Any],
    ) -> None:
        seq = int(event.get("_seq") or 0)
        conn.execute(
            """
            INSERT OR REPLACE INTO workbench_chat_run_events(
                run_id, seq, event_json, created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (
                str(run_id),
                seq,
                _encode_durable_event(event),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.execute(
            """
            UPDATE workbench_chat_runs
            SET last_seq = CASE WHEN last_seq < ? THEN ? ELSE last_seq END
            WHERE run_id = ?
            """,
            (seq, seq, str(run_id)),
        )
        _trim_durable_events(conn, str(run_id), seq)

    def finalize(self, run: "ChatRun") -> None:
        outcome = run.outcome if isinstance(run.outcome, dict) else {}
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE workbench_chat_runs
                SET status = ?, completed_at = ?, termination_reason = ?,
                    outcome_kind = ?, last_seq = ?
                WHERE run_id = ?
                """,
                (
                    run.status,
                    now_iso,
                    run.termination_reason,
                    str(outcome.get("kind") or ""),
                    run.seq,
                    run.run_id,
                ),
            )
            _compact_finalized_run_events(conn, run, now_iso)
            self._replay_base_seq.pop(str(run.run_id), None)
            if run.status == "error":
                _prune_excess_chat_runs(
                    conn, run.chat_id, status="error", keep=_MAX_RETAINED_ERROR_RUNS_PER_CHAT
                )

    def delete_chat(self, chat_id: str) -> None:
        """Remove durable replay state after its owning chat is deleted."""
        with self._lock, closing(self._connect()) as conn, conn:
            run_ids = [
                str(row["run_id"])
                for row in conn.execute(
                    "SELECT run_id FROM workbench_chat_runs WHERE chat_id = ?",
                    (str(chat_id),),
                ).fetchall()
            ]
            if run_ids:
                _delete_run_ids(conn, run_ids)
            else:
                conn.execute("DELETE FROM workbench_chat_runs WHERE chat_id = ?", (str(chat_id),))

    def recover_interrupted(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT run_id, last_seq FROM workbench_chat_runs
                WHERE completed_at = ''
                """
            ).fetchall()
            for row in rows:
                event = {
                    "_seq": int(row["last_seq"]) + 1,
                    "runId": str(row["run_id"]),
                    "type": "error",
                    "code": "process_restarted",
                    "message": localized(
                        "The Cyrene process restarted before this run completed.",
                        "Cyrene 进程在本次运行完成前已重启。",
                    ),
                }
                self._append_locked(conn, str(row["run_id"]), event)
                conn.execute(
                    """
                    UPDATE workbench_chat_runs
                    SET status = 'error', completed_at = ?,
                        termination_reason = 'process_restarted',
                        outcome_kind = 'error'
                    WHERE run_id = ?
                    """,
                    (now, str(row["run_id"])),
                )
            return len(rows)

    def load_by_run_id(self, run_id: str) -> "ChatRun | None":
        return self._load("run_id = ?", (str(run_id),))

    def load_latest_for_chat(self, chat_id: str) -> "ChatRun | None":
        return self._load(
            "chat_id = ?",
            (str(chat_id),),
            order_by="created_at DESC",
        )

    def _load(
        self,
        where: str,
        args: tuple[Any, ...],
        *,
        order_by: str = "created_at DESC",
    ) -> "ChatRun | None":
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"""
                SELECT run_id, chat_id, status, created_at, completed_at,
                       termination_reason, outcome_kind, last_seq
                FROM workbench_chat_runs
                WHERE {where}
                ORDER BY {order_by}
                LIMIT 1
                """,
                args,
            ).fetchone()
            if row is None:
                return None
            event_rows = conn.execute(
                """
                SELECT event_json, seq FROM workbench_chat_run_events
                WHERE run_id = ? ORDER BY seq
                """,
                (str(row["run_id"]),),
            ).fetchall()
        events = []
        event_sizes = []
        for event_row in event_rows:
            try:
                event, byte_size = _decode_durable_event_with_size(event_row["event_json"])
            except Exception:
                logger.warning(
                    "Corrupt durable event row dropped (run=%s, row=%s)",
                    str(row["run_id"]), event_row["seq"],
                    exc_info=True,
                )
                continue
            if isinstance(event, dict):
                events.append(event)
                event_sizes.append(byte_size)
        return ChatRun.restore(
            run_id=str(row["run_id"]),
            chat_id=str(row["chat_id"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            termination_reason=str(row["termination_reason"]),
            outcome_kind=str(row["outcome_kind"]),
            last_seq=int(row["last_seq"]),
            events=events,
            event_sizes=event_sizes,
            completed=bool(row["completed_at"]),
        )


_GLOBAL_SUBAGENT_EVENTS = frozenset({"subagent_update", "agent_comm"})


class ChatRun:
    """One in-flight conversation exchange and its replayable event buffer."""

    def __init__(
        self,
        chat_id: str,
        ack_event: dict[str, Any],
        *,
        max_buffer: int = _MAX_BUFFER_EVENTS,
        db_path: str = "",
        persist_live_message: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        from cyrene.workbench.application.inbox import (
            WorkbenchAgentInbox,
            WorkbenchGuidanceChannel,
        )

        ack = dict(ack_event)
        self._timing_enabled = bool(ack.pop("_timingEnabled", False))
        self._latency_started_monotonic = float(
            ack.pop("_latencyStartedMonotonic", time.monotonic())
        )
        self._first_delta_timed = False
        self._first_delta_seen = False
        self._first_delta_listeners: list[Callable[[], Any]] = []
        self.chat_id = str(chat_id)
        self.run_id = f"run_{uuid4().hex}"
        self.created_at = datetime.now(timezone.utc).isoformat()
        self._event_store: ChatRunEventStore | None = None
        self._event_store_pending: list[dict[str, Any]] = []
        self._event_store_flush_lock = asyncio.Lock()
        self._event_store_flush_wake = asyncio.Event()
        self._event_store_flush_task: asyncio.Task[None] | None = None
        self._publish_lock = asyncio.Lock()
        self._persist_live_message = persist_live_message
        self._live_checkpoint_pending: dict[str, dict[str, Any]] = {}
        self._live_checkpoint_lock = asyncio.Lock()
        self._live_checkpoint_wake = asyncio.Event()
        self._live_checkpoint_task: asyncio.Task[None] | None = None
        self._persisted_timeline_removals: set[str] = set()
        self.inbox = WorkbenchAgentInbox(
            self.chat_id, db_path=db_path, run_id=self.run_id
        )
        self.guidance_channel = WorkbenchGuidanceChannel(self.inbox)
        self.max_buffer = max(2, int(max_buffer))
        self.seq = 1
        # Event 1 is always the ack so a fresh attach (cursor 0) replays the
        # whole exchange from the top.
        self.timeline = RunTimeline(self.run_id)
        self.timeline.bind_user_turn(ack)
        ack_record = _SerializedEventDict(
            {"_seq": 1, "runId": self.run_id, **ack, "timeline": self.timeline.snapshot()}
        )
        self.events: list[dict[str, Any]] = [ack_record]
        self.subscribers: set[asyncio.Event] = set()
        self.done = asyncio.Event()
        self.ready = asyncio.Event()
        self.task: asyncio.Task[Any] | None = None
        self.saw_reply_events = False
        self.saw_reply_start = False
        self.saw_reply_done = False
        self.latest_plan: dict[str, Any] | None = None
        raw_ack = _serialize_event_json(ack_record)
        self._event_sizes = [
            (len(raw_ack) + 1) if raw_ack.isascii() else (len(raw_ack.encode("utf-8")) + 1)
        ]
        self._buffer_bytes = self._event_sizes[0]
        self.status = "running"
        self.termination_reason = ""
        # Result for non-streaming callers, set by the runner:
        #   {"kind": "reply", "payload": {...}}    — assistant reply persisted
        #   {"kind": "awaiting", "pending": {...}} — paused for an answer
        #   {"kind": "error", "exc": Exception}    — run failed
        self.outcome: dict[str, Any] | None = None
        self.settler: Settler | None = None

    @classmethod
    def restore(
        cls,
        *,
        run_id: str,
        chat_id: str,
        status: str,
        created_at: str,
        termination_reason: str,
        outcome_kind: str,
        last_seq: int,
        events: list[dict[str, Any]],
        completed: bool,
        event_sizes: list[int] | None = None,
    ) -> "ChatRun":
        """Rehydrate a completed/crash-recovered run without creating an inbox."""
        run = cls.__new__(cls)
        run.chat_id = str(chat_id)
        run.run_id = str(run_id)
        run.created_at = str(created_at)
        run._event_store = None
        run._event_store_pending = []
        run._event_store_flush_lock = asyncio.Lock()
        run._event_store_flush_wake = asyncio.Event()
        run._event_store_flush_task = None
        run._publish_lock = asyncio.Lock()
        run._persist_live_message = None
        run._live_checkpoint_pending = {}
        run._live_checkpoint_lock = asyncio.Lock()
        run._live_checkpoint_wake = asyncio.Event()
        run._live_checkpoint_task = None
        run._persisted_timeline_removals = set()
        run.inbox = None
        run.guidance_channel = None
        run.max_buffer = max(_MAX_BUFFER_EVENTS, len(events))
        run.seq = int(last_seq)
        run.events = list(events)
        run._event_sizes = (
            list(event_sizes)
            if event_sizes is not None and len(event_sizes) == len(events)
            else [len(_ndjson_line(event).encode("utf-8")) for event in events]
        )
        run._buffer_bytes = sum(run._event_sizes)
        run.subscribers = set()
        run.done = asyncio.Event()
        run.ready = asyncio.Event()
        run.ready.set()
        if completed:
            run.done.set()
        run.task = None
        run.saw_reply_events = any(
            str(event.get("type") or "").startswith(_REPLY_EVENT_PREFIX)
            for event in events
        )
        run.saw_reply_start = any(str(event.get("type") or "") == "reply_start" for event in events)
        run.saw_reply_done = any(str(event.get("type") or "") == "reply_done" for event in events)
        run.latest_plan = None
        for event in events:
            if str(event.get("type") or "") in {"plan", "plan_progress"}:
                p = event.get("payload") if isinstance(event.get("payload"), dict) else event
                cand = p.get("plan") if isinstance(p, dict) else None
                if isinstance(cand, dict):
                    run.latest_plan = cand
        run.timeline = RunTimeline(run.run_id)
        for event in events:
            if event.get("type") == "ack":
                run.timeline.bind_user_turn(event)
            patch = event.get("timeline")
            if isinstance(patch, dict) and patch.get("version") in {1, 2}:
                run.timeline.ingest(patch)
            else:
                run.timeline.apply(event)
        run.timeline.counter = max((int(message.get("timelineOrder") or 0)
                                    for message in run.timeline.records.values()), default=0)
        run.status = str(status)
        run.termination_reason = str(termination_reason)
        run.outcome = {"kind": str(outcome_kind)} if outcome_kind else None
        run.settler = None
        run._latency_started_monotonic = time.monotonic()
        run._timing_enabled = False
        run._first_delta_timed = True
        run._first_delta_seen = True
        run._first_delta_listeners = []
        return run

    def add_first_delta_listener(self, callback: Callable[[], Any]) -> None:
        """Invoke ``callback`` once when the run emits its first visible or reasoning delta."""
        if self._first_delta_seen:
            try:
                callback()
            except Exception:
                logger.exception("first_delta listener failed for %s", self.run_id)
            return
        self._first_delta_listeners.append(callback)

    def _timing_event(self, stage: str, **attributes: Any) -> dict[str, Any]:
        return {
            "type": "chat_timing",
            "stage": str(stage),
            "source": "server",
            "serverElapsedMs": round(
                max(0.0, time.monotonic() - self._latency_started_monotonic) * 1000,
                3,
            ),
            "clientRequestId": str(
                (self.events[0] if self.events else {}).get("clientRequestId") or ""
            ),
            **attributes,
        }

    async def mark_timing(self, stage: str, **attributes: Any) -> None:
        await self.publish(self._timing_event(stage, **attributes))

    async def configure_event_store(self, store: ChatRunEventStore) -> None:
        await asyncio.to_thread(store.create, self)
        # Attach only after the initial write succeeds. If setup fails, the
        # manager can continue with the in-memory replay buffer without later
        # publishes repeatedly hitting the unavailable projection.
        self._event_store = store

    def _schedule_event_store_flush(self, *, immediate: bool = False) -> None:
        task = self._event_store_flush_task
        if task is not None and not task.done():
            if immediate:
                self._event_store_flush_wake.set()
            return
        self._event_store_flush_wake.clear()
        delay = 0.0 if immediate else _DURABLE_EVENT_BATCH_INTERVAL_SECONDS
        task = asyncio.create_task(self._flush_event_store_after_delay(delay))
        self._event_store_flush_task = task

        def _settled(done: asyncio.Task[None]) -> None:
            if self._event_store_flush_task is done:
                self._event_store_flush_task = None
            try:
                done.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception(
                    "Failed to batch durable chat events for run %s",
                    self.run_id,
                )

        task.add_done_callback(_settled)

    async def _flush_event_store_after_delay(self, delay: float) -> None:
        if delay > 0:
            try:
                await asyncio.wait_for(self._event_store_flush_wake.wait(), delay)
            except asyncio.TimeoutError:
                pass
        while True:
            self._event_store_flush_wake.clear()
            await self._flush_event_store_now()
            # A publish during the write belongs to the next batch. Never
            # cancel the writer: cancelling to_thread does not stop its work.
            if not self._event_store_pending:
                return

    async def _flush_event_store_now(self) -> None:
        store = self._event_store
        if store is None:
            self._event_store_pending.clear()
            return
        async with self._event_store_flush_lock:
            if not self._event_store_pending:
                return
            batch = self._event_store_pending
            self._event_store_pending = []
            try:
                await asyncio.to_thread(store.append_many, self.run_id, batch)
            except asyncio.CancelledError:
                # ``to_thread`` work may still commit after its awaiter is
                # cancelled. Re-queueing is safe because writes are idempotent
                # by (run_id, seq), and guarantees a terminal flush cannot race
                # past an in-flight batch.
                self._event_store_pending = [*batch, *self._event_store_pending]
                raise
            except Exception:
                # Preserve order for a later terminal flush/retry.
                self._event_store_pending = [*batch, *self._event_store_pending]
                raise

    async def flush_event_store(self) -> None:
        """Flush queued durable events before terminal/finalize boundaries."""
        scheduled = self._event_store_flush_task
        current = asyncio.current_task()
        if scheduled is not None and scheduled is not current and not scheduled.done():
            self._event_store_flush_wake.set()
            await asyncio.gather(asyncio.shield(scheduled), return_exceptions=True)
        if self._event_store_flush_task is scheduled:
            self._event_store_flush_task = None
        await self._flush_event_store_now()

    @staticmethod
    def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
        payload = event.get("payload")
        return payload if isinstance(payload, dict) else event

    @classmethod
    def _visible_reply_delta(cls, event: dict[str, Any]) -> str:
        event_type = str(event.get("type") or "")
        payload = cls._event_payload(event)
        if event_type in {"reply_delta", "message.delta"}:
            return str(
                payload.get("delta")
                if payload.get("delta") is not None
                else payload.get("text") or payload.get("content") or ""
            )
        return ""

    def visible_interrupted_messages(self) -> list[dict[str, Any]]:
        """Return non-empty partial assistant/activity timeline records when interrupted."""
        now = utc_now_iso()
        out: list[dict[str, Any]] = []
        for raw in self.timeline.messages():
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            role = str(item.get("role") or "")
            if role != "assistant":
                continue
            content = str(item.get("content") or "").strip()
            trace = item.get("trace") if isinstance(item.get("trace"), list) else []
            reasoning = str(item.get("reasoning") or "").strip()
            attachments = item.get("attachments") if isinstance(item.get("attachments"), list) else []
            if not content and not trace and not reasoning and not attachments and not item.get("assistantCard"):
                continue
            item["status"] = "cancelled"
            item["interrupted"] = True
            item.setdefault("runId", self.run_id)
            if not str(item.get("createdAt") or item.get("created_at") or "").strip():
                item["createdAt"] = now
            if item.get("reasoningActive"):
                item["reasoningActive"] = False
            out.append(item)
        return out

    def terminal_timeline_messages(
        self,
        activity_messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return the same identified records delivered to live clients."""

        return self.timeline.messages()

    def _schedule_live_checkpoint_drain(self) -> None:
        task = self._live_checkpoint_task
        if task is not None and not task.done():
            return
        self._live_checkpoint_wake.clear()
        task = asyncio.create_task(self._drain_live_checkpoints_after_delay())
        self._live_checkpoint_task = task

        def _settled(done: asyncio.Task[None]) -> None:
            if self._live_checkpoint_task is done:
                self._live_checkpoint_task = None
            try:
                done.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Live timeline checkpoint drain failed for %s", self.chat_id)

        task.add_done_callback(_settled)

    async def _drain_live_checkpoints_after_delay(self) -> None:
        try:
            await asyncio.wait_for(
                self._live_checkpoint_wake.wait(),
                _LIVE_CHECKPOINT_BATCH_INTERVAL_SECONDS,
            )
        except asyncio.TimeoutError:
            pass
        await self._drain_live_checkpoints()

    async def _drain_live_checkpoints(self) -> None:
        persister = self._persist_live_message
        if persister is None:
            self._live_checkpoint_pending.clear()
            return
        async with self._live_checkpoint_lock:
            while self._live_checkpoint_pending:
                batch = list(self._live_checkpoint_pending.values())
                self._live_checkpoint_pending.clear()

                def _persist_batch(records: list[dict[str, Any]] = batch) -> None:
                    for record in records:
                        try:
                            persister(self.chat_id, record)
                        except Exception:
                            if record.get("timelineRemoved") is True:
                                logger.exception("Failed to remove replaced reply for %s", self.chat_id)
                            else:
                                logger.exception("Failed to checkpoint timeline record for %s", self.chat_id)

                await asyncio.to_thread(_persist_batch)

    async def flush_live_checkpoints(self) -> None:
        """Wait for any coalesced background live checkpoints to finish."""
        self._live_checkpoint_wake.set()
        task = self._live_checkpoint_task
        current = asyncio.current_task()
        if task is not None and task is not current and not task.done():
            await asyncio.gather(asyncio.shield(task), return_exceptions=True)
        if self._live_checkpoint_pending:
            await self._drain_live_checkpoints()

    async def _publish_one(self, event: dict[str, Any]) -> bool:
        """Append one already-ordered event and fan it out to attached clients.

        Used both as the agent's ``_reply_stream_writer`` (so the agent's own
        ``reply_*`` / ``intermediate_message`` events are captured) and directly
        by the runner for terminal events. Event fanout is authoritative for
        the live exchange; durable replay and live checkpoints flush outside
        ``_publish_lock`` so SQLite contention cannot delay live delivery.
        """
        event_type = str(event.get("type") or "")
        if event_type in _DUPLEX_OBSERVED_EVENTS:
            _notify_duplex_stream_observer(self.chat_id, self.run_id, event_type, event)
        if _accepts_usage_event(event_type):
            try:
                await _publish_usage_event(event, session_id=self.chat_id)
            except Exception:
                logger.debug(
                    "Failed to publish Workbench usage event for %s",
                    self.chat_id,
                    exc_info=True,
                )
        if event_type in _GLOBAL_SUBAGENT_EVENTS:
            try:
                from cyrene.observability import debug

                await debug.publish_event(dict(event), session_id=self.chat_id)
            except Exception:
                logger.debug(
                    "Failed to publish Workbench subagent SSE event for %s",
                    self.chat_id,
                    exc_info=True,
                )
        self.seq += 1
        stored = _SerializedEventDict({"_seq": self.seq, "runId": self.run_id, **_replay_event_payload(event, event_type)})
        self.events.append(stored)
        size = _event_byte_size(stored, eager_serialize=bool(self.subscribers))
        self._event_sizes.append(size)
        self._buffer_bytes += size
        if self._event_store is not None:
            self._event_store_pending.append(stored)
            batchable = (
                event_type in _BATCHABLE_DURABLE_EVENT_TYPES
                or (event_type == "reply_done" and event.get("intermediate") is True)
            )
            flush_immediately = (
                not batchable
                or len(self._event_store_pending) >= _DURABLE_EVENT_BATCH_MAX
            )
            self._schedule_event_store_flush(immediate=flush_immediately)
        overflow = max(0, len(self.events) - self.max_buffer)
        removed_bytes = sum(self._event_sizes[1:1 + overflow])
        while self._buffer_bytes - removed_bytes > _MAX_BUFFER_BYTES and len(self.events) - overflow > 2:
            removed_bytes += self._event_sizes[1 + overflow]
            overflow += 1
        if overflow:
            del self.events[1:1 + overflow]
            del self._event_sizes[1:1 + overflow]
            self._buffer_bytes -= removed_bytes
        if event_type.startswith(_REPLY_EVENT_PREFIX):
            self.saw_reply_events = True
            if event_type == "reply_start":
                self.saw_reply_start = True
            elif event_type == "reply_done":
                self.saw_reply_done = True
        elif event_type in {"plan", "plan_progress"}:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else event
            candidate = payload.get("plan") if isinstance(payload, dict) else None
            if isinstance(candidate, dict):
                self.latest_plan = candidate
        for signal in self.subscribers:
            signal.set()

        needs_checkpoint_flush = False
        if self._persist_live_message is not None:
            patch = event.get("timeline")
            if isinstance(patch, dict):
                persisted_removals = self._persisted_timeline_removals
                queued_any = False
                for identity in patch.get("removedMessageIds") or ():
                    if identity in persisted_removals:
                        continue
                    persisted_removals.add(identity)
                    self._live_checkpoint_pending[f"__rm__:{identity}"] = {
                        "id": identity,
                        "timelineRemoved": True,
                    }
                    queued_any = True
                patch_messages = patch.get("messages")
                if patch_messages:
                    for message in patch_messages:
                        if message.get("status") == "running":
                            continue
                        mid = str(message.get("id") or "")
                        if mid:
                            self._live_checkpoint_pending[mid] = message
                            queued_any = True
                patch_updates = patch.get("updates")
                if patch_updates:
                    for update in patch_updates:
                        message = self.timeline.records.get(update["id"])
                        if message is None or message.get("status") == "running":
                            continue
                        mid = str(message.get("id") or "")
                        if mid:
                            self._live_checkpoint_pending[mid] = message
                            queued_any = True
                if queued_any or self._live_checkpoint_pending:
                    if (
                        event_type in _LIVE_CHECKPOINT_FLUSH_EVENTS
                        and not (
                            event_type == "reply_done"
                            and event.get("intermediate") is True
                        )
                    ):
                        needs_checkpoint_flush = True
                    else:
                        self._schedule_live_checkpoint_drain()
        return needs_checkpoint_flush

    async def publish(self, event: dict[str, Any]) -> None:
        """Project once, then deliver the same records to storage and clients."""

        value = dict(event)
        execution_run_id = str(value.get("executionRunId") or value.get("runId") or "")
        if execution_run_id:
            value["executionRunId"] = execution_run_id
        value["runId"] = self.run_id
        needs_checkpoint_flush = False
        first_delta_callbacks: list[Callable[[], Any]] = []
        async with self._publish_lock:
            if value.get("type") == "chat_timing" and "serverElapsedMs" not in value:
                value = self._timing_event(str(value.get("stage") or "unknown"),
                                          **{key: item for key, item in value.items()
                                             if key not in {"type", "stage", "source", "serverElapsedMs"}})
            is_first_delta = (
                self._visible_reply_delta(value)
                or bool(value.get("type") == "reasoning_delta" and value.get("delta"))
            )
            if not self._first_delta_seen and is_first_delta:
                self._first_delta_seen = True
                if self._first_delta_listeners:
                    first_delta_callbacks = list(self._first_delta_listeners)
                    self._first_delta_listeners.clear()
            if not self._first_delta_timed and self._timing_enabled and is_first_delta:
                self._first_delta_timed = True
                await self._publish_one(self._timing_event("first_delta"))
            value["timeline"] = self.timeline.apply(value)
            needs_checkpoint_flush = await self._publish_one(value)
        for callback in first_delta_callbacks:
            try:
                callback()
            except Exception:
                logger.exception("first_delta listener failed for %s", self.run_id)
        if needs_checkpoint_flush:
            await self.flush_live_checkpoints()


class ChatRunManager:
    """Owns background conversation runs so they outlive their HTTP requests."""

    def __init__(
        self,
        *,
        max_buffer: int = _MAX_BUFFER_EVENTS,
        retention_seconds: float = _RETENTION_SECONDS,
        shutdown_grace_seconds: float = _SHUTDOWN_GRACE_SECONDS,
    ) -> None:
        self.runs: dict[str, ChatRun] = {}
        self.closed = False
        self._max_buffer = int(max_buffer)
        self._retention_seconds = float(retention_seconds)
        self._shutdown_grace_seconds = float(shutdown_grace_seconds)
        self._cleanup_tasks: set[asyncio.Task[Any]] = set()
        self._db_path = ""
        self._event_store: ChatRunEventStore | None = None
        self._repository = ChatRepository()
        # Unconfigured managers (mostly isolated tests) get a private control
        # plane. ``configure`` switches production to the DB-scoped coordinator.
        self._coordinator = RunCoordinator(f"chat-manager:{id(self)}")
        self._leases: dict[str, RunLease] = {}
        from cyrene.workbench.core_adapter.conversation_runtime import ConversationRuntime

        self.conversation_runtime = ConversationRuntime()

    def configure(self, db_path: str) -> None:
        """Configure durable inbox and run-event storage before runs start."""
        if self._coordinator.active_leases(owner_type="conversation"):
            raise RuntimeError("cannot reconfigure ChatRunManager while runs are active")
        self._db_path = str(db_path or "")
        if self._db_path:
            self._repository.configure(self._db_path)
        self.conversation_runtime.configure(self._db_path)
        if self._db_path:
            from cyrene.workbench.persistence.schema import ensure_schema

            ensure_schema(self._db_path)
        self._coordinator = (
            run_coordinator_for(self._db_path)
            if self._db_path
            else RunCoordinator(f"chat-manager:{id(self)}")
        )
        if self._event_store is not None:
            self._event_store.close()
            self._event_store = None
        try:
            self._event_store = (
                ChatRunEventStore(self._db_path) if self._db_path else None
            )
        except Exception:
            # Durable run replay is an optional projection. A locked or
            # unavailable event store must not prevent Workbench Chat itself
            # from starting; the live in-memory buffer remains usable.
            self._event_store = None
            logger.exception(
                "Chat durable event store is unavailable; continuing with in-memory replay"
            )

    @property
    def configured_db_path(self) -> str:
        return self._db_path

    def settle_chat_running_status(self, chat_id: str) -> None:
        self._settle_chat_running_status(chat_id)

    def get(self, chat_id: str) -> ChatRun | None:
        """Return only an actively running exchange."""
        run = self.runs.get(str(chat_id))
        if run is not None and run.done.is_set():
            return None
        return run

    def get_replayable(self, chat_id: str) -> ChatRun | None:
        """Return a retained run, including one that has just finished.

        Finished runs stay in ``runs`` for the retention window specifically so
        a reconnect can replay terminal events.  Keeping this separate from
        :meth:`get` prevents a completed exchange from blocking a new send.
        """
        run = self.runs.get(str(chat_id))
        if run is not None:
            return run
        if self._event_store is not None:
            return self._event_store.load_latest_for_chat(str(chat_id))
        return None

    def get_by_run_id(self, run_id: str) -> ChatRun | None:
        """Return an active run by its public run identifier."""
        target = str(run_id or "")
        for run in self.runs.values():
            if run.run_id == target and not run.done.is_set():
                return run
        return None

    def get_replayable_by_run_id(self, run_id: str) -> ChatRun | None:
        """Return a retained run, including one that has just finished."""
        target = str(run_id or "")
        for run in self.runs.values():
            if run.run_id == target:
                return run
        if self._event_store is not None:
            return self._event_store.load_by_run_id(target)
        return None

    def _persist_interrupted_timeline_messages(
        self,
        chat_id: str,
        run_id: str,
        partial_messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Persist interrupted partial assistant messages before notifying clients."""
        if not partial_messages or self._repository is None:
            return []
        now = utc_now_iso()
        additions: list[dict[str, Any]] = []
        for raw in partial_messages:
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            item["status"] = "cancelled"
            item["interrupted"] = True
            item.setdefault("runId", run_id)
            if not str(item.get("createdAt") or item.get("created_at") or "").strip():
                item["createdAt"] = now
            additions.append(item)
        if not additions:
            return []

        def persist(chat: dict[str, Any]) -> bool:
            model = str(chat.get("model") or "")
            if model:
                for item in additions:
                    item.setdefault("model", model)
            merge_chat_messages_chronologically(chat, additions)
            if chat.get("status") == "running":
                chat["status"] = "idle"
            chat["updatedAt"] = max(str(chat.get("updatedAt") or ""), now)
            return True

        self._repository.mutate_one(str(chat_id or ""), persist)
        return additions

    async def _commit_and_publish_interrupt(
        self,
        run: ChatRun,
        partial_messages: list[dict[str, Any]],
    ) -> None:
        if partial_messages and self._repository is not None:
            try:
                await asyncio.to_thread(
                    self._persist_interrupted_timeline_messages,
                    run.chat_id,
                    run.run_id,
                    partial_messages,
                )
            except Exception:
                logger.warning(
                    "Failed to persist partial interrupted reply for %s",
                    run.chat_id,
                    exc_info=True,
                )
        interrupt_event: dict[str, Any] = {"type": "interrupted", "chatId": run.chat_id}
        if partial_messages:
            interrupt_event["assistantMessages"] = partial_messages
        await run.publish(interrupt_event)

    def _begin_interrupt(self, chat_id: str) -> tuple[ChatRun, list[dict[str, Any]]] | None:
        run = self.get(chat_id)
        if run is None:
            return None
        partial_messages = run.visible_interrupted_messages()
        self.conversation_runtime.request_cancel(chat_id, "user_interrupted")
        run.status = "cancelled"
        run.termination_reason = "user_interrupted"
        run.outcome = {"kind": "interrupted"}
        self._coordinator.interrupt(
            "conversation",
            run.chat_id,
            reason=run.termination_reason,
        )
        return run, partial_messages

    def interrupt(self, chat_id: str) -> bool:
        """Cancel a live run, committing visible partial replies before publishing interrupted."""
        started = self._begin_interrupt(chat_id)
        if started is None:
            return False
        run, partial_messages = started
        try:
            asyncio.create_task(self._commit_and_publish_interrupt(run, partial_messages))
        except RuntimeError:
            if partial_messages and self._repository is not None:
                try:
                    self._persist_interrupted_timeline_messages(run.chat_id, run.run_id, partial_messages)
                except Exception:
                    logger.warning("Failed to persist partial interrupted reply for %s", run.chat_id, exc_info=True)
        return True

    async def interrupt_and_persist(self, chat_id: str) -> bool:
        """Cancel a live run and await durable persistence of partial output before publishing."""
        started = self._begin_interrupt(chat_id)
        if started is None:
            return False
        run, partial_messages = started
        await self._commit_and_publish_interrupt(run, partial_messages)
        return True

    async def terminate(
        self,
        chat_id: str,
        *,
        termination_reason: str = "chat_deleted",
    ) -> bool:
        """Cancel, await, and forget a run before its chat record is deleted."""
        target = str(chat_id or "")
        run = self.runs.get(target)
        had_run = run is not None
        if run is not None:
            run.status = "cancelled"
            run.termination_reason = str(termination_reason or "chat_deleted")
            run.outcome = {"kind": "deleted"}
            self.conversation_runtime.request_cancel(target, run.termination_reason)
            task = run.task
            self._coordinator.interrupt(
                "conversation",
                target,
                reason=run.termination_reason,
            )
            if task is not None and not task.done() and self._coordinator.get(
                "conversation", target
            ) is None:
                task.cancel()
            if task is not None and task is not asyncio.current_task():
                await asyncio.gather(task, return_exceptions=True)
            # A task cancelled before its first event-loop turn never enters
            # ``_drive`` and therefore cannot execute its normal finalizer.
            # Close/wake explicitly so subscribers and inbox workers cannot
            # survive deletion in that narrow startup window.
            if not run.done.is_set():
                try:
                    await run.inbox.close(termination_reason=run.termination_reason)
                except Exception:
                    logger.exception("Failed to close deleted chat inbox %s", target)
                run.ready.set()
                run.done.set()
                for signal in run.subscribers:
                    signal.set()
            if self.runs.get(target) is run:
                self.runs.pop(target, None)
            lease = self._leases.pop(run.run_id, None)
            if lease is not None:
                self._coordinator.finish(
                    lease,
                    status=run.status,
                    termination_reason=run.termination_reason,
                )
        if self._event_store is not None:
            try:
                await asyncio.to_thread(self._event_store.delete_chat, target)
            except Exception:
                # Durable replay cleanup must never resurrect or keep a live
                # agent merely because its old database became unavailable.
                logger.exception("Failed to delete durable run history for chat %s", target)
        return had_run

    def start_or_get(
        self,
        chat_id: str,
        ack_event: dict[str, Any],
        runner: Runner,
        *,
        stream: bool = True,
        settler: Settler | None = None,
    ) -> tuple[ChatRun, bool]:
        """Start a background run for ``chat_id``, or return the live one.

        When a run is already in flight for this conversation (e.g. a double
        submit, or a reconnect that raced the original), the existing run is
        returned with ``is_new=False`` so the caller attaches to it instead of
        starting a competing agent — keeping one agent per conversation.

        ``stream`` remains part of the route contract, but native Agent and
        external-Agent adapters both receive :meth:`ChatRun.publish` explicitly;
        no legacy reply-writer ContextVar is installed by the manager.

        ``settler`` runs after the manager has persisted the terminal outcome
        and before :attr:`ChatRun.done` is exposed. Route-specific projections
        can therefore publish one final state without owning task lifecycle or
        duplicating run-outcome persistence.
        """
        chat_id = str(chat_id)
        existing = self.get(chat_id)
        if existing is not None:
            return existing, False

        # Do not open SQLite while handling the HTTP request.  The driver
        # attaches storage from a worker thread before invoking the runner.
        run = ChatRun(
            chat_id,
            ack_event,
            max_buffer=self._max_buffer,
            db_path="",
            persist_live_message=self._persist_live_public_message,
        )
        run.settler = settler
        lease = self._coordinator.try_acquire(
            "conversation",
            chat_id,
            run.run_id,
            request_id=str(ack_event.get("clientRequestId") or ""),
            run_type="conversation",
            bind_current_task=False,
            payload=run,
        )
        if lease is None:
            active = self._coordinator.get("conversation", chat_id)
            attached = active.payload if active is not None else None
            if isinstance(attached, ChatRun):
                return attached, False
            # The owner exists but was not created by this transcript adapter.
            # This should never happen because owner namespaces are distinct,
            # but surfacing it is safer than starting an unowned duplicate.
            raise RuntimeError(f"conversation run ownership conflict: {chat_id}")
        self.runs[chat_id] = run
        self._leases[run.run_id] = lease

        try:
            # The native ConversationRuntime receives its publisher explicitly.
            # Keep only the Workbench guidance inbox binding for the route-level
            # admission API; no legacy Agent ContextVars are installed here.
            del stream
            from cyrene.workbench.application.inbox import _workbench_agent_inbox

            inbox_token = _workbench_agent_inbox.set(run.inbox)
            try:
                run.task = asyncio.create_task(self._drive(run, runner))
            finally:
                _workbench_agent_inbox.reset(inbox_token)
            if run.task is None or not self._coordinator.attach_task(lease, run.task):
                raise RuntimeError(f"conversation run lost ownership: {chat_id}")
        except Exception:
            if self.runs.get(chat_id) is run:
                self.runs.pop(chat_id, None)
            self._leases.pop(run.run_id, None)
            self._coordinator.finish(
                lease,
                status="error",
                termination_reason="start_failed",
            )
            raise
        return run, True

    async def _drive(self, run: ChatRun, runner: Runner) -> None:
        run.guidance_channel.bind_owner_loop(asyncio.get_running_loop())
        run_span = trace_span(
            "run",
            "workbench_chat",
            span_id=run.run_id,
            trace_id=run.run_id,
            run_id=run.run_id,
            db_path=self._db_path,
            attributes={"chat_id": run.chat_id},
        ).start()
        try:
            if self._event_store is not None or self._db_path:
                await asyncio.to_thread(_attach_run_storage, self._event_store, self._db_path, run)
                if self._db_path and run.inbox.has_guidance_nowait():
                    run.guidance_channel.notify()
            run.ready.set()
            from cyrene.core.retry import retry_runtime_operation

            async def retrying(attempt: int) -> None:
                run.status = "running"
                await run.publish({"type": "runtime_retry", "attempt": attempt,
                                   "limit": 3, "code": "chat_run_driver_failed"})

            await retry_runtime_operation(
                lambda: runner(run),
                should_retry=lambda: run.status != "cancelled" and
                    str((run.outcome or {}).get("kind") or "") not in {"reply", "awaiting", "error"},
                on_retry=retrying,
            )
        except asyncio.CancelledError:
            run.status = "cancelled"
            if not run.termination_reason:
                run.termination_reason = "cancelled"
            raise
        except Exception as exc:
            outcome_kind = str((run.outcome or {}).get("kind") or "")
            if outcome_kind in {"reply", "awaiting"}:
                # Once the runner has persisted and published a terminal
                # outcome, later projection/telemetry failures cannot revoke
                # it.  In particular, a delayed SQLite status repair used to
                # emit an error after ``saved`` and poison the following run.
                logger.exception(
                    "Chat run post-terminal cleanup failed for %s",
                    run.chat_id,
                )
            else:
                logger.exception("Chat run driver crashed for %s", run.chat_id)
                from cyrene.platform.doctor.repository import record_runtime_incident
                incident_id = record_runtime_incident(exc, chat_id=run.chat_id, run_id=run.run_id, stage="run_driver_or_finalization")
                run.status = "error"
                run.termination_reason = "driver_error"
                run.outcome = {"kind": "error", "exc": exc}
                try:
                    await run.publish({
                        "type": "error",
                        "error": "chat_run_driver_failed",
                        "code": "chat_run_driver_failed",
                        **({"incidentId": incident_id} if incident_id else {}),
                        "detail_key": "workbenchChat.error.driverFailed",
                        "message": localized(
                            "The agent run stopped unexpectedly. Please retry.",
                            "智能体运行意外停止，请重试。",
                        ),
                    })
                except Exception:
                    logger.exception("Failed to publish chat driver error for %s", run.chat_id)
                try:
                    await asyncio.to_thread(self._settle_chat_running_status, run.chat_id)
                except Exception:
                    logger.exception("Failed to settle crashed chat %s", run.chat_id)
        finally:
            run.ready.set()
            outcome_kind = str((run.outcome or {}).get("kind") or "")
            # Close the guidance admission window before the first await in
            # finalization. This prevents an error-path guidance request from
            # being accepted while inbox cleanup is already underway.
            if run.status == "running":
                run.status = "error" if outcome_kind == "error" else "finishing"
            if not run.termination_reason:
                if run.status == "error" or outcome_kind == "error":
                    run.termination_reason = "agent_error"
                elif outcome_kind == "awaiting":
                    run.termination_reason = "awaiting_user"
                else:
                    run.termination_reason = "completed"
            try:
                run.guidance_channel.close()
                await run.inbox.close(termination_reason=run.termination_reason)
            except Exception:
                # Cleanup must never prevent ``done`` from waking streams and
                # non-streaming callers.
                logger.exception("Failed to close chat inbox for %s", run.chat_id)
            run.status = "done" if run.status in {"running", "finishing"} else run.status
            try:
                await run.flush_live_checkpoints()
            except Exception:
                logger.exception("Failed to flush live checkpoints for %s", run.chat_id)
            persistence_span = trace_span(
                "persistence",
                "run_finalize",
                attributes={"durable_store": bool(self._db_path)},
            ).start()
            if self._db_path:
                try:
                    await asyncio.to_thread(
                        self._record_chat_run_outcome,
                        run.chat_id,
                        run_id=run.run_id,
                        status=run.status,
                        termination_reason=run.termination_reason,
                        outcome_kind=outcome_kind,
                        created_at=run.created_at,
                    )
                except Exception:
                    logger.exception("Failed to persist chat run outcome for %s", run.chat_id)
            if run._event_store is not None:
                try:
                    await run.flush_event_store()
                    await asyncio.to_thread(run._event_store.finalize, run)
                except Exception:
                    # ``_flush_event_store_now`` re-queued the failed batch, so
                    # the pending count is exactly what never reached SQLite.
                    # Log it loudly so the lock-contention tradeoff (bounded
                    # wait vs. event loss on restart) stays observable.
                    logger.exception(
                        "Failed to finalize durable event log for run %s; "
                        "%d event(s) not persisted (in-memory only, lost on restart)",
                        run.run_id,
                        len(run._event_store_pending),
                    )
            if run.settler is not None:
                try:
                    await run.settler(run)
                except Exception:
                    logger.exception(
                        "Failed to publish terminal chat state for %s",
                        run.chat_id,
                    )
            await persistence_span.finish()
            await run_span.finish(status=run.status)
            # Durable transcript/event projection is terminal at this point.
            # Release ownership before exposing ``done`` so a new send cannot
            # attach to a completed-but-not-yet-released run during shell wake.
            lease = self._leases.pop(run.run_id, None)
            if lease is not None:
                self._coordinator.finish(
                    lease,
                    status=run.status,
                    termination_reason=run.termination_reason,
                )
            # Shell-wake checks ``done`` to decide whether this chat is still
            # busy, so expose completion before attempting the pending wake.
            run.done.set()
            # A shell-exit wake may have been queued while this chat was busy.
            if run.termination_reason != "chat_deleted":
                try:
                    from cyrene.platform.shell_wake import get_shell_wake_service

                    await get_shell_wake_service().try_dispatch(run.chat_id)
                except Exception:
                    logger.exception(
                        "Failed to dispatch pending shell wake for chat %s", run.chat_id
                    )
            # Nudge attached streams so they re-check ``done`` immediately rather
            # than waiting out the poll timeout.
            for signal in run.subscribers:
                signal.set()
            self._schedule_cleanup(run)

    def _schedule_cleanup(self, run: ChatRun) -> None:
        """Drop a finished run from the registry after the retention window."""
        if run.termination_reason == "chat_deleted":
            if self.runs.get(run.chat_id) is run:
                self.runs.pop(run.chat_id, None)
            return
        if self._retention_seconds <= 0:
            if self.runs.get(run.chat_id) is run:
                self.runs.pop(run.chat_id, None)
            return
        try:
            task = asyncio.create_task(self._cleanup(run))
        except RuntimeError:
            # No running loop (shutdown / teardown) — drop immediately.
            if self.runs.get(run.chat_id) is run:
                self.runs.pop(run.chat_id, None)
            return
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def _cleanup(self, run: ChatRun) -> None:
        await asyncio.sleep(self._retention_seconds)
        if self.runs.get(run.chat_id) is run:
            self.runs.pop(run.chat_id, None)

    async def stream(self, run: ChatRun, cursor: int = 0) -> AsyncGenerator[str, None]:
        """Yield NDJSON lines for ``run``: replay events after ``cursor``, then
        follow the live stream until the run finishes.

        ``cursor`` is the highest ``_seq`` the client has already seen; a fresh
        client passes ``0`` to replay from the ack. The replay snapshot and the
        live subscription are registered with no ``await`` between them, so no
        event can slip through the gap; a ``_seq`` high-water mark dedupes the
        boundary defensively.
        """
        last = int(cursor or 0)
        changed = asyncio.Event()
        run.subscribers.add(changed)
        try:
            while True:
                # No await between clearing the signal and taking the replay
                # view: publications cannot fall between subscription and read.
                changed.clear()
                start = bisect_right(run.events, last, key=lambda event: int(event.get("_seq") or 0))
                backlog = run.events[start:]
                first_retained = int(run.events[1]["_seq"]) if len(run.events) > 1 else run.seq + 1
                if run.seq > 1 and first_retained > 2 and max(last, 1) < first_retained - 1:
                    terminal = [event for event in backlog if event.get("type") in {"saved", "error", "interrupted", "awaiting_user"}]
                    snapshot = {"type": "timeline_snapshot", "_seq": run.seq, "runId": run.run_id,
                                "timeline": run.timeline.snapshot()}
                    backlog = ([run.events[0]] if last == 0 else []) + [snapshot, *terminal]
                for event in backlog:
                    last = max(last, int(event.get("_seq") or 0))
                    yield _ndjson_line(event)
                # Release the bounded replay view before waiting. A subscriber
                # owns a cursor and signal, never an accumulating event queue.
                backlog.clear()
                if run.done.is_set() and last >= run.seq:
                    break
                if last < run.seq:
                    continue
                try:
                    await asyncio.wait_for(changed.wait(), timeout=_STREAM_POLL_SECONDS)
                except asyncio.TimeoutError:
                    continue
        finally:
            run.subscribers.discard(changed)

    async def persist_model_status_message(
        self,
        chat_id: str,
        round_id: str,
        *,
        status: str,
        model: str,
        retry_count: int = 0,
        retry_limit: int = 0,
    ) -> None:
        """Insert or update the single durable model-status card for a round."""

        session = str(chat_id or "").strip()
        if not session:
            return
        message = model_status_message(
            session,
            round_id,
            status=status,
            model=model,
            retry_count=retry_count,
            retry_limit=retry_limit,
        )
        await asyncio.to_thread(
            self._persist_live_public_message,
            session,
            message,
        )

    def _persist_live_public_message(
        self,
        chat_id: str,
        message: dict[str, Any],
    ) -> None:
        """Checkpoint one already-visible intermediate message in O(1)."""

        target = str(chat_id or "").strip()
        if not target or not isinstance(message, dict) or not str(message.get("id") or "").strip():
            return
        entry = dict(message)
        if entry.get("timelineRemoved") is True:
            if self._repository.remove_live_message(target, str(entry["id"])):
                return

            def remove(chat: dict[str, Any]) -> None:
                chat["messages"] = [
                    item for item in chat.get("messages", [])
                    if item.get("id") != entry["id"]
                ]

            self._repository.mutate_one(target, remove)
            return

        if not entry.get("timelineVersion"):
            entry["intermediate"] = True
            entry.pop("trace", None)
            entry.pop("opensActivity", None)

        if self._repository.upsert_live_message(target, entry):
            return

        def persist(chat: dict[str, Any]) -> None:
            merge_chat_messages_chronologically(chat, [entry])
            model_status = (
                entry.get("modelStatus")
                if isinstance(entry.get("modelStatus"), dict)
                else {}
            )
            if str(model_status.get("status") or "") == "switched":
                actual_model = str(model_status.get("model") or "").strip()
                if actual_model:
                    chat["lastModel"] = actual_model
            chat["updatedAt"] = str(
                entry.get("createdAt") or chat.get("updatedAt") or utc_now_iso()
            )

        self._repository.mutate_one(target, persist)

    def _settle_chat_running_status(self, chat_id: str) -> None:
        def settle(chat: dict[str, Any]) -> bool:
            if chat.get("status") != "running":
                return False
            chat["status"] = "idle"
            chat.pop("pendingQuestion", None)
            chat["updatedAt"] = utc_now_iso()
            return True

        self._repository.mutate_metadata(str(chat_id or ""), settle)

    def _record_chat_run_outcome(
        self,
        chat_id: str,
        *,
        run_id: str,
        status: str,
        termination_reason: str = "",
        outcome_kind: str = "",
        created_at: str = "",
    ) -> None:
        def record(chat: dict[str, Any]) -> bool:
            previous = (
                chat.get("lastRun")
                if isinstance(chat.get("lastRun"), dict)
                else {}
            )
            previous_created = str(previous.get("createdAt") or "")
            if previous_created and created_at and previous_created > created_at:
                return False
            completed_at = utc_now_iso()
            chat["lastRun"] = {
                "id": str(run_id or ""),
                "status": str(status or "idle"),
                "terminationReason": str(termination_reason or ""),
                "outcome": str(outcome_kind or ""),
                "createdAt": str(created_at or ""),
                "completedAt": completed_at,
            }
            if chat.get("status") == "running":
                chat["status"] = "idle"
            chat["updatedAt"] = completed_at
            return True

        self._repository.mutate_metadata(str(chat_id or ""), record)

    def _reconcile_inbox_guidance_messages(self) -> int:
        """Repair the inbox/transcript crash window from durable inbox rows."""

        if not self._db_path:
            return 0
        from cyrene.workbench.application.inbox import read_workbench_guidance_records
        from cyrene.workbench.application.guidance_payloads import guidance_message_provenance

        records = read_workbench_guidance_records(self._db_path)
        if not records:
            return 0
        by_session: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            session_id = str(record.get("sessionId") or "")
            if session_id:
                by_session.setdefault(session_id, []).append(record)
        repaired = 0
        for session_id, session_records in by_session.items():
            session_repaired = 0

            def repair(chat: dict[str, Any]) -> bool:
                nonlocal session_repaired
                messages = chat.setdefault("messages", [])
                changed = False
                for record in session_records:
                    event_id = str(record.get("eventId") or "")
                    message_id = str(record.get("messageId") or "")
                    existing = next((item for item in messages if isinstance(item, dict)
                                     and (str(item.get("id") or "") == message_id
                                          or (event_id and item.get("guidanceEventId") == event_id))), None)
                    provenance = guidance_message_provenance(record)
                    if existing is not None:
                        if any(existing.get(key) != value for key, value in provenance.items()):
                            existing.update(provenance)
                            session_repaired += 1
                            changed = True
                        continue
                    entry = {
                        "id": message_id,
                        "role": "user",
                        "content": str(record.get("content") or ""),
                        "createdAt": str(record.get("createdAt") or utc_now_iso()),
                        "guidance": True,
                        "guidanceEventId": event_id,
                        **provenance,
                        "runId": str(record.get("runId") or ""),
                    }
                    client_request_id = str(record.get("clientRequestId") or "")
                    if client_request_id:
                        entry["clientRequestId"] = client_request_id
                    merge_chat_messages_chronologically(chat, [entry])
                    chat["updatedAt"] = max(
                        str(chat.get("updatedAt") or ""),
                        str(entry["createdAt"]),
                    )
                    session_repaired += 1
                    changed = True
                return changed

            self._repository.mutate_one(session_id, repair)
            repaired += session_repaired
        return repaired

    def startup(self) -> None:
        """End ownerless runs through AgentSession before admitting new work."""
        self.closed = False
        try:
            if not self._db_path:
                return
            summaries = self._repository.read_summaries().get("chats", []) or []
            chat_ids = [
                str(chat.get("id") or "")
                for chat in summaries
                if isinstance(chat, dict) and str(chat.get("id") or "")
            ]
            checkpoints = (
                self.conversation_runtime.context_checkpoints(chat_ids)
                if chat_ids
                else {}
            )
            for chat in summaries:
                if not isinstance(chat, dict):
                    continue
                chat_id = str(chat.get("id") or "")
                if not chat_id:
                    continue
                checkpoint = checkpoints.get(chat_id)
                stopped = False
                if checkpoint and checkpoint.get("status") == "running":
                    stopped = self.conversation_runtime.stop_interrupted(
                        chat_id, reason="process_restarted",
                    )
                    if stopped:
                        checkpoint = self.conversation_runtime.context_checkpoint(chat_id)
                if stopped or str(chat.get("status") or "") == "running":
                    def settle_startup(
                        record: dict[str, Any],
                        *,
                        cp: dict[str, Any] | None = checkpoint,
                        was_stopped: bool = stopped,
                    ) -> bool:
                        record["status"] = "idle"
                        if cp and cp.get("status") == "awaiting_user":
                            pending = cp.get("pending_question")
                            record["pendingQuestion"] = (
                                pending.as_dict()
                                if hasattr(pending, "as_dict")
                                else None
                            )
                            plan = cp.get("active_plan")
                            if plan is not None:
                                record["activePlan"] = plan
                            record["lastRun"] = {
                                "id": str(cp.get("run_id") or ""),
                                "status": "awaiting_user",
                                "terminationReason": "awaiting_user",
                                "outcome": "awaiting",
                                "createdAt": str(record.get("updatedAt") or ""),
                                "completedAt": datetime.now(timezone.utc).isoformat(),
                            }
                        elif was_stopped:
                            record.pop("pendingQuestion", None)
                            record["lastRun"] = {
                                "id": str((cp or {}).get("run_id") or ""),
                                "status": "cancelled",
                                "terminationReason": "process_restarted",
                                "outcome": "cancelled",
                                "createdAt": str(record.get("updatedAt") or ""),
                                "completedAt": datetime.now(timezone.utc).isoformat(),
                            }
                        else:
                            record.pop("pendingQuestion", None)
                            record["lastRun"] = {
                                "id": "",
                                "status": "error",
                                "terminationReason": "process_restarted",
                                "outcome": "error",
                                "createdAt": str(record.get("updatedAt") or ""),
                                "completedAt": datetime.now(timezone.utc).isoformat(),
                            }
                        completed_at = str(record["lastRun"].get("completedAt") or "")
                        if completed_at:
                            record["updatedAt"] = completed_at
                        return True

                    self._repository.mutate_metadata(chat_id, settle_startup)
                else:
                    # Older Workbench versions cached only labels for an idle
                    # chat's pending authorization. Restore the issued choices.
                    cached = chat.get("pendingQuestion")
                    if (
                        not isinstance(cached, dict)
                        or not str(cached.get("id") or "").startswith("permission_")
                        or not any(isinstance(item, str) for item in cached.get("options") or ())
                    ):
                        continue
                    pending = (checkpoint or {}).get("pending_question")
                    if pending and pending.id == cached["id"]:
                        options = pending.as_dict()["options"]
                        if options != cached.get("options"):
                            def update_options(record: dict[str, Any], *, opts: Any = options) -> bool:
                                target_cached = record.get("pendingQuestion")
                                if not isinstance(target_cached, dict) or target_cached.get("options") == opts:
                                    return False
                                target_cached["options"] = opts
                                return True

                            self._repository.mutate_metadata(chat_id, update_options)
        except Exception:
            logger.exception("Chat run startup recovery failed")
        try:
            if self._db_path:
                self._reconcile_inbox_guidance_messages()
        except Exception:
            logger.exception("Chat guidance transcript reconciliation failed")
        try:
            if self._event_store is not None:
                self._event_store.recover_interrupted()
        except Exception:
            logger.exception("Chat durable run recovery failed")

    async def shutdown(self) -> None:
        """On graceful shutdown, give in-flight runs a chance to finalize (so a
        planned restart still persists replies) before cancelling the rest."""
        self.closed = True
        self.conversation_runtime.begin_shutdown()
        tasks = [run.task for run in self.runs.values() if run.task is not None and not run.task.done()]
        if tasks:
            _done, pending = await asyncio.wait(tasks, timeout=self._shutdown_grace_seconds)
            for task in pending:
                for run in self.runs.values():
                    if run.task is task:
                        run.termination_reason = "shutdown_timeout"
                        # A timed-out Chat run is reported as cancelled below.
                        # Persist that same terminal state while the execution
                        # owner still holds its Session, before closing workers
                        # or publishing the terminal Chat projection.
                        self.conversation_runtime.request_cancel(
                            run.chat_id, "shutdown_timeout",
                        )
                        break
        # Stop the execution owner before its shielded waiters. Runtime-only
        # shutdown may preserve checkpoints, but Chat runs declared terminated
        # above must already have their durable cancellation marker.
        await self.conversation_runtime.shutdown(grace_seconds=0)
        for run in self.runs.values():
            # An operation's CancelledError also enters _run's finalizer, but
            # does not increment the waiter's Task.cancelling() counter. The
            # domain state, not that counter, owns the finalization boundary.
            if run.status == "running" and run.task in tasks and not run.task.done():
                run.task.cancel()
        await wait_for_tasks(tasks)
        for run_id, lease in list(self._leases.items()):
            if lease.task is None or lease.task.done():
                self._coordinator.finish(
                    lease,
                    status="cancelled",
                    termination_reason=lease.termination_reason or "shutdown",
                )
                self._leases.pop(run_id, None)
        await cancel_and_wait(self._cleanup_tasks)
        self._cleanup_tasks.clear()
        if self._event_store is not None:
            self._event_store.close()


# Detached post-reply bookkeeping (workspace-changes finalize, structured
# memory capture, learning schedule) owned at the cyrene layer so both the
# route and the runtime shutdown path can drain it without a layering cycle.
_POST_REPLY_BOOKKEEPING_TASKS: set[asyncio.Task[Any]] = set()


async def drain_post_reply_bookkeeping_tasks() -> None:
    """Cancel-safe shutdown drain for the detached post-reply bookkeeping tasks.

    Workspace-changes finalize, structured memory capture and the learning
    schedule are fire-and-forget; without a drain they are silently lost on app
    exit (previously they ran inline inside the run task, which ChatRunManager's
    shutdown waits for). Await them with a bounded grace period, cancel whatever
    is still pending, and discard the registry so the drain stays idempotent.
    """
    tasks = list(_POST_REPLY_BOOKKEEPING_TASKS)
    if not tasks:
        return
    try:
        _done, pending = await asyncio.wait(tasks, timeout=10.0)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        raise
    finally:
        _POST_REPLY_BOOKKEEPING_TASKS.clear()


def schedule_post_reply_bookkeeping(coro: Any, *, error_context: str) -> None:
    """Track one detached post-reply bookkeeping task in the registry.

    The done callback drops the task reference and surfaces its exception (if
    any) so a failing detached workload never goes silent.
    """

    def _done(task: asyncio.Task[Any]) -> None:
        _POST_REPLY_BOOKKEEPING_TASKS.discard(task)
        if task.cancelled():
            return
        try:
            exc = task.exception()
        except asyncio.CancelledError:
            return
        if exc is not None:
            logger.error("Detached task failed: %s", error_context, exc_info=exc)

    task = asyncio.create_task(coro)
    _POST_REPLY_BOOKKEEPING_TASKS.add(task)
    task.add_done_callback(_done)


# One process-wide owner for ordinary Workbench conversation runs.  Keeping
# the singleton here makes the lifecycle independent from the retired route
# composition module and gives WebUI startup/shutdown one explicit boundary.
_CHAT_RUN_MANAGER = ChatRunManager()

# Model providers are deliberately independent from the Workbench package.
# Bind their low-level status seam here, where the process-owned conversation
# manager and its configured repository are both available.
register_model_status_persister(_CHAT_RUN_MANAGER.persist_model_status_message)


def get_chat_run_manager() -> ChatRunManager:
    return _CHAT_RUN_MANAGER


def startup_chat_runs(db_path: str = "") -> None:
    if str(db_path or "").strip() and _CHAT_RUN_MANAGER._db_path != str(db_path):
        _CHAT_RUN_MANAGER.configure(str(db_path))
    _CHAT_RUN_MANAGER.startup()


async def shutdown_chat_runs() -> None:
    await _CHAT_RUN_MANAGER.shutdown()
    await drain_post_reply_bookkeeping_tasks()


__all__ = [
    "ChatRun",
    "ChatRunManager",
    "drain_post_reply_bookkeeping_tasks",
    "get_chat_run_manager",
    "schedule_post_reply_bookkeeping",
    "shutdown_chat_runs",
    "startup_chat_runs",
]
