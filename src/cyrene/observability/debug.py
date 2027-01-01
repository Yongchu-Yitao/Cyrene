"""
Debug logging for LLM calls. Logs every request/response to a file.
Activated by `python -m cyrene.platform.host --verbose`.
"""

import asyncio
import json
import logging
import uuid as _uuid
import zlib
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any
from weakref import WeakValueDictionary

from cyrene.config import DATA_DIR, DB_PATH
from cyrene.observability.context_trace import strip_context_metadata, summarize_context_trace

logger = logging.getLogger(__name__)

VERBOSE = False
_log_file: Path | None = None
_write_failure_reported = False
_PERMISSION_EVENT_TYPES = frozenset({
    "auto_review",
    "permission_decision",
    "destructive_confirmation",
    "external_upload_confirmation",
    "self_configuration_confirmation",
    "host_lifecycle_confirmation",
})
_FULL_EVENT_TYPES = frozenset({"llm_call", "tool_call"}) | _PERMISSION_EVENT_TYPES
_HEARTBEAT_SENTINEL = object()
_HEARTBEAT_INTERVAL_SECONDS = 15.0

# Usage/stats writes used to run synchronously on the main path (several
# SQLite commits per LLM call). They are now batched off the hot path: events
# are queued here and flushed by a background task with one connection and one
# commit. Telemetry is best-effort — a full queue drops the oldest events.
_TELEMETRY_FLUSH_INTERVAL = 2.0
_TELEMETRY_QUEUE_MAX = 2000
_telemetry_pending: deque[dict] = deque()
_telemetry_flush_task: asyncio.Task | None = None
_telemetry_batch_task: asyncio.Task | None = None


def init_debug_log() -> None:
    """Create a timestamped debug log file."""
    global _log_file
    if not VERBOSE:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    _log_file = DATA_DIR / f"debug_{ts}.jsonl"
    _write_entry({"type": "session_start", "timestamp": datetime.now(timezone.utc).isoformat()})
    logger.info("Debug log: %s", _log_file)


