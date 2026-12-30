"""Shared runtime state and host protocol for cyrene_duplex sub-coordinators."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Protocol

from .deliver import DeliveryBatch
from .intake import IntakeCoalescer
from .models import FloorState, PlaybackWatermark, SpokenSegment, UtteranceProjection
from .voice_adapters import VoiceSentenceBuffer

MAX_REPLAY_FRAMES = 400
NON_WORK_DIRECT_TOOLS = frozenset({"send_message", "exit_voice_mode"})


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


async def host_session_status(host: Any, session_id: str) -> str:
    """Read host session status off the event loop when the host provides an async path."""
    async_fn = getattr(host, "session_status_async", None)
    if callable(async_fn):
        return str(await async_fn(session_id))
    return str(host.session_status(session_id))


async def host_live_pending_question(host: Any, session_id: str) -> dict[str, Any] | None:
    """Read host pending question off the event loop when the host provides an async path."""
    async_fn = getattr(host, "live_pending_question_async", None)
    if callable(async_fn):
        return await async_fn(session_id)
    return host.live_pending_question(session_id)


async def host_read_only_context_snapshot(host: Any, session_id: str) -> dict[str, Any]:
    """Read host context snapshot off the event loop when the host provides an async path."""
    async_fn = getattr(host, "read_only_context_snapshot_async", None)
    if callable(async_fn):
        return await async_fn(session_id)
    return host.read_only_context_snapshot(session_id)


@dataclass(frozen=True, slots=True)
class TalkPrefixSnapshot:
    """Append-only frozen baseline prefix for KV-cache reuse across multi-turn Talk replies."""

    work_epoch: int
    frozen_snapshot_json: str
    frozen_at_ms: int
    run_id: str = ""


@dataclass
class SessionRuntime:
    """Mutable per-session runtime state shared by AudioFloor, TalkEngine, and WorkBridge."""

    session_id: str
    coalescer: IntakeCoalescer
    floor_state: FloorState = "idle"
    idle_since_ms: int = 0
    active_utterance: UtteranceProjection | None = None
    latest_watermark: PlaybackWatermark | None = None
    pending_tool_summary: str = ""
    active_run_id: str = ""
    active_turn_generation: int = 0
    work_epoch: int = 0
    talk_prefix_snapshot: TalkPrefixSnapshot | None = None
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
    voice_mode_revision: int = 0
    voice_wake_token: int = 0
    sentence_buffer: VoiceSentenceBuffer = field(default_factory=VoiceSentenceBuffer)
    tts_queue: asyncio.Queue[tuple[int, int, str, SpokenSegment | None, bool] | None] = field(default_factory=asyncio.Queue)
    active_tts_stream_key: tuple[int, int, str] | None = None
    active_tts_seg_queue: asyncio.Queue[SpokenSegment | None] | None = None
    tts_worker: asyncio.Task[None] | None = None
    tts_cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    tts_seq: int = 0
    tts_segment_id: int = 0
    last_spoken_run_id: str = ""
    seen_voice_req_ids: list[str] = field(default_factory=list)

    def reset_work_cycle(self, *, request: str = "") -> None:
        self.work_epoch += 1
        self.talk_prefix_snapshot = None
        self.current_work_request = request
        self.active_tools.clear()
        self.work_turn_used_tools = False
        self.side_conversation_active = False
        self.deferred_work_spoken_text = ""


__all__ = [
    "DuplexHostPort",
    "MAX_REPLAY_FRAMES",
    "NON_WORK_DIRECT_TOOLS",
    "SessionRuntime",
    "TalkPrefixSnapshot",
    "host_live_pending_question",
    "host_read_only_context_snapshot",
    "host_session_status",
]
