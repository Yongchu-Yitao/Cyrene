"""WorkChannelBridge: owns work-channel turns, task lifecycle, fences, and floor-gap deliveries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import logging
from typing import Any
from uuid import uuid4

from .arbitrator import ArbitrationContext
from .audio_floor import AudioFloorManager
from .barrier import SideEffectBarrier
from .deliver import DeliverArbiter, DeliveryBatch
from .intake import reconcile_spoken_prefix
from .models import ArbitrationDecision, ArbitrationUnit, FloorState, SteeringDecision, TaskLedgerEntry
from .runtime_state import DuplexHostPort, NON_WORK_DIRECT_TOOLS, SessionRuntime, host_session_status
from .store import DuplexStore

logger = logging.getLogger(__name__)

EmitFrameFn = Callable[..., dict[str, Any]]
ScheduleFn = Callable[[int, Callable[[], Awaitable[None]]], Any]


class WorkChannelBridge:
    """Bridges duplex steering decisions and background task events to Cyrene's Work Channel."""

    def __init__(
        self,
        store: DuplexStore,
        host: DuplexHostPort,
        *,
        barrier: SideEffectBarrier,
        deliver: DeliverArbiter,
        audio_floor: AudioFloorManager,
        emit_frame: EmitFrameFn,
        now_ms_fn: Callable[[], int],
        schedule_fn: ScheduleFn | None = None,
    ) -> None:
        self.store = store
        self.host = host
        self.barrier = barrier
        self.deliver = deliver
        self.audio_floor = audio_floor
        self._emit = emit_frame
        self._now_ms = now_ms_fn
        self._schedule_fn = schedule_fn

    def on_turn_started(self, rt: SessionRuntime) -> int:
        gen = self.store.get_generation(rt.session_id)
        rt.active_turn_generation = gen
        self.barrier.acknowledge_generation(rt.session_id, gen)
        return gen

    def on_guidance_applied(self, rt: SessionRuntime, *, run_id: str = "") -> int:
        if run_id:
            rt.active_run_id = run_id
        gen = self.store.get_generation(rt.session_id)
        rt.active_turn_generation = gen
        self.barrier.acknowledge_generation(rt.session_id, gen)
        return gen

    def on_tool_preparing(self, rt: SessionRuntime, tool_name: str, summary: str = "") -> None:
        name = str(tool_name or "").strip()
        rt.pending_tool_summary = f"{name}: {summary}" if summary else name
        if name and name not in NON_WORK_DIRECT_TOOLS:
            rt.work_turn_used_tools = True
            if name not in rt.active_tools:
                rt.active_tools.append(name)

    def on_main_tool_started(self, rt: SessionRuntime, tool_name: str, *, run_id: str = "") -> None:
        if run_id:
            rt.active_run_id = run_id
        name = str(tool_name or "").strip()
        if name:
            rt.pending_tool_summary = name
            if name not in NON_WORK_DIRECT_TOOLS:
                rt.work_turn_used_tools = True
                if name not in rt.active_tools:
                    rt.active_tools.append(name)

    def on_main_tool_finished(self, rt: SessionRuntime, tool_name: str, *, run_id: str = "") -> None:
        if run_id:
            rt.active_run_id = run_id
        name = str(tool_name or "").strip()
        if name and name in rt.active_tools:
            rt.active_tools.remove(name)
        if not rt.active_tools:
            rt.pending_tool_summary = ""

    def erect_preemption_fence(
        self,
        rt: SessionRuntime,
        *,
        decision: ArbitrationDecision,
        session_status: str,
    ) -> tuple[int | None, bool]:
        """Bump generation and mark superseded tasks BEFORE releasing SideEffectBarrier."""
        should_preempt_work = (
            decision.decision == SteeringDecision.PREEMPT_PIVOT
            or bool(decision.interrupt_main_turn or decision.cancel_target_tasks)
        )
        if decision.decision not in {SteeringDecision.PREEMPT_PIVOT, SteeringDecision.PREEMPT_STOP} or not should_preempt_work:
            return None, False
        new_gen = self.store.bump_generation(rt.session_id)
        preempted = bool((decision.interrupt_main_turn and session_status == "running") or decision.cancel_target_tasks)
        if decision.cancel_target_tasks:
            for task_id in decision.target_task_ids:
                updated = self.store.supersede_task(task_id, reason=decision.reason_code or "user_pivot")
                if updated is not None:
                    self._emit(rt.session_id, "task.ledger.patch", {"task": updated.as_dict()}, generation=new_gen)
        return new_gen, preempted

    async def apply_work_decision(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        decision: ArbitrationDecision,
        context: ArbitrationContext,
        effective_gen: int,
    ) -> None:
        primary_req_id = unit.client_request_ids[0]
        if decision.decision == SteeringDecision.AMEND_TASK:
            await self._apply_amend_task(rt, unit=unit, decision=decision, effective_gen=effective_gen)
            return
        if decision.decision == SteeringDecision.ANSWER_PENDING:
            await self._apply_answer_pending(rt, unit=unit, context=context)
            return
        if decision.decision == SteeringDecision.COALESCED_FOLLOWUP:
            await self._apply_coalesced_followup(rt, unit=unit, primary_req_id=primary_req_id, effective_gen=effective_gen)
            return
        if (
            decision.decision == SteeringDecision.PREEMPT_STOP
            and not decision.interrupt_main_turn
            and not decision.cancel_target_tasks
        ):
            self.audio_floor.mute_speech_keep_working(
                rt,
                generation=effective_gen,
                reason=decision.reason_code or "mute_speech_keep_working",
            )
            await self.record_user_interruption(rt, unit, primary_req_id, effective_gen)
            return
        await self._apply_preempt_work(rt, unit=unit, decision=decision, primary_req_id=primary_req_id, effective_gen=effective_gen)

    async def _apply_amend_task(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        decision: ArbitrationDecision,
        effective_gen: int,
    ) -> None:
        primary_req_id = unit.client_request_ids[0]
        for task_id in decision.target_task_ids:
            await self.host.amend_task(rt.session_id, task_id, unit.merged_text, request_id=f"{primary_req_id}:{task_id}")
            entry = self.store.get_task(task_id)
            if entry is not None:
                self._emit(rt.session_id, "task.ledger.patch", {"task": entry.as_dict()}, generation=effective_gen)

    async def _apply_answer_pending(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
    ) -> None:
        pending = context.pending_question or {}
        question_id = str(unit.target_id or pending.get("id") or "")
        answer_text = str(unit.action_payload.get("answer") or unit.merged_text or unit.action or "")
        if question_id:
            await self.host.answer_pending(rt.session_id, question_id, answer_text, ui_action=(unit.modality == "ui_action"))

    async def _apply_coalesced_followup(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        primary_req_id: str,
        effective_gen: int,
    ) -> None:
        if await host_session_status(self.host, rt.session_id) == "running":
            res = await self.host.admit_boundary_followup(
                rt.session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
                generation=effective_gen,
            )
            if not (res.get("promoted_to_next_turn") or res.get("status") == "chat_not_running"):
                return
        rt.reset_work_cycle(request=unit.merged_text)
        rt.active_turn_generation = effective_gen
        self.barrier.acknowledge_generation(rt.session_id, effective_gen)
        await self.host.start_main_turn(
            rt.session_id,
            unit.merged_text,
            client_request_id=primary_req_id,
            attachments=list(unit.attachments),
            generation=effective_gen,
        )

    async def _apply_preempt_work(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        decision: ArbitrationDecision,
        primary_req_id: str,
        effective_gen: int,
    ) -> None:
        rt.mute_current_turn_tts = False
        rt.user_muted_turn_tts = False
        rt.muted_turn_run_id = ""
        rt.active_side_id = ""
        watermark = unit.watermark or rt.latest_watermark
        delivered_prefix, kept_chars = reconcile_spoken_prefix(rt.active_utterance, watermark)
        truncated_id = rt.active_utterance.utterance_id if rt.active_utterance is not None else rt.active_tts_utterance_id
        rt.floor_state = "flushing"
        self.store.set_floor_state(rt.session_id, "flushing")
        await self.audio_floor.abort_tts_below(rt, effective_gen)
        self._emit(
            rt.session_id,
            "output.flush",
            {
                "min_generation": effective_gen,
                "min_audio_epoch": rt.audio_epoch,
                "truncated_utterance_id": truncated_id,
                "kept_chars": kept_chars,
                "kept_text": delivered_prefix,
                "reason": decision.reason_code or decision.decision.value.lower(),
            },
            generation=effective_gen,
        )
        self.barrier.sync_generation(rt.session_id, effective_gen)
        if decision.cancel_target_tasks:
            for task_id in decision.target_task_ids:
                await self.host.stop_task(rt.session_id, task_id)

        if decision.decision == SteeringDecision.PREEMPT_STOP:
            if decision.interrupt_main_turn and await host_session_status(self.host, rt.session_id) == "running":
                await self.host.interrupt_main_turn(rt.session_id, reason=decision.reason_code or "user_stop")
            await self.record_user_interruption(rt, unit, primary_req_id, effective_gen)
            rt.active_utterance = None
            rt.talk_prefix_snapshot = None
            rt.floor_state = "idle"
            rt.idle_since_ms = self._now_ms()
            self.store.set_floor_state(rt.session_id, "idle", active_utterance_id="")
            return

        rt.reset_work_cycle(request=unit.merged_text)
        watermark_payload = {
            "display_chars": kept_chars,
            "kept_text": delivered_prefix,
            "generation": effective_gen,
            "preserve_partial_prefix": True,
        }
        if await host_session_status(self.host, rt.session_id) == "running":
            res = await self.host.admit_preempt_pivot(
                rt.session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
                generation=effective_gen,
                spoken_watermark=watermark_payload,
            )
            if not (res.get("promoted_to_next_turn") or res.get("status") == "chat_not_running"):
                return
        rt.active_turn_generation = effective_gen
        self.barrier.acknowledge_generation(rt.session_id, effective_gen)
        await self.host.start_main_turn(
            rt.session_id,
            unit.merged_text,
            client_request_id=primary_req_id,
            attachments=list(unit.attachments),
            generation=effective_gen,
        )

    async def record_user_interruption(
        self,
        rt: SessionRuntime,
        unit: ArbitrationUnit,
        primary_req_id: str,
        generation: int,
    ) -> None:
        if unit.modality == "ui_action" or (not unit.merged_text.strip() and not unit.attachments):
            return
        recorder = getattr(self.host, "record_user_interruption", None)
        if not callable(recorder):
            return
        try:
            saved_user_msg = await recorder(
                rt.session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
            )
            if isinstance(saved_user_msg, Mapping):
                self._emit(
                    rt.session_id,
                    "user.message.saved",
                    {"client_request_id": primary_req_id, "user_message": dict(saved_user_msg)},
                    generation=generation,
                )
        except Exception:
            logger.warning("Failed to persist user interruption message for %s", rt.session_id, exc_info=True)

    def on_task_lifecycle(
        self,
        operation: str,
        owner_session_id: str,
        task_id: str,
        details: Mapping[str, Any],
    ) -> TaskLedgerEntry | None:
        if operation == "session_create":
            entry = self.store.upsert_task(
                task_id=task_id,
                owner_session_id=owner_session_id,
                origin_context_id=str(details.get("origin_context_id") or ""),
                title=str(details.get("title") or ""),
                status="running",
                latest_run_id=str((details.get("result") or {}).get("run_id") or ""),
                last_milestone="started",
            )
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
            return entry
        if operation == "session_stop":
            entry = self.store.upsert_task(task_id=task_id, owner_session_id=owner_session_id, status="cancelling", last_milestone="stopped")
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
            return entry
        if operation == "session_send_message":
            entry = self.store.upsert_task(task_id=task_id, owner_session_id=owner_session_id, status="running", last_milestone="updated")
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
            return entry
        return None

    async def handle_task_event(
        self,
        rt: SessionRuntime,
        task_id: str,
        event: Mapping[str, Any],
        *,
        event_id: str = "",
        event_task_generation: int | None = None,
    ) -> bool:
        resolved_event_id = event_id or f"dlv_{task_id}_{event.get('run_id') or ''}_{event.get('node_id') or uuid4().hex[:8]}"
        outcome, item = self.deliver.accept_task_event(
            session_id=rt.session_id,
            task_id=task_id,
            event_id=resolved_event_id,
            event=event,
            now_ms=self._now_ms(),
            event_task_generation=event_task_generation,
        )
        if outcome == "discarded_stale":
            self._emit(
                rt.session_id,
                "task.stale_discarded",
                {
                    "event_id": item.event_id,
                    "task_id": task_id,
                    "task_generation": item.task_generation,
                    "reason": item.payload.get("fence_reason", "stale"),
                },
            )
            return True
        entry = self.store.get_task(task_id)
        if entry is not None:
            self._emit(rt.session_id, "task.ledger.patch", {"task": entry.as_dict()})
        self.schedule_delivery_check(rt)
        return True

    def schedule_delivery_check(self, rt: SessionRuntime) -> None:
        release_at = self.deliver.next_release_time_ms(
            rt.session_id,
            idle_since_ms=rt.idle_since_ms,
            voice_mode=rt.voice_mode,
        )
        if release_at is None:
            return
        delay_ms = max(0, release_at - self._now_ms())
        if self._schedule_fn is not None:
            self._schedule_fn(delay_ms, lambda: self.try_release_deliveries(rt))
            return
        if rt.deliver_timer is not None and not rt.deliver_timer.done():
            rt.deliver_timer.cancel()

        async def _wait_and_deliver() -> None:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                await self.try_release_deliveries(rt)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Duplex delivery release failed for %s", rt.session_id)

        rt.deliver_timer = asyncio.create_task(_wait_and_deliver())

    async def try_release_deliveries(self, rt: SessionRuntime, *, force_flush: bool = False) -> DeliveryBatch | None:
        status = await host_session_status(self.host, rt.session_id)
        effective_floor: FloorState = (
            "main_streaming" if status == "running" and rt.floor_state == "idle" else rt.floor_state
        )
        batch = self.deliver.collect_ready_batch(
            rt.session_id,
            floor_state=effective_floor,
            input_active=rt.coalescer.input_active or rt.coalescer.has_pending,
            idle_since_ms=rt.idle_since_ms,
            now_ms=self._now_ms(),
            voice_mode=rt.voice_mode,
            force_flush=force_flush,
        )
        if batch is None:
            return None
        rt.floor_state = "delivering"
        self.store.set_floor_state(rt.session_id, "delivering")
        self._emit(
            rt.session_id,
            "delivery.notice",
            {
                "event_ids": batch.event_ids,
                "task_ids": batch.task_ids,
                "priority": batch.highest_priority,
                "summary": batch.summary_text,
                "items": [item.as_dict() for item in batch.items],
            },
        )
        try:
            await self.host.deliver_batch_to_assistant(rt.session_id, batch)
        except Exception:
            self.store.mark_deliveries_state(batch.event_ids, "pending")
            logger.exception("Failed to dispatch duplex delivery batch to %s", rt.session_id)
            raise
        finally:
            if rt.floor_state == "delivering":
                rt.floor_state = "idle"
                rt.idle_since_ms = self._now_ms()
                self.store.set_floor_state(rt.session_id, "idle")
        return batch


__all__ = ["WorkChannelBridge"]
