"""MiniMax cloud text-to-speech adapter owned by the Voice Plugin."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import io
import json
import logging
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import wave

import httpx

logger = logging.getLogger(__name__)

TURBO_MODEL_ID = "speech-2.8-turbo"
HD_MODEL_ID = "speech-2.8-hd"
MODEL_IDS = (TURBO_MODEL_ID, HD_MODEL_ID)
DEFAULT_VOICE_ID = "male-qn-qingse"
DEFAULT_SAMPLE_RATE = 32_000
_STREAM_PCM_CHUNK_BYTES = DEFAULT_SAMPLE_RATE * 2 // 4  # ~250ms at 32kHz 16-bit mono PCM
_OFFICIAL_HOSTS = frozenset({"api.minimax.io", "api.minimaxi.com"})


def _is_minimax_connection(connection: dict[str, Any]) -> bool:
    options = connection.get("options")
    preset = str(
        options.get("provider_preset") if isinstance(options, dict) else ""
    ).strip().lower()
    connection_id = str(connection.get("id") or "").strip().lower()
    name = str(connection.get("name") or "").strip().lower()
    try:
        host = (urlsplit(str(connection.get("base_url") or "")).hostname or "").lower()
    except ValueError:
        host = ""
    return (
        preset == "minimax"
        or connection_id == "minimax"
        or name == "minimax"
        or host in _OFFICIAL_HOSTS
    )


def configured_connection(model: str | None = None) -> dict[str, Any] | None:
    """Return the first enabled MiniMax model connection with an API key."""
    from cyrene.core.plugin import application_plugin_service

    service = application_plugin_service("model_configuration")
    if service is None:
        return None
    configuration = service.get_model_configuration()
    return next(
        (
            dict(connection)
            for connection in configuration.get("connections", [])
            if isinstance(connection, dict)
            and connection.get("enabled", True)
            and str(connection.get("api_key") or "").strip()
            and _is_minimax_connection(connection)
            and (model is None or any(
                profile.get("connection_id") == connection.get("id")
                and profile.get("enabled", True) and profile.get("model") == model
                for profile in configuration.get("profiles", [])
            ))
        ),
        None,
    )


VOICES = (DEFAULT_VOICE_ID, "female-shaonv", "presenter_female")


def available_models() -> tuple[str, ...]:
    return tuple(model for model in MODEL_IDS if configured_connection(model))


def is_configured() -> bool:
    return configured_connection() is not None


def _endpoint(base_url: str) -> str:
    value = str(base_url or "").strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError("MiniMax model service URL is invalid")
    if (parsed.hostname or "").lower() in _OFFICIAL_HOSTS:
        return urlunsplit((parsed.scheme, parsed.netloc, "/v1/t2a_v2", "", ""))
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = f"{path}/t2a_v2"
    else:
        path = f"{path}/v1/t2a_v2"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _build_payload(
    text: str,
    *,
    model: str,
    voice_id: str,
    stream: bool,
    audio_format: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "text": text,
        "stream": bool(stream),
        "voice_setting": {
            "voice_id": str(voice_id or DEFAULT_VOICE_ID).strip() or DEFAULT_VOICE_ID,
            "speed": 1,
            "vol": 1,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": DEFAULT_SAMPLE_RATE,
            "format": audio_format,
            "channel": 1,
        },
        "output_format": "hex",
        "subtitle_enable": False,
    }
    if stream:
        payload["stream_options"] = {"exclude_aggregated_audio": True}
    return payload


def _parse_json_audio(result: Any) -> tuple[bytes, int]:
    if not isinstance(result, dict):
        raise RuntimeError("MiniMax TTS returned an invalid response")
    base_resp = result.get("base_resp")
    try:
        status_code = int(base_resp.get("status_code") or 0) if isinstance(base_resp, dict) else 0
    except (TypeError, ValueError) as exc:
        raise RuntimeError("MiniMax TTS returned an invalid response") from exc
    if status_code != 0:
        status_message = str(base_resp.get("status_msg") or "request rejected").strip()
        raise RuntimeError(f"MiniMax TTS error {status_code}: {status_message}")
    data = result.get("data")
    if not isinstance(data, dict):
        return b"", 0
    chunk_status = int(data.get("status") or 0)
    audio_hex = str(data.get("audio") or "").strip()
    if not audio_hex:
        return b"", chunk_status
    try:
        return bytes.fromhex(audio_hex), chunk_status
    except ValueError as exc:
        raise RuntimeError("MiniMax TTS returned invalid audio") from exc


def _resolve_request_context(model: str) -> tuple[str, dict[str, str]]:
    if model not in MODEL_IDS:
        raise ValueError("unsupported MiniMax speech model")
    connection = configured_connection(model)
    if connection is None:
        raise RuntimeError("Configure MiniMax in Model Services before using MiniMax TTS")
    endpoint = _endpoint(str(connection.get("base_url") or ""))
    headers = {
        "Authorization": f"Bearer {connection['api_key']}",
        "Content-Type": "application/json",
    }
    return endpoint, headers


def synthesize(
    text: str,
    *,
    model: str,
    voice_id: str = DEFAULT_VOICE_ID,
) -> bytes:
    endpoint, headers = _resolve_request_context(model)
    payload = _build_payload(text, model=model, voice_id=voice_id, stream=False, audio_format="wav")
    try:
        with httpx.Client(
            timeout=httpx.Timeout(90.0, connect=10.0),
            follow_redirects=False,
        ) as client:
            response = client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            result = response.json()
    except httpx.TimeoutException as exc:
        raise RuntimeError("MiniMax TTS request timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"MiniMax TTS request failed with HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("MiniMax TTS request failed") from exc
    audio, _ = _parse_json_audio(result)
    if not audio:
        raise RuntimeError("MiniMax TTS returned empty audio")
    return audio


async def synthesize_async(
    text: str,
    *,
    model: str,
    voice_id: str = DEFAULT_VOICE_ID,
    client: httpx.AsyncClient | None = None,
) -> bytes:
    """Async Keep-Alive non-streaming WAV synthesis preserving exact sync contract."""
    endpoint, headers = _resolve_request_context(model)
    payload = _build_payload(text, model=model, voice_id=voice_id, stream=False, audio_format="wav")
    try:
        if client is not None:
            response = await client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            result = response.json()
        else:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(90.0, connect=10.0),
                follow_redirects=False,
            ) as owned:
                response = await owned.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
                result = response.json()
    except httpx.TimeoutException as exc:
        raise RuntimeError("MiniMax TTS request timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"MiniMax TTS request failed with HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("MiniMax TTS request failed") from exc
    audio, _ = _parse_json_audio(result)
    if not audio:
        raise RuntimeError("MiniMax TTS returned empty audio")
    return audio


async def _iter_sse_audio(
    response: httpx.Response,
    *,
    cancel_event: asyncio.Event | None,
) -> AsyncIterator[bytes]:
    emitted_any = False
    async for raw_line in response.aiter_lines():
        if cancel_event is not None and cancel_event.is_set():
            return
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if not body or body == "[DONE]":
            continue
        try:
            parsed = json.loads(body)
        except ValueError:
            continue
        audio, status = _parse_json_audio(parsed)
        if status == 2:
            if not emitted_any and audio:
                yield audio
            return
        if audio:
            emitted_any = True
            yield audio


def _pcm16_to_wav(pcm: bytes, *, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit little-endian mono PCM into a self-contained RIFF/WAVE payload."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def _is_wav_payload(payload: bytes) -> bool:
    return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WAVE"


async def _iter_sse_wav_chunks(
    response: httpx.Response,
    *,
    cancel_event: asyncio.Event | None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> AsyncIterator[bytes]:
    """Coalesce streamed 16-bit PCM SSE chunks into sample-aligned self-contained WAV frames."""
    buf = bytearray()
    async for chunk in _iter_sse_audio(response, cancel_event=cancel_event):
        if _is_wav_payload(chunk):
            if len(buf) >= 2:
                emit_len = len(buf) - (len(buf) % 2)
                yield _pcm16_to_wav(bytes(buf[:emit_len]), sample_rate=sample_rate)
                del buf[:emit_len]
            yield chunk
            continue
        buf.extend(chunk)
        if len(buf) >= _STREAM_PCM_CHUNK_BYTES:
            emit_len = len(buf) - (len(buf) % 2)
            yield _pcm16_to_wav(bytes(buf[:emit_len]), sample_rate=sample_rate)
            del buf[:emit_len]
    if (cancel_event is None or not cancel_event.is_set()) and len(buf) >= 2:
        emit_len = len(buf) - (len(buf) % 2)
        yield _pcm16_to_wav(bytes(buf[:emit_len]), sample_rate=sample_rate)


async def _stream_sse_wav_request(
    client: httpx.AsyncClient,
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    cancel_event: asyncio.Event | None,
) -> AsyncIterator[bytes]:
    async with client.stream("POST", endpoint, headers=headers, json=payload) as response:
        response.raise_for_status()
        ctype = str(response.headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            raw_body = await response.aread()
            audio, _ = _parse_json_audio(json.loads(raw_body.decode("utf-8")))
            if audio:
                yield audio if _is_wav_payload(audio) else _pcm16_to_wav(audio[: len(audio) - (len(audio) % 2)])
            return
        async for wav_chunk in _iter_sse_wav_chunks(response, cancel_event=cancel_event):
            yield wav_chunk


async def synthesize_stream_async(
    text: str,
    *,
    model: str,
    voice_id: str = DEFAULT_VOICE_ID,
    client: httpx.AsyncClient | None = None,
    cancel_event: asyncio.Event | None = None,
) -> AsyncIterator[bytes]:
    """Native SSE streaming MiniMax TTS yielding WebAudio-safe WAV chunks with fallback."""
    if cancel_event is not None and cancel_event.is_set():
        return
    endpoint, headers = _resolve_request_context(model)
    payload = _build_payload(text, model=model, voice_id=voice_id, stream=True, audio_format="pcm")
    emitted_any = False
    owned_client: httpx.AsyncClient | None = None
    active_client = client
    if active_client is None:
        owned_client = httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0), follow_redirects=False)
        active_client = owned_client
    try:
        try:
            async for wav_chunk in _stream_sse_wav_request(
                active_client, endpoint, headers, payload, cancel_event=cancel_event
            ):
                emitted_any = True
                yield wav_chunk
        except asyncio.CancelledError:
            raise
        except Exception:
            if emitted_any or (cancel_event is not None and cancel_event.is_set()):
                raise
            logger.debug("MiniMax SSE stream unavailable; falling back to async WAV synthesis", exc_info=True)
            wav = await synthesize_async(text, model=model, voice_id=voice_id, client=active_client)
            if cancel_event is None or not cancel_event.is_set():
                yield wav
    finally:
        if owned_client is not None:
            await owned_client.aclose()


__all__ = [
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_VOICE_ID",
    "HD_MODEL_ID",
    "MODEL_IDS",
    "TURBO_MODEL_ID",
    "configured_connection",
    "is_configured",
    "synthesize",
    "synthesize_async",
    "synthesize_stream_async",
]
