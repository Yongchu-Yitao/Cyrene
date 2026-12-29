"""DeepSeek's shared speech service, using the official model connection."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import io
import json
import logging
from typing import Any
import wave
from urllib.parse import urlsplit

import httpx

from cyrene.core.plugin import application_plugin_service
from cyrene.platform.network_proxy import configured_proxy_url

logger = logging.getLogger(__name__)

MODEL_ID = "deepseek"
VOICES = ("stella", "tide")
DEFAULT_SAMPLE_RATE = 24_000
_STREAM_PCM_CHUNK_BYTES = DEFAULT_SAMPLE_RATE * 2 // 4  # ~250ms at 24kHz 16-bit mono PCM
MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 120


def configured_connection() -> dict | None:
    service = application_plugin_service("model_configuration")
    if service is None:
        return None
    for connection in service.get_model_configuration().get("connections", []):
        if not connection.get("enabled", True) or not str(connection.get("api_key") or "").strip():
            continue
        try:
            url = urlsplit(connection.get("base_url") or "")
            if (url.scheme == "https" and url.hostname == "api.deepseek.com"
                    and url.username is None and url.password is None and url.port in (None, 443)):
                return connection
        except ValueError:
            continue
    return None


def _validate_wav_payload(payload: bytes) -> None:
    if len(payload) > MAX_BYTES:
        raise ValueError("DeepSeek audio exceeds 8 MiB")
    try:
        with wave.open(io.BytesIO(payload), "rb") as wav:
            frames = wav.getnframes()
            if (wav.getsampwidth() != 2 or wav.getnchannels() not in (1, 2)
                    or wav.getframerate() not in (8000, 16000, 22050, 24000, 32000, 44100, 48000)
                    or not 0 < frames <= MAX_SECONDS * wav.getframerate()):
                raise ValueError("DeepSeek requires 16-bit PCM WAV up to 120 seconds")
    except (EOFError, wave.Error) as exc:
        raise ValueError("Invalid WAV recording") from exc


def _parse_asr_response(response: httpx.Response) -> dict:
    try:
        result = response.json()
        text = result["text"].strip()
        duration = int(result["duration_ms"]) / 1000
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise RuntimeError("Invalid DeepSeek transcription") from exc
    return {
        "text": text,
        "raw_text": text,
        "silence_only": not text,
        "segments": int(bool(text)),
        "duration_seconds": duration,
        "model": MODEL_ID,
    }


def _validate_wav_audio(audio: bytes) -> bytes:
    if len(audio) <= 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise RuntimeError("DeepSeek returned invalid WAV audio")
    return audio


def _request(tool: str, **kwargs) -> httpx.Response:
    connection = configured_connection()
    if not connection:
        raise RuntimeError("DeepSeek model service is unavailable")
    try:
        with httpx.Client(
            timeout=httpx.Timeout(90, connect=10),
            trust_env=False,
            proxy=configured_proxy_url(opt_in=connection.get("use_proxy") is True) or None,
        ) as client:
            response = client.post(
                f"https://api.deepseek.com/v1/tools/{tool}",
                headers={"Authorization": f"Bearer {connection['api_key']}"},
                **kwargs,
            )
            response.raise_for_status()
            return response
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"DeepSeek {tool} returned HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"DeepSeek {tool} connection failed") from exc


async def _request_async(
    tool: str,
    *,
    client: httpx.AsyncClient | None = None,
    **kwargs,
) -> httpx.Response:
    connection = configured_connection()
    if not connection:
        raise RuntimeError("DeepSeek model service is unavailable")
    proxy = configured_proxy_url(opt_in=connection.get("use_proxy") is True) or None
    use_external = client is not None and proxy is None
    headers = {"Authorization": f"Bearer {connection['api_key']}"}
    url = f"https://api.deepseek.com/v1/tools/{tool}"
    try:
        if use_external:
            assert client is not None
            response = await client.post(url, headers=headers, **kwargs)
            response.raise_for_status()
            return response
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(90, connect=10),
            trust_env=False,
            proxy=proxy,
        ) as owned:
            response = await owned.post(url, headers=headers, **kwargs)
            response.raise_for_status()
            return response
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"DeepSeek {tool} returned HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"DeepSeek {tool} connection failed") from exc


def transcribe(payload: bytes) -> dict:
    _validate_wav_payload(payload)
    return _parse_asr_response(_request("asr", files={"file": ("recording.wav", payload, "audio/wav")}))


async def transcribe_async(payload: bytes, *, client: httpx.AsyncClient | None = None) -> dict:
    _validate_wav_payload(payload)
    response = await _request_async("asr", client=client, files={"file": ("recording.wav", payload, "audio/wav")})
    return _parse_asr_response(response)


def synthesize(text: str, voice: str) -> bytes:
    if voice not in VOICES:
        raise ValueError("Unknown DeepSeek voice")
    return _validate_wav_audio(_request("tts", json={"text": text, "voice_id": voice, "format": "wav"}).content)


async def synthesize_async(text: str, voice: str, *, client: httpx.AsyncClient | None = None) -> bytes:
    if voice not in VOICES:
        raise ValueError("Unknown DeepSeek voice")
    response = await _request_async("tts", client=client, json={"text": text, "voice_id": voice, "format": "wav"})
    return _validate_wav_audio(response.content)


def _pcm16_to_wav(pcm: bytes, *, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit little-endian mono PCM into a self-contained RIFF/WAVE payload."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def _join_spoken_parts(parts: list[str]) -> str:
    joined = ""
    for raw in parts:
        piece = str(raw or "").strip()
        if not piece:
            continue
        if joined and joined[-1].isascii() and joined[-1].isalnum() and piece[0].isascii() and piece[0].isalnum():
            joined += " " + piece
        else:
            joined += piece
    return joined


def _tts_ws_url(voice: str) -> str:
    return f"wss://api.deepseek.com/v1/tools/tts?voice_id={voice}&format=pcm&filter_markdown=true"


def _open_tts_ws(voice: str, api_key: str, *, proxy: str | None):
    from websockets.asyncio.client import connect

    return connect(
        _tts_ws_url(voice),
        additional_headers={"Authorization": f"Bearer {api_key}"},
        proxy=proxy,
        open_timeout=10,
        close_timeout=5,
        max_size=MAX_BYTES,
    )


async def _next_item_cancelable(
    iterator: AsyncIterator[str],
    cancel_event: asyncio.Event | None,
) -> tuple[bool, str]:
    if cancel_event is not None and cancel_event.is_set():
        return True, ""
    if cancel_event is None:
        try:
            return False, await iterator.__anext__()
        except StopAsyncIteration:
            return True, ""
    next_task = asyncio.create_task(iterator.__anext__())
    cancel_task = asyncio.create_task(cancel_event.wait())
    try:
        done, _ = await asyncio.wait((next_task, cancel_task), return_when=asyncio.FIRST_COMPLETED)
        if cancel_task in done:
            next_task.cancel()
            await asyncio.gather(next_task, return_exceptions=True)
            return True, ""
        try:
            return False, next_task.result()
        except StopAsyncIteration:
            return True, ""
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            await asyncio.gather(cancel_task, return_exceptions=True)


async def _recv_ws_cancelable(ws, cancel_event: asyncio.Event | None) -> tuple[bool, Any]:
    if cancel_event is not None and cancel_event.is_set():
        return True, None
    if cancel_event is None:
        return False, await ws.recv()
    recv_task = asyncio.create_task(ws.recv())
    cancel_task = asyncio.create_task(cancel_event.wait())
    try:
        done, _ = await asyncio.wait((recv_task, cancel_task), return_when=asyncio.FIRST_COMPLETED)
        if cancel_task in done:
            recv_task.cancel()
            await asyncio.gather(recv_task, return_exceptions=True)
            return True, None
        return False, recv_task.result()
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            await asyncio.gather(cancel_task, return_exceptions=True)


async def _send_ws_text_stream(
    ws,
    first_text: str,
    text_iter: AsyncIterator[str],
    collected: list[str],
    cancel_event: asyncio.Event | None,
) -> None:
    await ws.send(json.dumps({"event": "text", "text": first_text}, ensure_ascii=False))
    while True:
        stopped, raw_piece = await _next_item_cancelable(text_iter, cancel_event)
        if stopped:
            break
        piece = str(raw_piece or "").strip()
        if not piece:
            continue
        collected.append(piece)
        await ws.send(json.dumps({"event": "text", "text": piece}, ensure_ascii=False))
    if cancel_event is None or not cancel_event.is_set():
        await ws.send(json.dumps({"event": "finish_text"}))


def _check_ws_control_message(raw_message: str) -> bool:
    """Return True when the DeepSeek TTS WebSocket signals completion; raise on error."""
    try:
        parsed = json.loads(raw_message)
    except ValueError:
        return False
    if not isinstance(parsed, dict):
        return False
    event = str(parsed.get("event") or "").strip().lower()
    if event == "error" or parsed.get("error"):
        raise RuntimeError(f"DeepSeek tts stream error: {parsed.get('error') or parsed.get('message') or 'unknown'}")
    if event == "finish":
        code = str(parsed.get("code") or "").strip().lower()
        if code and code not in {"success", "ok", "0"}:
            raise RuntimeError(f"DeepSeek tts stream finished with error code: {code}")
        return True
    return False


async def _stream_ws_utterance(
    voice: str,
    api_key: str,
    *,
    proxy: str | None,
    first_text: str,
    text_iter: AsyncIterator[str],
    collected: list[str],
    cancel_event: asyncio.Event | None,
) -> AsyncIterator[bytes]:
    from websockets.exceptions import ConnectionClosedOK

    pcm_buf = bytearray()
    async with _open_tts_ws(voice, api_key, proxy=proxy) as ws:
        sender = asyncio.create_task(
            _send_ws_text_stream(ws, first_text, text_iter, collected, cancel_event)
        )
        try:
            while cancel_event is None or not cancel_event.is_set():
                try:
                    cancelled, message = await _recv_ws_cancelable(ws, cancel_event)
                except ConnectionClosedOK:
                    break
                if cancelled:
                    return
                if isinstance(message, (bytes, bytearray)):
                    pcm_buf.extend(message)
                    if len(pcm_buf) >= _STREAM_PCM_CHUNK_BYTES:
                        emit_len = len(pcm_buf) - (len(pcm_buf) % 2)
                        yield _pcm16_to_wav(bytes(pcm_buf[:emit_len]), sample_rate=DEFAULT_SAMPLE_RATE)
                        del pcm_buf[:emit_len]
                elif isinstance(message, str) and _check_ws_control_message(message):
                    break
            if (cancel_event is None or not cancel_event.is_set()) and len(pcm_buf) >= 2:
                emit_len = len(pcm_buf) - (len(pcm_buf) % 2)
                yield _pcm16_to_wav(bytes(pcm_buf[:emit_len]), sample_rate=DEFAULT_SAMPLE_RATE)
        finally:
            if not sender.done():
                sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)


async def stream_tts_async(
    voice: str,
    text_iter: AsyncIterator[str],
    *,
    cancel_event: asyncio.Event | None = None,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[bytes]:
    """Stream one entire utterance through a single stateful DeepSeek TTS WebSocket session."""
    if voice not in VOICES:
        raise ValueError("Unknown DeepSeek voice")
    if cancel_event is not None and cancel_event.is_set():
        return
    connection = configured_connection()
    if not connection:
        raise RuntimeError("DeepSeek model service is unavailable")

    first_text = ""
    while not first_text:
        stopped, raw_piece = await _next_item_cancelable(text_iter, cancel_event)
        if stopped:
            return
        first_text = str(raw_piece or "").strip()

    collected = [first_text]
    emitted_any = False
    proxy = configured_proxy_url(opt_in=connection.get("use_proxy") is True) or None
    try:
        async for wav_chunk in _stream_ws_utterance(
            voice,
            str(connection["api_key"]),
            proxy=proxy,
            first_text=first_text,
            text_iter=text_iter,
            collected=collected,
            cancel_event=cancel_event,
        ):
            emitted_any = True
            yield wav_chunk
        if emitted_any or (cancel_event is not None and cancel_event.is_set()):
            return
        raise RuntimeError("DeepSeek tts stream produced no audio")
    except asyncio.CancelledError:
        raise
    except Exception:
        if emitted_any or (cancel_event is not None and cancel_event.is_set()):
            raise
        logger.debug("DeepSeek WebSocket TTS unavailable; falling back to HTTP WAV synthesis", exc_info=True)
        while cancel_event is None or not cancel_event.is_set():
            stopped, raw_piece = await _next_item_cancelable(text_iter, cancel_event)
            if stopped:
                break
            piece = str(raw_piece or "").strip()
            if piece:
                collected.append(piece)
        if cancel_event is not None and cancel_event.is_set():
            return
        joined = _join_spoken_parts(collected)
        if not joined:
            return
        wav = await synthesize_async(joined, voice, client=client)
        if cancel_event is None or not cancel_event.is_set():
            yield wav


async def synthesize_stream_async(
    text: str,
    voice: str,
    *,
    cancel_event: asyncio.Event | None = None,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[bytes]:
    """Stream one text segment via DeepSeek WebSocket TTS with HTTP WAV fallback."""
    async def _single() -> AsyncIterator[str]:
        yield text

    async for chunk in stream_tts_async(voice, _single(), cancel_event=cancel_event, client=client):
        yield chunk
