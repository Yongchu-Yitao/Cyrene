"""Deterministic virtual clock driving scheduled callbacks without wall-clock sleeps."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import heapq


class VirtualClock:
    """Discrete-event virtual clock in milliseconds."""

    def __init__(self, start_ms: int = 0) -> None:
        self._now_ms = int(start_ms)
        self._seq = 0
        self._heap: list[tuple[int, int, Callable[[], Awaitable[None] | None]]] = []

    @property
    def now_ms(self) -> int:
        return self._now_ms

    def schedule(self, delay_ms: int, callback: Callable[[], Awaitable[None] | None]) -> None:
        at = self._now_ms + max(0, int(delay_ms))
        self.schedule_at(at, callback)

    def schedule_at(self, at_ms: int, callback: Callable[[], Awaitable[None] | None]) -> None:
        self._seq += 1
        heapq.heappush(self._heap, (max(self._now_ms, int(at_ms)), self._seq, callback))

    async def wait_event(self, event: asyncio.Event, timeout_s: float) -> bool:
        """Virtual-clock-aware wait for SideEffectBarrier micro-wait tests."""
        if event.is_set():
            return True
        deadline = self._now_ms + max(1, int(round(timeout_s * 1000)))
        while not event.is_set() and self._heap and self._heap[0][0] <= deadline:
            await self.step_one()
        if not event.is_set() and self._now_ms < deadline:
            self._now_ms = deadline
        return event.is_set()

    async def step_one(self) -> bool:
        if not self._heap:
            return False
        at_ms, _seq, callback = heapq.heappop(self._heap)
        if at_ms > self._now_ms:
            self._now_ms = at_ms
        res = callback()
        if asyncio.iscoroutine(res) or isinstance(res, asyncio.Future):
            await res
        return True

    async def run_until(self, end_ms: int, *, max_steps: int = 5000) -> int:
        steps = 0
        while self._heap and self._heap[0][0] <= int(end_ms) and steps < max_steps:
            await self.step_one()
            steps += 1
        if int(end_ms) > self._now_ms:
            self._now_ms = int(end_ms)
        return steps

    async def drain(self, *, max_steps: int = 5000) -> int:
        steps = 0
        while self._heap and steps < max_steps:
            await self.step_one()
            steps += 1
        return steps
