"""WebSocket control frame protocol & reserved binary audio frame codec."""

from __future__ import annotations

import struct
from typing import Any, Mapping

from .models import DuplexInput, PlaybackWatermark

BINARY_MAGIC = b"CYDX"
BINARY_HEADER_STRUCT = struct.Struct(">4sBBIHHH")  # 16 bytes: magic, kind, flags, gen, utterance_hash, seq, reserved
BINARY_FRAME_AUDIO_UP = 0x01
BINARY_FRAME_AUDIO_DOWN = 0x02


def parse_client_frame(raw: Mapping[str, Any], *, session_id: str, now_ms: int) -> tuple[str, Any]:
    """Parse one inbound JSON WS frame into a typed control command."""
    frame_type = str(raw.get("type") or "").strip()
    if frame_type == "client.input":
        modality = str(raw.get("modality") or "text").strip().lower()
        if modality not in {"text", "voice_transcript", "ui_action"}:
            modality = "text"
        attachments = raw.get("attachments")
        normalized_attachments = (
            tuple(dict(item) for item in attachments if isinstance(item, Mapping))
            if isinstance(attachments, list)
            else ()
        )
        return (
            "input",
            DuplexInput(
                client_request_id=str(raw.get("client_request_id") or raw.get("clientRequestId") or "").strip(),
                session_id=session_id,
                text=str(raw.get("text") or raw.get("message") or ""),
                modality=modality,  # type: ignore[arg-type]
                attachments=normalized_attachments,
                watermark=PlaybackWatermark.from_mapping(raw.get("watermark")),
                is_partial=bool(raw.get("is_partial") or raw.get("isPartial")),
                received_at_ms=now_ms,
            ),
        )
    if frame_type == "client.input_activity":
        return (
            "activity",
            {
                "active": str(raw.get("state") or "").strip().lower() == "active",
                "modality": str(raw.get("modality") or "typing").strip().lower(),
            },
        )
    if frame_type == "client.watermark":
        return ("watermark", PlaybackWatermark.from_mapping(raw))
    if frame_type == "client.barge_in":
        return (
            "barge_in",
            {
                "generation": int(raw.get("generation") or 0),
                "reason": str(raw.get("reason") or "user_stop"),
                "watermark": PlaybackWatermark.from_mapping(raw.get("watermark")),
            },
        )
    if frame_type == "client.action":
        action_payload = raw.get("payload")
        return (
            "input",
            DuplexInput(
                client_request_id=str(raw.get("client_request_id") or raw.get("clientRequestId") or "").strip(),
                session_id=session_id,
                text=str(raw.get("text") or ""),
                modality="ui_action",
                action=str(raw.get("action") or "").strip(),
                target_id=str(raw.get("target_id") or raw.get("targetId") or "").strip(),
                action_payload=dict(action_payload) if isinstance(action_payload, Mapping) else {},
                received_at_ms=now_ms,
            ),
        )
    if frame_type == "client.voice_mode":
        return (
            "voice_mode",
            {
                "enabled": raw.get("enabled") is True,
                "wake_agent": raw.get("wake_agent", True) is not False,
            },
        )
    if frame_type == "client.voice_utterance_end":
        return (
            "voice_utterance_end",
            {
                "client_request_id": str(raw.get("client_request_id") or raw.get("clientRequestId") or "").strip(),
                "utterance_hash": int(raw.get("utterance_hash") or raw.get("utteranceHash") or 0) & 0xFFFF,
                "assistant_speaking": bool(raw.get("assistant_speaking") or raw.get("assistantSpeaking")),
                "watermark": PlaybackWatermark.from_mapping(raw.get("watermark")),
                "sample_rate": int(raw.get("sample_rate") or 16000),
            },
        )
    if frame_type == "client.playback_state":
        return (
            "playback_state",
            {
                "speaking": bool(raw.get("speaking")),
                "generation": int(raw.get("generation") or 0),
                "audio_epoch": int(raw.get("audio_epoch") or raw.get("audioEpoch") or 0),
                "utterance_id": str(raw.get("utterance_id") or raw.get("utteranceId") or "").strip(),
            },
        )
    if frame_type == "client.ping":
        return ("ping", {"ts_ms": int(raw.get("ts_ms") or now_ms)})
    return ("unknown", dict(raw))


def pack_binary_audio_frame(
    *,
    kind: int,
    generation: int,
    utterance_hash: int,
    seq: int,
    payload: bytes,
    flags: int = 0,
) -> bytes:
    """Pack a 16-byte header + PCM/WAV bytes for Phase 2 API voice streaming."""
    header = BINARY_HEADER_STRUCT.pack(
        BINARY_MAGIC,
        int(kind) & 0xFF,
        int(flags) & 0xFF,
        int(generation) & 0xFFFFFFFF,
        int(utterance_hash) & 0xFFFF,
        int(seq) & 0xFFFF,
        0,
    )
    return header + payload


def unpack_binary_audio_frame(data: bytes) -> tuple[dict[str, int], bytes]:
    """Unpack a reserved 16-byte duplex binary audio frame."""
    if len(data) < BINARY_HEADER_STRUCT.size:
        raise ValueError("Binary duplex frame is shorter than 16-byte header")
    magic, kind, flags, generation, utterance_hash, seq, _reserved = BINARY_HEADER_STRUCT.unpack_from(data, 0)
    if magic != BINARY_MAGIC:
        raise ValueError("Invalid duplex binary frame magic")
    return (
        {
            "kind": kind,
            "flags": flags,
            "generation": generation,
            "utterance_hash": utterance_hash,
            "seq": seq,
        },
        data[BINARY_HEADER_STRUCT.size :],
    )
