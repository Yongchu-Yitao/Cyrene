"""API-only cascaded voice ports reserved for Phase 2 voice integration.

Full-duplex voice mode exclusively allows cloud API speech models (no local
ONNX ASR/TTS on the real-time duplex path). Phase 1 ships these clean async
contracts plus a silence gate so Phase 2 adapters drop in without modifying
the duplex control plane.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .models import SpokenSegment


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """One streaming audio chunk emitted by a cloud TTS adapter."""

    generation: int
    utterance_id: str
    segment_id: int
    chunk_seq: int
    sample_rate: int
    pcm_or_wav: bytes
    duration_ms: int = 0
    is_final_chunk: bool = False


@dataclass(frozen=True, slots=True)
class VoiceTranscriptEvent:
    """One partial or final transcript produced by a cloud ASR adapter."""

    text: str
    is_final: bool
    confidence: float = 1.0
    provider: str = ""


class SilenceGate:
    """Lightweight client/ingress gate preventing idle silence from burning cloud ASR quota."""

    def __init__(self, *, idle_suspend_ms: int = 4000) -> None:
        self.idle_suspend_ms = max(500, int(idle_suspend_ms))
        self.speech_active = False
        self.last_speech_ms = 0
        self.frames_forwarded = 0
        self.frames_dropped_silent = 0

    def on_speech_activity(self, active: bool, now_ms: int) -> None:
        self.speech_active = bool(active)
        if active:
            self.last_speech_ms = int(now_ms)

    def should_forward_audio(self, now_ms: int) -> bool:
        if self.speech_active or (
            self.last_speech_ms > 0 and (int(now_ms) - self.last_speech_ms) <= self.idle_suspend_ms
        ):
            self.frames_forwarded += 1
            return True
        self.frames_dropped_silent += 1
        return False


@runtime_checkable
class ApiVoiceIngressPort(Protocol):
    """Cloud API ASR ingress (e.g. DashScope Paraformer/Qwen-ASR WS, OpenAI Realtime Transcription, DeepSeek ASR)."""

    provider_id: str

    async def feed_audio_frame(self, pcm16: bytes, *, sample_rate: int, now_ms: int) -> list[VoiceTranscriptEvent]: ...

    async def on_speech_end(self, *, now_ms: int) -> VoiceTranscriptEvent | None: ...

    async def close(self) -> None: ...


@runtime_checkable
class ApiVoiceEgressPort(Protocol):
    """Cancellation-friendly cloud API TTS egress (e.g. MiniMax stream=True, DashScope CosyVoice, OpenAI TTS)."""

    provider_id: str

    def synthesize_stream(
        self,
        segment: SpokenSegment,
        *,
        generation: int,
        utterance_id: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[AudioChunk]: ...

    async def abort_below_generation(self, min_generation: int) -> int: ...

    async def close(self) -> None: ...


class NullApiVoiceEgress:
    """Phase 1 default no-op voice egress; signals text-only capability."""

    provider_id = "disabled"

    async def synthesize_stream(
        self,
        segment: SpokenSegment,
        *,
        generation: int,
        utterance_id: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[AudioChunk]:
        if False:  # pragma: no cover
            yield AudioChunk(generation, utterance_id, segment.segment_id, 0, 16000, b"")

    async def abort_below_generation(self, min_generation: int) -> int:
        return 0

    async def close(self) -> None:
        return None
