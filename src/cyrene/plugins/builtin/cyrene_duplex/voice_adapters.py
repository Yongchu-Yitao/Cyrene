"""API-only cascaded voice adapters (Cloud ASR ingress + Cloud TTS egress) for cyrene_duplex.

Strictly enforces ``voice_policy="api_only"``: only cloud API speech models
configured in ``cyrene_voice`` (e.g. DeepSeek ASR, DeepSeek TTS, MiniMax TTS)
are permitted on the real-time full-duplex path. Local ONNX models are never
invoked here.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
import io
import logging
import re
from typing import Any
import wave

import httpx

from cyrene.core.plugin import application_plugin_service

from .models import SpokenSegment
from .voice_ports import AudioChunk, SilenceGate, VoiceTranscriptEvent

logger = logging.getLogger(__name__)

_API_ASR_PROVIDERS = frozenset({"deepseek"})
_API_TTS_PROVIDERS = frozenset({"deepseek", "minimax"})
_MAX_PCM_BUFFER_BYTES = 16000 * 2 * 30  # 30s at 16kHz 16-bit mono
_SENTENCE_BREAK_RE = re.compile(r"(.*?[。！？!?；;\n]+)", re.S)
_CLAUSE_BREAK_CHARS = ("，", ",", "：", ":", "、", " ")
_MARKDOWN_STRIP_RE = re.compile(
    r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|!\[[^\]]*\]\([^)]*\)|https?://\S+|[#*_~`]+"
)


@dataclass(frozen=True, slots=True)
class ApiVoiceCapabilities:
    """Live API-only voice readiness resolved from cyrene_voice settings."""

    voice_duplex: bool = False
    voice_policy: str = "api_only"
    asr_ready: bool = False
    tts_ready: bool = False
    asr_provider: str = ""
    tts_provider: str = ""
    tts_model: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "voice_duplex": self.voice_duplex,
            "voice_policy": self.voice_policy,
            "voice_asr_ready": self.asr_ready,
            "voice_tts_ready": self.tts_ready,
            "voice_asr_provider": self.asr_provider,
            "voice_tts_provider": self.tts_provider,
            "voice_tts_model": self.tts_model,
            "voice_provider": self.tts_provider or "disabled",
        }


def resolve_api_voice_capabilities(status_override: Mapping[str, Any] | None = None) -> ApiVoiceCapabilities:
    """Resolve whether cloud API ASR + TTS are both configured and ready."""
    status: Mapping[str, Any] | None = status_override
    if status is None:
        voice_service = application_plugin_service("voice")
        if voice_service is not None and callable(getattr(voice_service, "status", None)):
            try:
                raw = voice_service.status()
                status = raw if isinstance(raw, Mapping) else None
            except Exception:
                logger.debug("Failed to inspect voice service status", exc_info=True)
                status = None
    if not isinstance(status, Mapping):
        return ApiVoiceCapabilities()

    asr_provider = str(status.get("asr_provider") or "").strip().lower()
    tts_provider = str(status.get("tts_provider") or "").strip().lower()
    asr_ready = bool(status.get("asr_ready")) and asr_provider in _API_ASR_PROVIDERS
    tts_ready = bool(status.get("tts_ready")) and tts_provider in _API_TTS_PROVIDERS
    return ApiVoiceCapabilities(
        voice_duplex=asr_ready and tts_ready,
        voice_policy="api_only",
        asr_ready=asr_ready,
        tts_ready=tts_ready,
        asr_provider=asr_provider if asr_ready else "",
        tts_provider=tts_provider if tts_ready else "",
        tts_model=str(status.get("tts_model") or "") if tts_ready else "",
    )


def pcm16_to_wav_bytes(pcm16: bytes, *, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes into a RIFF/WAVE container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(max(1, int(channels)))
        wav.setsampwidth(2)
        wav.setframerate(max(8000, int(sample_rate)))
        wav.writeframes(pcm16)
    return buf.getvalue()


def normalize_spoken_text(text: str) -> str:
    """Strip markdown / code fences / URLs into concise speakable text."""
    voice_service = application_plugin_service("voice")
    if voice_service is not None:
        cloud_norm = getattr(voice_service, "normalize_cloud_tts_text", None)
        if callable(cloud_norm):
            try:
                return str(cloud_norm(str(text or "")) or "").strip()
            except Exception:
                pass
        legacy_norm = getattr(voice_service, "normalize_tts_text", None)
        if callable(legacy_norm):
            try:
                cleaned = str(legacy_norm(str(text or "")) or "").strip()
                if cleaned:
                    return cleaned
            except Exception:
                pass
    cleaned = _MARKDOWN_STRIP_RE.sub(" ", str(text or ""))
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class VoiceSentenceBuffer:
    """Incremental clause/sentence splitter that keeps display_end_char aligned."""

    def __init__(self, *, max_clause_chars: int = 96) -> None:
        self.max_clause_chars = max(32, int(max_clause_chars))
        self._emitted_cursor: int = 0
        self._full_display: str = ""

    def reset(self) -> None:
        self._emitted_cursor = 0
        self._full_display = ""

    def push_delta(self, delta: str) -> list[tuple[str, int, int]]:
        """Append streamed display text; return list of (spoken_text, display_start, display_end)."""
        if not delta:
            return []
        self._full_display += str(delta)
        return self._drain(flush_tail=False)

    def flush(self) -> list[tuple[str, int, int]]:
        """Flush any remaining buffered tail when the stream finishes."""
        return self._drain(flush_tail=True)

    def _drain(self, *, flush_tail: bool) -> list[tuple[str, int, int]]:
        results: list[tuple[str, int, int]] = []
        # Never split inside an unclosed fenced code block while streaming.
        if not flush_tail and self._full_display.count("```") % 2 == 1:
            return results

        while self._emitted_cursor < len(self._full_display):
            remaining = self._full_display[self._emitted_cursor :]
            match = _SENTENCE_BREAK_RE.match(remaining)
            if match is not None:
                end_offset = match.end()
            elif len(remaining) >= self.max_clause_chars:
                window = remaining[: self.max_clause_chars]
                cut = max((window.rfind(ch) for ch in _CLAUSE_BREAK_CHARS), default=-1)
                end_offset = (cut + 1) if cut >= 24 else self.max_clause_chars
            elif flush_tail:
                end_offset = len(remaining)
            else:
                break

            start_char = self._emitted_cursor
            end_char = start_char + end_offset
            raw_slice = self._full_display[start_char:end_char]
            self._emitted_cursor = end_char
            spoken = normalize_spoken_text(raw_slice)
            if spoken:
                results.append((spoken, start_char, end_char))
        return results


def _default_api_asr_transcribe(wav_bytes: bytes) -> dict[str, Any]:
    """Invoke cloud API ASR strictly refusing local ONNX models."""
    caps = resolve_api_voice_capabilities()
    if not caps.asr_ready:
        raise RuntimeError("Cloud API ASR is not configured (voice_policy=api_only).")
    voice_service = application_plugin_service("voice")
    if voice_service is None:
        raise RuntimeError("Voice service is unavailable.")
    return dict(voice_service.transcribe(wav_bytes))


def _default_api_tts_synthesize(text: str) -> bytes:
    """Invoke cloud API TTS strictly refusing local ONNX models."""
    caps = resolve_api_voice_capabilities()
    if not caps.tts_ready:
        raise RuntimeError("Cloud API TTS is not configured (voice_policy=api_only).")
    voice_service = application_plugin_service("voice")
    if voice_service is None:
        raise RuntimeError("Voice service is unavailable.")
    return bytes(voice_service.synthesize(text))


def _make_keepalive_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(90.0, connect=10.0),
        follow_redirects=False,
        limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
    )


class CyreneApiVoiceIngress:
    """API-only cloud ASR ingress backed by cyrene_voice's existing cloud ASR provider."""

    def __init__(
        self,
        *,
        transcribe_fn: Callable[[bytes], dict[str, Any]] | None = None,
        capabilities_fn: Callable[[], ApiVoiceCapabilities] | None = None,
        silence_gate: SilenceGate | None = None,
    ) -> None:
        self._custom_transcribe_fn = transcribe_fn
        self._transcribe_fn = transcribe_fn or _default_api_asr_transcribe
        self._capabilities_fn = capabilities_fn or resolve_api_voice_capabilities
        self.silence_gate = silence_gate or SilenceGate()
        self._pcm_buffers: dict[tuple[str, int], bytearray] = {}
        self._sample_rates: dict[tuple[str, int], int] = {}
        self._http_client: httpx.AsyncClient | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = _make_keepalive_http_client()
        return self._http_client

    @property
    def provider_id(self) -> str:
        return self._capabilities_fn().asr_provider or "disabled"

    def is_ready(self) -> bool:
        return self._capabilities_fn().asr_ready

    def clear_session(self, session_id: str) -> None:
        for key in [k for k in self._pcm_buffers if k[0] == session_id]:
            self._pcm_buffers.pop(key, None)
            self._sample_rates.pop(key, None)

    async def feed_audio_frame(
        self,
        pcm16: bytes,
        *,
        sample_rate: int = 16000,
        now_ms: int = 0,
        session_id: str = "assistant_global",
        utterance_hash: int = 0,
    ) -> list[VoiceTranscriptEvent]:
        if not pcm16:
            return []
        self.silence_gate.on_speech_activity(True, now_ms)
        if not self.silence_gate.should_forward_audio(now_ms):
            return []
        key = (session_id, int(utterance_hash) & 0xFFFF)
        if key not in self._pcm_buffers:
            session_keys = [k for k in self._pcm_buffers if k[0] == session_id]
            while len(session_keys) >= 8:
                oldest = session_keys.pop(0)
                self._pcm_buffers.pop(oldest, None)
                self._sample_rates.pop(oldest, None)
            self._pcm_buffers[key] = bytearray()
        buf = self._pcm_buffers[key]
        self._sample_rates[key] = max(8000, int(sample_rate or 16000))
        if len(buf) + len(pcm16) <= _MAX_PCM_BUFFER_BYTES:
            buf.extend(pcm16)
        return []

    async def on_speech_end(
        self,
        *,
        now_ms: int = 0,
        session_id: str = "assistant_global",
        utterance_hash: int = 0,
    ) -> VoiceTranscriptEvent | None:
        self.silence_gate.on_speech_activity(False, now_ms)
        key = (session_id, int(utterance_hash) & 0xFFFF)
        buf = self._pcm_buffers.pop(key, None)
        rate = self._sample_rates.pop(key, 16000)
        if buf is None and key[1] != 0:
            fallback_key = (session_id, 0)
            buf = self._pcm_buffers.pop(fallback_key, None)
            rate = self._sample_rates.pop(fallback_key, 16000)
        if not buf or len(buf) < 640:
            return None
        caps = self._capabilities_fn()
        if not caps.asr_ready:
            return None
        wav_bytes = pcm16_to_wav_bytes(bytes(buf), sample_rate=rate, channels=1)
        result = await self._transcribe_wav(wav_bytes)
        if not isinstance(result, Mapping) or result.get("silence_only") is True:
            return None
        text = str(result.get("text") or "").strip()
        if not text:
            return None
        return VoiceTranscriptEvent(
            text=text,
            is_final=True,
            confidence=1.0,
            provider=str(result.get("model") or caps.asr_provider or "api"),
        )

    async def _reset_http_client(self) -> None:
        client = self._http_client
        self._http_client = None
        if client is not None and not client.is_closed:
            try:
                await client.aclose()
            except Exception:
                pass

    async def _transcribe_wav(self, wav_bytes: bytes) -> dict[str, Any]:
        if self._custom_transcribe_fn is None:
            voice_service = application_plugin_service("voice")
            async_fn = getattr(voice_service, "transcribe_api_async", None) if voice_service is not None else None
            if callable(async_fn):
                try:
                    return dict(await async_fn(wav_bytes, client=self._client()))
                except Exception:
                    # Stale Keep-Alive sockets can drop after idle gaps; refresh client and retry once.
                    await self._reset_http_client()
                    return dict(await async_fn(wav_bytes, client=self._client()))
        return await asyncio.to_thread(self._transcribe_fn, wav_bytes)

    async def close(self) -> None:
        self._pcm_buffers.clear()
        self._sample_rates.clear()
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
        self._http_client = None


