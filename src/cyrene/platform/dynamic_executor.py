"""Idle-shrinking ThreadPoolExecutor for asyncio I/O offloading.

Preserves full burst concurrency up to ``max_workers`` while allowing excess
worker threads to exit cleanly after ``idle_timeout`` seconds of inactivity,
avoiding permanently pinned thread stacks and thread-local allocations.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
import threading
import time
from typing import Any, Callable


class DynamicThreadPoolExecutor(ThreadPoolExecutor):
    """ThreadPoolExecutor whose workers scale up on demand and shrink when idle."""

    def __init__(
        self,
        *,
        min_workers: int = 4,
        max_workers: int = 32,
        idle_timeout: float = 60.0,
        thread_name_prefix: str = "cyrene-io",
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        if min_workers < 0 or min_workers > max_workers:
            raise ValueError("min_workers must be between 0 and max_workers")
        if idle_timeout <= 0:
            raise ValueError("idle_timeout must be positive")
        self._min_workers = int(min_workers)
        self._max_workers = int(max_workers)
        self._idle_timeout = float(idle_timeout)
        self._prefix = str(thread_name_prefix or "worker")
        self._condition = threading.Condition(threading.Lock())
        self._queue: deque[tuple[Future[Any], Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = deque()
        self._threads: set[threading.Thread] = set()
        self._worker_count = 0
        self._idle_workers = 0
        self._thread_seq = 0
        self._shutdown = False

    @property
    def worker_count(self) -> int:
        with self._condition:
            return self._worker_count

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        with self._condition:
            if self._shutdown:
                raise RuntimeError("cannot schedule new futures after shutdown")
            self._queue.append((future, fn, args, kwargs))
            if self._idle_workers > 0:
                self._condition.notify()
            # Notified workers are still counted as idle until they reacquire
            # this lock. Reserve one per pending item before growing the pool.
            if len(self._queue) > self._idle_workers and self._worker_count < self._max_workers:
                self._worker_count += 1
                self._thread_seq += 1
                new_thread = threading.Thread(
                    target=self._worker_loop,
                    name=f"{self._prefix}_{self._thread_seq}",
                    daemon=True,
                )
                try:
                    new_thread.start()
                except BaseException:
                    self._worker_count -= 1
                    self._queue.pop()
                    raise
                self._threads.add(new_thread)
        return future

    @staticmethod
    def _run_item(future: Future[Any], fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:
            future.set_exception(exc)
        else:
            future.set_result(result)

    def _worker_loop(self) -> None:
        current = threading.current_thread()
        try:
            while True:
                item: tuple[Future[Any], Callable[..., Any], tuple[Any, ...], dict[str, Any]] | None = None
                with self._condition:
                    deadline: float | None = None
                    while not self._queue and not self._shutdown:
                        if self._worker_count > self._min_workers:
                            now = time.monotonic()
                            if deadline is None:
                                deadline = now + self._idle_timeout
                            remaining = deadline - now
                            if remaining <= 0:
                                self._worker_count -= 1
                                self._threads.discard(current)
                                return
                            self._idle_workers += 1
                            try:
                                self._condition.wait(timeout=remaining)
                            finally:
                                self._idle_workers -= 1
                        else:
                            deadline = None
                            self._idle_workers += 1
                            try:
                                self._condition.wait()
                            finally:
                                self._idle_workers -= 1
                    if self._queue:
                        item = self._queue.popleft()
                    elif self._shutdown:
                        self._worker_count -= 1
                        self._threads.discard(current)
                        return
                if item is not None:
                    self._run_item(*item)
                    del item
        except BaseException:
            with self._condition:
                self._worker_count = max(0, self._worker_count - 1)
                self._threads.discard(current)
            raise

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._condition:
            self._shutdown = True
            pending = self._queue if cancel_futures else ()
            if cancel_futures:
                self._queue = deque()
            self._condition.notify_all()
            threads = list(self._threads)
        # Cancellation callbacks may themselves inspect or use the executor.
        for future, *_ in pending:
            future.cancel()
        if wait:
            current = threading.current_thread()
            for thread in threads:
                if thread is not current:
                    thread.join()
