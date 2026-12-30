"""AudioFloorManager: owns TTS floor, audio_epoch arbitration, voice handoff, and ASR/TTS loops."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import time
from typing import Any
from uuid import uuid4
import zlib

from cyrene.localization import localized

from .models import DuplexInput, PlaybackWatermark, SpokenSegment, UtteranceProjection
from .protocol import BINARY_FRAME_AUDIO_DOWN, pack_binary_audio_frame
from .runtime_state import (
    DuplexHostPort,
    SessionRuntime,
    host_live_pending_question,
    host_session_status,
)
from .store import DuplexStore
from .voice_adapters import (
    ApiVoiceCapabilities,
    CyreneApiVoiceEgress,
    VoiceSentenceBuffer,
    resolve_api_voice_capabilities,
)
from .voice_ports import ApiVoiceEgressPort, ApiVoiceIngressPort, NullApiVoiceEgress

logger = logging.getLogger(__name__)

EmitFrameFn = Callable[..., dict[str, Any]]
EmitBinaryFn = Callable[[str, bytes], None]
ScheduleFn = Callable[[int, Callable[[], Awaitable[None]]], Any]
AdmitVoiceFn = Callable[[DuplexInput], Awaitable[dict[str, Any]]]


def _voice_wake_prompt(task_titles: list[str]) -> str:
    task_note = f" Active background tasks: {', '.join(task_titles[:3])}." if task_titles else ""
    return localized(
        "[Full-duplex voice mode started]\n"
        "The user opened full-duplex voice mode and has been quiet for a few seconds. "
        "Greet them naturally in one short spoken sentence in their language and ask what they need."
        "{task_note} Keep spoken responses concise and conversational.",
        "[全双工语音模式已开启]\n"
        "用户开启全双工实时语音对话后暂时没有先开口。请用一句简短、自然的口语向用户打招呼并询问需要帮什么。"
        "{task_note} 语音模式下回复尽量口语化、简洁直接。",
        task_note=task_note,
    )


def _pending_voice_prompt(prompt_text: str) -> str:
    if prompt_text:
        return localized(
            "Voice mode is live. There is a pending question waiting for your confirmation: {prompt}",
            "语音模式已开启，当前有一项待你确认的问题：{prompt}",
            prompt=prompt_text[:180],
        )
    return localized(
        "Voice mode is live, and there is a pending confirmation on screen.",
        "语音模式已开启，屏幕上有一项待确认的操作。",
    )


def _audio_mime_for_bytes(payload: bytes) -> str:
    if payload[:4] == b"RIFF" and payload[8:12] == b"WAVE":
        return "audio/wav"
    return "audio/mpeg"


async def _finish_asr_ingress(
    voice_ingress: ApiVoiceIngressPort,
    *,
    now_ms: int,
    session_id: str,
    utterance_hash: int,
) -> Any:
    try:
        return await voice_ingress.on_speech_end(
            now_ms=now_ms,
            session_id=session_id,
            utterance_hash=utterance_hash,
        )
    except TypeError:
        return await voice_ingress.on_speech_end(now_ms=now_ms, session_id=session_id)


def _enqueue_utterance_segments(
    floor: "AudioFloorManager",
    rt: SessionRuntime,
    utterance: UtteranceProjection,
    segments: list[tuple[str, int, int]],
) -> None:
    for spoken_text, start_char, end_char in segments:
        seg = SpokenSegment(
            segment_id=rt.tts_segment_id,
            spoken_text=spoken_text,
            display_start=start_char,
            display_end=end_char,
        )
        rt.tts_segment_id += 1
        floor.enqueue_tts_segment(rt, utterance.generation, utterance.utterance_id, seg)


def _finish_intermediate_audio(
    floor: "AudioFloorManager",
    rt: SessionRuntime,
    *,
    generation: int,
    run_id: str,
    final_text: str,
    intermediate: bool,
    cancelled: bool,
    tts_muted: bool,
    already_spoken: bool,
) -> None:
    utterance = rt.active_utterance
    allow_tts = not cancelled and rt.voice_mode and not tts_muted and not rt.side_conversation_active
    if utterance is not None:
        if allow_tts:
            if not intermediate and final_text and not utterance.display_text and not already_spoken:
                utterance.append_display(final_text)
                _enqueue_utterance_segments(floor, rt, utterance, rt.sentence_buffer.push_delta(final_text))
            _enqueue_utterance_segments(floor, rt, utterance, rt.sentence_buffer.flush())
            floor.finish_tts_utterance(rt, utterance.generation, utterance.utterance_id)
            if not intermediate and run_id:
                rt.last_spoken_run_id = run_id
        payload: dict[str, Any] = {
            "utterance_id": utterance.utterance_id,
            "run_id": run_id,
            "total_chars": len(utterance.display_text),
        }
        if intermediate:
            payload["intermediate"] = True
        floor.emit_frame(rt.session_id, "assistant.done", payload, generation=utterance.generation)
    elif not intermediate and allow_tts and final_text and not already_spoken:
        utt_id = f"utt_{run_id or uuid4().hex[:8]}"
        floor.supersede_tts_audio(rt, reason="new_agent_reply", new_utterance_id=utt_id, min_generation=generation, emit_flush=True)
        floor.enqueue_tts_text(rt, generation, utt_id, final_text)
        if run_id:
            rt.last_spoken_run_id = run_id
    rt.sentence_buffer.reset()
    rt.active_utterance = None


def _finish_side_active_audio(
    floor: "AudioFloorManager",
    rt: SessionRuntime,
    *,
    generation: int,
    run_id: str,
    final_text: str,
    already_spoken: bool,
) -> None:
    utterance = rt.active_utterance
    spoken_payload = (final_text or (utterance.display_text if utterance is not None else "")).strip()
    if rt.voice_mode and not rt.user_muted_turn_tts and not already_spoken and spoken_payload:
        utt_id = utterance.utterance_id if utterance is not None else f"utt_{run_id or uuid4().hex[:8]}"
        if rt.side_replies_in_flight > 0:
            rt.deferred_work_spoken_text = spoken_payload
        else:
            floor.enqueue_tts_text(rt, generation, utt_id, spoken_payload, append=True)
        if run_id:
            rt.last_spoken_run_id = run_id
    if utterance is not None:
        floor.emit_frame(
            rt.session_id,
            "assistant.done",
            {"utterance_id": utterance.utterance_id, "run_id": run_id, "total_chars": len(utterance.display_text)},
            generation=utterance.generation,
        )


def _finish_standard_audio(
    floor: "AudioFloorManager",
    rt: SessionRuntime,
    *,
    generation: int,
    run_id: str,
    final_text: str,
    tts_muted: bool,
    already_spoken: bool,
) -> None:
    utterance = rt.active_utterance
    if utterance is None and final_text and rt.voice_mode and not already_spoken and not tts_muted:
        utt_id = f"utt_{run_id or uuid4().hex[:8]}"
        floor.supersede_tts_audio(rt, reason="new_agent_reply", new_utterance_id=utt_id, min_generation=generation, emit_flush=True)
        utterance = UtteranceProjection(utterance_id=utt_id, generation=generation, run_id=run_id)
        rt.active_utterance = utterance
        rt.sentence_buffer.reset()
        rt.tts_segment_id = 0
    if utterance is None:
        return
    if rt.voice_mode and not tts_muted:
        if final_text and not utterance.display_text and not already_spoken:
            utterance.append_display(final_text)
            _enqueue_utterance_segments(floor, rt, utterance, rt.sentence_buffer.push_delta(final_text))
        _enqueue_utterance_segments(floor, rt, utterance, rt.sentence_buffer.flush())
        floor.finish_tts_utterance(rt, utterance.generation, utterance.utterance_id)
        if run_id:
            rt.last_spoken_run_id = run_id
    floor.emit_frame(
        rt.session_id,
        "assistant.done",
        {"utterance_id": utterance.utterance_id, "run_id": run_id or utterance.run_id, "total_chars": len(utterance.display_text)},
        generation=utterance.generation,
    )


def _reset_terminal_audio_state(store: DuplexStore, rt: SessionRuntime, now_ms: int) -> None:
    rt.mute_current_turn_tts = False
    rt.user_muted_turn_tts = False
    rt.muted_turn_run_id = ""
    rt.sentence_buffer.reset()
    rt.active_utterance = None
    rt.pending_tool_summary = ""
    rt.active_tools.clear()
    rt.work_turn_used_tools = False
    rt.side_conversation_active = False
    rt.talk_prefix_snapshot = None
    rt.current_work_request = ""
    rt.active_run_id = ""
    rt.floor_state = "idle"
    rt.idle_since_ms = now_ms
    store.set_floor_state(rt.session_id, "idle", active_utterance_id="")


class AudioFloorManager:
    """Exclusive owner of duplex audio_epoch, TTS queue, voice handoff, and ASR ingress."""

    def __init__(
        self,
        store: DuplexStore,
        host: DuplexHostPort,
        *,
        emit_frame: EmitFrameFn,
        emit_binary: EmitBinaryFn,
        now_ms_fn: Callable[[], int],
        voice_ingress: ApiVoiceIngressPort | None = None,
        voice_egress: ApiVoiceEgressPort | None = None,
        voice_capabilities_fn: Callable[[], ApiVoiceCapabilities] | None = None,
        schedule_fn: ScheduleFn | None = None,
        voice_wake_delay_ms: int = 5000,
    ) -> None:
        self.store = store
        self.host = host
        self.emit_frame = emit_frame
        self._emit = emit_frame
        self._emit_binary = emit_binary
        self._now_ms = now_ms_fn
        self.voice_ingress = voice_ingress
        self.voice_egress: ApiVoiceEgressPort = voice_egress or NullApiVoiceEgress()
        self._voice_capabilities_fn = voice_capabilities_fn
        self._voice_caps_cache: ApiVoiceCapabilities | None = None
        self._voice_caps_cached_at: float = 0.0
        self._voice_caps_ttl_s: float = 2.0
        self._schedule_fn = schedule_fn
        self._voice_wake_delay_ms = max(0, int(voice_wake_delay_ms))

    def voice_capabilities(self, *, force_refresh: bool = False) -> ApiVoiceCapabilities:
        if self._voice_capabilities_fn is not None:
            return self._voice_capabilities_fn()
        if self.voice_ingress is None or isinstance(self.voice_egress, NullApiVoiceEgress):
            return ApiVoiceCapabilities()
        if not isinstance(self.voice_egress, CyreneApiVoiceEgress) and self.voice_egress.provider_id == "disabled":
            return ApiVoiceCapabilities()
        now = time.monotonic()
        if (
            not force_refresh
            and self._voice_caps_cache is not None
            and (now - self._voice_caps_cached_at) < self._voice_caps_ttl_s
        ):
            return self._voice_caps_cache
        resolved = resolve_api_voice_capabilities()
        self._voice_caps_cache = resolved
        self._voice_caps_cached_at = now
        return resolved

    def is_assistant_speaking(self, rt: SessionRuntime) -> bool:
        if not rt.voice_mode:
            return False
        recently_interrupted = (
            rt.barge_in_interrupted_at_ms > 0
            and (self._now_ms() - rt.barge_in_interrupted_at_ms) <= 12000
        )
        return bool(
            rt.client_speaking
            or rt.active_tts_utterance_id
            or not rt.tts_queue.empty()
            or recently_interrupted
        )

    def is_tts_muted_for_turn(self, rt: SessionRuntime, run_id: str = "") -> bool:
        if not rt.mute_current_turn_tts:
            return False
        if rt.muted_turn_run_id and run_id and run_id != rt.muted_turn_run_id:
            return False
        return True

    def cancel_voice_wakeup(self, rt: SessionRuntime) -> None:
        rt.voice_wake_token += 1
        if rt.voice_wake_timer is not None and not rt.voice_wake_timer.done():
            rt.voice_wake_timer.cancel()
        rt.voice_wake_timer = None

    def _close_active_tts_stream(self, rt: SessionRuntime) -> None:
        seg_q = rt.active_tts_seg_queue
        rt.active_tts_stream_key = None
        rt.active_tts_seg_queue = None
        if seg_q is not None:
            seg_q.put_nowait(None)

    def supersede_tts_audio(
        self,
        rt: SessionRuntime,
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
        self._close_active_tts_stream(rt)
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
                else self.store.get_generation(rt.session_id)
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

    def on_client_playback_state(self, rt: SessionRuntime, *, speaking: bool, utterance_id: str = "") -> None:
        rt.client_speaking = bool(speaking)
        if speaking:
            if utterance_id:
                rt.active_tts_utterance_id = utterance_id
        elif rt.tts_queue.empty() and (not utterance_id or utterance_id == rt.active_tts_utterance_id):
            rt.active_tts_utterance_id = ""

    def mute_speech_keep_working(self, rt: SessionRuntime, *, generation: int, reason: str) -> None:
        running = self.host.session_status(rt.session_id) == "running"
        rt.muted_turn_run_id = rt.active_run_id or (
            rt.active_utterance.run_id if rt.active_utterance is not None else ""
        )
        rt.mute_current_turn_tts = running
        rt.user_muted_turn_tts = running
        rt.deferred_work_spoken_text = ""
        self.supersede_tts_audio(
            rt,
            reason=reason or "mute_speech_keep_working",
            new_utterance_id="",
            min_generation=generation,
            emit_flush=True,
        )

    def enqueue_tts_segment(
        self,
        rt: SessionRuntime,
        generation: int,
        utterance_id: str,
        segment: SpokenSegment,
        *,
        audio_epoch: int | None = None,
        append: bool = False,
    ) -> None:
        if not rt.voice_mode or self.voice_egress.provider_id == "disabled":
            return
        effective_epoch = int(rt.audio_epoch) if audio_epoch is None else int(audio_epoch)
        if effective_epoch < rt.audio_epoch:
            return
        if (not append or not rt.active_tts_utterance_id) and rt.active_tts_utterance_id != utterance_id:
            rt.active_tts_utterance_id = utterance_id
        stream_key = (int(generation), effective_epoch, utterance_id)
        if rt.active_tts_stream_key == stream_key and rt.active_tts_seg_queue is not None:
            rt.active_tts_seg_queue.put_nowait(segment)
            return
        self._ensure_tts_worker(rt)
        rt.tts_queue.put_nowait((int(generation), effective_epoch, utterance_id, segment, bool(append)))

    def finish_tts_utterance(
        self,
        rt: SessionRuntime,
        generation: int,
        utterance_id: str,
        *,
        audio_epoch: int | None = None,
        append: bool = False,
    ) -> None:
        if not rt.voice_mode or self.voice_egress.provider_id == "disabled" or not utterance_id:
            return
        effective_epoch = int(rt.audio_epoch) if audio_epoch is None else int(audio_epoch)
        if effective_epoch < rt.audio_epoch:
            return
        stream_key = (int(generation), effective_epoch, utterance_id)
        if rt.active_tts_stream_key == stream_key and rt.active_tts_seg_queue is not None:
            self._close_active_tts_stream(rt)
            return
        if rt.tts_worker is not None and not rt.tts_worker.done():
            rt.tts_queue.put_nowait((int(generation), effective_epoch, utterance_id, None, bool(append)))

    def enqueue_tts_text(
        self,
        rt: SessionRuntime,
        generation: int,
        utterance_id: str,
        text: str,
        *,
        audio_epoch: int | None = None,
        append: bool = False,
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
            self.enqueue_tts_segment(rt, generation, utterance_id, seg, audio_epoch=audio_epoch, append=append)
        if segments:
            self.finish_tts_utterance(rt, generation, utterance_id, audio_epoch=audio_epoch, append=append)

    def push_display_delta_to_tts(self, rt: SessionRuntime, utterance: UtteranceProjection, delta: str) -> None:
        _enqueue_utterance_segments(self, rt, utterance, rt.sentence_buffer.push_delta(delta))

    def flush_deferred_work_tts(self, rt: SessionRuntime, *, generation: int) -> None:
        deferred = rt.deferred_work_spoken_text
        if not deferred:
            return
        rt.deferred_work_spoken_text = ""
        if rt.voice_mode and not rt.user_muted_turn_tts:
            self.enqueue_tts_text(rt, generation, f"utt_deferred_{uuid4().hex[:8]}", deferred, append=True)

    def handle_main_stream_finished(
        self,
        rt: SessionRuntime,
        *,
        generation: int,
        run_id: str = "",
        final_text: str = "",
        intermediate: bool = False,
        run_terminal: bool = True,
        cancelled: bool = False,
    ) -> bool:
        """Finalize main-stream utterance audio and return True when the turn reached terminal idle."""
        effective_run_id = run_id or (rt.active_utterance.run_id if rt.active_utterance is not None else rt.active_run_id)
        already_spoken = bool(run_id and rt.last_spoken_run_id == run_id)
        tts_muted = self.is_tts_muted_for_turn(rt, effective_run_id) or rt.user_muted_turn_tts
        if intermediate or not run_terminal:
            _finish_intermediate_audio(
                self,
                rt,
                generation=generation,
                run_id=effective_run_id,
                final_text=final_text,
                intermediate=intermediate,
                cancelled=cancelled,
                tts_muted=tts_muted,
                already_spoken=already_spoken,
            )
            return False

        if not cancelled and rt.side_conversation_active:
            _finish_side_active_audio(
                self,
                rt,
                generation=generation,
                run_id=effective_run_id,
                final_text=final_text,
                already_spoken=already_spoken,
            )
        elif not cancelled:
            _finish_standard_audio(
                self,
                rt,
                generation=generation,
                run_id=effective_run_id,
                final_text=final_text,
                tts_muted=tts_muted,
                already_spoken=already_spoken,
            )
        _reset_terminal_audio_state(self.store, rt, self._now_ms())
        return True

    async def abort_tts_below(self, rt: SessionRuntime, min_generation: int) -> None:
        rt.audio_epoch += 1
        rt.active_tts_utterance_id = ""
        rt.client_speaking = False
        rt.last_spoken_text = ""
        rt.tts_cancel_event.set()
        rt.tts_cancel_event = asyncio.Event()
        self._close_active_tts_stream(rt)
        kept: list[tuple[int, int, str, SpokenSegment | None, bool] | None] = []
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

    def _ensure_tts_worker(self, rt: SessionRuntime) -> None:
        if rt.tts_worker is not None and not rt.tts_worker.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        rt.tts_worker = loop.create_task(self._run_tts_worker(rt), name=f"cyrene-duplex-tts:{rt.session_id}")

    async def _run_tts_worker(self, rt: SessionRuntime) -> None:
        try:
            while True:
                item = await rt.tts_queue.get()
                if item is None:
                    return
                generation, audio_epoch, utterance_id, segment, append = item
                if segment is None:
                    continue
                supports_utt = (
                    callable(getattr(self.voice_egress, "supports_utterance_stream", None))
                    and self.voice_egress.supports_utterance_stream()
                )
                if supports_utt:
                    await self._synthesize_and_emit_utterance(
                        rt, generation, audio_epoch, utterance_id, segment, append
                    )
                else:
                    await self._synthesize_and_emit_segment(
                        rt, generation, audio_epoch, utterance_id, segment, append
                    )
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Duplex TTS worker crashed for %s", rt.session_id)

    def _drain_matching_utterance_segments(
        self,
        rt: SessionRuntime,
        stream_key: tuple[int, int, str],
        seg_queue: asyncio.Queue[SpokenSegment | None],
    ) -> bool:
        saw_eof = False
        deferred: list[tuple[int, int, str, SpokenSegment | None, bool] | None] = []
        while not rt.tts_queue.empty():
            try:
                queued = rt.tts_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if queued is None:
                deferred.append(queued)
                continue
            q_key = (queued[0], queued[1], queued[2])
            if q_key == stream_key and not saw_eof:
                if queued[3] is None:
                    saw_eof = True
                else:
                    seg_queue.put_nowait(queued[3])
            else:
                deferred.append(queued)
        for item in deferred:
            rt.tts_queue.put_nowait(item)
        return saw_eof

    async def _synthesize_and_emit_utterance(
        self,
        rt: SessionRuntime,
        generation: int,
        audio_epoch: int,
        utterance_id: str,
        first_segment: SpokenSegment,
        append: bool = False,
    ) -> None:
        current_gen = self.store.get_generation(rt.session_id)
        if not rt.voice_mode or generation < current_gen or audio_epoch < rt.audio_epoch:
            return
        cancel_event = rt.tts_cancel_event
        stream_key = (generation, audio_epoch, utterance_id)
        seg_queue: asyncio.Queue[SpokenSegment | None] = asyncio.Queue()
        seg_queue.put_nowait(first_segment)
        saw_eof = self._drain_matching_utterance_segments(rt, stream_key, seg_queue)
        if saw_eof:
            seg_queue.put_nowait(None)
        else:
            rt.active_tts_stream_key = stream_key
            rt.active_tts_seg_queue = seg_queue

        utterance_hash = zlib.crc32(utterance_id.encode("utf-8")) & 0xFFFF
        latest_seg = first_segment
        first_display_start = first_segment.display_start

        async def _iter_segments():
            nonlocal latest_seg
            while not cancel_event.is_set():
                get_task = asyncio.create_task(seg_queue.get())
                cancel_task = asyncio.create_task(cancel_event.wait())
                try:
                    done, _ = await asyncio.wait(
                        (get_task, cancel_task),
                        timeout=15.0,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if not done or cancel_task in done:
                        get_task.cancel()
                        await asyncio.gather(get_task, return_exceptions=True)
                        return
                    seg = get_task.result()
                finally:
                    if not cancel_task.done():
                        cancel_task.cancel()
                        await asyncio.gather(cancel_task, return_exceptions=True)
                if seg is None:
                    return
                latest_seg = seg
                rt.last_spoken_text = (rt.last_spoken_text + " " + seg.spoken_text).strip()[-400:]
                yield seg

        try:
            async for chunk in self.voice_egress.synthesize_utterance_stream(
                _iter_segments(),
                generation=generation,
                utterance_id=utterance_id,
                cancel_event=cancel_event,
            ):
                latest_gen = self.store.get_generation(rt.session_id)
                if not rt.voice_mode or cancel_event.is_set() or generation < latest_gen or audio_epoch < rt.audio_epoch:
                    break
                rt.tts_seq = (rt.tts_seq + 1) & 0xFFFF
                self._emit(
                    rt.session_id,
                    "voice.audio.meta",
                    {
                        "utterance_id": utterance_id,
                        "utterance_hash": utterance_hash,
                        "audio_epoch": audio_epoch,
                        "queue_mode": "append" if append else "preempt",
                        "segment_id": latest_seg.segment_id,
                        "chunk_seq": chunk.chunk_seq,
                        "seq": rt.tts_seq,
                        "spoken_text": latest_seg.spoken_text,
                        "display_start_char": first_display_start,
                        "display_end_char": latest_seg.display_end,
                        "duration_ms": chunk.duration_ms,
                        "sample_rate": chunk.sample_rate,
                        "mime": _audio_mime_for_bytes(chunk.pcm_or_wav),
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
        finally:
            if rt.active_tts_seg_queue is seg_queue:
                rt.active_tts_stream_key = None
                rt.active_tts_seg_queue = None

    async def _synthesize_and_emit_segment(
        self,
        rt: SessionRuntime,
        generation: int,
        audio_epoch: int,
        utterance_id: str,
        segment: SpokenSegment,
        append: bool = False,
    ) -> None:
        current_gen = self.store.get_generation(rt.session_id)
        if not rt.voice_mode or generation < current_gen or audio_epoch < rt.audio_epoch:
            return
        cancel_event = rt.tts_cancel_event
        utterance_hash = zlib.crc32(utterance_id.encode("utf-8")) & 0xFFFF
        recorded_text = False
        async for chunk in self.voice_egress.synthesize_stream(
            segment,
            generation=generation,
            utterance_id=utterance_id,
            cancel_event=cancel_event,
        ):
            latest_gen = self.store.get_generation(rt.session_id)
            if not rt.voice_mode or cancel_event.is_set() or generation < latest_gen or audio_epoch < rt.audio_epoch:
                break
            rt.tts_seq = (rt.tts_seq + 1) & 0xFFFF
            if not recorded_text:
                rt.last_spoken_text = (rt.last_spoken_text + " " + segment.spoken_text).strip()[-400:]
                recorded_text = True
            self._emit(
                rt.session_id,
                "voice.audio.meta",
                {
                    "utterance_id": utterance_id,
                    "utterance_hash": utterance_hash,
                    "audio_epoch": audio_epoch,
                    "queue_mode": "append" if append else "preempt",
                    "segment_id": segment.segment_id,
                    "chunk_seq": chunk.chunk_seq,
                    "seq": rt.tts_seq,
                    "spoken_text": segment.spoken_text,
                    "display_start_char": segment.display_start,
                    "display_end_char": segment.display_end,
                    "duration_ms": chunk.duration_ms,
                    "sample_rate": chunk.sample_rate,
                    "mime": _audio_mime_for_bytes(chunk.pcm_or_wav),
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

    async def set_voice_mode(self, rt: SessionRuntime, *, enabled: bool, wake_agent: bool = True, reason: str = "") -> dict[str, Any]:
        caps = self.voice_capabilities(force_refresh=True)
        if enabled and not caps.voice_duplex:
            self._emit(rt.session_id, "voice.unavailable", {"code": "api_voice_not_configured", "capabilities": caps.as_dict()})
            return {"ok": False, "enabled": False, "code": "api_voice_not_configured", "capabilities": caps.as_dict()}
        rt.voice_mode_revision += 1
        self.cancel_voice_wakeup(rt)
        if not enabled:
            return await self._disable_voice_mode(rt, caps=caps, reason=reason)
        return await self._enable_voice_mode(rt, caps=caps, wake_agent=wake_agent)

    def _superseded_mode(self, rt: SessionRuntime) -> dict[str, Any]:
        return {
            "ok": True, "enabled": rt.voice_mode, "superseded": True,
            "woke_agent": False, "generation": self.store.get_generation(rt.session_id),
        }

    async def _disable_voice_mode(self, rt: SessionRuntime, *, caps: ApiVoiceCapabilities, reason: str) -> dict[str, Any]:
        revision = rt.voice_mode_revision
        rt.voice_mode = False
        rt.barge_in_interrupted_at_ms = 0
        rt.sentence_buffer.reset()
        if self.voice_ingress is not None and hasattr(self.voice_ingress, "clear_session"):
            self.voice_ingress.clear_session(rt.session_id)
        gen = self.store.bump_generation(rt.session_id)
        await self.abort_tts_below(rt, gen)
        if revision != rt.voice_mode_revision or rt.voice_mode:
            return self._superseded_mode(rt)
        stop_reason = str(reason or "voice_mode_stopped").strip() or "voice_mode_stopped"
        self._emit(
            rt.session_id,
            "output.flush",
            {"min_generation": gen, "min_audio_epoch": rt.audio_epoch, "truncated_utterance_id": "", "kept_chars": 0, "reason": stop_reason},
            generation=gen,
        )
        self._emit(rt.session_id, "voice.mode.changed", {"enabled": False, "state": "idle", "reason": stop_reason, "capabilities": caps.as_dict()}, generation=gen)
        return {"ok": True, "enabled": False, "woke_agent": False, "reason": stop_reason, "generation": gen, "capabilities": caps.as_dict()}

    async def _enable_voice_mode(self, rt: SessionRuntime, *, caps: ApiVoiceCapabilities, wake_agent: bool) -> dict[str, Any]:
        revision, token = rt.voice_mode_revision, rt.voice_wake_token
        rt.voice_mode = True
        self._ensure_tts_worker(rt)
        status = await host_session_status(self.host, rt.session_id)
        if revision != rt.voice_mode_revision or not rt.voice_mode:
            return self._superseded_mode(rt)
        gen = self.store.get_generation(rt.session_id)
        wake_agent = wake_agent and token == rt.voice_wake_token
        woke_agent = False
        wake_scheduled = False
        self._emit(rt.session_id, "voice.mode.changed", {"enabled": True, "state": "listening", "capabilities": caps.as_dict()}, generation=gen)
        if wake_agent and status == "idle":
            if self._voice_wake_delay_ms <= 0 and self._schedule_fn is None:
                woke_agent = await self._run_idle_voice_wakeup(rt, token)
                if revision != rt.voice_mode_revision or not rt.voice_mode:
                    return self._superseded_mode(rt)
            else:
                wake_scheduled = True
                self._schedule_idle_voice_wakeup(rt)
        elif wake_agent and status == "awaiting_user":
            pending = (await host_live_pending_question(self.host, rt.session_id)) or {}
            if revision != rt.voice_mode_revision or not rt.voice_mode or token != rt.voice_wake_token:
                return self._superseded_mode(rt)
            spoken = _pending_voice_prompt(str(pending.get("text") or "").strip())
            utt_id = f"voice_pending_{uuid4().hex[:8]}"
            self.supersede_tts_audio(rt, reason="voice_pending_prompt", new_utterance_id=utt_id, min_generation=gen, emit_flush=True)
            self.enqueue_tts_text(rt, gen, utt_id, spoken)
        return {"ok": True, "enabled": True, "woke_agent": woke_agent, "wake_scheduled": wake_scheduled, "wake_delay_ms": self._voice_wake_delay_ms, "generation": gen, "capabilities": caps.as_dict()}

    async def _run_idle_voice_wakeup(self, rt: SessionRuntime, expected_token: int) -> bool:
        if not rt.voice_mode or rt.voice_wake_token != expected_token:
            return False
        if (
            await host_session_status(self.host, rt.session_id) != "idle"
            or not rt.voice_mode
            or rt.voice_wake_token != expected_token
            or rt.coalescer.input_active
            or rt.coalescer.has_pending
            or self.is_assistant_speaking(rt)
        ):
            return False
        gen = self.store.get_generation(rt.session_id)
        self._emit(rt.session_id, "voice.mode.changed", {"enabled": True, "state": "waking", "capabilities": self.voice_capabilities().as_dict()}, generation=gen)
        titles = [t.title or t.task_id for t in self.store.list_tasks(rt.session_id, active_only=True)]
        wake_prompt = _voice_wake_prompt(titles)
        try:
            await self.host.start_main_turn(rt.session_id, wake_prompt, client_request_id=f"voice_wake_{uuid4().hex[:10]}", attachments=[], generation=gen, hidden_wakeup=True)
        except TypeError:
            await self.host.start_main_turn(rt.session_id, wake_prompt, client_request_id=f"voice_wake_{uuid4().hex[:10]}", attachments=[], generation=gen)
        return True

    def _schedule_idle_voice_wakeup(self, rt: SessionRuntime) -> None:
        self.cancel_voice_wakeup(rt)
        token = rt.voice_wake_token
        delay_ms = self._voice_wake_delay_ms
        if self._schedule_fn is not None:
            self._schedule_fn(delay_ms, lambda: self._run_idle_voice_wakeup(rt, token))
            return

        async def _wait_and_wake() -> None:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                await self._run_idle_voice_wakeup(rt, token)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Delayed voice wakeup failed for %s", rt.session_id)

        rt.voice_wake_timer = asyncio.create_task(_wait_and_wake())

    async def on_voice_audio_frame(
        self,
        rt: SessionRuntime,
        pcm16: bytes,
        *,
        sample_rate: int = 16000,
        utterance_hash: int = 0,
        admit_input: AdmitVoiceFn,
    ) -> bool:
        caps = self.voice_capabilities()
        if self.voice_ingress is None or not caps.asr_ready:
            return False
        self.cancel_voice_wakeup(rt)
        if not rt.voice_mode:
            rt.voice_mode = True
            self._ensure_tts_worker(rt)
        try:
            events = await self.voice_ingress.feed_audio_frame(
                pcm16,
                sample_rate=sample_rate,
                now_ms=self._now_ms(),
                session_id=rt.session_id,
                utterance_hash=utterance_hash,
            )
        except TypeError:
            events = await self.voice_ingress.feed_audio_frame(pcm16, sample_rate=sample_rate, now_ms=self._now_ms(), session_id=rt.session_id)
        for evt in events:
            if not evt.text:
                continue
            self._emit(rt.session_id, "voice.transcript", {"text": evt.text, "is_final": evt.is_final, "provider": evt.provider})
            if evt.is_final:
                await admit_input(
                    DuplexInput(
                        client_request_id=f"voice_{uuid4().hex[:10]}",
                        session_id=rt.session_id,
                        text=evt.text,
                        modality="voice_transcript",
                        watermark=rt.latest_watermark,
                        received_at_ms=self._now_ms(),
                    )
                )
        return True

    async def on_voice_utterance_end(
        self,
        rt: SessionRuntime,
        *,
        client_request_id: str = "",
        utterance_hash: int = 0,
        assistant_speaking: bool | None = None,
        watermark: PlaybackWatermark | None = None,
        admit_input: AdmitVoiceFn,
    ) -> dict[str, Any]:
        self.cancel_voice_wakeup(rt)
        if assistant_speaking is True:
            rt.barge_in_interrupted_at_ms = self._now_ms()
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
                evt = await _finish_asr_ingress(
                    self.voice_ingress,
                    now_ms=self._now_ms(),
                    session_id=rt.session_id,
                    utterance_hash=utterance_hash,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Duplex cloud ASR failed for %s: %s", rt.session_id, exc, exc_info=True)
                if not rt.client_speaking and not rt.active_tts_utterance_id and rt.tts_queue.empty():
                    rt.barge_in_interrupted_at_ms = 0
                self._emit(
                    rt.session_id,
                    "voice.transcript",
                    {"client_request_id": req_id, "text": "", "silence_only": True, "is_final": True, "error": str(exc)[:160]},
                )
                return {"ok": False, "code": "asr_failed", "error": str(exc)[:160], "client_request_id": req_id}
            if evt is None or not evt.text.strip():
                if not rt.client_speaking and not rt.active_tts_utterance_id and rt.tts_queue.empty():
                    rt.barge_in_interrupted_at_ms = 0
                self._emit(rt.session_id, "voice.transcript", {"client_request_id": req_id, "text": "", "silence_only": True, "is_final": True})
                return {"ok": True, "silence_only": True, "client_request_id": req_id}
            self._emit(rt.session_id, "voice.transcript", {"client_request_id": req_id, "text": evt.text, "is_final": True, "provider": evt.provider})
            result = await admit_input(
                DuplexInput(
                    client_request_id=req_id,
                    session_id=rt.session_id,
                    text=evt.text,
                    modality="voice_transcript",
                    watermark=rt.latest_watermark,
                    received_at_ms=self._now_ms(),
                )
            )
            return {"ok": True, "client_request_id": req_id, "transcript": evt.text, "admitted": result}

    async def shutdown(self, runtimes: list[SessionRuntime]) -> None:
        tasks: list[asyncio.Task[Any]] = []
        for rt in runtimes:
            rt.voice_mode = False
            self.cancel_voice_wakeup(rt)
            rt.tts_cancel_event.set()
            self._close_active_tts_stream(rt)
            if rt.tts_worker is not None and not rt.tts_worker.done():
                rt.tts_worker.cancel()
                tasks.append(rt.tts_worker)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.voice_ingress is not None:
            await self.voice_ingress.close()
        await self.voice_egress.close()


__all__ = ["AudioFloorManager"]
