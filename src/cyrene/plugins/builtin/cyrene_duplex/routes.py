"""WebSocket and REST control-plane routes owned by cyrene_duplex."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Body, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from cyrene.workbench.projects.assistant import ASSISTANT_ID

from .coordinator import DuplexCoordinator
from .models import DuplexInput, PlaybackWatermark
from .protocol import parse_client_frame, unpack_binary_audio_frame

logger = logging.getLogger(__name__)


def _is_supported_duplex_chat(chat_id: str) -> bool:
    return str(chat_id or "").strip() == ASSISTANT_ID


def register_duplex_routes(router: APIRouter, coordinator: DuplexCoordinator) -> None:
    @router.get("/api/workbench/assistant/duplex/state")
    async def api_assistant_duplex_state():
        return coordinator.hello_payload(ASSISTANT_ID)

    @router.post("/api/workbench/assistant/duplex/input")
    async def api_assistant_duplex_input(body: dict[str, Any] = Body(...)):
        text = str(body.get("text") or body.get("message") or "").strip()
        attachments = body.get("attachments")
        normalized_attachments = (
            tuple(dict(item) for item in attachments if isinstance(item, dict))
            if isinstance(attachments, list)
            else ()
        )
        modality = str(body.get("modality") or "text").strip().lower()
        if modality not in {"text", "voice_transcript", "ui_action"}:
            modality = "text"
        if not text and not normalized_attachments and modality != "ui_action":
            return JSONResponse(
                {"error": "Input message or attachment is required.", "code": "duplex_input_empty"},
                status_code=422,
            )
        item = DuplexInput(
            client_request_id=str(body.get("client_request_id") or body.get("clientRequestId") or "").strip(),
            session_id=ASSISTANT_ID,
            text=text,
            modality=modality,  # type: ignore[arg-type]
            attachments=normalized_attachments,
            watermark=PlaybackWatermark.from_mapping(body.get("watermark")),
            action=str(body.get("action") or "").strip(),
            target_id=str(body.get("target_id") or body.get("targetId") or "").strip(),
            action_payload=dict(body.get("payload") or {}) if isinstance(body.get("payload"), dict) else {},
            received_at_ms=coordinator.now_ms(),
        )
        return await coordinator.admit_input(item)

    @router.post("/api/workbench/assistant/duplex/activity")
    async def api_assistant_duplex_activity(body: dict[str, Any] = Body(...)):
        active = str(body.get("state") or "").strip().lower() == "active" or body.get("active") is True
        modality = str(body.get("modality") or "typing").strip().lower()
        coordinator.on_input_activity(ASSISTANT_ID, active=active, modality=modality)
        return {"ok": True, "active": active, "modality": modality}

    @router.post("/api/workbench/assistant/duplex/watermark")
    async def api_assistant_duplex_watermark(body: dict[str, Any] = Body(...)):
        wm = PlaybackWatermark.from_mapping(body)
        coordinator.on_client_watermark(ASSISTANT_ID, wm)
        return {"ok": True}

    @router.post("/api/workbench/assistant/duplex/voice/mode")
    async def api_assistant_duplex_voice_mode(body: dict[str, Any] = Body(...)):
        enabled = body.get("enabled") is True
        wake_agent = body.get("wake_agent", body.get("wakeAgent", True)) is not False
        return await coordinator.set_voice_mode(ASSISTANT_ID, enabled=enabled, wake_agent=wake_agent)

    @router.websocket("/api/workbench/chats/{chat_id}/duplex")
    async def ws_chat_duplex(
        websocket: WebSocket,
        chat_id: str,
        last_event_seq: int = Query(default=0, ge=0),
    ):
        if not _is_supported_duplex_chat(chat_id):
            await websocket.close(code=1008, reason="Duplex mode is scoped to personal assistant.")
            return
        await websocket.accept()
        sub_id, queue, replay = coordinator.subscribe(chat_id, last_event_seq=last_event_seq)
        try:
            await websocket.send_json(coordinator.hello_payload(chat_id))
            for frame in replay:
                await websocket.send_json(frame)

            async def _writer() -> None:
                while True:
                    frame = await queue.get()
                    if isinstance(frame, (bytes, bytearray)):
                        await websocket.send_bytes(bytes(frame))
                    else:
                        await websocket.send_json(frame)

            async def _reader() -> None:
                while True:
                    message = await websocket.receive()
                    msg_type = message.get("type")
                    if msg_type == "websocket.disconnect":
                        return
                    if message.get("bytes") is not None:
                        try:
                            header, audio_bytes = unpack_binary_audio_frame(message["bytes"])
                        except ValueError as exc:
                            await websocket.send_json({"type": "error", "code": "invalid_binary_frame", "error": str(exc)})
                            continue
                        ok = await coordinator.on_voice_audio_frame(
                            chat_id,
                            audio_bytes,
                            sample_rate=16000,
                            utterance_hash=header["utterance_hash"],
                        )
                        if not ok:
                            await websocket.send_json({
                                "type": "voice.unavailable",
                                "code": "api_voice_not_configured",
                                "generation": header["generation"],
                            })
                        continue
                    raw_text = message.get("text")
                    if not raw_text:
                        continue
                    try:
                        raw_obj = json.loads(raw_text)
                    except ValueError:
                        await websocket.send_json({"type": "error", "code": "invalid_json", "error": "Invalid JSON frame"})
                        continue
                    if not isinstance(raw_obj, dict):
                        continue
                    kind, parsed = parse_client_frame(raw_obj, session_id=chat_id, now_ms=coordinator.now_ms())
                    if kind == "input":
                        await coordinator.admit_input(parsed)
                    elif kind == "activity":
                        coordinator.on_input_activity(chat_id, active=parsed["active"], modality=parsed["modality"])
                    elif kind == "watermark":
                        coordinator.on_client_watermark(chat_id, parsed)
                    elif kind == "barge_in":
                        coordinator.on_client_barge_in(chat_id, reason=parsed["reason"], watermark=parsed["watermark"])
                    elif kind == "voice_mode":
                        await coordinator.set_voice_mode(
                            chat_id,
                            enabled=parsed["enabled"],
                            wake_agent=parsed["wake_agent"],
                        )
                    elif kind == "voice_utterance_end":
                        await coordinator.on_voice_utterance_end(
                            chat_id,
                            client_request_id=parsed.get("client_request_id", ""),
                            utterance_hash=parsed.get("utterance_hash", 0),
                            assistant_speaking=parsed.get("assistant_speaking"),
                            watermark=parsed["watermark"],
                        )
                    elif kind == "playback_state":
                        coordinator.on_client_playback_state(
                            chat_id,
                            speaking=parsed["speaking"],
                            utterance_id=parsed.get("utterance_id", ""),
                        )
                    elif kind == "ping":
                        await websocket.send_json({"type": "server.pong", "ts_ms": coordinator.now_ms()})

            writer_task = asyncio.create_task(_writer())
            reader_task = asyncio.create_task(_reader())
            done, pending = await asyncio.wait(
                (writer_task, reader_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if task.cancelled():
                    continue
                exc = task.exception()
                if exc is not None and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                    logger.warning("Duplex WS closed with error for %s: %s", chat_id, exc)
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            coordinator.unsubscribe(chat_id, sub_id)
