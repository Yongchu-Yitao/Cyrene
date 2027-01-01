"""PreToolUse side-effect commit barrier for optimistic pseudo-full-duplex execution."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

READ_ONLY_ASSISTANT_TOOLS = frozenset({
    "task_list",
    "task_inspect",
    "task_load_context",
    "remote_devices_status",
    "search_context",
    "SearchKnowledge",
    "SearchLibrary",
    "WebSearch",
    "schedule.list",
    "schedule.runs",
    "card.get",
    "card.list",
    "Read",
})

MUTATING_ASSISTANT_TOOLS = frozenset({
    "task_start",
    "task_update",
    "task_stop",
    "task_answer_question",
    "work_device_transfer",
    "send_file",
    "schedule.create",
    "schedule.edit",
    "schedule.pause",
    "schedule.resume",
    "schedule.cancel",
    "card.create",
    "card.update",
    "card.pin",
    "card.archive",
    "Write",
    "Edit",
    "Trash",
})


@dataclass
class _SessionBarrierState:
    pending_count: int = 0
    fragment_pending: bool = False
    settled_event: asyncio.Event = field(default_factory=asyncio.Event)
    generation: int = 1
    preempted_for_generation: int = 0

    def __post_init__(self) -> None:
        self.settled_event.set()


class SideEffectBarrier:
    """Hold mutating tools briefly (<=350ms) while parallel arbitration is in flight.

    Read-only tools and LLM token streaming bypass the barrier with 0ms latency.
    If arbitration settles as PREEMPT_PIVOT or PREEMPT_STOP, the mutating tool
    is blocked cleanly before creating redundant tasks or side effects.
    """

    def __init__(
        self,
        *,
        max_wait_s: float = 0.35,
        wait_fn: Callable[[asyncio.Event, float], Awaitable[bool]] | None = None,
    ) -> None:
        self.max_wait_s = max(0.01, float(max_wait_s))
        self._wait_fn = wait_fn
        self._states: dict[str, _SessionBarrierState] = {}

    def _state(self, session_id: str) -> _SessionBarrierState:
        state = self._states.get(session_id)
        if state is None:
            state = _SessionBarrierState()
            self._states[session_id] = state
        return state

    def sync_generation(self, session_id: str, generation: int) -> None:
        state = self._state(session_id)
        target = int(generation)
        if target > state.generation:
            state.generation = target
        if state.preempted_for_generation > 0 and state.preempted_for_generation < target:
            state.preempted_for_generation = 0

    def acknowledge_generation(self, session_id: str, generation: int) -> None:
        """Clear any stale preemption latch once a new generation or post-guidance step starts."""
        state = self._state(session_id)
        target = int(generation)
        if target > state.generation:
            state.generation = target
        if state.preempted_for_generation > 0 and state.preempted_for_generation <= target:
            state.preempted_for_generation = 0

    def set_fragment_pending(self, session_id: str, pending: bool) -> None:
        state = self._state(session_id)
        state.fragment_pending = bool(pending)
        self._refresh_event(state)

    def begin_arbitration(self, session_id: str) -> None:
        state = self._state(session_id)
        state.pending_count += 1
        self._refresh_event(state)

    def end_arbitration(
        self,
        session_id: str,
        *,
        preempted: bool = False,
        new_generation: int | None = None,
    ) -> None:
        state = self._state(session_id)
        prev_generation = state.generation
        bumped = new_generation is not None and int(new_generation) > prev_generation
        if bumped:
            state.generation = int(new_generation)
        if preempted:
            # Latch ONLY the superseded generation, never the newly bumped generation,
            # so the newly started turn/step can execute its own mutating tools freely.
            state.preempted_for_generation = prev_generation if bumped else state.generation
        state.pending_count = max(0, state.pending_count - 1)
        self._refresh_event(state)

    def has_pending(self, session_id: str) -> bool:
        state = self._states.get(session_id)
        if state is None:
            return False
        return state.pending_count > 0 or state.fragment_pending

    @staticmethod
    def _refresh_event(state: _SessionBarrierState) -> None:
        if state.pending_count > 0 or state.fragment_pending:
            state.settled_event.clear()
        else:
            state.settled_event.set()

    @staticmethod
    def is_read_only_tool(tool_name: str, *, declared_read_only: bool = False) -> bool:
        if declared_read_only:
            return True
        name = str(tool_name or "").strip()
        if name in READ_ONLY_ASSISTANT_TOOLS:
            return True
        if name in MUTATING_ASSISTANT_TOOLS:
            return False
        return False

    async def gate_tool(
        self,
        session_id: str,
        tool_name: str,
        *,
        declared_read_only: bool = False,
        observed_generation: int | None = None,
    ) -> dict[str, Any]:
        """Return PreToolUse decision dict: allow or block if preempted during micro-barrier."""
        if self.is_read_only_tool(tool_name, declared_read_only=declared_read_only):
            return {"decision": "allow"}

        state = self._state(session_id)
        baseline_gen = state.generation if observed_generation is None else int(observed_generation)

        if state.pending_count > 0 or state.fragment_pending:
            if self._wait_fn is not None:
                await self._wait_fn(state.settled_event, self.max_wait_s)
            else:
                try:
                    await asyncio.wait_for(state.settled_event.wait(), timeout=self.max_wait_s)
                except TimeoutError:
                    pass

        if state.generation > baseline_gen or (
            state.preempted_for_generation >= baseline_gen and state.preempted_for_generation > 0
        ):
            # Consume the one-shot preemption latch for this superseded generation so
            # the newly started generation can execute its own tools freely.
            if state.preempted_for_generation <= baseline_gen:
                state.preempted_for_generation = 0
            return {
                "decision": "block",
                "reason": "superseded_by_user_preemption",
                "message": (
                    f"Blocked '{tool_name}' before side effects because new user instructions "
                    "preempted the current turn."
                ),
            }
        return {"decision": "allow"}
