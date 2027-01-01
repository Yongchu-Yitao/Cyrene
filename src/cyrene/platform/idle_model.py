"""Idle-timeout unloader for heavy in-process local ML model singletons.

Models stay warm for fast repeated inference and are unloaded only after a full
continuous idle window (default 30 minutes) with zero in-flight inference calls.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import gc
import logging
import threading
import time

logger = logging.getLogger(__name__)

LOCAL_MODEL_IDLE_UNLOAD_SECONDS = 30.0 * 60.0


class IdleUnloadController:
    """Track active uses of a model singleton and unload after continuous idle."""

    def __init__(
        self,
        name: str,
        unload: Callable[[], bool | None],
        *,
        idle_seconds: float = LOCAL_MODEL_IDLE_UNLOAD_SECONDS,
    ) -> None:
        self.name = str(name)
        self._unload = unload
        self.idle_seconds = float(idle_seconds)
        self._lock = threading.Condition()
        self._unloading = False
        self._active = 0
        self._last_used = 0.0
        self._generation = 0
        self._timer: threading.Timer | None = None

    @contextmanager
    def use(self) -> Iterator[None]:
        with self._lock:
            self._lock.wait_for(lambda: not self._unloading)
            self._active += 1
            self._generation += 1
            self._last_used = time.monotonic()
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        delay = float(self.idle_seconds)
        with self._lock:
            self._active = max(0, self._active - 1)
            self._last_used = time.monotonic()
            self._generation += 1
            gen = self._generation
            old_timer = self._timer
            self._timer = None
            new_timer: threading.Timer | None = None
            if self._active == 0 and delay > 0:
                new_timer = threading.Timer(delay, self._on_timer, args=(gen,))
                new_timer.daemon = True
                new_timer.name = f"cyrene-ml-idle-{self.name}"
                self._timer = new_timer
        if old_timer is not None:
            old_timer.cancel()
        if new_timer is not None:
            new_timer.start()

    def _on_timer(self, expected_generation: int) -> None:
        with self._lock:
            if self._unloading or self._active > 0 or self._generation != expected_generation:
                return
            remaining = float(self.idle_seconds) - (time.monotonic() - self._last_used)
            if remaining > 0.01:
                timer = threading.Timer(remaining, self._on_timer, args=(expected_generation,))
                timer.daemon = True
                timer.name = f"cyrene-ml-idle-{self.name}"
                self._timer = timer
                timer.start()
                return
            self._timer = None
            # Reserve the idle window before releasing the lock. The callback
            # can take model-specific locks, so run it outside the condition.
            self._unloading = True
        try:
            unloaded = self._unload()
        except Exception:
            logger.debug("Idle unload failed for local model %s", self.name, exc_info=True)
            return
        finally:
            with self._lock:
                self._unloading = False
                self._lock.notify_all()
        if unloaded is not False:
            gc.collect()
            logger.info("Unloaded idle local model %s after %.0fs inactivity", self.name, self.idle_seconds)

    def cancel(self) -> None:
        with self._lock:
            self._generation += 1
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()
