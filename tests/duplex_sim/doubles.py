"""Deterministic simulation doubles for DuplexCoordinator, audio playback, and tasks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from cyrene.plugins.builtin.cyrene_duplex.coordinator import DuplexCoordinator
from cyrene.plugins.builtin.cyrene_duplex.deliver import DeliveryBatch
from cyrene.plugins.builtin.cyrene_duplex.models import PlaybackWatermark

from .clock import VirtualClock


@dataclass
class SimAuditLog:
    """Authoritative telemetry recorded by the simulator for invariant verification."""

    events: list[dict[str, Any]] = field(default_factory=list)
    model_cancel_count: int = 0
    task_cancel_count: int = 0
    executed_mutating_tools: list[dict[str, Any]] = field(default_factory=list)
    blocked_mutating_tools: list[dict[str, Any]] = field(default_factory=list)
    partial_assistant_records: list[dict[str, Any]] = field(default_factory=list)
    delivered_batches: list[dict[str, Any]] = field(default_factory=list)
    stale_discarded_events: list[dict[str, Any]] = field(default_factory=list)
    permission_answers: list[dict[str, Any]] = field(default_factory=list)
    clarification_answers: list[dict[str, Any]] = field(default_factory=list)
    started_main_turns: list[dict[str, Any]] = field(default_factory=list)
    boundary_followups: list[dict[str, Any]] = field(default_factory=list)
    amended_tasks: list[dict[str, Any]] = field(default_factory=list)
    side_replies: list[dict[str, Any]] = field(default_factory=list)
    context_mutations: list[dict[str, Any]] = field(default_factory=list)
    dropped_409_inputs: list[str] = field(default_factory=list)


class FakeAudioClient:
    """Simulates a 4.5 chars/sec API voice playback ring with <40ms local flush & watermark."""

    def __init__(self, clock: VirtualClock, *, chars_per_sec: float = 4.5) -> None:
        self.clock = clock
        self.chars_per_sec = chars_per_sec
        self.active_utterance_id: str = ""
        self.active_generation: int = 0
        self.buffered_text: str = ""
        self.playback_started_ms: int = 0
        self.flushed_at_ms: list[int] = []
        self.played_chars_at_last_flush: int = 0

    def on_frame(self, frame: dict[str, Any]) -> None:
        ftype = frame.get("type")
        if ftype == "assistant.delta":
            gen = int(frame.get("generation") or 0)
            utt = str(frame.get("utterance_id") or "")
            if utt != self.active_utterance_id or gen > self.active_generation:
                self.active_utterance_id = utt
                self.active_generation = gen
                self.buffered_text = ""
                self.playback_started_ms = self.clock.now_ms
            self.buffered_text += str(frame.get("delta") or "")
        elif ftype == "output.flush":
            self.played_chars_at_last_flush = self.current_played_chars()
            self.flushed_at_ms.append(self.clock.now_ms)
            self.active_generation = max(self.active_generation, int(frame.get("min_generation") or 0))
            self.buffered_text = ""
            self.active_utterance_id = ""

    def current_played_chars(self) -> int:
        if not self.buffered_text:
            return 0
        elapsed_s = max(0.0, (self.clock.now_ms - self.playback_started_ms) / 1000.0)
        return min(len(self.buffered_text), int(elapsed_s * self.chars_per_sec))

    def watermark(self) -> PlaybackWatermark:
        played = self.current_played_chars()
        return PlaybackWatermark(
            utterance_id=self.active_utterance_id,
            generation=self.active_generation,
            played_chars=played,
            played_ms=max(0, self.clock.now_ms - self.playback_started_ms),
        )


class SimDuplexHostPort:
    """Deterministic in-memory host satisfying DuplexHostPort for all 10 scenarios."""

    def __init__(self, clock: VirtualClock, audit: SimAuditLog) -> None:
        self.clock = clock
        self.audit = audit
        self.coordinator: DuplexCoordinator | None = None
        self.status_by_session: dict[str, str] = {}
        self.pending_question_by_session: dict[str, dict[str, Any] | None] = {}
        self.active_context_by_session: dict[str, str] = {"assistant_global": "ctx_main"}
        self.recent_messages: list[dict[str, Any]] = []
        self.force_seal_race_once: bool = False
        self.stopped_tasks: list[str] = []

    def bind(self, coordinator: DuplexCoordinator) -> None:
        self.coordinator = coordinator
        coordinator.add_trace_listener(self._on_trace)

    def _on_trace(self, frame: dict[str, Any]) -> None:
        self.audit.events.append(frame)
        ftype = frame.get("type")
        if ftype == "task.stale_discarded":
            self.audit.stale_discarded_events.append(frame)
        elif ftype == "side.reply.done":
            self.audit.side_replies.append(frame)

    def session_status(self, session_id: str) -> str:
        return self.status_by_session.get(session_id, "idle")

    def live_pending_question(self, session_id: str) -> dict[str, Any] | None:
        return self.pending_question_by_session.get(session_id)

    def read_only_context_snapshot(self, session_id: str) -> dict[str, Any]:
        return {
            "chat_id": session_id,
            "active_context_id": self.active_context_by_session.get(session_id, ""),
            "context_catalog": [
                {"context_id": self.active_context_by_session.get(session_id, ""), "title": "Main", "active": True}
            ],
            "recent_messages": list(self.recent_messages[-8:]),
            "checkpoint": {"status": self.session_status(session_id)},
        }

    async def start_main_turn(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
    ) -> dict[str, Any]:
        self.status_by_session[session_id] = "running"
        self.recent_messages.append({"role": "user", "content": text})
        record = {
            "session_id": session_id,
            "text": text,
            "client_request_id": client_request_id,
            "generation": generation,
            "at_ms": self.clock.now_ms,
        }
        self.audit.started_main_turns.append(record)
        return {"run_id": f"run_{client_request_id}", "status": "started"}

    async def admit_boundary_followup(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
    ) -> dict[str, Any]:
        if self.force_seal_race_once:
            self.force_seal_race_once = False
            self.status_by_session[session_id] = "idle"
            return {"status": "chat_not_running", "promoted_to_next_turn": True}
        record = {
            "session_id": session_id,
            "text": text,
            "client_request_id": client_request_id,
            "generation": generation,
            "at_ms": self.clock.now_ms,
        }
        self.audit.boundary_followups.append(record)
        return {"queued": True, "delivery_mode": "boundary"}

    async def admit_preempt_pivot(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
        spoken_watermark: dict[str, Any],
    ) -> dict[str, Any]:
        if self.force_seal_race_once:
            self.force_seal_race_once = False
            self.status_by_session[session_id] = "idle"
            return {"status": "chat_not_running", "promoted_to_next_turn": True}
        self.audit.model_cancel_count += 1
        kept_text = str(spoken_watermark.get("kept_text") or "")
        if kept_text:
            self.audit.partial_assistant_records.append({
                "session_id": session_id,
                "generation": generation,
                "content": kept_text,
                "spoken_chars": len(kept_text),
                "at_ms": self.clock.now_ms,
            })
            self.recent_messages.append({"role": "assistant", "content": kept_text, "partial": True, "interrupted": True})
        self.recent_messages.append({"role": "user", "content": text})
        self.audit.started_main_turns.append({
            "session_id": session_id,
            "text": text,
            "client_request_id": client_request_id,
            "generation": generation,
            "preempt_pivot": True,
            "at_ms": self.clock.now_ms,
        })
        return {"queued": True, "delivery_mode": "preempt"}

    async def interrupt_main_turn(self, session_id: str, *, reason: str) -> bool:
        self.audit.model_cancel_count += 1
        self.status_by_session[session_id] = "idle"
        return True

    async def answer_pending(
        self,
        session_id: str,
        question_id: str,
        answer_text: str,
        *,
        ui_action: bool,
    ) -> dict[str, Any]:
        pending = self.pending_question_by_session.get(session_id) or {}
        kind = str(pending.get("kind") or "clarification")
        entry = {
            "session_id": session_id,
            "question_id": question_id,
            "kind": kind,
            "answer": answer_text,
            "ui_action": ui_action,
            "at_ms": self.clock.now_ms,
        }
        if kind != "clarification":
            self.audit.permission_answers.append(entry)
        else:
            self.audit.clarification_answers.append(entry)
        self.pending_question_by_session[session_id] = None
        self.status_by_session[session_id] = "running"
        return {"ok": True}

    async def amend_task(
        self,
        owner_session_id: str,
        task_id: str,
        message: str,
        *,
        request_id: str,
    ) -> dict[str, Any]:
        self.audit.amended_tasks.append({
            "owner_session_id": owner_session_id,
            "task_id": task_id,
            "message": message,
            "request_id": request_id,
            "at_ms": self.clock.now_ms,
        })
        return {"ok": True, "status": "queued"}

    async def stop_task(self, owner_session_id: str, task_id: str) -> bool:
        self.audit.task_cancel_count += 1
        self.stopped_tasks.append(task_id)
        return True

    async def deliver_batch_to_assistant(self, session_id: str, batch: DeliveryBatch) -> bool:
        self.audit.delivered_batches.append({
            "session_id": session_id,
            "event_ids": batch.event_ids,
            "task_ids": batch.task_ids,
            "priority": batch.highest_priority,
            "summary": batch.summary_text,
            "items": [item.as_dict() for item in batch.items],
            "at_ms": self.clock.now_ms,
        })
        return True

    async def attempt_mutating_tool(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
        *,
        observed_generation: int,
    ) -> dict[str, Any]:
        """Simulate a PreToolUse SideEffectBarrier check before executing a mutating tool."""
        assert self.coordinator is not None
        decision = await self.coordinator.barrier.gate_tool(
            session_id,
            tool_name,
            declared_read_only=False,
            observed_generation=observed_generation,
        )
        record = {
            "tool": tool_name,
            "args": args,
            "decision": decision["decision"],
            "observed_generation": observed_generation,
            "at_ms": self.clock.now_ms,
        }
        if decision["decision"] == "block":
            self.audit.blocked_mutating_tools.append(record)
        else:
            self.audit.executed_mutating_tools.append(record)
        return decision
