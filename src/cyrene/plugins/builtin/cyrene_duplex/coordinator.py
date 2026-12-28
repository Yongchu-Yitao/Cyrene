"""DuplexCoordinator: unified ingress, optimistic execution, parallel arbitration, and delivery."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
import logging
import time
from typing import Any, Protocol
from uuid import uuid4
import zlib

from cyrene.localization import localized

from .arbitrator import ArbitrationContext, ParallelArbitrator
from .barrier import SideEffectBarrier
from .deliver import DeliverArbiter, DeliveryBatch, HoldController
from .intake import IntakeCoalescer, reconcile_spoken_prefix
from .models import (
    ArbitrationDecision,
    ArbitrationUnit,
    DuplexFrame,
    DuplexInput,
    FloorState,
    PlaybackWatermark,
    SpokenSegment,
    SteeringDecision,
    TaskLedgerEntry,
    UtteranceProjection,
)
from .protocol import BINARY_FRAME_AUDIO_DOWN, pack_binary_audio_frame
from .store import DuplexStore
from .voice_adapters import (
    ApiVoiceCapabilities,
    VoiceSentenceBuffer,
    resolve_api_voice_capabilities,
)
from .voice_ports import ApiVoiceEgressPort, ApiVoiceIngressPort, NullApiVoiceEgress

logger = logging.getLogger(__name__)

_MAX_REPLAY_FRAMES = 400
_NON_WORK_DIRECT_TOOLS = frozenset({"send_message", "exit_voice_mode"})


class DuplexHostPort(Protocol):
    """Host abstraction implemented by Workbench in production and SimHost in duplex_sim."""

    def session_status(self, session_id: str) -> str: ...

    def live_pending_question(self, session_id: str) -> dict[str, Any] | None: ...

    def read_only_context_snapshot(self, session_id: str) -> dict[str, Any]: ...

    async def start_main_turn(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
    ) -> dict[str, Any]: ...

    async def admit_boundary_followup(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
    ) -> dict[str, Any]: ...

    async def admit_preempt_pivot(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
        spoken_watermark: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def interrupt_main_turn(self, session_id: str, *, reason: str) -> bool: ...

    async def answer_pending(
        self,
        session_id: str,
        question_id: str,
        answer_text: str,
        *,
        ui_action: bool,
    ) -> dict[str, Any]: ...

    async def amend_task(
        self,
        owner_session_id: str,
        task_id: str,
        message: str,
        *,
        request_id: str,
    ) -> dict[str, Any]: ...

    async def stop_task(self, owner_session_id: str, task_id: str) -> bool: ...

    async def deliver_batch_to_assistant(self, session_id: str, batch: DeliveryBatch) -> bool: ...


@dataclass
class _SessionRuntime:
    session_id: str
    coalescer: IntakeCoalescer
    floor_state: FloorState = "idle"
    idle_since_ms: int = 0
    active_utterance: UtteranceProjection | None = None
    latest_watermark: PlaybackWatermark | None = None
    pending_tool_summary: str = ""
    active_run_id: str = ""
    active_turn_generation: int = 0
    current_work_request: str = ""
    active_tools: list[str] = field(default_factory=list)
    work_turn_used_tools: bool = False
    side_conversation_active: bool = False
    active_side_id: str = ""
    side_replies_in_flight: int = 0
    deferred_work_spoken_text: str = ""
    user_muted_turn_tts: bool = False
    event_seq: int = 0
    recent_frames: list[dict[str, Any]] = field(default_factory=list)
    subscribers: dict[str, asyncio.Queue[dict[str, Any] | bytes]] = field(default_factory=dict)
    coalesce_timer: asyncio.Task[None] | None = None
    deliver_timer: asyncio.Task[None] | None = None
    admission_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    voice_asr_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    voice_mode: bool = False
    client_speaking: bool = False
    audio_epoch: int = 0
    active_tts_utterance_id: str = ""
    last_spoken_text: str = ""
    barge_in_interrupted_at_ms: int = 0
    mute_current_turn_tts: bool = False
    muted_turn_run_id: str = ""
    voice_wake_timer: asyncio.Task[None] | None = None
    voice_wake_token: int = 0
    sentence_buffer: VoiceSentenceBuffer = field(default_factory=VoiceSentenceBuffer)
    tts_queue: asyncio.Queue[tuple[int, int, str, SpokenSegment] | None] = field(default_factory=asyncio.Queue)
    tts_worker: asyncio.Task[None] | None = None
    tts_cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    tts_seq: int = 0
    tts_segment_id: int = 0
    last_spoken_run_id: str = ""
    seen_voice_req_ids: list[str] = field(default_factory=list)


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
        side_responder: Any | None = None,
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
        self.voice_ingress: ApiVoiceIngressPort | None = voice_ingress
        self.voice_egress: ApiVoiceEgressPort = voice_egress or NullApiVoiceEgress()
        self._voice_capabilities_fn = voice_capabilities_fn
        self._now_ms_fn = now_ms_fn or (lambda: int(time.time() * 1000))
        self._schedule_fn = schedule_fn
        self._complete_window_ms = complete_window_ms
        self._fragment_window_ms = fragment_window_ms
        self._voice_wake_delay_ms = max(0, int(voice_wake_delay_ms))
        self._sessions: dict[str, _SessionRuntime] = {}
        self._trace_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._observer_attacher: Callable[[], bool] | None = None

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

    def _runtime(self, session_id: str) -> _SessionRuntime:
        rt = self._sessions.get(session_id)
        if rt is None:
            self.store.get_or_create_session(session_id)
            rt = _SessionRuntime(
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
        return int(self.store.get_or_create_session(session_id)["session_generation"])

    def active_turn_generation(self, session_id: str) -> int:
        rt = self._runtime(session_id)
        if rt.active_turn_generation <= 0:
            rt.active_turn_generation = self.current_generation(session_id)
        return rt.active_turn_generation

    def on_turn_started(self, session_id: str) -> int:
        self.ensure_observers_attached()
        rt = self._runtime(session_id)
        gen = self.current_generation(session_id)
        rt.active_turn_generation = gen
        self.barrier.acknowledge_generation(session_id, gen)
        return gen

    def on_guidance_applied(self, session_id: str, *, run_id: str = "") -> int:
        rt = self._runtime(session_id)
        if run_id:
            rt.active_run_id = run_id
        gen = self.current_generation(session_id)
        rt.active_turn_generation = gen
        self.barrier.acknowledge_generation(session_id, gen)
        return gen

    def on_main_tool_started(self, session_id: str, tool_name: str, *, run_id: str = "") -> None:
        self.ensure_observers_attached()
        rt = self._runtime(session_id)
        if run_id:
            rt.active_run_id = run_id
        name = str(tool_name or "").strip()
        if name:
            rt.pending_tool_summary = name
            if name not in _NON_WORK_DIRECT_TOOLS:
                rt.work_turn_used_tools = True
                if name not in rt.active_tools:
                    rt.active_tools.append(name)

    def on_main_tool_finished(self, session_id: str, tool_name: str, *, run_id: str = "") -> None:
        rt = self._runtime(session_id)
        if run_id:
            rt.active_run_id = run_id
        name = str(tool_name or "").strip()
        if name and name in rt.active_tools:
            rt.active_tools.remove(name)
        if not rt.active_tools:
            rt.pending_tool_summary = ""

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
        if len(rt.recent_frames) > _MAX_REPLAY_FRAMES:
            del rt.recent_frames[: len(rt.recent_frames) - _MAX_REPLAY_FRAMES]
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
        if self._voice_capabilities_fn is not None:
            return self._voice_capabilities_fn()
        if self.voice_ingress is None or self.voice_egress.provider_id == "disabled":
            return ApiVoiceCapabilities()
        return resolve_api_voice_capabilities()

    def hello_payload(self, session_id: str) -> dict[str, Any]:
        self.ensure_observers_attached()
        snap = self.store.snapshot(session_id)
        rt = self._runtime(session_id)
        voice_caps = self.voice_capabilities()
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
                **voice_caps.as_dict(),
            },
        }

    # --- Live main-stream & watermark observation hooks ---

    def _is_assistant_speaking(self, rt: _SessionRuntime) -> bool:
        if not rt.voice_mode:
            return False
        recently_interrupted = (
            rt.barge_in_interrupted_at_ms > 0
            and (self.now_ms() - rt.barge_in_interrupted_at_ms) <= 12000
        )
        return bool(
            rt.client_speaking
            or rt.active_tts_utterance_id
            or not rt.tts_queue.empty()
            or recently_interrupted
        )

    def is_voice_mode_active(self, session_id: str) -> bool:
        rt = self._sessions.get(session_id)
        return bool(rt and rt.voice_mode)

    def _cancel_voice_wakeup(self, rt: _SessionRuntime) -> None:
        rt.voice_wake_token += 1
        if rt.voice_wake_timer is not None and not rt.voice_wake_timer.done():
            rt.voice_wake_timer.cancel()
        rt.voice_wake_timer = None

    def _supersede_tts_audio(
        self,
        rt: _SessionRuntime,
        *,
        reason: str,
        new_utterance_id: str = "",
        min_generation: int | None = None,
        emit_flush: bool = True,
        preserve_spoken_text: bool = False,
    ) -> int:
        prev_utterance_id = rt.active_tts_utterance_id
        had_audio = bool(rt.client_speaking or prev_utterance_id or not rt.tts_queue.empty())
        rt.audio_epoch += 1
        rt.tts_cancel_event.set()
        rt.tts_cancel_event = asyncio.Event()
        while not rt.tts_queue.empty():
            try:
                rt.tts_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        rt.active_tts_utterance_id = new_utterance_id
        if not new_utterance_id:
            rt.client_speaking = False
            if not preserve_spoken_text:
                rt.last_spoken_text = ""
        elif prev_utterance_id and prev_utterance_id != new_utterance_id and not preserve_spoken_text:
            rt.last_spoken_text = ""
        if new_utterance_id:
            rt.barge_in_interrupted_at_ms = 0
        if emit_flush and rt.voice_mode and had_audio:
            effective_gen = (
                int(min_generation)
                if min_generation is not None
                else self.current_generation(rt.session_id)
            )
            self._emit(
                rt.session_id,
                "output.flush",
                {
                    "min_generation": effective_gen,
                    "min_audio_epoch": rt.audio_epoch,
                    "active_utterance_id": new_utterance_id,
                    "truncated_utterance_id": prev_utterance_id,
                    "kept_chars": 0,
                    "reason": reason,
                },
                generation=effective_gen,
            )
        return rt.audio_epoch

    def on_client_playback_state(self, session_id: str, *, speaking: bool, utterance_id: str = "") -> None:
        rt = self._runtime(session_id)
        rt.client_speaking = bool(speaking)
        if speaking:
            if utterance_id:
                rt.active_tts_utterance_id = utterance_id
        elif rt.tts_queue.empty() and (not utterance_id or utterance_id == rt.active_tts_utterance_id):
            rt.active_tts_utterance_id = ""

    def _is_tts_muted_for_turn(self, rt: _SessionRuntime, run_id: str = "") -> bool:
        if not rt.mute_current_turn_tts:
            return False
        if rt.muted_turn_run_id and run_id and run_id != rt.muted_turn_run_id:
            return False
        return True

    def on_main_stream_started(self, session_id: str, *, utterance_id: str, run_id: str = "") -> None:
        self.ensure_observers_attached()
        rt = self._runtime(session_id)
        self._cancel_voice_wakeup(rt)
        if run_id:
            rt.active_run_id = run_id
        if rt.mute_current_turn_tts and (not rt.muted_turn_run_id or (run_id and run_id != rt.muted_turn_run_id)):
            if not rt.side_conversation_active:
                rt.mute_current_turn_tts = False
                rt.muted_turn_run_id = ""
        gen = self.current_generation(session_id)
        if rt.active_turn_generation <= 0:
            rt.active_turn_generation = gen
        if rt.voice_mode and not self._is_tts_muted_for_turn(rt, run_id) and not rt.side_conversation_active:
            self._supersede_tts_audio(
                rt,
                reason="new_agent_reply",
                new_utterance_id=utterance_id,
                min_generation=gen,
                emit_flush=True,
            )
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
        if rt.voice_mode and not self._is_tts_muted_for_turn(rt, rt.active_utterance.run_id):
            for spoken_text, start_char, end_char in rt.sentence_buffer.push_delta(delta):
                seg = SpokenSegment(
                    segment_id=rt.tts_segment_id,
                    spoken_text=spoken_text,
                    display_start=start_char,
                    display_end=end_char,
                )
                rt.tts_segment_id += 1
                self._enqueue_tts_segment(rt, rt.active_utterance.generation, rt.active_utterance.utterance_id, seg)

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
        utterance = rt.active_utterance
        already_spoken = bool(run_id and rt.last_spoken_run_id == run_id)
        effective_run_id = run_id or (utterance.run_id if utterance is not None else rt.active_run_id)
        tts_muted = self._is_tts_muted_for_turn(rt, effective_run_id) or rt.user_muted_turn_tts
        side_chat_was_active = bool(rt.side_conversation_active)
        if intermediate or not run_terminal:
            if utterance is not None:
                if not cancelled and rt.voice_mode and not tts_muted and not side_chat_was_active:
                    if not intermediate and final_text and not utterance.display_text and not already_spoken:
                        utterance.append_display(final_text)
                        for spoken_text, start_char, end_char in rt.sentence_buffer.push_delta(final_text):
                            seg = SpokenSegment(
                                segment_id=rt.tts_segment_id,
                                spoken_text=spoken_text,
                                display_start=start_char,
                                display_end=end_char,
                            )
                            rt.tts_segment_id += 1
                            self._enqueue_tts_segment(rt, utterance.generation, utterance.utterance_id, seg)
                    for spoken_text, start_char, end_char in rt.sentence_buffer.flush():
                        seg = SpokenSegment(
                            segment_id=rt.tts_segment_id,
                            spoken_text=spoken_text,
                            display_start=start_char,
                            display_end=end_char,
                        )
                        rt.tts_segment_id += 1
                        self._enqueue_tts_segment(rt, utterance.generation, utterance.utterance_id, seg)
                    if not intermediate and effective_run_id:
                        rt.last_spoken_run_id = effective_run_id
                self._emit(
                    session_id,
                    "assistant.done",
                    {
                        "utterance_id": utterance.utterance_id,
                        "run_id": effective_run_id,
                        "total_chars": len(utterance.display_text),
                        **({"intermediate": True} if intermediate else {}),
                    },
                    generation=utterance.generation,
                )
            elif (
                not intermediate
                and not cancelled
                and final_text
                and rt.voice_mode
                and not already_spoken
                and not tts_muted
                and not side_chat_was_active
            ):
                gen = self.current_generation(session_id)
                utt_id = f"utt_{effective_run_id or uuid4().hex[:8]}"
                self._supersede_tts_audio(
                    rt,
                    reason="new_agent_reply",
                    new_utterance_id=utt_id,
                    min_generation=gen,
                    emit_flush=True,
                )
                self._enqueue_tts_text(rt, gen, utt_id, final_text)
                if effective_run_id:
                    rt.last_spoken_run_id = effective_run_id
            rt.sentence_buffer.reset()
            rt.active_utterance = None
            return

        if (
            not cancelled
            and rt.voice_mode
            and side_chat_was_active
            and not rt.user_muted_turn_tts
            and not already_spoken
            and (final_text or (utterance is not None and utterance.display_text))
        ):
            spoken_payload = (
                final_text
                if final_text
                else (utterance.display_text if utterance is not None else "")
            ).strip()
            gen = self.current_generation(session_id)
            utt_id = utterance.utterance_id if utterance is not None else f"utt_{effective_run_id or uuid4().hex[:8]}"
            if spoken_payload:
                if rt.side_replies_in_flight > 0:
                    rt.deferred_work_spoken_text = spoken_payload
                else:
                    # Append cleanly behind the side conversation without cutting off active side TTS.
                    self._enqueue_tts_text(rt, gen, utt_id, spoken_payload)
                if effective_run_id:
                    rt.last_spoken_run_id = effective_run_id
            if utterance is not None:
                self._emit(
                    session_id,
                    "assistant.done",
                    {
                        "utterance_id": utterance.utterance_id,
                        "run_id": effective_run_id,
                        "total_chars": len(utterance.display_text),
                    },
                    generation=utterance.generation,
                )
        elif not cancelled:
            if utterance is None and final_text and rt.voice_mode and not already_spoken and not tts_muted:
                gen = self.current_generation(session_id)
                utt_id = f"utt_{run_id or uuid4().hex[:8]}"
                self._supersede_tts_audio(
                    rt,
                    reason="new_agent_reply",
                    new_utterance_id=utt_id,
                    min_generation=gen,
                    emit_flush=True,
                )
                utterance = UtteranceProjection(
                    utterance_id=utt_id,
                    generation=gen,
                    run_id=run_id,
                )
                rt.active_utterance = utterance
                rt.sentence_buffer.reset()
                rt.tts_segment_id = 0
            if utterance is not None:
                if rt.voice_mode and not tts_muted:
                    if final_text and not utterance.display_text and not already_spoken:
                        utterance.append_display(final_text)
                        for spoken_text, start_char, end_char in rt.sentence_buffer.push_delta(final_text):
                            seg = SpokenSegment(
                                segment_id=rt.tts_segment_id,
                                spoken_text=spoken_text,
                                display_start=start_char,
                                display_end=end_char,
                            )
                            rt.tts_segment_id += 1
                            self._enqueue_tts_segment(rt, utterance.generation, utterance.utterance_id, seg)
                    for spoken_text, start_char, end_char in rt.sentence_buffer.flush():
                        seg = SpokenSegment(
                            segment_id=rt.tts_segment_id,
                            spoken_text=spoken_text,
                            display_start=start_char,
                            display_end=end_char,
                        )
                        rt.tts_segment_id += 1
                        self._enqueue_tts_segment(rt, utterance.generation, utterance.utterance_id, seg)
                    if effective_run_id:
                        rt.last_spoken_run_id = effective_run_id
                self._emit(
                    session_id,
                    "assistant.done",
                    {
                        "utterance_id": utterance.utterance_id,
                        "run_id": run_id or utterance.run_id,
                        "total_chars": len(utterance.display_text),
                    },
                    generation=utterance.generation,
                )
        rt.mute_current_turn_tts = False
        rt.user_muted_turn_tts = False
        rt.muted_turn_run_id = ""
        rt.sentence_buffer.reset()
        rt.active_utterance = None
        rt.pending_tool_summary = ""
        rt.active_tools.clear()
        rt.work_turn_used_tools = False
        rt.side_conversation_active = False
        rt.current_work_request = ""
        rt.active_run_id = ""
        rt.floor_state = "idle"
        rt.idle_since_ms = self.now_ms()
        self.store.set_floor_state(session_id, "idle", active_utterance_id="")
        self._schedule_delivery_check(session_id)

    def on_tool_preparing(self, session_id: str, tool_name: str, summary: str = "") -> None:
        rt = self._runtime(session_id)
        name = str(tool_name or "").strip()
        rt.pending_tool_summary = f"{name}: {summary}" if summary else name
        if name and name not in _NON_WORK_DIRECT_TOOLS:
            rt.work_turn_used_tools = True
            if name not in rt.active_tools:
                rt.active_tools.append(name)

    def on_client_watermark(self, session_id: str, watermark: PlaybackWatermark | None) -> None:
        if watermark is None:
            return
        rt = self._runtime(session_id)
        rt.latest_watermark = watermark

    def on_input_activity(self, session_id: str, *, active: bool, modality: str = "typing") -> None:
        rt = self._runtime(session_id)
        now = self.now_ms()
        if modality == "vad":
            rt.voice_mode = True
        if active:
            self._cancel_voice_wakeup(rt)
        deadline = rt.coalescer.set_input_activity(active, now)
        if active:
            if rt.floor_state == "idle":
                rt.floor_state = "user_input_active"
                self.store.set_floor_state(session_id, "user_input_active")
        else:
            if rt.floor_state == "user_input_active" and not rt.coalescer.has_pending:
                rt.floor_state = "idle"
                rt.idle_since_ms = now
                self.store.set_floor_state(session_id, "idle")
                self._schedule_delivery_check(session_id)
        if deadline > now:
            self._schedule_coalesce_flush(session_id, deadline)

    def on_client_barge_in(self, session_id: str, *, reason: str = "user_stop", watermark: PlaybackWatermark | None = None) -> None:
        rt = self._runtime(session_id)
        self._cancel_voice_wakeup(rt)
        if watermark is not None:
            rt.latest_watermark = watermark
        if rt.voice_mode and (rt.client_speaking or rt.active_tts_utterance_id or not rt.tts_queue.empty()):
            rt.barge_in_interrupted_at_ms = self.now_ms()
            self._supersede_tts_audio(
                rt,
                reason=reason or "user_speaking_barge_in",
                new_utterance_id="",
                emit_flush=True,
                preserve_spoken_text=True,
            )
        self.barrier.set_fragment_pending(session_id, True)
        self._emit(session_id, "barge_in.acknowledged", {"reason": reason})

    # --- Unified Ingress ---

    async def admit_input(self, item: DuplexInput) -> dict[str, Any]:
        """Single ingress for text, voice transcripts, and UI actions (zero 409 races)."""
        self.ensure_observers_attached()
        session_id = item.session_id
        rt = self._runtime(session_id)
        request_id = item.client_request_id or f"duplex_{uuid4().hex[:12]}"
        normalized_item = DuplexInput(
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
        if normalized_item.watermark is not None:
            rt.latest_watermark = normalized_item.watermark
        if normalized_item.modality == "voice_transcript":
            rt.voice_mode = True
        self._cancel_voice_wakeup(rt)

        async with rt.admission_lock:
            gen = self.current_generation(session_id)
            if not normalized_item.is_partial:
                inserted, existing = self.store.record_input(
                    client_request_id=request_id,
                    session_id=session_id,
                    session_generation=gen,
                    modality=normalized_item.modality,
                    content=normalized_item.text,
                    watermark=normalized_item.watermark.as_dict() if normalized_item.watermark else None,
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

            status = self.host.session_status(session_id)
            active_tasks = self.store.list_tasks(session_id, active_only=True)
            assistant_speaking = self._is_assistant_speaking(rt)

            # Fast zero-overhead direct path when completely idle (neither generating nor speaking aloud).
            if (
                status == "idle"
                and not assistant_speaking
                and not active_tasks
                and not rt.coalescer.has_pending
                and normalized_item.modality != "ui_action"
                and not normalized_item.is_partial
            ):
                self._emit(session_id, "input.admitted", {"client_request_id": request_id, "state": "direct"})
                self.store.update_input_decision(request_id, decision="DIRECT", status="applied")
                rt.current_work_request = normalized_item.text
                rt.active_tools.clear()
                rt.work_turn_used_tools = False
                rt.side_conversation_active = False
                rt.deferred_work_spoken_text = ""
                rt.active_turn_generation = gen
                self.barrier.acknowledge_generation(session_id, gen)
                dispatch = await self.host.start_main_turn(
                    session_id,
                    normalized_item.text,
                    client_request_id=request_id,
                    attachments=list(normalized_item.attachments),
                    generation=gen,
                )
                return {
                    "ok": True,
                    "state": "direct",
                    "client_request_id": request_id,
                    "generation": gen,
                    **dispatch,
                }

            # Optimistic pseudo-full-duplex path: DO NOT cancel ongoing run!
            # Coalesce fragments and run ParallelArbitrator concurrently.
            immediate_unit, deadline_ms = rt.coalescer.push(normalized_item)
            self.barrier.set_fragment_pending(session_id, rt.coalescer.has_pending)
            self._emit(
                session_id,
                "input.admitted",
                {
                    "client_request_id": request_id,
                    "state": "arbitrating" if immediate_unit is not None else "listening",
                },
            )
            if immediate_unit is None:
                if deadline_ms > 0:
                    self._schedule_coalesce_flush(session_id, deadline_ms)
                return {
                    "ok": True,
                    "state": "listening",
                    "client_request_id": request_id,
                    "generation": gen,
                    "coalesce_deadline_ms": deadline_ms,
                }

        # Run arbitration and side-reply execution outside admission_lock so subsequent
        # user messages / barge-ins are never queued behind a slow LLM response.
        decision = await self._arbitrate_and_apply(immediate_unit)
        return {
            "ok": True,
            "state": "arbitrated",
            "client_request_id": request_id,
            "generation": self.current_generation(session_id),
            "decision": decision.as_dict(),
        }

    async def flush_coalescer_now(self, session_id: str) -> ArbitrationDecision | None:
        rt = self._runtime(session_id)
        unit = rt.coalescer.flush(self.now_ms())
        self.barrier.set_fragment_pending(session_id, rt.coalescer.has_pending)
        if unit is None:
            return None
        return await self._arbitrate_and_apply(unit)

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

    async def _arbitrate_and_apply(self, unit: ArbitrationUnit) -> ArbitrationDecision:
        session_id = unit.session_id
        rt = self._runtime(session_id)
        self.barrier.begin_arbitration(session_id)
        barrier_released = False
        preempted = False
        new_gen: int | None = None
        try:
            status = self.host.session_status(session_id)
            pending_question = self.host.live_pending_question(session_id)
            active_tasks = tuple(self.store.list_tasks(session_id, active_only=True))
            snap = self.host.read_only_context_snapshot(session_id)
            utterance = rt.active_utterance
            spoken_tail = (
                " ".join(seg.spoken_text for seg in utterance.spoken_segments[-3:])
                if utterance is not None and utterance.spoken_segments
                else (
                    utterance.display_text[-200:]
                    if utterance is not None
                    else rt.last_spoken_text[-240:]
                )
            )
            recently_interrupted = (
                rt.barge_in_interrupted_at_ms > 0
                and (self.now_ms() - rt.barge_in_interrupted_at_ms) <= 12000
            )
            pending_tool_name = rt.pending_tool_summary.split(":", 1)[0].strip()
            main_doing_work = bool(
                status == "running"
                and (
                    rt.active_tools
                    or rt.work_turn_used_tools
                    or (pending_tool_name and pending_tool_name not in _NON_WORK_DIRECT_TOOLS)
                )
            )
            context = ArbitrationContext(
                session_status=status,
                active_utterance_tail=utterance.display_text[-300:] if utterance is not None else "",
                active_utterance_spoken=spoken_tail,
                assistant_speaking_audio=self._is_assistant_speaking(rt),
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
            decision = await self.arbitrator.arbitrate(unit, context)
            should_preempt_work = (
                decision.decision == SteeringDecision.PREEMPT_PIVOT
                or bool(decision.interrupt_main_turn or decision.cancel_target_tasks)
            )
            if decision.decision in {SteeringDecision.PREEMPT_PIVOT, SteeringDecision.PREEMPT_STOP} and should_preempt_work:
                new_gen = self.store.bump_generation(session_id)
                preempted = bool(
                    (decision.interrupt_main_turn and status == "running")
                    or decision.cancel_target_tasks
                )
                # Erect GenerationFence BEFORE releasing barrier or stopping tasks!
                if decision.cancel_target_tasks:
                    for task_id in decision.target_task_ids:
                        updated = self.store.supersede_task(task_id, reason=decision.reason_code or "user_pivot")
                        if updated is not None:
                            self._emit(session_id, "task.ledger.patch", {"task": updated.as_dict()}, generation=new_gen)
            # Release SideEffectBarrier immediately once arbitration & fence settle — never hold
            # the barrier across slow side-reply LLM generation or host turn startup!
            self.barrier.end_arbitration(session_id, preempted=preempted, new_generation=new_gen)
            barrier_released = True
            return await self._apply_decision(
                unit=unit,
                decision=decision,
                context=context,
                context_snapshot=snap,
                new_gen=new_gen,
                preempted=preempted,
            )
        finally:
            if not barrier_released:
                self.barrier.end_arbitration(session_id, preempted=preempted, new_generation=new_gen)

    async def _apply_decision(
        self,
        *,
        unit: ArbitrationUnit,
        decision: ArbitrationDecision,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        new_gen: int | None,
        preempted: bool,
    ) -> ArbitrationDecision:
        session_id = unit.session_id
        rt = self._runtime(session_id)
        effective_gen = new_gen if new_gen is not None else self.current_generation(session_id)
        primary_req_id = unit.client_request_ids[0]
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
            {
                "client_request_id": primary_req_id,
                "client_request_ids": list(unit.client_request_ids),
                **decision.as_dict(),
                "session_generation": effective_gen,
            },
            generation=effective_gen,
        )

        if decision.decision in {SteeringDecision.IGNORE, SteeringDecision.IGNORE_ECHO}:
            return decision

        if decision.decision == SteeringDecision.SIDE_REPLY:
            await self._execute_side_reply(
                unit=unit,
                generation=effective_gen,
                context_snapshot=context_snapshot,
                active_tasks=list(context.active_tasks),
                pending_question=context.pending_question,
            )
            return decision

        if decision.decision == SteeringDecision.AMEND_TASK:
            for task_id in decision.target_task_ids:
                await self.host.amend_task(
                    session_id,
                    task_id,
                    unit.merged_text,
                    request_id=f"{primary_req_id}:{task_id}",
                )
                entry = self.store.get_task(task_id)
                if entry is not None:
                    self._emit(session_id, "task.ledger.patch", {"task": entry.as_dict()}, generation=effective_gen)
            return decision

        if decision.decision == SteeringDecision.ANSWER_PENDING:
            pending = context.pending_question or {}
            question_id = str(unit.target_id or pending.get("id") or "")
            answer_text = str(unit.action_payload.get("answer") or unit.merged_text or unit.action or "")
            if question_id:
                await self.host.answer_pending(
                    session_id,
                    question_id,
                    answer_text,
                    ui_action=(unit.modality == "ui_action"),
                )
            return decision

        if decision.decision == SteeringDecision.COALESCED_FOLLOWUP:
            if self.host.session_status(session_id) == "running":
                res = await self.host.admit_boundary_followup(
                    session_id,
                    unit.merged_text,
                    client_request_id=primary_req_id,
                    attachments=list(unit.attachments),
                    generation=effective_gen,
                )
                if res.get("promoted_to_next_turn") or res.get("status") == "chat_not_running":
                    rt.current_work_request = unit.merged_text
                    rt.active_tools.clear()
                    rt.work_turn_used_tools = False
                    rt.side_conversation_active = False
                    rt.active_turn_generation = effective_gen
                    self.barrier.acknowledge_generation(session_id, effective_gen)
                    await self.host.start_main_turn(
                        session_id,
                        unit.merged_text,
                        client_request_id=primary_req_id,
                        attachments=list(unit.attachments),
                        generation=effective_gen,
                    )
            else:
                rt.current_work_request = unit.merged_text
                rt.active_tools.clear()
                rt.work_turn_used_tools = False
                rt.side_conversation_active = False
                rt.active_turn_generation = effective_gen
                self.barrier.acknowledge_generation(session_id, effective_gen)
                await self.host.start_main_turn(
                    session_id,
                    unit.merged_text,
                    client_request_id=primary_req_id,
                    attachments=list(unit.attachments),
                    generation=effective_gen,
                )
            return decision

        # PREEMPT_STOP with interrupt_main_turn=False and cancel_target_tasks=False:
        # User asked the assistant to stop speaking aloud ("别说了 / 闭嘴") without cancelling
        # the ongoing work — silence TTS for this turn while letting the agent keep working!
        if (
            decision.decision == SteeringDecision.PREEMPT_STOP
            and not decision.interrupt_main_turn
            and not decision.cancel_target_tasks
        ):
            rt.muted_turn_run_id = rt.active_run_id or (
                rt.active_utterance.run_id if rt.active_utterance is not None else ""
            )
            running = self.host.session_status(session_id) == "running"
            rt.mute_current_turn_tts = running
            rt.user_muted_turn_tts = running
            rt.deferred_work_spoken_text = ""
            self._supersede_tts_audio(
                rt,
                reason=decision.reason_code or "mute_speech_keep_working",
                new_utterance_id="",
                min_generation=effective_gen,
                emit_flush=True,
            )
            await self._record_user_interruption(session_id, unit, primary_req_id, effective_gen)
            return decision

        # PREEMPT_PIVOT / PREEMPT_STOP (cancelling or pivoting active work)
        rt.mute_current_turn_tts = False
        rt.user_muted_turn_tts = False
        rt.muted_turn_run_id = ""
        rt.active_side_id = ""
        watermark = unit.watermark or rt.latest_watermark
        delivered_prefix, kept_chars = reconcile_spoken_prefix(rt.active_utterance, watermark)
        truncated_id = (
            rt.active_utterance.utterance_id
            if rt.active_utterance is not None
            else rt.active_tts_utterance_id
        )
        rt.floor_state = "flushing"
        self.store.set_floor_state(session_id, "flushing")
        await self._abort_tts_below(rt, effective_gen)
        self._emit(
            session_id,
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
        # Release barrier right after fence & flush so blocked tools unblock immediately.
        self.barrier.sync_generation(session_id, effective_gen)

        if decision.cancel_target_tasks:
            for task_id in decision.target_task_ids:
                await self.host.stop_task(session_id, task_id)

        if decision.decision == SteeringDecision.PREEMPT_STOP:
            if decision.interrupt_main_turn and self.host.session_status(session_id) == "running":
                await self.host.interrupt_main_turn(session_id, reason=decision.reason_code or "user_stop")
            await self._record_user_interruption(session_id, unit, primary_req_id, effective_gen)
            rt.active_utterance = None
            rt.floor_state = "idle"
            rt.idle_since_ms = self.now_ms()
            self.store.set_floor_state(session_id, "idle", active_utterance_id="")
            return decision

        # PREEMPT_PIVOT: splice with exact delivered_prefix watermark
        rt.current_work_request = unit.merged_text
        rt.side_conversation_active = False
        rt.deferred_work_spoken_text = ""
        watermark_payload = {
            "display_chars": kept_chars,
            "kept_text": delivered_prefix,
            "generation": effective_gen,
            "preserve_partial_prefix": True,
        }
        if self.host.session_status(session_id) == "running":
            res = await self.host.admit_preempt_pivot(
                session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
                generation=effective_gen,
                spoken_watermark=watermark_payload,
            )
            if res.get("promoted_to_next_turn") or res.get("status") == "chat_not_running":
                rt.active_tools.clear()
                rt.work_turn_used_tools = False
                rt.active_turn_generation = effective_gen
                self.barrier.acknowledge_generation(session_id, effective_gen)
                await self.host.start_main_turn(
                    session_id,
                    unit.merged_text,
                    client_request_id=primary_req_id,
                    attachments=list(unit.attachments),
                    generation=effective_gen,
                )
        else:
            rt.active_tools.clear()
            rt.work_turn_used_tools = False
            rt.active_turn_generation = effective_gen
            self.barrier.acknowledge_generation(session_id, effective_gen)
            await self.host.start_main_turn(
                session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
                generation=effective_gen,
            )
        return decision

    async def _record_user_interruption(
        self,
        session_id: str,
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
                session_id,
                unit.merged_text,
                client_request_id=primary_req_id,
                attachments=list(unit.attachments),
            )
            if isinstance(saved_user_msg, Mapping):
                self._emit(
                    session_id,
                    "user.message.saved",
                    {
                        "client_request_id": primary_req_id,
                        "user_message": dict(saved_user_msg),
                    },
                    generation=generation,
                )
        except Exception:
            logger.warning("Failed to persist user interruption message for %s", session_id, exc_info=True)

    async def _execute_side_reply(
        self,
        *,
        unit: ArbitrationUnit,
        generation: int,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None,
    ) -> None:
        side_id = f"side_{uuid4().hex[:10]}"
        session_id = unit.session_id
        rt = self._runtime(session_id)
        if self.host.session_status(session_id) == "running":
            # Isolate work-channel intermediate prose from hijacking TTS while the user
            # converses on the parallel talk channel (even without background task_start).
            rt.side_conversation_active = True
            rt.mute_current_turn_tts = True
            rt.muted_turn_run_id = rt.active_run_id or (
                rt.active_utterance.run_id if rt.active_utterance is not None else ""
            )
        rt.active_side_id = side_id
        rt.side_replies_in_flight += 1
        self._emit(
            session_id,
            "side.reply.start",
            {"side_id": side_id, "in_reply_to": unit.client_request_ids[0], "question": unit.merged_text},
            generation=generation,
        )
        side_history = self.store.list_unsynced_side_exchanges(session_id, limit=12)
        ongoing_work = {
            "request": rt.current_work_request,
            "active_tools": list(rt.active_tools),
            "used_tools": bool(rt.work_turn_used_tools),
            "output_tail": rt.active_utterance.display_text[-260:] if rt.active_utterance is not None else "",
        }
        streamed_chunks: list[str] = []
        side_sentence_buf = VoiceSentenceBuffer()
        side_seg_id = 0
        tts_prepared = False
        side_audio_epoch: int | None = None

        def _is_still_current() -> bool:
            return rt.active_side_id == side_id

        def _prepare_side_tts(*, force_reset: bool = False) -> None:
            nonlocal tts_prepared, side_audio_epoch
            if not rt.voice_mode or not _is_still_current():
                return
            if tts_prepared and not force_reset:
                return
            tts_prepared = True
            side_audio_epoch = self._supersede_tts_audio(
                rt,
                reason="new_side_reply",
                new_utterance_id=side_id,
                min_generation=generation,
                emit_flush=True,
            )

        def _on_side_reset() -> None:
            nonlocal side_seg_id
            streamed_chunks.clear()
            side_sentence_buf.reset()
            side_seg_id = 0
            if tts_prepared:
                _prepare_side_tts(force_reset=True)

        def _on_side_delta(delta: str) -> None:
            nonlocal side_seg_id
            if not _is_still_current():
                return
            chunk = str(delta or "")
            if not chunk:
                return
            streamed_chunks.append(chunk)
            self._emit(
                session_id,
                "side.reply.delta",
                {"side_id": side_id, "delta": chunk},
                generation=generation,
            )
            if rt.voice_mode:
                _prepare_side_tts()
                for spoken_text, start_char, end_char in side_sentence_buf.push_delta(chunk):
                    seg = SpokenSegment(
                        segment_id=side_seg_id,
                        spoken_text=spoken_text,
                        display_start=start_char,
                        display_end=end_char,
                    )
                    side_seg_id += 1
                    self._enqueue_tts_segment(
                        rt,
                        generation,
                        side_id,
                        seg,
                        audio_epoch=side_audio_epoch,
                    )

        try:
            if self.side_responder is not None:
                try:
                    reply_text = await self.side_responder.respond(
                        question=unit.merged_text,
                        context_snapshot=context_snapshot,
                        active_tasks=active_tasks,
                        pending_question=pending_question,
                        side_history=side_history,
                        ongoing_work=ongoing_work,
                        on_delta=_on_side_delta,
                        on_reset=_on_side_reset,
                        voice_mode=rt.voice_mode,
                    )
                except TypeError:
                    reply_text = await self.side_responder.respond(
                        question=unit.merged_text,
                        context_snapshot=context_snapshot,
                        active_tasks=active_tasks,
                        pending_question=pending_question,
                    )
            else:
                reply_text = localized(
                    "Got it — we can talk about \"{question}\" while my current work keeps running.",
                    "行，咱们先聊「{question}」，手头的活还在继续。",
                    question=unit.merged_text[:60],
                )
            self.store.record_side_exchange(
                side_id=side_id,
                session_id=session_id,
                generation=generation,
                request_text=unit.merged_text,
                reply_text=reply_text,
            )
            streamed_text = "".join(streamed_chunks).strip()
            if streamed_text and streamed_text == reply_text.strip():
                if rt.voice_mode and tts_prepared and _is_still_current():
                    for spoken_text, start_char, end_char in side_sentence_buf.flush():
                        seg = SpokenSegment(
                            segment_id=side_seg_id,
                            spoken_text=spoken_text,
                            display_start=start_char,
                            display_end=end_char,
                        )
                        side_seg_id += 1
                        self._enqueue_tts_segment(
                            rt,
                            generation,
                            side_id,
                            seg,
                            audio_epoch=side_audio_epoch,
                        )
            else:
                # Non-streaming responder, or deterministic fallback after partial stream error.
                if not streamed_text:
                    self._emit(
                        session_id,
                        "side.reply.delta",
                        {"side_id": side_id, "delta": reply_text},
                        generation=generation,
                    )
                if rt.voice_mode and reply_text and _is_still_current():
                    _prepare_side_tts(force_reset=bool(streamed_text))
                    self._enqueue_tts_text(rt, generation, side_id, reply_text, audio_epoch=side_audio_epoch)
            self._emit(
                session_id,
                "side.reply.done",
                {"side_id": side_id, "in_reply_to": unit.client_request_ids[0], "text": reply_text},
                generation=generation,
            )
        finally:
            rt.side_replies_in_flight = max(0, rt.side_replies_in_flight - 1)
            if rt.active_side_id == side_id:
                rt.active_side_id = ""
            if rt.side_replies_in_flight == 0:
                deferred = rt.deferred_work_spoken_text
                if deferred:
                    rt.deferred_work_spoken_text = ""
                    if rt.voice_mode and not rt.user_muted_turn_tts:
                        self._enqueue_tts_text(
                            rt,
                            self.current_generation(session_id),
                            f"utt_deferred_{uuid4().hex[:8]}",
                            deferred,
                        )

    # --- Full-Duplex API Voice Mode (M5) ---

    def _ensure_tts_worker(self, rt: _SessionRuntime) -> None:
        if rt.tts_worker is not None and not rt.tts_worker.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        rt.tts_worker = loop.create_task(self._run_tts_worker(rt), name=f"cyrene-duplex-tts:{rt.session_id}")

    def _enqueue_tts_segment(
        self,
        rt: _SessionRuntime,
        generation: int,
        utterance_id: str,
        segment: SpokenSegment,
        *,
        audio_epoch: int | None = None,
    ) -> None:
        if not rt.voice_mode or self.voice_egress.provider_id == "disabled":
            return
        effective_epoch = int(rt.audio_epoch) if audio_epoch is None else int(audio_epoch)
        if effective_epoch < rt.audio_epoch:
            return
        if rt.active_tts_utterance_id != utterance_id:
            rt.active_tts_utterance_id = utterance_id
        self._ensure_tts_worker(rt)
        rt.tts_queue.put_nowait((int(generation), effective_epoch, utterance_id, segment))

    def _enqueue_tts_text(
        self,
        rt: _SessionRuntime,
        generation: int,
        utterance_id: str,
        text: str,
        *,
        audio_epoch: int | None = None,
    ) -> None:
        buf = VoiceSentenceBuffer()
        segments = buf.push_delta(text) + buf.flush()
        for idx, (spoken_text, start_char, end_char) in enumerate(segments):
            seg = SpokenSegment(
                segment_id=idx,
                spoken_text=spoken_text,
                display_start=start_char,
                display_end=end_char,
            )
            self._enqueue_tts_segment(rt, generation, utterance_id, seg, audio_epoch=audio_epoch)

    async def _abort_tts_below(self, rt: _SessionRuntime, min_generation: int) -> None:
        rt.audio_epoch += 1
        rt.active_tts_utterance_id = ""
        rt.client_speaking = False
        rt.last_spoken_text = ""
        rt.tts_cancel_event.set()
        rt.tts_cancel_event = asyncio.Event()
        kept: list[tuple[int, int, str, SpokenSegment] | None] = []
        while not rt.tts_queue.empty():
            try:
                item = rt.tts_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is None or (item[0] >= min_generation and item[1] >= rt.audio_epoch):
                kept.append(item)
        for item in kept:
            rt.tts_queue.put_nowait(item)
        await self.voice_egress.abort_below_generation(min_generation)

    async def _run_tts_worker(self, rt: _SessionRuntime) -> None:
        try:
            while True:
                item = await rt.tts_queue.get()
                if item is None:
                    return
                generation, audio_epoch, utterance_id, segment = item
                if (
                    not rt.voice_mode
                    or generation < self.current_generation(rt.session_id)
                    or audio_epoch < rt.audio_epoch
                ):
                    continue
                cancel_event = rt.tts_cancel_event
                utterance_hash = zlib.crc32(utterance_id.encode("utf-8")) & 0xFFFF
                async for chunk in self.voice_egress.synthesize_stream(
                    segment,
                    generation=generation,
                    utterance_id=utterance_id,
                    cancel_event=cancel_event,
                ):
                    if (
                        not rt.voice_mode
                        or cancel_event.is_set()
                        or generation < self.current_generation(rt.session_id)
                        or audio_epoch < rt.audio_epoch
                    ):
                        break
                    rt.tts_seq = (rt.tts_seq + 1) & 0xFFFF
                    rt.last_spoken_text = (rt.last_spoken_text + " " + segment.spoken_text).strip()[-400:]
                    self._emit(
                        rt.session_id,
                        "voice.audio.meta",
                        {
                            "utterance_id": utterance_id,
                            "utterance_hash": utterance_hash,
                            "audio_epoch": audio_epoch,
                            "segment_id": segment.segment_id,
                            "seq": rt.tts_seq,
                            "spoken_text": segment.spoken_text,
                            "display_start_char": segment.display_start,
                            "display_end_char": segment.display_end,
                            "duration_ms": chunk.duration_ms,
                            "sample_rate": chunk.sample_rate,
                            "mime": "audio/wav",
                        },
                        generation=generation,
                    )
                    frame_bytes = pack_binary_audio_frame(
                        kind=BINARY_FRAME_AUDIO_DOWN,
                        generation=generation,
                        utterance_hash=utterance_hash,
                        seq=rt.tts_seq,
                        payload=chunk.pcm_or_wav,
                    )
                    self._emit_binary(rt.session_id, frame_bytes)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Duplex TTS worker crashed for %s", rt.session_id)

    async def _run_idle_voice_wakeup(self, session_id: str, expected_token: int) -> bool:
        rt = self._runtime(session_id)
        if (
            not rt.voice_mode
            or rt.voice_wake_token != expected_token
            or self.host.session_status(session_id) != "idle"
            or rt.coalescer.input_active
            or rt.coalescer.has_pending
            or self._is_assistant_speaking(rt)
        ):
            return False
        gen = self.current_generation(session_id)
        caps = self.voice_capabilities()
        self._emit(
            session_id,
            "voice.mode.changed",
            {"enabled": True, "state": "waking", "capabilities": caps.as_dict()},
            generation=gen,
        )
        active_tasks = self.store.list_tasks(session_id, active_only=True)
        task_note = (
            f" Active background tasks: {', '.join(t.title or t.task_id for t in active_tasks[:3])}."
            if active_tasks
            else ""
        )
        wake_prompt = localized(
            "[Full-duplex voice mode started]\n"
            "The user opened full-duplex voice mode and has been quiet for a few seconds. "
            "Greet them naturally in one short spoken sentence in their language and ask what they need."
            "{task_note} Keep spoken responses concise and conversational.",
            "[全双工语音模式已开启]\n"
            "用户开启全双工实时语音对话后暂时没有先开口。请用一句简短、自然的口语向用户打招呼并询问需要帮什么。"
            "{task_note} 语音模式下回复尽量口语化、简洁直接。",
            task_note=task_note,
        )
        try:
            await self.host.start_main_turn(
                session_id,
                wake_prompt,
                client_request_id=f"voice_wake_{uuid4().hex[:10]}",
                attachments=[],
                generation=gen,
                hidden_wakeup=True,
            )
        except TypeError:
            await self.host.start_main_turn(
                session_id,
                wake_prompt,
                client_request_id=f"voice_wake_{uuid4().hex[:10]}",
                attachments=[],
                generation=gen,
            )
        return True

    def _schedule_idle_voice_wakeup(self, session_id: str) -> None:
        rt = self._runtime(session_id)
        self._cancel_voice_wakeup(rt)
        token = rt.voice_wake_token
        delay_ms = self._voice_wake_delay_ms
        if self._schedule_fn is not None:
            self._schedule_fn(delay_ms, lambda: self._run_idle_voice_wakeup(session_id, token))
            return

        async def _wait_and_wake() -> None:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                await self._run_idle_voice_wakeup(session_id, token)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Delayed voice wakeup failed for %s", session_id)

        rt.voice_wake_timer = asyncio.create_task(_wait_and_wake())

    async def set_voice_mode(
        self,
        session_id: str,
        *,
        enabled: bool,
        wake_agent: bool = True,
        reason: str = "",
    ) -> dict[str, Any]:
        """Toggle full-duplex API voice mode; wake idle assistant only if user stays silent for wake delay."""
        rt = self._runtime(session_id)
        caps = self.voice_capabilities()
        if enabled and not caps.voice_duplex:
            self._emit(
                session_id,
                "voice.unavailable",
                {"code": "api_voice_not_configured", "capabilities": caps.as_dict()},
            )
            return {
                "ok": False,
                "enabled": False,
                "code": "api_voice_not_configured",
                "capabilities": caps.as_dict(),
            }

        if not enabled:
            rt.voice_mode = False
            rt.barge_in_interrupted_at_ms = 0
            self._cancel_voice_wakeup(rt)
            rt.sentence_buffer.reset()
            if self.voice_ingress is not None and hasattr(self.voice_ingress, "clear_session"):
                self.voice_ingress.clear_session(session_id)
            gen = self.store.bump_generation(session_id)
            await self._abort_tts_below(rt, gen)
            stop_reason = str(reason or "voice_mode_stopped").strip() or "voice_mode_stopped"
            self._emit(
                session_id,
                "output.flush",
                {
                    "min_generation": gen,
                    "min_audio_epoch": rt.audio_epoch,
                    "truncated_utterance_id": "",
                    "kept_chars": 0,
                    "reason": stop_reason,
                },
                generation=gen,
            )
            self._emit(
                session_id,
                "voice.mode.changed",
                {"enabled": False, "state": "idle", "reason": stop_reason, "capabilities": caps.as_dict()},
                generation=gen,
            )
            return {"ok": True, "enabled": False, "woke_agent": False, "reason": stop_reason, "generation": gen, "capabilities": caps.as_dict()}

        rt.voice_mode = True
        self._ensure_tts_worker(rt)
        gen = self.current_generation(session_id)
        status = self.host.session_status(session_id)
        woke_agent = False
        wake_scheduled = False
        self._emit(
            session_id,
            "voice.mode.changed",
            {
                "enabled": True,
                "state": "listening",
                "capabilities": caps.as_dict(),
            },
            generation=gen,
        )

        if wake_agent:
            if status == "idle":
                if self._voice_wake_delay_ms <= 0 and self._schedule_fn is None:
                    self._cancel_voice_wakeup(rt)
                    woke_agent = await self._run_idle_voice_wakeup(session_id, rt.voice_wake_token)
                else:
                    wake_scheduled = True
                    self._schedule_idle_voice_wakeup(session_id)
            elif status == "awaiting_user":
                pending = self.host.live_pending_question(session_id) or {}
                prompt_text = str(pending.get("text") or "").strip()
                spoken = (
                    localized(
                        "Voice mode is live. There is a pending question waiting for your confirmation: {prompt}",
                        "语音模式已开启，当前有一项待你确认的问题：{prompt}",
                        prompt=prompt_text[:180],
                    )
                    if prompt_text
                    else localized(
                        "Voice mode is live, and there is a pending confirmation on screen.",
                        "语音模式已开启，屏幕上有一项待确认的操作。",
                    )
                )
                utt_id = f"voice_pending_{uuid4().hex[:8]}"
                self._supersede_tts_audio(
                    rt,
                    reason="voice_pending_prompt",
                    new_utterance_id=utt_id,
                    min_generation=gen,
                    emit_flush=True,
                )
                self._enqueue_tts_text(rt, gen, utt_id, spoken)

        return {
            "ok": True,
            "enabled": True,
            "woke_agent": woke_agent,
            "wake_scheduled": wake_scheduled,
            "wake_delay_ms": self._voice_wake_delay_ms,
            "generation": gen,
            "capabilities": caps.as_dict(),
        }

    async def on_voice_audio_frame(
        self,
        session_id: str,
        pcm16: bytes,
        *,
        sample_rate: int = 16000,
        utterance_hash: int = 0,
    ) -> bool:
        """Accept uplink 16kHz PCM16 audio frames into API ASR ingress."""
        caps = self.voice_capabilities()
        if self.voice_ingress is None or not caps.asr_ready:
            return False
        rt = self._runtime(session_id)
        self._cancel_voice_wakeup(rt)
        if not rt.voice_mode:
            rt.voice_mode = True
            self._ensure_tts_worker(rt)
        try:
            events = await self.voice_ingress.feed_audio_frame(
                pcm16,
                sample_rate=sample_rate,
                now_ms=self.now_ms(),
                session_id=session_id,
                utterance_hash=utterance_hash,
            )
        except TypeError:
            events = await self.voice_ingress.feed_audio_frame(
                pcm16,
                sample_rate=sample_rate,
                now_ms=self.now_ms(),
                session_id=session_id,
            )
        for evt in events:
            if evt.text:
                self._emit(
                    session_id,
                    "voice.transcript",
                    {"text": evt.text, "is_final": evt.is_final, "provider": evt.provider},
                )
                if evt.is_final:
                    await self.admit_input(
                        DuplexInput(
                            client_request_id=f"voice_{uuid4().hex[:10]}",
                            session_id=session_id,
                            text=evt.text,
                            modality="voice_transcript",
                            watermark=rt.latest_watermark,
                            received_at_ms=self.now_ms(),
                        )
                    )
        return True

    async def on_voice_utterance_end(
        self,
        session_id: str,
        *,
        client_request_id: str = "",
        utterance_hash: int = 0,
        assistant_speaking: bool | None = None,
        watermark: PlaybackWatermark | None = None,
    ) -> dict[str, Any]:
        """Finalize one spoken utterance via cloud API ASR in strict FIFO speaking order."""
        rt = self._runtime(session_id)
        self._cancel_voice_wakeup(rt)
        if assistant_speaking is True:
            # Playback was already stopped locally on barge-in; record transient interruption
            # marker without latching rt.client_speaking=True forever.
            rt.barge_in_interrupted_at_ms = self.now_ms()
            rt.client_speaking = False
        async with rt.voice_asr_lock:
            if watermark is not None:
                rt.latest_watermark = watermark
            req_id = str(client_request_id or "").strip() or f"voice_{uuid4().hex[:10]}"
            if req_id in rt.seen_voice_req_ids:
                return {"ok": True, "duplicate": True, "client_request_id": req_id}
            rt.seen_voice_req_ids.append(req_id)
            if len(rt.seen_voice_req_ids) > 128:
                del rt.seen_voice_req_ids[: len(rt.seen_voice_req_ids) - 128]
            caps = self.voice_capabilities()
            if self.voice_ingress is None or not caps.asr_ready:
                return {"ok": False, "code": "api_voice_not_configured"}
            try:
                evt = await self.voice_ingress.on_speech_end(
                    now_ms=self.now_ms(),
                    session_id=session_id,
                    utterance_hash=utterance_hash,
                )
            except TypeError:
                evt = await self.voice_ingress.on_speech_end(now_ms=self.now_ms(), session_id=session_id)
            if evt is None or not evt.text.strip():
                self._emit(
                    session_id,
                    "voice.transcript",
                    {"client_request_id": req_id, "text": "", "silence_only": True, "is_final": True},
                )
                return {"ok": True, "silence_only": True, "client_request_id": req_id}
            self._emit(
                session_id,
                "voice.transcript",
                {"client_request_id": req_id, "text": evt.text, "is_final": True, "provider": evt.provider},
            )
            result = await self.admit_input(
                DuplexInput(
                    client_request_id=req_id,
                    session_id=session_id,
                    text=evt.text,
                    modality="voice_transcript",
                    watermark=rt.latest_watermark,
                    received_at_ms=self.now_ms(),
                )
            )
            return {"ok": True, "client_request_id": req_id, "transcript": evt.text, "admitted": result}

    # --- Task Lifecycle & Asynchronous Delivery Observer ---

    def on_task_lifecycle(
        self,
        operation: str,
        owner_session_id: str,
        task_id: str,
        details: Mapping[str, Any],
    ) -> TaskLedgerEntry | None:
        """Mirror session_management task create/update/stop into TaskLedger."""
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
            entry = self.store.upsert_task(
                task_id=task_id,
                owner_session_id=owner_session_id,
                status="cancelling",
                last_milestone="stopped",
            )
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
            return entry
        if operation == "session_send_message":
            entry = self.store.upsert_task(
                task_id=task_id,
                owner_session_id=owner_session_id,
                status="running",
                last_milestone="updated",
            )
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
            return entry
        return None

    async def handle_task_event(
        self,
        owner_session_id: str,
        task_id: str,
        event: Mapping[str, Any],
        *,
        event_id: str = "",
        event_task_generation: int | None = None,
    ) -> bool:
        """Intercept background task notifications through GenerationFence + DeliverArbiter."""
        resolved_event_id = event_id or f"dlv_{task_id}_{event.get('run_id') or ''}_{event.get('node_id') or uuid4().hex[:8]}"
        outcome, item = self.deliver.accept_task_event(
            session_id=owner_session_id,
            task_id=task_id,
            event_id=resolved_event_id,
            event=event,
            now_ms=self.now_ms(),
            event_task_generation=event_task_generation,
        )
        if outcome == "discarded_stale":
            self._emit(
                owner_session_id,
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
            self._emit(owner_session_id, "task.ledger.patch", {"task": entry.as_dict()})
        self._schedule_delivery_check(owner_session_id)
        return True

    def _schedule_delivery_check(self, session_id: str) -> None:
        rt = self._runtime(session_id)
        release_at = self.deliver.next_release_time_ms(
            session_id,
            idle_since_ms=rt.idle_since_ms,
            voice_mode=rt.voice_mode,
        )
        if release_at is None:
            return
        delay_ms = max(0, release_at - self.now_ms())
        if self._schedule_fn is not None:
            self._schedule_fn(delay_ms, lambda: self.try_release_deliveries(session_id))
            return
        if rt.deliver_timer is not None and not rt.deliver_timer.done():
            rt.deliver_timer.cancel()

        async def _wait_and_deliver() -> None:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                await self.try_release_deliveries(session_id)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Duplex delivery release failed for %s", session_id)

        rt.deliver_timer = asyncio.create_task(_wait_and_deliver())

    async def try_release_deliveries(self, session_id: str, *, force_flush: bool = False) -> DeliveryBatch | None:
        rt = self._runtime(session_id)
        status = self.host.session_status(session_id)
        effective_floor: FloorState = (
            "main_streaming"
            if status == "running" and rt.floor_state == "idle"
            else rt.floor_state
        )
        batch = self.deliver.collect_ready_batch(
            session_id,
            floor_state=effective_floor,
            input_active=rt.coalescer.input_active or rt.coalescer.has_pending,
            idle_since_ms=rt.idle_since_ms,
            now_ms=self.now_ms(),
            voice_mode=rt.voice_mode,
            force_flush=force_flush,
        )
        if batch is None:
            return None
        rt.floor_state = "delivering"
        self.store.set_floor_state(session_id, "delivering")
        self._emit(
            session_id,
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
            await self.host.deliver_batch_to_assistant(session_id, batch)
        except Exception:
            # Re-queue pending on transient dispatch error so restart/next tick retries safely.
            self.store.mark_deliveries_state(batch.event_ids, "pending")
            logger.exception("Failed to dispatch duplex delivery batch to %s", session_id)
            raise
        finally:
            if rt.floor_state == "delivering":
                rt.floor_state = "idle"
                rt.idle_since_ms = self.now_ms()
                self.store.set_floor_state(session_id, "idle")
        return batch

    async def shutdown(self) -> None:
        tasks: list[asyncio.Task[Any]] = []
        for rt in self._sessions.values():
            rt.voice_mode = False
            self._cancel_voice_wakeup(rt)
            rt.tts_cancel_event.set()
            for timer in (rt.coalesce_timer, rt.deliver_timer, rt.tts_worker):
                if timer is not None and not timer.done():
                    timer.cancel()
                    tasks.append(timer)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.voice_ingress is not None:
            await self.voice_ingress.close()
        await self.voice_egress.close()
