"""Shared native file notifications with subscriptions armed before state reads."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Any, Callable

from watchfiles import awatch

_UNSET = object()


def _stat_revision(paths: set[str]) -> tuple[tuple[str, int, int, int] | None, ...]:
    snapshot: list[tuple[str, int, int, int] | None] = []
    for path in sorted(paths):
        try:
            st = os.stat(path)
        except OSError:
            snapshot.append(None)
        else:
            snapshot.append((path, st.st_ino, st.st_size, st.st_mtime_ns))
    return tuple(snapshot)


class FileChangeFeed:
    def __init__(
        self,
        paths: list[Path],
        *,
        keepalive: Callable[[], Any] | None = None,
        revision: Callable[[], object] | None = None,
    ) -> None:
        self.paths = {str(path.resolve()) for path in paths}
        self._basenames = {os.path.basename(p) for p in self.paths}
        self.keepalive = keepalive
        self.revision = revision
        self._listeners: set[asyncio.Event] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._anchor = None
        self._last_revision: object = _UNSET

    def _set_all_listeners(self) -> None:
        for listener in tuple(self._listeners):
            listener.set()

    def notify(self) -> None:
        """Wake active listeners immediately after an in-process write."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._set_all_listeners()
        else:
            try:
                loop.call_soon_threadsafe(self._set_all_listeners)
            except RuntimeError:
                pass

    def _read_revision(self) -> object:
        if self.revision is not None:
            return self.revision()
        return _stat_revision(self.paths)

    async def _watch(self) -> None:
        async for _ in awatch(
            *{str(Path(path).parent) for path in self.paths},
            recursive=False, debounce=150, step=100,
            watch_filter=lambda _, path: os.path.basename(path) in self._basenames and str(Path(path).resolve()) in self.paths,
        ):
            current = await asyncio.to_thread(self._read_revision)
            if self._last_revision is not _UNSET and current == self._last_revision:
                continue
            self._last_revision = current
            self._set_all_listeners()

    @asynccontextmanager
    async def listen(self):
        changed = asyncio.Event()
        async with self._lock:
            self._listeners.add(changed)
            self._loop = asyncio.get_running_loop()
            try:
                if self._task is None and self.paths:
                    for path in self.paths:
                        Path(path).parent.mkdir(parents=True, exist_ok=True)
                    if self.keepalive:
                        self._anchor = await asyncio.to_thread(self.keepalive)
                    self._last_revision = await asyncio.to_thread(self._read_revision)
                    self._task = asyncio.create_task(self._watch())
                    # awatch constructs its native watcher before its first
                    # thread await. Arm it before the caller reads durable state.
                    await asyncio.sleep(0)
                    if self._task.done():
                        self._task.result()
            except BaseException:
                self._listeners.discard(changed)
                if not self._listeners:
                    self._loop = None
                    self._last_revision = _UNSET
                if self._anchor:
                    await asyncio.to_thread(self._anchor.close)
                    self._anchor = None
                self._task = None
                raise
        try:
            yield changed
        finally:
            async with self._lock:
                self._listeners.discard(changed)
                if not self._listeners:
                    self._loop = None
                    self._last_revision = _UNSET
                    if self._task:
                        self._task.cancel()
                        await asyncio.gather(self._task, return_exceptions=True)
                        self._task = None
                    if self._anchor:
                        await asyncio.to_thread(self._anchor.close)
                        self._anchor = None

    async def wait(self, changed: asyncio.Event, *, timeout: float | None = None, stop: asyncio.Event | None = None) -> None:
        waits = [asyncio.create_task(changed.wait())]
        if stop is not None:
            waits.append(asyncio.create_task(stop.wait()))
        targets = [*waits, *([self._task] if self._task else [])]
        try:
            done, _ = await asyncio.wait(targets, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if self._task in done:
                self._task.result()  # surface a failed watcher, never silently stall
        finally:
            for task in waits:
                task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
