"""TalkEnginePort and MiniSkydive-inspired single-pass streaming Talk-Arbiter."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import logging
import re
from typing import Any, Protocol

from .arbitrator import (
    ArbitrationContext,
    ParallelArbitrator,
    apply_safety_guards,
    coerce_tier1_decision,
)
from .models import ArbitrationDecision, ArbitrationUnit, SteeringDecision
from .recall_tools import RecallToolResult, TalkRecallRegistry
from .runtime_state import TalkPrefixSnapshot
from .side_responder import SideDeltaCallback, SideModelCallable, SideResponder, build_frozen_talk_snapshot

logger = logging.getLogger(__name__)

DecisionSettledCallback = Callable[[ArbitrationDecision], Awaitable[None]]
UnifiedStreamCallable = SideModelCallable

_FENCE_PREFIX_RE = re.compile(r"^\s*```(?:json)?\s*\n?", re.IGNORECASE)
_FENCE_CLOSE_RE = re.compile(r"^\s*```\s*\n?")
_HISTORY_SIDE_HEADER = (
    '{"decision":"SIDE_REPLY","interrupt_main_turn":false,"target_task_ids":[],'
    '"cancel_target_tasks":false,"keep_pending_question":true,"confidence":1.0,"reason_code":"parallel_chat"}\n'
)


@dataclass(frozen=True, slots=True)
class TalkTurnResult:
    """Outcome of one TalkEngine pass (arbitration + optional streamed side reply)."""

    decision: ArbitrationDecision
    side_reply_text: str = ""
    side_reply_handled: bool = False
    single_pass: bool = False
    recall_result: RecallToolResult | None = None


class TalkEnginePort(Protocol):
    """Pluggable foreground Talk Channel contract (cascaded streaming or future native omni)."""

    async def process_unit(
        self,
        *,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        side_history: Sequence[Mapping[str, Any]],
        ongoing_work: Mapping[str, Any],
        prefix_snapshot: TalkPrefixSnapshot,
        voice_mode: bool,
        on_decision_settled: DecisionSettledCallback,
        on_side_delta: SideDeltaCallback | None = None,
        on_side_reset: Callable[[], Awaitable[None] | None] | None = None,
    ) -> TalkTurnResult: ...


def _scan_balanced_json_object(text: str) -> tuple[int, int] | None:
    """Find the span (start, end_exclusive) of the first balanced JSON object in text."""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return start, idx + 1
    return None


def _parse_recall_directive(header: Mapping[str, Any]) -> tuple[str, str] | None:
    raw = header.get("recall")
    if not isinstance(raw, Mapping):
        return None
    tool = str(raw.get("tool") or "").strip()
    query = str(raw.get("query") or "").strip()
    return (tool, query) if tool else None


class UnifiedStreamParser:
    """Incremental parser for Line-1 JSON decision header + Line-2+ streamed reply body."""

    def __init__(self) -> None:
        self._buffer: str = ""
        self._header_parsed: bool = False
        self._failed: bool = False
        self._leading_stripped: bool = False
        self.header_obj: dict[str, Any] | None = None
        self.body_chunks: list[str] = []

    @property
    def failed(self) -> bool:
        return self._failed

    @property
    def header_ready(self) -> bool:
        return self._header_parsed and self.header_obj is not None

    def reset(self) -> None:
        self._buffer = ""
        self._header_parsed = False
        self._failed = False
        self._leading_stripped = False
        self.header_obj = None
        self.body_chunks.clear()

    def feed(self, delta: str) -> tuple[dict[str, Any] | None, str]:
        """Consume a streamed chunk; returns (newly_parsed_header_or_None, body_delta)."""
        if not delta or self._failed:
            return None, ""
        if self._header_parsed:
            return None, self._accept_body(delta)
        self._buffer += delta
        cleaned = _FENCE_PREFIX_RE.sub("", self._buffer)
        stripped = cleaned.lstrip()
        if stripped and not stripped.startswith("{"):
            self._failed = True
            return None, ""
        span = _scan_balanced_json_object(cleaned)
        if span is None:
            if len(cleaned) > 1200:
                self._failed = True
            return None, ""
        start, end = span
        raw_json = cleaned[start:end]
        tail = cleaned[end:]
        try:
            parsed = json.loads(raw_json)
        except (ValueError, TypeError):
            self._failed = True
            return None, ""
        if not isinstance(parsed, dict) or not parsed.get("decision"):
            self._failed = True
            return None, ""
        self._header_parsed = True
        self.header_obj = parsed
        self._buffer = ""
        tail = _FENCE_CLOSE_RE.sub("", tail)
        body = self._accept_body(tail)
        return parsed, body

    def finalize(self) -> tuple[dict[str, Any] | None, str]:
        """Flush any buffered single-line header at stream completion."""
        if self._header_parsed or self._failed or not self._buffer.strip():
            return None, ""
        return self.feed("\n")

    def _accept_body(self, chunk: str) -> str:
        if not chunk:
            return ""
        text = chunk
        if not self._leading_stripped:
            text = _FENCE_CLOSE_RE.sub("", text).lstrip("\r\n ")
            if not text:
                return ""
            self._leading_stripped = True
        self.body_chunks.append(text)
        return text

    @property
    def body_text(self) -> str:
        return "".join(self.body_chunks).strip()


def _unified_system_prompt(available_recall_tools: Sequence[str], voice_mode: bool) -> str:
    voice_note = (
        " Voice mode is active: keep spoken body concise (2-4 natural spoken sentences, no markdown tables)."
        if voice_mode
        else ""
    )
    recall_note = (
        f" Optional read-only recall tools (only for SIDE_REPLY when snapshot lacks details): "
        f"{', '.join(available_recall_tools)}. To request one, add "
        '"recall":{"tool":"<name>","query":"<keywords>"} in the line-1 JSON and omit the body.'
        if available_recall_tools
        else ""
    )
    return (
        "You are Cyrene's real-time full-duplex Talk-Arbiter (System 1). "
        "In ONE streaming pass, ALWAYS output TWO parts:\n"
        "Line 1: ONE compact single-line valid JSON object with keys: "
        "decision (IGNORE|COALESCED_FOLLOWUP|AMEND_TASK|SIDE_REPLY|ANSWER_PENDING|PREEMPT_PIVOT|PREEMPT_STOP), "
        "interrupt_main_turn (bool), target_task_ids (list[str]), cancel_target_tasks (bool), "
        "keep_pending_question (bool), confidence (0..1), reason_code (str).\n"
        "Line 2+ (after a newline): ONLY when decision='SIDE_REPLY' (and no recall tool requested), "
        "immediately write Cyrene's natural first-person conversational reply in the user's language while "
        "ongoing work continues undisturbed. For AMEND_TASK / COALESCED_FOLLOWUP / PREEMPT_PIVOT you may "
        "optionally write one brief natural spoken confirmation sentence (<=18 chars). For IGNORE or "
        "PREEMPT_STOP, output ONLY Line 1 JSON and nothing else.\n"
        "Steering rules: "
        "1) PREEMPT_STOP: mute-only ('shut up/stop talking' without cancelling work) -> "
        "interrupt_main_turn=false, cancel_target_tasks=false, reason_code='mute_speech_keep_working'; "
        "cancel-work -> interrupt_main_turn=true, cancel_target_tasks=(true if cancelling background tasks), reason_code='cancel_work'. "
        "2) SIDE_REPLY: use when work/tools/tasks/side-chat are active and the user chats, asks a question, "
        "or explores another topic without cancelling ongoing work. Never approve permissions or expose internal IDs. "
        "3) PREEMPT_PIVOT: explicit replacement/cancellation of current work, or resuming after speech_stopped_on_barge_in=true. "
        "4) IGNORE: passive backchannels while running and speech_stopped_on_barge_in=false. "
        "5) ANSWER_PENDING: only for clarification pending_question, NEVER for permission cards."
        f"{voice_note}{recall_note}"
    )


def build_unified_talk_arbiter_prompt(
    *,
    unit: ArbitrationUnit,
    context: ArbitrationContext,
    context_snapshot: Mapping[str, Any],
    side_history: Sequence[Mapping[str, Any]],
    ongoing_work: Mapping[str, Any],
    prefix_snapshot: TalkPrefixSnapshot | None,
    available_recall_tools: Sequence[str],
    voice_mode: bool,
) -> list[dict[str, str]]:
    """Build an Append-Only KV-cache-friendly prompt for single-pass decision + reply."""
    system = _unified_system_prompt(available_recall_tools, voice_mode)
    frozen_content = (
        prefix_snapshot.frozen_snapshot_json
        if prefix_snapshot is not None and prefix_snapshot.frozen_snapshot_json
        else build_frozen_talk_snapshot(
            context_snapshot=context_snapshot,
            active_tasks=context.active_tasks,
            ongoing_work=ongoing_work,
        )
    )
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": frozen_content},
        {
            "role": "assistant",
            "content": '{"decision":"IGNORE","interrupt_main_turn":false,"target_task_ids":[],"cancel_target_tasks":false,"keep_pending_question":true,"confidence":1.0,"reason_code":"ready"}',
        },
    ]
    for turn in list(side_history)[-8:]:
        if not isinstance(turn, Mapping):
            continue
        req = str(turn.get("request_text") or "").strip()
        rep = str(turn.get("reply_text") or "").strip()
        if req:
            messages.append({"role": "user", "content": req[:600]})
        if rep:
            # Keep every assistant turn in the exact Line-1 JSON + Line-2 body schema
            # so Turn 2+ never drifts into plain-text-only replies.
            messages.append({"role": "assistant", "content": _HISTORY_SIDE_HEADER + rep[:800]})

    pending = None
    if isinstance(context.pending_question, Mapping) and context.pending_question:
        pending = {
            "id": str(context.pending_question.get("id") or ""),
            "kind": str(context.pending_question.get("kind") or "clarification"),
            "text": str(context.pending_question.get("text") or "")[:200],
        }
    live_turn = {
        "session_status": context.session_status,
        "main_doing_work": bool(context.main_doing_work),
        "active_tools": list(context.active_tools[:6]),
        "side_conversation_active": bool(context.side_conversation_active),
        "assistant_speaking_audio": bool(context.assistant_speaking_audio),
        "speech_stopped_on_barge_in": bool(context.speech_stopped_on_barge_in),
        "main_output_tail": (context.active_utterance_tail or context.active_utterance_spoken)[-260:],
        "pending_tool": context.pending_tool_summary[:140],
        "pending_question": pending,
        "active_tasks": [
            {"task_id": t.task_id, "title": t.title[:60], "status": t.status, "milestone": t.last_milestone[:80]}
            for t in context.active_tasks[:6]
        ],
        "incoming_user_input": {
            "modality": unit.modality,
            "text": unit.merged_text[:600],
            "attachment_count": len(unit.attachments),
        },
    }
    messages.append({"role": "user", "content": json.dumps(live_turn, ensure_ascii=False)})
    return messages


class CascadedStreamingTalkEngine:
    """Default TalkEnginePort: Tier-0 fast path -> Unified Single-Pass Streaming -> Safe Fallback."""

    def __init__(
        self,
        arbitrator: ParallelArbitrator,
        side_responder: SideResponder | None = None,
        *,
        unified_stream_call: UnifiedStreamCallable | None = None,
        recall_registry: TalkRecallRegistry | None = None,
        unified_timeout_s: float = 25.0,
        header_timeout_s: float = 2.5,
    ) -> None:
        self.arbitrator = arbitrator
        self.side_responder = side_responder
        self._unified_stream_call = unified_stream_call
        self.recall_registry = (
            recall_registry
            if recall_registry is not None
            else (side_responder.recall_registry if side_responder is not None else TalkRecallRegistry())
        )
        self._unified_timeout_s = max(0.5, float(unified_timeout_s))
        self._header_timeout_s = min(self._unified_timeout_s, max(0.2, float(header_timeout_s)))

    async def process_unit(
        self,
        *,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        side_history: Sequence[Mapping[str, Any]],
        ongoing_work: Mapping[str, Any],
        prefix_snapshot: TalkPrefixSnapshot,
        voice_mode: bool,
        on_decision_settled: DecisionSettledCallback,
        on_side_delta: SideDeltaCallback | None = None,
        on_side_reset: Callable[[], Awaitable[None] | None] | None = None,
    ) -> TalkTurnResult:
        # 1. Deterministic <5ms Tier-0 fast path (UI actions, acoustic self-echo, empty input).
        #    When any semantic LLM is configured, ZERO natural-language keyword matching runs.
        allow_offline = not self.arbitrator.has_semantic_classifier and self._unified_stream_call is None
        tier0 = self.arbitrator.classify_tier0(unit, context, allow_offline_rules=allow_offline)
        if tier0 is not None:
            guarded = apply_safety_guards(unit, context, tier0)
            await on_decision_settled(guarded)
            return TalkTurnResult(decision=guarded, single_pass=False)

        # 2. Single-pass streaming Talk-Arbiter (1 LLM roundtrip for decision + SIDE_REPLY stream).
        if self._unified_stream_call is not None:
            unified = await self._run_unified_pass(
                unit=unit,
                context=context,
                context_snapshot=context_snapshot,
                side_history=side_history,
                ongoing_work=ongoing_work,
                prefix_snapshot=prefix_snapshot,
                voice_mode=voice_mode,
                on_decision_settled=on_decision_settled,
                on_side_delta=on_side_delta,
                on_side_reset=on_side_reset,
            )
            if unified is not None:
                return unified
            # Unified Talk-Arbiter already failed or timed out on the configured fast model;
            # fall back directly to deterministic heuristics instead of stacking a second
            # Tier-1 LLM timeout on the exact same model.
            decision = apply_safety_guards(unit, context, self.arbitrator.classify_heuristic(unit, context))
            await on_decision_settled(decision)
            return TalkTurnResult(decision=decision, single_pass=False)

        # 3. Fallback to classic ParallelArbitrator (+ SideResponder handled by coordinator).
        decision = await self.arbitrator.arbitrate(unit, context)
        await on_decision_settled(decision)
        return TalkTurnResult(decision=decision, single_pass=False)

    async def _run_unified_pass(
        self,
        *,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        side_history: Sequence[Mapping[str, Any]],
        ongoing_work: Mapping[str, Any],
        prefix_snapshot: TalkPrefixSnapshot,
        voice_mode: bool,
        on_decision_settled: DecisionSettledCallback,
        on_side_delta: SideDeltaCallback | None,
        on_side_reset: Callable[[], Awaitable[None] | None] | None,
    ) -> TalkTurnResult | None:
        messages = build_unified_talk_arbiter_prompt(
            unit=unit,
            context=context,
            context_snapshot=context_snapshot,
            side_history=side_history,
            ongoing_work=ongoing_work,
            prefix_snapshot=prefix_snapshot,
            available_recall_tools=self.recall_registry.available_tools(),
            voice_mode=voice_mode,
        )
        settled_decision, recall_directive, body_text = await self._execute_unified_stream(
            messages=messages,
            unit=unit,
            context=context,
            on_decision_settled=on_decision_settled,
            on_side_delta=on_side_delta,
            on_side_reset=on_side_reset,
        )
        if settled_decision is None:
            return None
        return await self._finalize_unified_result(
            decision=settled_decision,
            body_text=body_text,
            recall_directive=recall_directive,
            unit=unit,
            context=context,
            context_snapshot=context_snapshot,
            side_history=side_history,
            ongoing_work=ongoing_work,
            prefix_snapshot=prefix_snapshot,
            voice_mode=voice_mode,
            on_side_delta=on_side_delta,
            on_side_reset=on_side_reset,
        )

    async def _execute_unified_stream(
        self,
        *,
        messages: list[dict[str, str]],
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        on_decision_settled: DecisionSettledCallback,
        on_side_delta: SideDeltaCallback | None,
        on_side_reset: Callable[[], Awaitable[None] | None] | None,
    ) -> tuple[ArbitrationDecision | None, tuple[str, str] | None, str]:
        parser = UnifiedStreamParser()
        settled_decision: ArbitrationDecision | None = None
        recall_directive: tuple[str, str] | None = None
        settled_called = False
        header_done = asyncio.Event()

        async def _settle(header: dict[str, Any]) -> None:
            nonlocal settled_decision, recall_directive, settled_called
            if settled_called:
                return
            coerced = coerce_tier1_decision(header)
            if coerced is None:
                parser._failed = True
                header_done.set()
                return
            guarded = apply_safety_guards(unit, context, coerced)
            settled_decision = guarded
            if guarded.decision == SteeringDecision.SIDE_REPLY:
                recall_directive = _parse_recall_directive(header)
            settled_called = True
            header_done.set()
            await on_decision_settled(guarded)

        async def _emit_body_if_side(body: str) -> None:
            if (
                body
                and settled_decision is not None
                and settled_decision.decision == SteeringDecision.SIDE_REPLY
                and recall_directive is None
                and callable(on_side_delta)
            ):
                maybe = on_side_delta(body)
                if asyncio.iscoroutine(maybe):
                    await maybe

        async def _on_delta(chunk: str) -> None:
            header, body = parser.feed(chunk)
            if header is not None:
                await _settle(header)
            elif parser.failed:
                header_done.set()
            await _emit_body_if_side(body)

        async def _on_reset() -> None:
            if settled_called:
                return
            parser.reset()
            if callable(on_side_reset):
                maybe = on_side_reset()
                if asyncio.iscoroutine(maybe):
                    await maybe

        try:
            raw = await self._await_unified_stream(
                messages,
                header_done=header_done,
                on_delta=_on_delta,
                on_reset=_on_reset,
            )
            if not settled_called:
                header, body = (parser.feed(raw) if raw and not parser.header_ready and not parser.failed else (None, ""))
                if header is None:
                    header, more = parser.finalize()
                    body = body + more
                if header is not None:
                    await _settle(header)
                    await _emit_body_if_side(body)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Unified streaming Talk-Arbiter failed; falling back", exc_info=True)
            if not settled_called:
                return None, None, ""
        return settled_decision, recall_directive, parser.body_text

    async def _await_unified_stream(
        self,
        messages: list[dict[str, str]],
        *,
        header_done: asyncio.Event,
        on_delta: SideDeltaCallback,
        on_reset: Callable[[], Awaitable[None] | None],
    ) -> str:
        """Enforce fast header_timeout_s for Line-1 JSON and full unified_timeout_s for streamed body."""
        stream_task = asyncio.create_task(self._call_unified_stream(messages, on_delta=on_delta, on_reset=on_reset))
        header_waiter = asyncio.create_task(header_done.wait())
        try:
            done, _ = await asyncio.wait(
                (stream_task, header_waiter),
                timeout=self._header_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                stream_task.cancel()
                await asyncio.gather(stream_task, return_exceptions=True)
                raise TimeoutError("Unified Talk-Arbiter header timed out")
            if stream_task in done:
                return stream_task.result()
            return await asyncio.wait_for(stream_task, timeout=self._unified_timeout_s)
        finally:
            if not header_waiter.done():
                header_waiter.cancel()
                await asyncio.gather(header_waiter, return_exceptions=True)
            if not stream_task.done():
                stream_task.cancel()
                await asyncio.gather(stream_task, return_exceptions=True)

    async def _call_unified_stream(
        self,
        messages: list[dict[str, str]],
        *,
        on_delta: SideDeltaCallback,
        on_reset: Callable[[], Awaitable[None] | None],
    ) -> str:
        assert self._unified_stream_call is not None
        try:
            return str(await self._unified_stream_call(messages, on_delta=on_delta, on_reset=on_reset) or "")
        except TypeError:
            try:
                return str(await self._unified_stream_call(messages, on_delta=on_delta) or "")
            except TypeError:
                return str(await self._unified_stream_call(messages) or "")

    async def _finalize_unified_result(
        self,
        *,
        decision: ArbitrationDecision,
        body_text: str,
        recall_directive: tuple[str, str] | None,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        context_snapshot: Mapping[str, Any],
        side_history: Sequence[Mapping[str, Any]],
        ongoing_work: Mapping[str, Any],
        prefix_snapshot: TalkPrefixSnapshot,
        voice_mode: bool,
        on_side_delta: SideDeltaCallback | None,
        on_side_reset: Callable[[], Awaitable[None] | None] | None,
    ) -> TalkTurnResult:
        if decision.decision == SteeringDecision.SIDE_REPLY:
            if recall_directive is not None:
                tool_name, query = recall_directive
                recalled = await self.recall_registry.execute(
                    tool_name,
                    query or unit.merged_text,
                    session_id=unit.session_id,
                )
                if self.side_responder is not None:
                    reply = await self.side_responder.respond(
                        question=unit.merged_text,
                        context_snapshot=context_snapshot,
                        active_tasks=list(context.active_tasks),
                        pending_question=context.pending_question,
                        side_history=side_history,
                        ongoing_work=ongoing_work,
                        prefix_snapshot=prefix_snapshot,
                        recall_result=recalled,
                        session_id=unit.session_id,
                        on_delta=on_side_delta,
                        on_reset=on_side_reset,
                        voice_mode=voice_mode,
                    )
                    return TalkTurnResult(
                        decision=decision,
                        side_reply_text=reply,
                        side_reply_handled=True,
                        single_pass=False,
                        recall_result=recalled,
                    )
            if body_text:
                return TalkTurnResult(
                    decision=decision,
                    side_reply_text=body_text,
                    side_reply_handled=True,
                    single_pass=True,
                )
            return TalkTurnResult(decision=decision, side_reply_handled=False, single_pass=False)

        if body_text and not decision.brief_ack and decision.decision in {
            SteeringDecision.AMEND_TASK,
            SteeringDecision.COALESCED_FOLLOWUP,
            SteeringDecision.PREEMPT_PIVOT,
        }:
            decision = ArbitrationDecision(
                decision=decision.decision,
                interrupt_main_turn=decision.interrupt_main_turn,
                target_task_ids=decision.target_task_ids,
                cancel_target_tasks=decision.cancel_target_tasks,
                keep_pending_question=decision.keep_pending_question,
                confidence=decision.confidence,
                brief_ack=body_text[:160],
                reason_code=decision.reason_code,
                tier=decision.tier,
            )
        return TalkTurnResult(decision=decision, single_pass=True)


__all__ = [
    "CascadedStreamingTalkEngine",
    "DecisionSettledCallback",
    "TalkEnginePort",
    "TalkTurnResult",
    "UnifiedStreamCallable",
    "UnifiedStreamParser",
    "build_unified_talk_arbiter_prompt",
]