class CyreneApiVoiceEgress:
    """Cancellation-friendly Keep-Alive cloud TTS egress preserving DeepSeek & MiniMax."""

    def __init__(
        self,
        *,
        synthesize_fn: Callable[[str], bytes] | None = None,
        capabilities_fn: Callable[[], ApiVoiceCapabilities] | None = None,
    ) -> None:
        self._custom_synthesize_fn = synthesize_fn
        self._synthesize_fn = synthesize_fn or _default_api_tts_synthesize
        self._capabilities_fn = capabilities_fn or resolve_api_voice_capabilities
        self._min_generation: int = 1
        self._active_cancels: dict[int, list[asyncio.Event]] = {}
        self._http_client: httpx.AsyncClient | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = _make_keepalive_http_client()
        return self._http_client

    @property
    def provider_id(self) -> str:
        return self._capabilities_fn().tts_provider or "disabled"

    def is_ready(self) -> bool:
        return self._capabilities_fn().tts_ready

    def supports_utterance_stream(self) -> bool:
        """True when active provider supports one continuous WS TTS session per utterance."""
        if self._custom_synthesize_fn is not None:
            return False
        caps = self._capabilities_fn()
        if not caps.tts_ready or caps.tts_provider != "deepseek":
            return False
        voice_service = application_plugin_service("voice")
        return voice_service is not None and callable(getattr(voice_service, "stream_api_utterance_async", None))

    async def synthesize_utterance_stream(
        self,
        segments_iter: AsyncIterator[SpokenSegment],
        *,
        generation: int,
        utterance_id: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[AudioChunk]:
        if generation < self._min_generation or cancel_event.is_set():
            return
        voice_service = application_plugin_service("voice")
        stream_fn = getattr(voice_service, "stream_api_utterance_async", None) if voice_service is not None else None
        if not callable(stream_fn):
            return
        latest_seg_id = 0

        async def _text_iter() -> AsyncIterator[str]:
            nonlocal latest_seg_id
            async for seg in segments_iter:
                if generation < self._min_generation or cancel_event.is_set():
                    return
                spoken = normalize_spoken_text(seg.spoken_text)
                if not spoken:
                    continue
                latest_seg_id = seg.segment_id
                yield spoken

        self._active_cancels.setdefault(int(generation), []).append(cancel_event)
        chunk_seq = 0
        stream = stream_fn(_text_iter(), client=self._client(), cancel_event=cancel_event)
        cancel_waiter = asyncio.create_task(cancel_event.wait())
        try:
            while not cancel_event.is_set() and generation >= self._min_generation:
                next_task = asyncio.create_task(stream.__anext__())
                done, _ = await asyncio.wait((next_task, cancel_waiter), return_when=asyncio.FIRST_COMPLETED)
                if cancel_waiter in done:
                    next_task.cancel()
                    await asyncio.gather(next_task, return_exceptions=True)
                    return
                try:
                    payload, sample_rate = next_task.result()
                except StopAsyncIteration:
                    return
                if not payload:
                    continue
                is_wav = payload[:4] == b"RIFF" and payload[8:12] == b"WAVE"
                yield AudioChunk(
                    generation=int(generation),
                    utterance_id=utterance_id,
                    segment_id=latest_seg_id,
                    chunk_seq=chunk_seq,
                    sample_rate=_wav_sample_rate(payload) if is_wav else int(sample_rate or 24000),
                    pcm_or_wav=payload,
                    duration_ms=_wav_duration_ms(payload) if is_wav else 0,
                    is_final_chunk=False,
                )
                chunk_seq += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Cloud API utterance TTS stream failed for %s", utterance_id, exc_info=True)
        finally:
            cancel_waiter.cancel()
            await asyncio.gather(cancel_waiter, return_exceptions=True)
            if hasattr(stream, "aclose"):
                await stream.aclose()
            entries = self._active_cancels.get(int(generation))
            if entries and cancel_event in entries:
                entries.remove(cancel_event)

    async def synthesize_stream(
        self,
        segment: SpokenSegment,
        *,
        generation: int,
        utterance_id: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[AudioChunk]:
        if generation < self._min_generation or cancel_event.is_set():
            return
        spoken = normalize_spoken_text(segment.spoken_text)
        if not spoken:
            return
        caps = self._capabilities_fn()
        if not caps.tts_ready:
            return
        self._active_cancels.setdefault(int(generation), []).append(cancel_event)
        try:
            async for chunk in self._iter_audio_chunks(
                spoken,
                segment=segment,
                generation=int(generation),
                utterance_id=utterance_id,
                cancel_event=cancel_event,
            ):
                if generation < self._min_generation or cancel_event.is_set():
                    return
                yield chunk
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Cloud API TTS synthesis failed for segment %s", segment.segment_id, exc_info=True)
            return
        finally:
            entries = self._active_cancels.get(int(generation))
            if entries and cancel_event in entries:
                entries.remove(cancel_event)

    async def _iter_audio_chunks(
        self,
        spoken: str,
        *,
        segment: SpokenSegment,
        generation: int,
        utterance_id: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[AudioChunk]:
        if self._custom_synthesize_fn is None:
            voice_service = application_plugin_service("voice")
            stream_fn = getattr(voice_service, "synthesize_api_stream_async", None) if voice_service is not None else None
            if callable(stream_fn):
                chunk_seq = 0
                stream = stream_fn(spoken, client=self._client(), cancel_event=cancel_event)
                cancel_waiter = asyncio.create_task(cancel_event.wait())
                try:
                    while not cancel_event.is_set() and generation >= self._min_generation:
                        next_task = asyncio.create_task(stream.__anext__())
                        done, _ = await asyncio.wait((next_task, cancel_waiter), return_when=asyncio.FIRST_COMPLETED)
                        if cancel_waiter in done:
                            next_task.cancel()
                            await asyncio.gather(next_task, return_exceptions=True)
                            return
                        try:
                            payload, sample_rate = next_task.result()
                        except StopAsyncIteration:
                            return
                        if not payload:
                            continue
                        is_wav = payload[:4] == b"RIFF" and payload[8:12] == b"WAVE"
                        yield AudioChunk(
                            generation=generation,
                            utterance_id=utterance_id,
                            segment_id=segment.segment_id,
                            chunk_seq=chunk_seq,
                            sample_rate=_wav_sample_rate(payload) if is_wav else int(sample_rate or 32000),
                            pcm_or_wav=payload,
                            duration_ms=_wav_duration_ms(payload) if is_wav else 0,
                            is_final_chunk=False,
                        )
                        chunk_seq += 1
                finally:
                    cancel_waiter.cancel()
                    await asyncio.gather(cancel_waiter, return_exceptions=True)
                    if hasattr(stream, "aclose"):
                        await stream.aclose()
                return

        wav_bytes = await asyncio.to_thread(self._synthesize_fn, spoken)
        if not wav_bytes or generation < self._min_generation or cancel_event.is_set():
            return
        yield AudioChunk(
            generation=generation,
            utterance_id=utterance_id,
            segment_id=segment.segment_id,
            chunk_seq=0,
            sample_rate=_wav_sample_rate(wav_bytes),
            pcm_or_wav=wav_bytes,
            duration_ms=_wav_duration_ms(wav_bytes),
            is_final_chunk=True,
        )

    async def abort_below_generation(self, min_generation: int) -> int:
        target = int(min_generation)
        if target > self._min_generation:
            self._min_generation = target
        aborted = 0
        for gen in list(self._active_cancels.keys()):
            if gen < target:
                for ev in self._active_cancels.pop(gen, []):
                    if not ev.is_set():
                        ev.set()
                        aborted += 1
        return aborted

    async def close(self) -> None:
        await self.abort_below_generation(self._min_generation + 10_000)
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
        self._http_client = None


def _wav_sample_rate(wav_bytes: bytes) -> int:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            return int(wav.getframerate() or 16000)
    except Exception:
        return 16000


def _wav_duration_ms(wav_bytes: bytes) -> int:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            rate = wav.getframerate() or 16000
            return int(round((wav.getnframes() / float(rate)) * 1000.0))
    except Exception:
        return 0


__all__ = [
    "ApiVoiceCapabilities",
    "CyreneApiVoiceEgress",
    "CyreneApiVoiceIngress",
    "VoiceSentenceBuffer",
    "normalize_spoken_text",
    "pcm16_to_wav_bytes",
    "resolve_api_voice_capabilities",
]