def _write_entry(entry: dict) -> None:
    """Append a JSON line to the debug log."""
    global _write_failure_reported
    if _log_file is None:
        return
    try:
        with open(_log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception:
        # Report once: a wedged debug log would otherwise spam one warning per
        # LLM call, hiding the very failures the file exists to expose.
        if not _write_failure_reported:
            _write_failure_reported = True
            logger.warning("Debug log write failed: %s", _log_file, exc_info=True)


class _EventImageURL(str):
    __slots__ = ("__weakref__",)


_image_urls: WeakValueDictionary[int, _EventImageURL] = WeakValueDictionary()
_image_lock = Lock()


def _shared_image_url(url: str) -> str:
    # A small key lets the last event release the entire URL. Compare the
    # content on hits so a hash collision can never substitute another image.
    key = hash(url)
    with _image_lock:
        existing = _image_urls.get(key)
        if existing is not None:
            return existing if existing == url else url
        shared = _EventImageURL(url)
        _image_urls[key] = shared
        return shared


def _share_event_images(event: dict) -> None:
    messages = event.get("messages")
    if event.get("type") != "llm_call" or not isinstance(messages, list):
        return
    # Copy only the path to an inline image. The caller can still own the
    # original messages, and mutable message dictionaries stay independent.
    updated = None
    for i, message in enumerate(messages):
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        blocks = None
        for j, block in enumerate(content):
            image = block.get("image_url") if isinstance(block, dict) else None
            url = image.get("url") if isinstance(image, dict) else None
            if not isinstance(url, str) or not url.startswith("data:image/"):
                continue
            if blocks is None:
                blocks = list(content)
            blocks[j] = {**block, "image_url": {**image, "url": _shared_image_url(url)}}
        if blocks is not None:
            if updated is None:
                updated = list(messages)
            updated[i] = {**message, "content": blocks}
    if updated is not None:
        event["messages"] = updated


def log_llm_call(
    caller: str,
    phase: str,
    messages: list,
    tools: list | None,
    response: dict,
    duration_ms: float,
) -> None:
    """Log one LLM call (request + response) — FULL content, no truncation."""
    if not VERBOSE:
        return

    # Clean messages for JSON serialization (remove non-serializable fields)
    clean_messages = _clean_for_json(strip_context_metadata(messages))

    # Generate event_id so this entry is queryable via get_full_event()
    import uuid as _uuid
    event_id = f"evt_{_uuid.uuid4().hex[:12]}"

    entry = {
        "type": "llm_call",
        "event_id": event_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "caller": caller,
        "phase": phase,
        "messages": clean_messages,
        "context_trace": _clean_for_json(summarize_context_trace(messages)),
        "tools": tools,
        "response": _clean_for_json(response),
        "duration_ms": round(duration_ms, 1),
    }
    _share_event_images(entry)
    _write_entry(entry)
    # Also store in _full_events for fast lookup (bounded & compressed past hot window)
    _store_full_event(event_id, dict(entry))




def _clean_for_json(obj):
    """Recursively clean an object for JSON serialization."""
    if obj is None:
        return None
    if isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {k: _clean_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean_for_json(i) for i in obj]
    return str(obj)


def get_log_path() -> str:
    """Return the current debug log path, or empty string."""
    return str(_log_file) if _log_file else ""


# ---------------------------------------------------------------------------
# Event bus — 实时事件推送给 Web UI
# ---------------------------------------------------------------------------

_event_subscribers: dict[asyncio.Queue[Any], str] = {}
_subscribers_by_session: dict[str, set[asyncio.Queue[Any]]] = {}
_indexed_subscriber_count = 0
_event_loop: asyncio.AbstractEventLoop | None = None
_recent_events: deque[dict] = deque(maxlen=500)
_full_events: dict[str, Any] = {}
_full_events_lock = Lock()
_MAX_FULL_EVENTS = 1000
_HOT_UNCOMPRESSED_FULL_EVENTS = 32
_MAX_FULL_EVENTS_COMPRESSED_BYTES = 16 * 1024 * 1024
_HOT_FULL_RECENT_EVENTS = 16
_SUBSCRIBER_QUEUE_MAXSIZE = 512


class _CompressedEvent:
    __slots__ = ("data",)

    def __init__(self, data: bytes) -> None:
        self.data = data


def _compress_event(event: dict[str, Any]) -> _CompressedEvent | dict[str, Any]:
    try:
        raw = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
        return _CompressedEvent(zlib.compress(raw, level=1))
    except Exception:
        return event


def _decompress_event(stored: Any) -> dict[str, Any] | None:
    if isinstance(stored, _CompressedEvent):
        try:
            decoded = json.loads(zlib.decompress(stored.data).decode("utf-8"))
        except Exception:
            return None
        if isinstance(decoded, dict):
            _share_event_images(decoded)
            return decoded
        return None
    return stored if isinstance(stored, dict) else None


def _store_full_event(event_id: str, event: dict[str, Any]) -> None:
    with _full_events_lock:
        _full_events[event_id] = event
        max_events = max(0, int(_MAX_FULL_EVENTS))
        if len(_full_events) > max_events:
            overflow = len(_full_events) - max_events
            for key in list(_full_events.keys())[:overflow]:
                _full_events.pop(key, None)
        # Keep the newest hot window uncompressed (preserving fast access and
        # _EventImageURL identity sharing) and zlib-compress older entries so
        # up to 1,000 events remain inspectable within a small memory budget.
        hot_limit = min(_HOT_UNCOMPRESSED_FULL_EVENTS, max_events)
        if len(_full_events) > hot_limit:
            keys = list(_full_events.keys())
            cold_keys = keys[:-hot_limit] if hot_limit > 0 else keys
            compressed_bytes = 0
            for key in cold_keys:
                val = _full_events.get(key)
                if isinstance(val, dict):
                    val = _compress_event(val)
                    _full_events[key] = val
                if isinstance(val, _CompressedEvent):
                    compressed_bytes += len(val.data)
            if compressed_bytes > _MAX_FULL_EVENTS_COMPRESSED_BYTES:
                for key in cold_keys:
                    if compressed_bytes <= _MAX_FULL_EVENTS_COMPRESSED_BYTES:
                        break
                    removed = _full_events.pop(key, None)
                    if isinstance(removed, _CompressedEvent):
                        compressed_bytes -= len(removed.data)


def _compact_recent_event(event: dict[str, Any]) -> dict[str, Any]:
    event_type = event.get("type")
    if event_type == "llm_call":
        compact: dict[str, Any] = {
            k: v
            for k, v in event.items()
            if k not in ("messages", "tools", "response")
        }
        messages = event.get("messages")
        if isinstance(messages, list):
            compact["message_count"] = len(messages)
        return compact
    if event_type == "tool_call":
        return {
            k: v
            for k, v in event.items()
            if k not in ("arguments", "result", "output")
        }
    return event


def _telemetry_event_copy(event: dict[str, Any]) -> dict[str, Any]:
    event_type = event.get("type")
    if event_type == "llm_call":
        return {
            k: event[k]
            for k in (
                "type",
                "timestamp",
                "status",
                "model",
                "round_id",
                "run_id",
                "session_id",
                "caller",
                "duration_ms",
                "usage",
                "usage_observation",
            )
            if k in event
        }
    if event_type == "tool_call":
        return {
            k: event[k]
            for k in ("type", "timestamp", "tool", "session_id", "caller")
            if k in event
        }
    return dict(event)


def _enqueue_subscriber(queue: asyncio.Queue[Any], item: Any) -> None:
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass


def enable_event_bus() -> None:
    """Initialize the event bus.

    Subscribers are registered lazily by :func:`subscribe`. Capturing the host
    loop here also gives synchronous persistence services a single thread-safe
    path into the same event stream.
    """
    global _event_loop
    _event_loop = asyncio.get_running_loop()


def _enqueue_telemetry(event: dict) -> None:
    """Queue one stats event for the background batcher (fire-and-forget)."""
    _telemetry_pending.append(event)
    if len(_telemetry_pending) > _TELEMETRY_QUEUE_MAX:
        _telemetry_pending.popleft()
    global _telemetry_flush_task
    if _telemetry_flush_task is None or _telemetry_flush_task.done():
        stale = True
    else:
        # The task may outlive its event loop if the loop was torn down
        # without cancelling it (pytest-asyncio function-scoped loops,
        # embedded asyncio.run cycles, dev reload); done() stays False then,
        # so also check whether the loop is closed.
        try:
            stale = _telemetry_flush_task.get_loop().is_closed()
        except RuntimeError:
            stale = True  # task no longer bound to a loop, treat as stale
    if stale:
        try:
            _telemetry_flush_task = asyncio.create_task(_telemetry_flush_loop())
        except RuntimeError:
            # No running loop in this context (thread/sync call); the events
            # stay queued and will flush when a loop starts the task.
            logger.warning("No running event loop to start telemetry flush task", exc_info=True)


async def _telemetry_flush_loop() -> None:
    while True:
        await asyncio.sleep(_TELEMETRY_FLUSH_INTERVAL)
        try:
            await _flush_telemetry_batch()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to flush telemetry stats batch")


def _usage_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _accounting_usage(event: dict) -> dict[str, int]:
    """Normalize Provider Plugin usage into the durable analytics schema."""

    raw = event.get("usage")
    raw = raw if isinstance(raw, dict) else {}
    observed = event.get("usage_observation")
    observed = observed if isinstance(observed, dict) else {}
    prompt = _usage_int(
        observed.get("prompt_tokens")
        or raw.get("prompt_tokens")
        or raw.get("input_tokens")
    )
    completion = _usage_int(
        observed.get("completion_tokens")
        or raw.get("completion_tokens")
        or raw.get("output_tokens")
    )
    total = _usage_int(
        observed.get("total_tokens") or raw.get("total_tokens")
    ) or prompt + completion
    details = raw.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    cache_hit = _usage_int(
        observed.get("cached_prompt_tokens")
        or raw.get("prompt_cache_hit_tokens")
        or raw.get("cached_input_tokens")
        or raw.get("cache_read_input_tokens")
        or details.get("cached_tokens")
    )
    cache_miss = _usage_int(
        observed.get("cache_miss_tokens")
        or raw.get("prompt_cache_miss_tokens")
    )
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "prompt_cache_hit_tokens": cache_hit,
        "prompt_cache_miss_tokens": cache_miss,
    }


