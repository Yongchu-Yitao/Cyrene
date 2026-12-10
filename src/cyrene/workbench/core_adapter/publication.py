"""Bounded live delivery; durable conversation state remains authoritative."""
from __future__ import annotations

import asyncio
from collections import deque
import contextvars
import inspect
import json
import logging
import tempfile
import threading
from concurrent.futures import Future

logger = logging.getLogger(__name__)
_sync_slots = threading.BoundedSemaphore(32)


async def _invoke_sync(publish, payload):
    # Arbitrary synchronous sinks must not block the owner loop, nor create an
    # unbounded number of hung threads across conversations.
    if not _sync_slots.acquire(blocking=False):
        raise RuntimeError("Synchronous publication capacity exhausted")
    result = Future()
    result.set_running_or_notify_cancel()
    copied_context = contextvars.copy_context()
    wrapped = asyncio.wrap_future(result)

    def run():
        try:
            value = copied_context.run(publish, payload)
        except BaseException as exc:
            result.set_exception(RuntimeError("Publisher exited") if isinstance(exc, SystemExit) else exc)
        else:
            result.set_result(value)
        finally:
            _sync_slots.release()

    try:
        threading.Thread(target=run, name="live-publication", daemon=True).start()
    except BaseException:
        _sync_slots.release()
        raise
    try:
        return await wrapped
    except asyncio.CancelledError:
        def discard(future):
            if future.exception() is None and inspect.iscoroutine(future.result()):
                future.result().close()
        result.add_done_callback(discard)
        raise


class PublicationQueue:
    CLOSE_TIMEOUT = 2.0
    MAX_PENDING = 256

    def __init__(self, publish, *, preserve_stream=False):
        self._publish = publish
        self._is_async = (
            inspect.iscoroutinefunction(publish)
            or inspect.iscoroutinefunction(getattr(publish, "__call__", None))
        )
        self._loop = asyncio.get_running_loop()
        self._lock = threading.RLock()
        self._pending: deque[dict] = deque()
        self._in_flight = False
        self._wake_scheduled = False
        self._closed = False
        self._overflow_reported = False
        self._preserve_stream = preserve_stream
        self._overflow = None
        self._read_at = 0
        self._written = 0
        self._consumer: asyncio.Task | None = None
        self._wake = asyncio.Event()

    async def _send(self, payload):
        try:
            if self._is_async:
                result = self._publish(payload)
            else:
                result = await _invoke_sync(self._publish, payload)
            if inspect.isawaitable(result):
                await result
        except SystemExit as exc:
            raise RuntimeError("Publisher exited") from exc

    def _discard_overflow(self):
        if self._overflow is not None:
            self._overflow.close()
            self._overflow = None
            self._read_at = self._written = 0

    def _pop_next_locked(self):
        if self._pending:
            payload = self._pending.popleft()
            if self._overflow is not None and len(self._pending) < self.MAX_PENDING:
                self._overflow.seek(self._read_at)
                line = self._overflow.readline()
                self._read_at = self._overflow.tell()
                if self._read_at >= self._written:
                    self._discard_overflow()
                if line:
                    self._pending.append(json.loads(line))
            self._in_flight = True
            return payload
        self._in_flight = False
        return None

    async def _drain(self) -> None:
        while True:
            self._wake.clear()
            with self._lock:
                self._wake_scheduled = False
                payload = self._pop_next_locked()
                closed = self._closed
            if payload is None:
                if closed:
                    return
                await self._wake.wait()
                continue
            try:
                await self._send(payload)
            except asyncio.CancelledError:
                with self._lock:
                    self._in_flight = False
                raise
            except Exception as exc:
                logger.warning(
                    "Live publication failed; durable result remains valid",
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
            finally:
                with self._lock:
                    self._in_flight = False

    def _signal_consumer(self) -> None:
        if self._consumer is None or self._consumer.done():
            task = self._loop.create_task(self._drain())

            def _swallow(done: asyncio.Task) -> None:
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(_swallow)
            self._consumer = task
        self._wake.set()

    def _schedule_wake_locked(self) -> None:
        if self._wake_scheduled:
            return
        self._wake_scheduled = True
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self._loop:
            self._signal_consumer()
        else:
            self._loop.call_soon_threadsafe(self._signal_consumer)

    def submit(self, payload) -> None:
        with self._lock:
            if self._closed:
                return
            if len(self._pending) >= self.MAX_PENDING:
                if self._preserve_stream:
                    # Keep cursor-addressable wire events in order during bursts.
                    # The anonymous overflow file lives only until the sink catches up.
                    if self._overflow is None:
                        self._overflow = tempfile.TemporaryFile()
                    self._overflow.seek(self._written)
                    self._overflow.write(json.dumps(payload, ensure_ascii=False, default=str).encode() + b"\n")
                    self._written = self._overflow.tell()
                    self._schedule_wake_locked()
                    return
                if not self._overflow_reported:
                    logger.warning("Live publication queue full; recover from durable state")
                    self._overflow_reported = True
                return
            self._pending.append(dict(payload))
            self._schedule_wake_locked()

    async def close(self) -> None:
        with self._lock:
            self._closed = True
            has_work = bool(self._pending or self._overflow is not None or self._in_flight)
            if has_work or (self._consumer is not None and not self._consumer.done()):
                self._signal_consumer()
            consumer = self._consumer
        if consumer is None or consumer.done():
            with self._lock:
                self._pending.clear()
                self._discard_overflow()
            return
        deadline = self._loop.time() + self.CLOSE_TIMEOUT
        try:
            remaining = deadline - self._loop.time()
            if remaining > 0:
                _done, pending = await asyncio.wait({consumer}, timeout=remaining)
                if pending:
                    logger.warning("Live publication deadline exceeded; recover from durable state")
            else:
                logger.warning("Live publication deadline exceeded; recover from durable state")
        finally:
            with self._lock:
                self._pending.clear()
                self._discard_overflow()
            if not consumer.done():
                consumer.cancel()
