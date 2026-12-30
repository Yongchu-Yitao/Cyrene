"""DuplexCoordinator: thin facade composing AudioFloorManager, TalkEnginePort, and WorkChannelBridge."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import logging
import time
from typing import Any
from uuid import uuid4

from cyrene.localization import localized

from .arbitrator import ArbitrationContext, ParallelArbitrator
from .audio_floor import AudioFloorManager
from .barrier import SideEffectBarrier
from .deliver import DeliverArbiter, DeliveryBatch, HoldController
from .intake import IntakeCoalescer
from .models import (
    ArbitrationDecision,
    ArbitrationUnit,
    DuplexFrame,
    DuplexInput,
    PlaybackWatermark,
    SpokenSegment,
    SteeringDecision,
    TaskLedgerEntry,
    UtteranceProjection,
)
from .runtime_state import (
    DuplexHostPort,
    MAX_REPLAY_FRAMES,
    NON_WORK_DIRECT_TOOLS,
    SessionRuntime,
    TalkPrefixSnapshot,
    host_live_pending_question,
    host_read_only_context_snapshot,
    host_session_status,
)
from .side_responder import SideResponder, build_frozen_talk_snapshot
from .store import DuplexStore
from .talk_engine import CascadedStreamingTalkEngine, TalkEnginePort, UnifiedStreamCallable
from .voice_adapters import ApiVoiceCapabilities, VoiceSentenceBuffer
from .voice_ports import ApiVoiceEgressPort, ApiVoiceIngressPort, NullApiVoiceEgress
from .work_bridge import WorkChannelBridge

logger = logging.getLogger(__name__)
_SessionRuntime = SessionRuntime


class _SideStreamRelay:
    """Routes incremental side-reply deltas to WS frames and audio_epoch-fenced TTS."""

    def __init__(
        self,
        *,
        rt: SessionRuntime,
        side_id: str,
        generation: int,
        audio_floor: AudioFloorManager,
        emit_frame: Callable[..., dict[str, Any]],
    ) -> None:
        self.rt = rt
        self.side_id = side_id
        self.generation = generation
        self.audio_floor = audio_floor
        self._emit = emit_frame
        self.streamed_chunks: list[str] = []
        self._sentence_buf = VoiceSentenceBuffer()
        self._seg_id = 0
        self._tts_prepared = False
        self.audio_epoch: int | None = None

    def is_current(self) -> bool:
        return self.rt.active_side_id == self.side_id

    def prepare_tts(self, *, force_reset: bool = False) -> None:
        if not self.rt.voice_mode or not self.is_current():
            return
        if self._tts_prepared and not force_reset:
            return
        self._tts_prepared = True
        self.audio_epoch = self.audio_floor.supersede_tts_audio(
            self.rt,
            reason="new_side_reply",
            new_utterance_id=self.side_id,
            min_generation=self.generation,
            emit_flush=True,
        )

    def on_reset(self) -> None:
        self.streamed_chunks.clear()
        self._sentence_buf.reset()
        self._seg_id = 0
        if self._tts_prepared:
            self.prepare_tts(force_reset=True)

    def on_delta(self, delta: str) -> None:
        if not self.is_current():
            return
        chunk = str(delta or "")
        if not chunk:
            return
        self.streamed_chunks.append(chunk)
        self._emit(self.rt.session_id, "side.reply.delta", {"side_id": self.side_id, "delta": chunk}, generation=self.generation)
        if not self.rt.voice_mode:
            return
        self.prepare_tts()
        for spoken_text, start_char, end_char in self._sentence_buf.push_delta(chunk):
            seg = SpokenSegment(segment_id=self._seg_id, spoken_text=spoken_text, display_start=start_char, display_end=end_char)
            self._seg_id += 1
            self.audio_floor.enqueue_tts_segment(self.rt, self.generation, self.side_id, seg, audio_epoch=self.audio_epoch)

    def finalize_audio(self, reply_text: str) -> None:
        streamed_text = "".join(self.streamed_chunks).strip()
        if streamed_text and streamed_text == reply_text.strip():
            if self.rt.voice_mode and self._tts_prepared and self.is_current():
                for spoken_text, start_char, end_char in self._sentence_buf.flush():
                    seg = SpokenSegment(segment_id=self._seg_id, spoken_text=spoken_text, display_start=start_char, display_end=end_char)
                    self._seg_id += 1
                    self.audio_floor.enqueue_tts_segment(self.rt, self.generation, self.side_id, seg, audio_epoch=self.audio_epoch)
                self.audio_floor.finish_tts_utterance(self.rt, self.generation, self.side_id, audio_epoch=self.audio_epoch)
            return
        if not streamed_text and reply_text:
            self._emit(self.rt.session_id, "side.reply.delta", {"side_id": self.side_id, "delta": reply_text}, generation=self.generation)
        if self.rt.voice_mode and reply_text and self.is_current():
            self.prepare_tts(force_reset=bool(streamed_text))
            self.audio_floor.enqueue_tts_text(self.rt, self.generation, self.side_id, reply_text, audio_epoch=self.audio_epoch)


def _ensure_frozen_talk_prefix(
    rt: SessionRuntime,
    *,
    context_snapshot: Mapping[str, Any],
    active_tasks: tuple[TaskLedgerEntry, ...],
    ongoing_work: Mapping[str, Any],
    now_ms: int,
) -> TalkPrefixSnapshot:
    existing = rt.talk_prefix_snapshot
    if existing is not None and existing.work_epoch == rt.work_epoch and existing.run_id == rt.active_run_id:
        return existing
    frozen = TalkPrefixSnapshot(
        work_epoch=rt.work_epoch,
        run_id=rt.active_run_id,
        frozen_snapshot_json=build_frozen_talk_snapshot(
            context_snapshot=context_snapshot,
            active_tasks=active_tasks,
            ongoing_work=ongoing_work,
        ),
        frozen_at_ms=now_ms,
    )
    rt.talk_prefix_snapshot = frozen
    return frozen


class DuplexCoordinator:
    """Central pseudo-full-duplex control plane for Cyrene's personal assistant."""

    def __init__(
        self,
        store: DuplexStore,
        host: DuplexHostPort,
        *,
        arbitrator: ParallelArbitrator | None = None,
        barrier: SideEffectBarrier | None = None,
        deliver: DeliverArbiter | None = None,
        hold: HoldController | None = None,
        side_responder: SideResponder | None = None,
        talk_engine: TalkEnginePort | None = None,
        unified_stream_call: UnifiedStreamCallable | None = None,
        voice_ingress: ApiVoiceIngressPort | None = None,
        voice_egress: ApiVoiceEgressPort | None = None,
        voice_capabilities_fn: Callable[[], ApiVoiceCapabilities] | None = None,
        now_ms_fn: Callable[[], int] | None = None,
        schedule_fn: Callable[[int, Callable[[], Awaitable[None]]], Any] | None = None,
        complete_window_ms: int = 120,
        fragment_window_ms: int = 650,
        voice_wake_delay_ms: int = 5000,
    ) -> None:
        self.store = store
        self.host = host
        self.arbitrator = arbitrator or ParallelArbitrator()
        self.barrier = barrier or SideEffectBarrier()
        self.deliver = deliver or DeliverArbiter(store)
        self.hold = hold or HoldController()
        self.side_responder = side_responder
        self.voice_ingress = voice_ingress
        self.voice_egress: ApiVoiceEgressPort = voice_egress or NullApiVoiceEgress()
        self._now_ms_fn = now_ms_fn or (lambda: int(time.time() * 1000))
        self._schedule_fn = schedule_fn
        self._complete_window_ms = complete_window_ms
        self._fragment_window_ms = fragment_window_ms
        self._sessions: dict[str, SessionRuntime] = {}
        self._trace_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._observer_attacher: Callable[[], bool] | None = None

        self.audio_floor = AudioFloorManager(
            store,
            host,
            emit_frame=self._emit,
            emit_binary=self._emit_binary,
            now_ms_fn=self.now_ms,
            voice_ingress=voice_ingress,
            voice_egress=self.voice_egress,
            voice_capabilities_fn=voice_capabilities_fn,
            schedule_fn=schedule_fn,
            voice_wake_delay_ms=voice_wake_delay_ms,
        )
        self.talk_engine: TalkEnginePort = talk_engine or CascadedStreamingTalkEngine(
            self.arbitrator,
            side_responder=side_responder,
            unified_stream_call=unified_stream_call,
        )
        self.work_bridge = WorkChannelBridge(
            store,
            host,
            barrier=self.barrier,
            deliver=self.deliver,
            audio_floor=self.audio_floor,
            emit_frame=self._emit,
            now_ms_fn=self.now_ms,
            schedule_fn=schedule_fn,
        )

    def set_observer_attacher(self, attacher: Callable[[], bool] | None) -> None:
        self._observer_attacher = attacher

    def ensure_observers_attached(self) -> bool:
        if self._observer_attacher is None:
            return False
        try:
            return bool(self._observer_attacher())
        except Exception:
            logger.debug("Duplex observer attach attempt failed", exc_info=True)
            return False

    def now_ms(self) -> int:
        return int(self._now_ms_fn())

    def add_trace_listener(self, listener: Callable[[dict[str, Any]], None]) -> None:
        if listener not in self._trace_listeners:
            self._trace_listeners.append(listener)

    def _runtime(self, session_id: str) -> SessionRuntime:
        rt = self._sessions.get(session_id)
        if rt is None:
            self.store.get_or_create_session(session_id)
            rt = SessionRuntime(
                session_id=session_id,
                coalescer=IntakeCoalescer(
                    complete_window_ms=self._complete_window_ms,
                    fragment_window_ms=self._fragment_window_ms,
                ),
                idle_since_ms=self.now_ms(),
            )
            self._sessions[session_id] = rt
        return rt

    def current_generation(self, session_id: str) -> int:
        return self.store.get_generation(session_id)

    def active_turn_generation(self, session_id: str) -> int:
        rt = self._runtime(session_id)
        if rt.active_turn_generation <= 0:
            rt.active_turn_generation = self.current_generation(session_id)
        return rt.active_turn_generation

    def on_turn_started(self, session_id: str) -> int:
        self.ensure_observers_attached()
        return self.work_bridge.on_turn_started(self._runtime(session_id))

    def on_guidance_applied(self, session_id: str, *, run_id: str = "") -> int:
        return self.work_bridge.on_guidance_applied(self._runtime(session_id), run_id=run_id)

    def on_main_tool_started(self, session_id: str, tool_name: str, *, run_id: str = "") -> None:
        self.ensure_observers_attached()
        self.work_bridge.on_main_tool_started(self._runtime(session_id), tool_name, run_id=run_id)

    def on_main_tool_finished(self, session_id: str, tool_name: str, *, run_id: str = "") -> None:
        self.work_bridge.on_main_tool_finished(self._runtime(session_id), tool_name, run_id=run_id)

    def on_tool_preparing(self, session_id: str, tool_name: str, summary: str = "") -> None:
        self.work_bridge.on_tool_preparing(self._runtime(session_id), tool_name, summary)

    def consume_unsynced_side_exchanges(self, session_id: str, *, limit: int = 8) -> list[dict[str, Any]]:
        exchanges = self.store.list_unsynced_side_exchanges(session_id, limit=limit)
        if exchanges:
            self.store.mark_side_exchanges_synced([str(item["side_id"]) for item in exchanges if item.get("side_id")])
        return exchanges

    def _emit(self, session_id: str, frame_type: str, payload: dict[str, Any], *, generation: int | None = None) -> dict[str, Any]:
        rt = self._runtime(session_id)
        rt.event_seq += 1
        gen = self.current_generation(session_id) if generation is None else int(generation)
        frame = DuplexFrame(
            type=frame_type,
            seq=rt.event_seq,
            session_id=session_id,
            generation=gen,
            payload=dict(payload),
            ts_ms=self.now_ms(),
        ).as_dict()
        rt.recent_frames.append(frame)
        if len(rt.recent_frames) > MAX_REPLAY_FRAMES:
            del rt.recent_frames[: len(rt.recent_frames) - MAX_REPLAY_FRAMES]
        for queue in list(rt.subscribers.values()):
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                pass
        for listener in list(self._trace_listeners):
            try:
                listener(frame)
            except Exception:
                logger.debug("Duplex trace listener error", exc_info=True)
        return frame

    def _emit_binary(self, session_id: str, payload: bytes) -> None:
        rt = self._runtime(session_id)
        for queue in list(rt.subscribers.values()):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def subscribe(self, session_id: str, *, last_event_seq: int = 0) -> tuple[str, asyncio.Queue[dict[str, Any] | bytes], list[dict[str, Any]]]:
        rt = self._runtime(session_id)
        sub_id = f"sub_{uuid4().hex[:10]}"
        queue: asyncio.Queue[dict[str, Any] | bytes] = asyncio.Queue(maxsize=512)
        rt.subscribers[sub_id] = queue
        replay = [frame for frame in rt.recent_frames if int(frame.get("seq") or 0) > int(last_event_seq)]
        return sub_id, queue, replay

    def unsubscribe(self, session_id: str, sub_id: str) -> None:
        rt = self._sessions.get(session_id)
        if rt is not None:
            rt.subscribers.pop(sub_id, None)

    def voice_capabilities(self) -> ApiVoiceCapabilities:
        return self.audio_floor.voice_capabilities()

    def is_voice_mode_active(self, session_id: str) -> bool:
        rt = self._sessions.get(session_id)
        return bool(rt and rt.voice_mode)

    def hello_payload(self, session_id: str) -> dict[str, Any]:
        self.ensure_observers_attached()
        snap = self.store.snapshot(session_id)
        rt = self._runtime(session_id)
        return {
            "type": "session.hello",
            "session_id": session_id,
            "session_generation": int(snap["session"]["session_generation"]),
            "floor_state": rt.floor_state,
            "voice_mode": rt.voice_mode,
            "tasks": snap["tasks"],
            "pending_deliveries": snap["pending_deliveries"],
            "side_exchanges": snap["side_exchanges"],
            "capabilities": {
                "text_duplex": True,
                "pseudo_full_duplex": True,
                **self.audio_floor.voice_capabilities(force_refresh=True).as_dict(),
            },
        }

    # --- Stream, Watermark, and Client Activity Hooks ---

    def on_client_playback_state(self, session_id: str, *, speaking: bool, utterance_id: str = "") -> None:
        self.audio_floor.on_client_playback_state(self._runtime(session_id), speaking=speaking, utterance_id=utterance_id)

    def on_client_watermark(self, session_id: str, watermark: PlaybackWatermark | None) -> None:
        if watermark is not None:
            self._runtime(session_id).latest_watermark = watermark

    def on_main_stream_started(self, session_id: str, *, utterance_id: str, run_id: str = "") -> None:
        self.ensure_observers_attached()
        rt = self._runtime(session_id)
        self.audio_floor.cancel_voice_wakeup(rt)
        if run_id:
            rt.active_run_id = run_id
        if rt.mute_current_turn_tts and (not rt.muted_turn_run_id or (run_id and run_id != rt.muted_turn_run_id)):
            if not rt.side_conversation_active:
                rt.mute_current_turn_tts = False
                rt.muted_turn_run_id = ""
        gen = self.current_generation(session_id)
        if rt.active_turn_generation <= 0:
            rt.active_turn_generation = gen
        if rt.voice_mode and not self.audio_floor.is_tts_muted_for_turn(rt, run_id) and not rt.side_conversation_active:
            self.audio_floor.supersede_tts_audio(rt, reason="new_agent_reply", new_utterance_id=utterance_id, min_generation=gen, emit_flush=True)
        rt.active_utterance = UtteranceProjection(utterance_id=utterance_id, generation=gen, run_id=run_id)
        rt.sentence_buffer.reset()
        rt.tts_segment_id = 0
        rt.latest_watermark = None
        rt.floor_state = "main_streaming"
        self.store.set_floor_state(session_id, "main_streaming", active_utterance_id=utterance_id)
        self.barrier.sync_generation(session_id, gen)

    def on_main_stream_delta(self, session_id: str, delta: str, *, utterance_id: str = "", run_id: str = "") -> None:
        rt = self._runtime(session_id)
        if rt.active_utterance is None:
            self.on_main_stream_started(session_id, utterance_id=utterance_id or f"utt_{uuid4().hex[:8]}", run_id=run_id)
        assert rt.active_utterance is not None
        rt.active_utterance.append_display(delta)
        self._emit(
            session_id,
            "assistant.delta",
            {
                "utterance_id": rt.active_utterance.utterance_id,
                "run_id": rt.active_utterance.run_id,
                "delta": delta,
                "char_offset": len(rt.active_utterance.display_text),
            },
            generation=rt.active_utterance.generation,
        )
        if rt.voice_mode and not self.audio_floor.is_tts_muted_for_turn(rt, rt.active_utterance.run_id):
            self.audio_floor.push_display_delta_to_tts(rt, rt.active_utterance, delta)

    def on_main_stream_finished(
        self,
        session_id: str,
        *,
        run_id: str = "",
        final_text: str = "",
        intermediate: bool = False,
        run_terminal: bool = True,
        cancelled: bool = False,
    ) -> None:
        rt = self._runtime(session_id)
        reached_idle = self.audio_floor.handle_main_stream_finished(
            rt,
            generation=self.current_generation(session_id),
            run_id=run_id,
            final_text=final_text,
            intermediate=intermediate,
            run_terminal=run_terminal,
            cancelled=cancelled,
        )
        if reached_idle:
            self.work_bridge.schedule_delivery_check(rt)

    def on_input_activity(self, session_id: str, *, active: bool, modality: str = "typing") -> None:
        rt = self._runtime(session_id)
        now = self.now_ms()
        if modality == "vad":
            rt.voice_mode = True
        if active:
            self.audio_floor.cancel_voice_wakeup(rt)
        deadline = rt.coalescer.set_input_activity(active, now)
        if active and rt.floor_state == "idle":
            rt.floor_state = "user_input_active"
            self.store.set_floor_state(session_id, "user_input_active")
        elif not active and rt.floor_state == "user_input_active" and not rt.coalescer.has_pending:
            rt.floor_state = "idle"
            rt.idle_since_ms = now
            self.store.set_floor_state(session_id, "idle")
            self.work_bridge.schedule_delivery_check(rt)
        if deadline > now:
            self._schedule_coalesce_flush(session_id, deadline)

    def on_client_barge_in(self, session_id: str, *, reason: str = "user_stop", watermark: PlaybackWatermark | None = None) -> None:
        rt = self._runtime(session_id)
        self.audio_floor.cancel_voice_wakeup(rt)
        if watermark is not None:
            rt.latest_watermark = watermark
        if rt.voice_mode and (rt.client_speaking or rt.active_tts_utterance_id or not rt.tts_queue.empty()):
            rt.barge_in_interrupted_at_ms = self.now_ms()
            self.audio_floor.supersede_tts_audio(
                rt,
                reason=reason or "user_speaking_barge_in",
                new_utterance_id="",
                emit_flush=True,
                preserve_spoken_text=True,
            )
        self.barrier.set_fragment_pending(session_id, True)
        self._emit(session_id, "barge_in.acknowledged", {"reason": reason})

    # --- Unified Ingress & Arbitration ---

    async def admit_input(self, item: DuplexInput) -> dict[str, Any]:
        """Single ingress for text, voice transcripts, and UI actions (zero 409 races)."""
        self.ensure_observers_attached()
        session_id = item.session_id
        rt = self._runtime(session_id)
        request_id = item.client_request_id or f"duplex_{uuid4().hex[:12]}"
        normalized = DuplexInput(
            client_request_id=request_id,
            session_id=session_id,
            text=item.text,
            modality=item.modality,
            attachments=item.attachments,
            watermark=item.watermark or rt.latest_watermark,
            is_partial=item.is_partial,
            action=item.action,
            target_id=item.target_id,
            action_payload=dict(item.action_payload),
            received_at_ms=item.received_at_ms or self.now_ms(),
        )
        if normalized.watermark is not None:
            rt.latest_watermark = normalized.watermark
        if normalized.modality == "voice_transcript":
            rt.voice_mode = True
        self.audio_floor.cancel_voice_wakeup(rt)

        async with rt.admission_lock:
            gen = self.current_generation(session_id)
            if not normalized.is_partial:
                inserted, existing = self.store.record_input(
                    client_request_id=request_id,
                    session_id=session_id,
                    session_generation=gen,
                    modality=normalized.modality,
                    content=normalized.text,
                    watermark=normalized.watermark.as_dict() if normalized.watermark else None,
                )
                if not inserted:
                    return {
                        "ok": True,
                        "duplicate": True,
                        "client_request_id": request_id,
                        "decision": existing.get("decision"),
                        "status": existing.get("status"),
                        "generation": int(existing.get("session_generation") or gen),
                    }

            status = await host_session_status(self.host, session_id)
            active_tasks = self.store.list_tasks(session_id, active_only=True)
            assistant_speaking = self.audio_floor.is_assistant_speaking(rt)
            if (
                status == "idle"
                and not assistant_speaking
                and not active_tasks
                and not rt.coalescer.has_pending
                and normalized.modality != "ui_action"
                and not normalized.is_partial
            ):
                self.store.update_input_decision(request_id, decision="DIRECT", status="applied")
                rt.reset_work_cycle(request=normalized.text)
                rt.active_turn_generation = gen
                self.barrier.acknowledge_generation(session_id, gen)
                dispatch = await self.host.start_main_turn(
                    session_id,
                    normalized.text,
                    client_request_id=request_id,
                    attachments=list(normalized.attachments),
                    generation=gen,
                )
                admitted_payload: dict[str, Any] = {"client_request_id": request_id, "state": "direct"}
                if isinstance(dispatch, Mapping):
                    run_id = str(dispatch.get("runId") or dispatch.get("run_id") or "")
                    if run_id:
                        admitted_payload["run_id"] = run_id
                self._emit(session_id, "input.admitted", admitted_payload)
                return {"ok": True, "state": "direct", "client_request_id": request_id, "generation": gen, **dispatch}

            immediate_unit, deadline_ms = rt.coalescer.push(normalized)
            self.barrier.set_fragment_pending(session_id, rt.coalescer.has_pending)
            self._emit(session_id, "input.admitted", {"client_request_id": request_id, "state": "arbitrating" if immediate_unit is not None else "listening"})
            if immediate_unit is None:
                if deadline_ms > 0:
                    self._schedule_coalesce_flush(session_id, deadline_ms)
                return {"ok": True, "state": "listening", "client_request_id": request_id, "generation": gen, "coalesce_deadline_ms": deadline_ms}

        decision = await self._arbitrate_and_apply(immediate_unit)
        return {"ok": True, "state": "arbitrated", "client_request_id": request_id, "generation": self.current_generation(session_id), "decision": decision.as_dict()}

    async def flush_coalescer_now(self, session_id: str) -> ArbitrationDecision | None:
        rt = self._runtime(session_id)
        unit = rt.coalescer.flush(self.now_ms())
        self.barrier.set_fragment_pending(session_id, rt.coalescer.has_pending)
        return await self._arbitrate_and_apply(unit) if unit is not None else None

    async def _flush_coalescer_if_due(self, session_id: str) -> None:
        rt = self._runtime(session_id)
        unit = rt.coalescer.flush_if_due(self.now_ms())
        self.barrier.set_fragment_pending(session_id, rt.coalescer.has_pending)
        if unit is not None:
            await self._arbitrate_and_apply(unit)

    def _schedule_coalesce_flush(self, session_id: str, deadline_ms: int) -> None:
        rt = self._runtime(session_id)
        delay_ms = max(0, int(deadline_ms) - self.now_ms())
        if self._schedule_fn is not None:
            self._schedule_fn(delay_ms, lambda: self._flush_coalescer_if_due(session_id))
            return
        if rt.coalesce_timer is not None and not rt.coalesce_timer.done():
            rt.coalesce_timer.cancel()

        async def _wait_and_flush() -> None:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                await self._flush_coalescer_if_due(session_id)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Duplex coalescer flush failed for %s", session_id)

        rt.coalesce_timer = asyncio.create_task(_wait_and_flush())

    def _build_arbitration_context(
        self,
        rt: SessionRuntime,
        status: str,
        active_tasks: tuple[TaskLedgerEntry, ...],
        snap: Mapping[str, Any],
        *,
        pending_question: dict[str, Any] | None = None,
    ) -> tuple[ArbitrationContext, dict[str, Any]]:
        utterance = rt.active_utterance
        spoken_tail = (
            " ".join(seg.spoken_text for seg in utterance.spoken_segments[-3:])
            if utterance is not None and utterance.spoken_segments
            else (utterance.display_text[-200:] if utterance is not None else rt.last_spoken_text[-240:])
        )
        recently_interrupted = rt.barge_in_interrupted_at_ms > 0 and (self.now_ms() - rt.barge_in_interrupted_at_ms) <= 12000
        pending_tool_name = rt.pending_tool_summary.split(":", 1)[0].strip()
        main_doing_work = bool(
            status == "running"
            and (rt.active_tools or rt.work_turn_used_tools or (pending_tool_name and pending_tool_name not in NON_WORK_DIRECT_TOOLS))
        )
        ctx = ArbitrationContext(
            session_status=status,
            active_utterance_tail=utterance.display_text[-300:] if utterance is not None else "",
            active_utterance_spoken=spoken_tail,
            assistant_speaking_audio=self.audio_floor.is_assistant_speaking(rt),
            speech_stopped_on_barge_in=recently_interrupted and not rt.client_speaking,
            pending_question=pending_question,
            pending_tool_summary=rt.pending_tool_summary,
            active_tasks=active_tasks,
            active_context_id=str(snap.get("active_context_id") or ""),
            main_doing_work=main_doing_work,
            active_tools=tuple(rt.active_tools),
            current_work_request=rt.current_work_request,
            side_conversation_active=rt.side_conversation_active,
        )
        ongoing_work = {
            "request": rt.current_work_request,
            "active_tools": list(rt.active_tools),
            "used_tools": bool(rt.work_turn_used_tools),
            "output_tail": utterance.display_text[-260:] if utterance is not None else "",
        }
        return ctx, ongoing_work

    async def _arbitrate_and_apply(self, unit: ArbitrationUnit) -> ArbitrationDecision:
        session_id = unit.session_id
        rt = self._runtime(session_id)
        self.barrier.begin_arbitration(session_id)
        barrier_released = False
        preempted = False
        new_gen: int | None = None
        effective_gen = self.current_generation(session_id)
        active_relay: _SideStreamRelay | None = None
        side_slot_opened = False
        primary_req_id = unit.client_request_ids[0]

        try:
            status = await host_session_status(self.host, session_id)
            active_tasks = tuple(self.store.list_tasks(session_id, active_only=True))
            snap, pending_question = await asyncio.gather(
                host_read_only_context_snapshot(self.host, session_id),
                host_live_pending_question(self.host, session_id),
            )
            context, ongoing_work = self._build_arbitration_context(
                rt,
                status,
                active_tasks,
                snap,
                pending_question=pending_question,
            )
            side_history = self.store.list_unsynced_side_exchanges(session_id, limit=12)
            prefix_snapshot = _ensure_frozen_talk_prefix(
                rt,
                context_snapshot=snap,
                active_tasks=active_tasks,
                ongoing_work=ongoing_work,
                now_ms=self.now_ms(),
            )

            async def _on_decision_settled(decision: ArbitrationDecision) -> None:
                nonlocal barrier_released, preempted, new_gen, effective_gen, active_relay, side_slot_opened
                new_gen, preempted = self.work_bridge.erect_preemption_fence(rt, decision=decision, session_status=status)
                effective_gen = new_gen if new_gen is not None else self.current_generation(session_id)
                self.barrier.end_arbitration(session_id, preempted=preempted, new_generation=new_gen)
                barrier_released = True
                rt.barge_in_interrupted_at_ms = 0
                for req_id in unit.client_request_ids:
                    self.store.update_input_decision(
                        req_id,
                        decision=decision.decision.value,
                        status="ignored" if decision.decision in {SteeringDecision.IGNORE, SteeringDecision.IGNORE_ECHO} else "applied",
                    )
                self._emit(
                    session_id,
                    "arbitration.decided",
                    {"client_request_id": primary_req_id, "client_request_ids": list(unit.client_request_ids), **decision.as_dict(), "session_generation": effective_gen},
                    generation=effective_gen,
                )
                if decision.decision == SteeringDecision.SIDE_REPLY:
                    current_status = await host_session_status(self.host, session_id)
                    active_relay = self._open_side_reply_slot(
                        rt,
                        unit=unit,
                        generation=effective_gen,
                        session_status=current_status,
                    )
                    side_slot_opened = True

            result = await self.talk_engine.process_unit(
                unit=unit,
                context=context,
                context_snapshot=snap,
                side_history=side_history,
                ongoing_work=ongoing_work,
                prefix_snapshot=prefix_snapshot,
                voice_mode=rt.voice_mode,
                on_decision_settled=_on_decision_settled,
                on_side_delta=lambda d: active_relay.on_delta(d) if active_relay is not None else None,
                on_side_reset=lambda: active_relay.on_reset() if active_relay is not None else None,
            )
            decision = result.decision
            if decision.decision in {SteeringDecision.IGNORE, SteeringDecision.IGNORE_ECHO}:
                return decision
            if decision.decision == SteeringDecision.SIDE_REPLY:
                assert active_relay is not None
                reply_text = result.side_reply_text
                if not result.side_reply_handled:
                    reply_text = await self._run_fallback_side_reply(
                        unit=unit,
                        context=context,
                        context_snapshot=snap,
                        side_history=side_history,
                        ongoing_work=ongoing_work,
                        prefix_snapshot=prefix_snapshot,
                        relay=active_relay,
                        voice_mode=rt.voice_mode,
                    )
                self._finish_side_reply(rt, relay=active_relay, unit=unit, reply_text=reply_text)
                side_slot_opened = False
                return decision

            await self.work_bridge.apply_work_decision(rt, unit=unit, decision=decision, context=context, effective_gen=effective_gen)
            return decision
        finally:
            if not barrier_released:
                self.barrier.end_arbitration(session_id, preempted=preempted, new_generation=new_gen)
            if side_slot_opened and active_relay is not None:
                self._close_side_reply_slot(rt, active_relay.side_id)

    def _open_side_reply_slot(
        self,
        rt: SessionRuntime,
        *,
        unit: ArbitrationUnit,
        generation: int,
        session_status: str | None = None,
    ) -> _SideStreamRelay:
        side_id = f"side_{uuid4().hex[:10]}"
        current_status = session_status if session_status is not None else self.host.session_status(rt.session_id)
        if current_status == "running":
            rt.side_conversation_active = True
            rt.mute_current_turn_tts = True
            rt.muted_turn_run_id = rt.active_run_id or (rt.active_utterance.run_id if rt.active_utterance is not None else "")
        rt.active_side_id = side_id
        rt.side_replies_in_flight += 1
        self._emit(rt.session_id, "side.reply.start", {"side_id": side_id, "in_reply_to": unit.client_request_ids[0], "question": unit.merged_text}, generation=generation)
        return _SideStreamRelay(rt=rt, side_id=side_id, generation=generation, audio_floor=self.audio_floor, emit_frame=self._emit)

    async def _run_fallback_side_reply(
        self,
        *,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        side_history: list[dict[str, Any]],
        ongoing_work: Mapping[str, Any],
        prefix_snapshot: TalkPrefixSnapshot,
        relay: _SideStreamRelay,
        voice_mode: bool,
    ) -> str:
        if self.side_responder is None:
            return localized(
                'Got it — we can talk about "{question}" while my current work keeps running.',
                "行，咱们先聊「{question}」，手头的活还在继续。",
                question=unit.merged_text[:60],
            )
        try:
            return await self.side_responder.respond(
                question=unit.merged_text,
                context_snapshot=context_snapshot,
                active_tasks=list(context.active_tasks),
                pending_question=context.pending_question,
                side_history=side_history,
                ongoing_work=ongoing_work,
                prefix_snapshot=prefix_snapshot,
                session_id=unit.session_id,
                on_delta=relay.on_delta,
                on_reset=relay.on_reset,
                voice_mode=voice_mode,
            )
        except TypeError:
            return await self.side_responder.respond(
                question=unit.merged_text,
                context_snapshot=context_snapshot,
                active_tasks=list(context.active_tasks),
                pending_question=context.pending_question,
            )

    def _finish_side_reply(self, rt: SessionRuntime, *, relay: _SideStreamRelay, unit: ArbitrationUnit, reply_text: str) -> None:
        self.store.record_side_exchange(
            side_id=relay.side_id,
            session_id=rt.session_id,
            generation=relay.generation,
            request_text=unit.merged_text,
            reply_text=reply_text,
        )
        relay.finalize_audio(reply_text)
        self._emit(rt.session_id, "side.reply.done", {"side_id": relay.side_id, "in_reply_to": unit.client_request_ids[0], "text": reply_text}, generation=relay.generation)
        self._close_side_reply_slot(rt, relay.side_id)

    def _close_side_reply_slot(self, rt: SessionRuntime, side_id: str) -> None:
        rt.side_replies_in_flight = max(0, rt.side_replies_in_flight - 1)
        if rt.active_side_id == side_id:
            rt.active_side_id = ""
        if rt.side_replies_in_flight == 0:
            self.audio_floor.flush_deferred_work_tts(rt, generation=self.current_generation(rt.session_id))

    # --- Voice & Background Task Delegation ---

    async def set_voice_mode(self, session_id: str, *, enabled: bool, wake_agent: bool = True, reason: str = "") -> dict[str, Any]:
        return await self.audio_floor.set_voice_mode(self._runtime(session_id), enabled=enabled, wake_agent=wake_agent, reason=reason)

    async def on_voice_audio_frame(self, session_id: str, pcm16: bytes, *, sample_rate: int = 16000, utterance_hash: int = 0) -> bool:
        return await self.audio_floor.on_voice_audio_frame(
            self._runtime(session_id),
            pcm16,
            sample_rate=sample_rate,
            utterance_hash=utterance_hash,
            admit_input=self.admit_input,
        )

    async def on_voice_utterance_end(
        self,
        session_id: str,
        *,
        client_request_id: str = "",
        utterance_hash: int = 0,
        assistant_speaking: bool | None = None,
        watermark: PlaybackWatermark | None = None,
    ) -> dict[str, Any]:
        return await self.audio_floor.on_voice_utterance_end(
            self._runtime(session_id),
            client_request_id=client_request_id,
            utterance_hash=utterance_hash,
            assistant_speaking=assistant_speaking,
            watermark=watermark,
            admit_input=self.admit_input,
        )

    def on_task_lifecycle(self, operation: str, owner_session_id: str, task_id: str, details: Mapping[str, Any]) -> TaskLedgerEntry | None:
        return self.work_bridge.on_task_lifecycle(operation, owner_session_id, task_id, details)

    async def handle_task_event(
        self,
        owner_session_id: str,
        task_id: str,
        event: Mapping[str, Any],
        *,
        event_id: str = "",
        event_task_generation: int | None = None,
    ) -> bool:
        return await self.work_bridge.handle_task_event(
            self._runtime(owner_session_id),
            task_id,
            event,
            event_id=event_id,
            event_task_generation=event_task_generation,
        )

    async def try_release_deliveries(self, session_id: str, *, force_flush: bool = False) -> DeliveryBatch | None:
        return await self.work_bridge.try_release_deliveries(self._runtime(session_id), force_flush=force_flush)

    async def shutdown(self) -> None:
        tasks: list[asyncio.Task[Any]] = []
        for rt in self._sessions.values():
            for timer in (rt.coalesce_timer, rt.deliver_timer):
                if timer is not None and not timer.done():
                    timer.cancel()
                    tasks.append(timer)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.audio_floor.shutdown(list(self._sessions.values()))


__all__ = ["DuplexCoordinator", "DuplexHostPort"]