async def _flush_telemetry_batch() -> None:
    from cyrene.platform.persistence.transactions import transaction_outcome

    global _telemetry_batch_task
    task = _telemetry_batch_task
    if task is None or task.done():
        task = asyncio.create_task(_commit_telemetry_batch())
        _telemetry_batch_task = task
    try:
        _, cancelled = await transaction_outcome(task)
    finally:
        if task.done() and _telemetry_batch_task is task:
            _telemetry_batch_task = None
    if cancelled:
        raise asyncio.CancelledError


async def _commit_telemetry_batch() -> None:
    if not _telemetry_pending:
        return
    events = list(_telemetry_pending)
    runtime_events: list[tuple] = []
    model_events: list[tuple] = []
    tool_events: list[tuple] = []
    permission_events: list[dict] = []
    token_events: list[dict] = []
    for event in events:
        timestamp = str(event.get("timestamp") or "")
        event_type = str(event.get("type") or "")
        if event_type == "llm_call":
            status = str(event.get("status") or "completed").strip().lower()
            if status not in {"completed", "success", "succeeded", "ok"}:
                continue
            usage = _accounting_usage(event)
            runtime_events.append((timestamp, usage))
            model = str(event.get("model") or "").strip()
            if model:
                model_events.append((timestamp, model, usage))
            token_events.append({
                "created_at": timestamp,
                "model": model,
                "round_id": str(event.get("round_id") or event.get("run_id") or ""),
                "session_id": str(event.get("session_id") or ""),
                "caller": str(event.get("caller") or "main_agent"),
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
                "cache_hit_tokens": usage["prompt_cache_hit_tokens"],
                "cache_miss_tokens": usage["prompt_cache_miss_tokens"],
                "duration_ms": int(event.get("duration_ms") or 0),
            })
        elif event_type == "tool_call":
            tool_events.append((timestamp, str(event.get("tool") or "")))
        elif event_type in _PERMISSION_EVENT_TYPES:
            permission_events.append(event)
    from cyrene.platform import database as cy_db

    await cy_db.record_usage_stats_batch(
        str(DB_PATH),
        runtime_events=runtime_events,
        model_events=model_events,
        tool_events=tool_events,
        permission_events=permission_events,
        token_events=token_events,
    )
    # Only drop the batch once the DB write succeeded; on failure the queue
    # keeps the events and the next flush cycle retries (the queue cap bounds
    # growth under persistent failure). Remove the exact objects committed by
    # this snapshot: events appended while the async DB write was in flight
    # must remain queued for the next batch, even if the queue cap evicted part
    # of the original prefix in the meantime.
    committed_ids = {id(event) for event in events}
    retained = [
        event for event in _telemetry_pending
        if id(event) not in committed_ids
    ]
    _telemetry_pending.clear()
    _telemetry_pending.extend(retained)


