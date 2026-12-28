"""Burst coalescing and dual-coordinate watermark reconciliation for duplex intake."""

from __future__ import annotations

import re
from uuid import uuid4

from .models import (
    ArbitrationUnit,
    DuplexInput,
    PlaybackWatermark,
    UtteranceProjection,
)

_FRAGMENT_LEAD_PATTERNS = frozenset({
    "等",
    "等下",
    "等等",
    "等一下",
    "稍等",
    "先等一下",
    "先别",
    "别",
    "不对",
    "不是",
    "错了",
    "hold on",
    "wait",
    "wait a sec",
    "wait a second",
    "hold up",
    "nope",
})

_PUNCT_STRIP_RE = re.compile(r"[\s，,。\.！!？?、；;：:…~\-]+")


def _normalized_phrase(text: str) -> str:
    return _PUNCT_STRIP_RE.sub(" ", str(text or "").strip().lower()).strip()


def is_fragment_lead(text: str) -> bool:
    """Return True when a short message looks like the first half of a burst."""
    cleaned = _normalized_phrase(text)
    if not cleaned:
        return False
    compact = cleaned.replace(" ", "")
    if cleaned in _FRAGMENT_LEAD_PATTERNS or compact in _FRAGMENT_LEAD_PATTERNS:
        return True
    return len(compact) <= 3 and any(compact.startswith(lead) for lead in ("等", "先别", "别", "不对"))


class IntakeCoalescer:
    """Clock-injectable coalescer shared by text bursts and streaming voice transcripts."""

    def __init__(
        self,
        *,
        complete_window_ms: int = 120,
        fragment_window_ms: int = 650,
        max_window_ms: int = 1500,
    ) -> None:
        self.complete_window_ms = max(0, int(complete_window_ms))
        self.fragment_window_ms = max(self.complete_window_ms, int(fragment_window_ms))
        self.max_window_ms = max(self.fragment_window_ms, int(max_window_ms))
        self._buffer: list[DuplexInput] = []
        self._first_at_ms: int = 0
        self._deadline_ms: int = 0
        self._input_active: bool = False
        self._partial_voice_text: str = ""

    @property
    def has_pending(self) -> bool:
        return bool(self._buffer) or bool(self._partial_voice_text)

    @property
    def deadline_ms(self) -> int:
        return self._deadline_ms

    @property
    def input_active(self) -> bool:
        return self._input_active

    def set_input_activity(self, active: bool, now_ms: int) -> int:
        """Track client typing pulse or voice VAD activity; returns updated deadline_ms."""
        self._input_active = bool(active)
        if active and self._buffer:
            extended = min(self._first_at_ms + self.max_window_ms, int(now_ms) + self.fragment_window_ms)
            self._deadline_ms = max(self._deadline_ms, extended)
        return self._deadline_ms

    def push(self, item: DuplexInput) -> tuple[ArbitrationUnit | None, int]:
        """Accept one input; returns (immediate_unit_or_None, next_flush_deadline_ms)."""
        now_ms = int(item.received_at_ms)
        if item.modality == "ui_action":
            unit = ArbitrationUnit(
                unit_id=f"unit_{uuid4().hex[:12]}",
                session_id=item.session_id,
                client_request_ids=(item.client_request_id,),
                merged_text=item.text,
                modality="ui_action",
                attachments=item.attachments,
                watermark=item.watermark,
                action=item.action,
                target_id=item.target_id,
                action_payload=dict(item.action_payload),
                created_at_ms=now_ms,
            )
            return unit, self._deadline_ms

        if item.modality == "voice_transcript" and item.is_partial:
            self._partial_voice_text = item.text.strip()
            self._input_active = True
            return None, self._deadline_ms

        if item.modality == "voice_transcript":
            self._partial_voice_text = ""
            self._input_active = False

        if not self._buffer:
            self._first_at_ms = now_ms
        self._buffer.append(item)

        if item.modality == "voice_transcript" and not item.is_partial:
            # Final ASR segment is already endpointed; flush immediately unless fragment.
            if not is_fragment_lead(item.text):
                return self.flush(now_ms), 0

        window = self.fragment_window_ms if (is_fragment_lead(item.text) or self._input_active) else self.complete_window_ms
        self._deadline_ms = min(self._first_at_ms + self.max_window_ms, now_ms + window)
        if window == 0:
            return self.flush(now_ms), 0
        return None, self._deadline_ms

    def flush_if_due(self, now_ms: int) -> ArbitrationUnit | None:
        if not self._buffer:
            return None
        if int(now_ms) < self._deadline_ms:
            return None
        return self.flush(now_ms)

    def flush(self, now_ms: int) -> ArbitrationUnit | None:
        if not self._buffer:
            return None
        items = list(self._buffer)
        self._buffer.clear()
        self._first_at_ms = 0
        self._deadline_ms = 0
        texts = [item.text.strip() for item in items if item.text.strip()]
        merged_text = "\n".join(texts)
        attachments: list[dict] = []
        for item in items:
            attachments.extend(item.attachments)
        latest_watermark = next(
            (item.watermark for item in reversed(items) if item.watermark is not None),
            None,
        )
        first = items[0]
        return ArbitrationUnit(
            unit_id=f"unit_{uuid4().hex[:12]}",
            session_id=first.session_id,
            client_request_ids=tuple(item.client_request_id for item in items),
            merged_text=merged_text,
            modality=items[-1].modality,
            attachments=tuple(attachments),
            watermark=latest_watermark,
            created_at_ms=int(now_ms),
        )


def reconcile_spoken_prefix(
    utterance: UtteranceProjection | None,
    watermark: PlaybackWatermark | None,
) -> tuple[str, int]:
    """Return (delivered_prefix, display_char_cutoff) for durable context alignment."""
    if utterance is None:
        if watermark and watermark.kept_text:
            return watermark.kept_text, len(watermark.kept_text)
        return "", 0
    return utterance.resolve_display_cutoff(watermark)
