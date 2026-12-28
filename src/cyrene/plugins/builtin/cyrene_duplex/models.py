"""Core data contracts for the Cyrene personal assistant pseudo-full-duplex harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Literal, Mapping


class SteeringDecision(str, Enum):
    IGNORE = "IGNORE"
    IGNORE_ECHO = "IGNORE_ECHO"
    COALESCED_FOLLOWUP = "COALESCED_FOLLOWUP"
    AMEND_TASK = "AMEND_TASK"
    SIDE_REPLY = "SIDE_REPLY"
    ANSWER_PENDING = "ANSWER_PENDING"
    PREEMPT_PIVOT = "PREEMPT_PIVOT"
    PREEMPT_STOP = "PREEMPT_STOP"


FloorState = Literal[
    "idle",
    "user_input_active",
    "arbitrating",
    "main_streaming",
    "flushing",
    "delivering",
]

InputModality = Literal["text", "voice_transcript", "ui_action"]

_CODE_FENCE_RE = re.compile(r"```[\s\S]*?(?:```|\Z)")
_CARD_DIRECTIVE_RE = re.compile(r"^\s*::[a-zA-Z][\w-]*\{[^\n}]*\}\s*$", re.MULTILINE)
_MARKDOWN_DECOR_RE = re.compile(r"[*_~`#>]+")
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]*")


@dataclass(frozen=True, slots=True)
class SpokenSegment:
    """One speakable clause mapped back to its exact display_text range."""

    segment_id: int
    spoken_text: str
    display_start: int
    display_end: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "spoken_text": self.spoken_text,
            "display_start": self.display_start,
            "display_end": self.display_end,
        }


def build_spoken_segments(display_text: str) -> tuple[SpokenSegment, ...]:
    """Build dual-coordinate display <-> spoken segments for Markdown/card replies."""
    text = str(display_text or "")
    if not text:
        return ()
    masked = list(text)
    for pattern in (_CODE_FENCE_RE, _CARD_DIRECTIVE_RE):
        for match in pattern.finditer(text):
            for idx in range(match.start(), match.end()):
                masked[idx] = " "
    cleaned_full = "".join(masked)
    segments: list[SpokenSegment] = []
    seg_id = 0
    for match in _SENTENCE_SPLIT_RE.finditer(cleaned_full):
        raw_chunk = match.group(0)
        spoken = _MARKDOWN_DECOR_RE.sub("", raw_chunk)
        spoken = re.sub(r"\s+", " ", spoken).strip()
        if not spoken:
            continue
        segments.append(
            SpokenSegment(
                segment_id=seg_id,
                spoken_text=spoken,
                display_start=match.start(),
                display_end=match.end(),
            )
        )
        seg_id += 1
    return tuple(segments)


@dataclass(slots=True)
class UtteranceProjection:
    """Tracks both raw Markdown display_text and spoken segment coordinates."""

    utterance_id: str
    generation: int
    run_id: str = ""
    display_text: str = ""
    spoken_segments: tuple[SpokenSegment, ...] = ()

    def append_display(self, delta: str) -> None:
        if not delta:
            return
        self.display_text += str(delta)
        self.spoken_segments = build_spoken_segments(self.display_text)

    def resolve_display_cutoff(self, watermark: "PlaybackWatermark | None") -> tuple[str, int]:
        """Map a text or voice watermark back to the exact delivered display prefix."""
        if not self.display_text:
            return "", 0
        if watermark is None:
            return self.display_text, len(self.display_text)
        if watermark.kept_text is not None:
            kept = str(watermark.kept_text)
            if self.display_text.startswith(kept):
                return kept, len(kept)
            return kept[: len(self.display_text)], min(len(kept), len(self.display_text))
        if watermark.spoken_segment_id is not None and self.spoken_segments:
            target = next(
                (seg for seg in self.spoken_segments if seg.segment_id == watermark.spoken_segment_id),
                None,
            )
            if target is not None:
                seg_len = max(1, len(target.spoken_text))
                played = max(0, min(seg_len, int(watermark.played_chars or 0)))
                ratio = played / seg_len
                span = max(0, target.display_end - target.display_start)
                cutoff = min(len(self.display_text), target.display_start + int(round(span * ratio)))
                return self.display_text[:cutoff], cutoff
        if watermark.played_chars is not None and self.spoken_segments:
            remaining = max(0, int(watermark.played_chars))
            for seg in self.spoken_segments:
                seg_len = len(seg.spoken_text)
                if remaining <= seg_len:
                    ratio = remaining / max(1, seg_len)
                    span = max(0, seg.display_end - seg.display_start)
                    cutoff = min(len(self.display_text), seg.display_start + int(round(span * ratio)))
                    return self.display_text[:cutoff], cutoff
                remaining -= seg_len
            return self.display_text, len(self.display_text)
        if watermark.rendered_chars is not None:
            cutoff = max(0, min(len(self.display_text), int(watermark.rendered_chars)))
            return self.display_text[:cutoff], cutoff
        return self.display_text, len(self.display_text)


@dataclass(frozen=True, slots=True)
class PlaybackWatermark:
    """Client-reported rendering (text) or audio playback (API voice) progress."""

    utterance_id: str = ""
    generation: int = 0
    rendered_chars: int | None = None
    spoken_segment_id: int | None = None
    played_chars: int | None = None
    played_ms: int | None = None
    kept_text: str | None = None

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "PlaybackWatermark | None":
        if not isinstance(raw, Mapping) or not raw:
            return None

        def _opt_int(key: str) -> int | None:
            val = raw.get(key)
            if val is None or val == "":
                return None
            try:
                return max(0, int(val))
            except (TypeError, ValueError):
                return None

        kept = raw.get("kept_text")
        return cls(
            utterance_id=str(raw.get("utterance_id") or raw.get("utteranceId") or ""),
            generation=int(raw.get("generation") or 0),
            rendered_chars=_opt_int("rendered_chars") if "rendered_chars" in raw else _opt_int("renderedChars"),
            spoken_segment_id=_opt_int("spoken_segment_id") if "spoken_segment_id" in raw else _opt_int("spokenSegmentId"),
            played_chars=_opt_int("played_chars") if "played_chars" in raw else _opt_int("playedChars"),
            played_ms=_opt_int("played_ms") if "played_ms" in raw else _opt_int("playedMs"),
            kept_text=str(kept) if isinstance(kept, str) else None,
        )

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "utterance_id": self.utterance_id,
            "generation": self.generation,
        }
        if self.rendered_chars is not None:
            out["rendered_chars"] = self.rendered_chars
        if self.spoken_segment_id is not None:
            out["spoken_segment_id"] = self.spoken_segment_id
        if self.played_chars is not None:
            out["played_chars"] = self.played_chars
        if self.played_ms is not None:
            out["played_ms"] = self.played_ms
        if self.kept_text is not None:
            out["kept_text"] = self.kept_text
        return out


@dataclass(frozen=True, slots=True)
class DuplexInput:
    """One raw user input admitted into the duplex control plane."""

    client_request_id: str
    session_id: str
    text: str
    modality: InputModality = "text"
    attachments: tuple[dict[str, Any], ...] = ()
    watermark: PlaybackWatermark | None = None
    is_partial: bool = False
    action: str = ""
    target_id: str = ""
    action_payload: dict[str, Any] = field(default_factory=dict)
    received_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ArbitrationUnit:
    """Coalesced atomic input submitted to ParallelArbitrator."""

    unit_id: str
    session_id: str
    client_request_ids: tuple[str, ...]
    merged_text: str
    modality: InputModality = "text"
    attachments: tuple[dict[str, Any], ...] = ()
    watermark: PlaybackWatermark | None = None
    action: str = ""
    target_id: str = ""
    action_payload: dict[str, Any] = field(default_factory=dict)
    created_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ArbitrationDecision:
    """Structured output of ParallelArbitrator."""

    decision: SteeringDecision
    interrupt_main_turn: bool = False
    target_task_ids: tuple[str, ...] = ()
    cancel_target_tasks: bool = False
    keep_pending_question: bool = True
    confidence: float = 1.0
    brief_ack: str = ""
    reason_code: str = ""
    tier: Literal["tier0", "tier1", "fallback"] = "tier0"

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "interrupt_main_turn": self.interrupt_main_turn,
            "target_task_ids": list(self.target_task_ids),
            "cancel_target_tasks": self.cancel_target_tasks,
            "keep_pending_question": self.keep_pending_question,
            "confidence": round(float(self.confidence), 3),
            "brief_ack": self.brief_ack,
            "reason_code": self.reason_code,
            "tier": self.tier,
        }


@dataclass(frozen=True, slots=True)
class TaskLedgerEntry:
    """Authoritative ledger row for one background task with generation fence."""

    task_id: str
    owner_session_id: str
    origin_context_id: str = ""
    task_generation: int = 1
    latest_run_id: str = ""
    title: str = ""
    status: str = "accepted"
    last_milestone: str = ""
    last_reported_at: float = 0.0
    superseded_reason: str = ""
    updated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "owner_session_id": self.owner_session_id,
            "origin_context_id": self.origin_context_id,
            "task_generation": self.task_generation,
            "latest_run_id": self.latest_run_id,
            "title": self.title,
            "status": self.status,
            "last_milestone": self.last_milestone,
            "last_reported_at": self.last_reported_at,
            "superseded_reason": self.superseded_reason,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class DeliveryItem:
    """One background event waiting for a safe floor gap to deliver."""

    event_id: str
    session_id: str
    task_id: str
    task_generation: int
    priority: int
    payload: dict[str, Any]
    state: str = "pending"
    created_at: str = ""
    delivered_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "task_generation": self.task_generation,
            "priority": self.priority,
            "payload": dict(self.payload),
            "state": self.state,
            "created_at": self.created_at,
            "delivered_at": self.delivered_at,
        }


@dataclass(frozen=True, slots=True)
class DuplexFrame:
    """Wire frame exchanged over WS /api/workbench/chats/{chat_id}/duplex."""

    type: str
    seq: int
    session_id: str
    generation: int
    payload: dict[str, Any]
    ts_ms: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "seq": self.seq,
            "session_id": self.session_id,
            "generation": self.generation,
            "ts_ms": self.ts_ms,
            **self.payload,
        }