def _publish_event_now(event: dict, session_id: str = "") -> None:
    event = dict(event)
    _share_event_images(event)
    if "timestamp" not in event:
        event["timestamp"] = datetime.now(timezone.utc).isoformat()
    if session_id:
        event["session_id"] = session_id

    if event.get("type") in _FULL_EVENT_TYPES:
        event_id = f"evt_{_uuid.uuid4().hex[:12]}"
        event["event_id"] = event_id
        _store_full_event(event_id, dict(event))
        _enqueue_telemetry(_telemetry_event_copy(event))

    _recent_events.append(event)
    if len(_recent_events) > _HOT_FULL_RECENT_EVENTS:
        compact_idx = len(_recent_events) - _HOT_FULL_RECENT_EVENTS - 1
        _recent_events[compact_idx] = _compact_recent_event(_recent_events[compact_idx])
    if not _event_subscribers:
        return
    if _indexed_subscriber_count == len(_event_subscribers):
        event_session = str(event.get("session_id") or "")
        if not event_session:
            for queue in tuple(_event_subscribers):
                _enqueue_subscriber(queue, event)
        else:
            global_subs = _subscribers_by_session.get("")
            if global_subs:
                for queue in tuple(global_subs):
                    _enqueue_subscriber(queue, event)
            scoped_subs = _subscribers_by_session.get(event_session)
            if scoped_subs:
                for queue in tuple(scoped_subs):
                    _enqueue_subscriber(queue, event)
        return
    for queue, subscriber_session_id in tuple(_event_subscribers.items()):
        if (
            subscriber_session_id
            and event.get("session_id") not in (subscriber_session_id, "")
        ):
            continue
        _enqueue_subscriber(queue, event)


async def publish_event(event: dict, session_id: str = "") -> None:
    """Publish one event from asynchronous runtime code."""
    _publish_event_now(event, session_id)


def publish_event_sync(event: dict, session_id: str = "") -> bool:
    """Publish from a synchronous persistence boundary on the host event loop.

    Worker-thread writes are handed to the loop captured by
    :func:`enable_event_bus`; writes already running on that loop dispatch
    immediately. A process without an enabled event host has no SSE clients, so
    there is deliberately no secondary delivery mechanism.
    """
    global _event_loop
    payload = dict(event)
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if running_loop is not None and (
        _event_loop is None or _event_loop.is_closed() or running_loop is _event_loop
    ):
        _event_loop = running_loop
        _publish_event_now(payload, session_id)
        return True
    if _event_loop is None or _event_loop.is_closed():
        return False
    _event_loop.call_soon_threadsafe(_publish_event_now, payload, session_id)
    return True


def _search_debug_logs(event_id: str) -> dict | None:
    """Search all debug log files on disk for *event_id*."""
    if not DATA_DIR.exists():
        return None
    log_files = sorted(DATA_DIR.glob("debug_*.jsonl"), reverse=True)
    for log_file in log_files:
        if not log_file.exists():
            continue
        try:
            with open(log_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except Exception:
                        continue
                    if entry.get("event_id") == event_id:
                        return entry
        except Exception:
            continue
    return None


def get_full_event(event_id: str) -> dict | None:
    """Return the full event data for *event_id*.

    Checks the in-memory _full_events dict first, then falls back to
    all debug JSONL log files on disk for persistence across daemon restarts.
    """
    # 1) Check in-memory dict (transparently decompressing cold entries)
    with _full_events_lock:
        stored = _full_events.get(event_id)
    event = _decompress_event(stored)
    if event is not None:
        return event

    # 2) Fall back to debug log files on disk
    return _search_debug_logs(event_id)


async def subscribe(session_id: str = ""):
    """Async generator — 供 SSE 端点消费事件流。

    自动初始化事件总线。每 15 秒发一次心跳保活。

    Each subscriber owns its queue, so every connected client receives every
    matching event. Session filtering happens during publication, before an
    event enters the queue, and therefore cannot consume another subscriber's
    event.
    """
    global _event_loop, _indexed_subscriber_count
    running_loop = asyncio.get_running_loop()
    if _event_loop is None or _event_loop.is_closed():
        _event_loop = running_loop
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_MAXSIZE)
    _event_subscribers[queue] = session_id
    bucket = _subscribers_by_session.setdefault(session_id, set())
    bucket.add(queue)
    _indexed_subscriber_count += 1
    heartbeat_interval = float(_HEARTBEAT_INTERVAL_SECONDS)
    tolerance = min(0.01, heartbeat_interval * 0.1) if heartbeat_interval > 0 else 0.0
    last_activity = running_loop.time()
    heartbeat_handle: asyncio.TimerHandle | None = None

    def _schedule_heartbeat(delay: float | None = None) -> None:
        nonlocal heartbeat_handle
        if heartbeat_handle is not None:
            return
        if delay is None:
            delay = max(
                tolerance,
                (last_activity + heartbeat_interval) - running_loop.time(),
            )
        heartbeat_handle = running_loop.call_later(delay, _on_heartbeat_timer)

    def _on_heartbeat_timer() -> None:
        nonlocal heartbeat_handle
        heartbeat_handle = None
        now = running_loop.time()
        remaining = (last_activity + heartbeat_interval) - now
        if remaining > tolerance:
            _schedule_heartbeat(remaining)
            return
        if queue.empty():
            queue.put_nowait(_HEARTBEAT_SENTINEL)
        # Do not re-arm while the queue already has an unconsumed heartbeat or
        # event; the consumer loop re-arms once it drains the queue and awaits.

    try:
        while True:
            if not queue.empty():
                item = queue.get_nowait()
            else:
                if heartbeat_handle is None:
                    _schedule_heartbeat()
                item = await queue.get()
            last_activity = running_loop.time()
            if item is _HEARTBEAT_SENTINEL:
                yield {
                    "type": "heartbeat",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            else:
                yield item
    finally:
        if heartbeat_handle is not None:
            heartbeat_handle.cancel()
        if _event_subscribers.pop(queue, None) is not None:
            _indexed_subscriber_count = max(0, _indexed_subscriber_count - 1)
        sub_bucket = _subscribers_by_session.get(session_id)
        if sub_bucket is not None:
            sub_bucket.discard(queue)
            if not sub_bucket:
                _subscribers_by_session.pop(session_id, None)


def get_recent_events(limit: int = 200) -> list[dict]:
    """Return a copy of the most recent runtime events for live UI overlays."""
    if limit <= 0:
        return []
    return list(_recent_events)[-limit:]
