"""Parallel semantic arbitrator (Tier-0 deterministic + Tier-1 fast model) with safety guards."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import json
import logging
import re
from typing import Any

from cyrene.localization import localized

from .models import (
    ArbitrationDecision,
    ArbitrationUnit,
    SteeringDecision,
    TaskLedgerEntry,
)

logger = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[\s，,。\.！!？?、；;：:…~\-—]+")

_BACKCHANNEL_PHRASES = frozenset({
    "嗯",
    "嗯嗯",
    "嗯好",
    "嗯好的",
    "哦",
    "噢",
    "好",
    "好的",
    "好滴",
    "好哒",
    "行",
    "可以",
    "收到",
    "了解",
    "知道了",
    "明白",
    "继续",
    "继续吧",
    "你继续",
    "没问题",
    "谢谢",
    "ok",
    "okay",
    "got it",
    "sounds good",
    "sure",
    "continue",
    "go ahead",
    "thanks",
    "thank you",
    "uh huh",
    "yeah",
    "yep",
    "alright",
})

_HARD_STOP_PHRASES = frozenset({
    "停",
    "停下",
    "停一下",
    "停止",
    "算了",
    "取消",
    "全部取消",
    "全停",
    "别做了",
    "不用做了",
    "中止",
    "stop",
    "cancel",
    "abort",
    "stop all",
    "cancel all",
})

_STOP_CUES = (
    "停下",
    "停一下",
    "停止",
    "别查了",
    "不用查了",
    "别看了",
    "不用看了",
    "别做了",
    "不用做了",
    "别说了",
    "不用说了",
    "全部取消",
    "取消吧",
    "全停",
    "stop it",
    "stop now",
    "cancel it",
    "abort",
)

_PIVOT_CUES = (
    "别查",
    "不用查",
    "不要查",
    "别改",
    "不要改",
    "不用改",
    "改查",
    "改成",
    "换成",
    "换用",
    "别做",
    "不要做",
    "重新来",
    "不对",
    "错了",
    "instead",
    "change to",
    "switch to",
    "don't",
    "do not",
    "never mind",
)

_SIDE_QUERY_CUES = (
    "顺便问",
    "顺便查一下我",
    "顺便看看我",
    "有什么日程",
    "有什么会",
    "几点开会",
    "什么意思",
    "安全吗",
    "有哪些文件",
    "影响哪些",
    "by the way",
    "quick question",
    "what does",
    "is it safe",
)

_AMEND_CUES = (
    "顺便把",
    "顺便也",
    "补充一下",
    "记得加上",
    "另外加上",
    "也加上",
    "导成",
    "导出成",
    "also include",
    "also export",
    "add a note",
)

_TALK_WHILE_WORKING_CUES = (
    "一边",
    "边查边",
    "边搜边",
    "边干活边",
    "聊一聊",
    "聊会儿",
    "聊聊",
    "先聊",
    "陪我聊",
    "聊别的",
    "先不聊这个",
    "不用查资料",
    "不需要查资料",
    "不用调用工具",
    "不需要工具",
    "不需要调用工具",
    "chat while",
    "talk while",
    "let's talk",
    "let's chat",
    "while you search",
    "while you work",
)

_CHAT_NO_TOOL_QUALIFIERS = (
    "不用查资料",
    "不需要查资料",
    "不要查资料",
    "不用搜资料",
    "不需要搜资料",
    "不用调用工具",
    "不需要调用工具",
    "不要调用工具",
    "不用工具",
    "不需要工具",
)


def _strip_chat_qualifiers(lowered: str) -> str:
    cleaned = lowered
    for qualifier in _CHAT_NO_TOOL_QUALIFIERS:
        cleaned = cleaned.replace(qualifier, "")
    return cleaned

PREEMPT_CONFIDENCE_THRESHOLD = 0.75


@dataclass(frozen=True, slots=True)
class ArbitrationContext:
    """Bounded read-only snapshot provided to ParallelArbitrator (<700 tokens)."""

    session_status: str  # idle | running | awaiting_user
    active_utterance_tail: str = ""
    active_utterance_spoken: str = ""
    assistant_speaking_audio: bool = False
    speech_stopped_on_barge_in: bool = False
    pending_question: Mapping[str, Any] | None = None
    pending_tool_summary: str = ""
    active_tasks: tuple[TaskLedgerEntry, ...] = ()
    active_context_id: str = ""
    main_doing_work: bool = False
    active_tools: tuple[str, ...] = ()
    current_work_request: str = ""
    side_conversation_active: bool = False


Tier1Classifier = Callable[
    [ArbitrationUnit, ArbitrationContext],
    Awaitable[ArbitrationDecision | Mapping[str, Any] | None],
]


def _normalize(text: str) -> str:
    return _PUNCT_RE.sub(" ", str(text or "").strip().lower()).strip()


def _is_voice_self_echo(spoken_input: str, active_spoken: str) -> bool:
    """Detect likely acoustic echo of the assistant's own active speech."""
    candidate = _normalize(spoken_input).replace(" ", "")
    reference = _normalize(active_spoken[-160:]).replace(" ", "")
    if len(candidate) < 4 or len(reference) < 4:
        return False
    if candidate in reference:
        return True
    overlap = sum(1 for ch in candidate if ch in reference)
    return (overlap / len(candidate)) >= 0.78 and len(candidate) <= len(reference) + 4


def _is_permission_question(pending: Mapping[str, Any] | None) -> bool:
    if not isinstance(pending, Mapping) or not pending:
        return False
    kind = str(pending.get("kind") or "clarification").strip().lower()
    return kind != "clarification"


def _has_pending_permission(context: ArbitrationContext) -> bool:
    return _is_permission_question(context.pending_question) or any(
        task.status == "waiting_permission" for task in context.active_tasks
    )


def _match_target_tasks(text: str, active_tasks: tuple[TaskLedgerEntry, ...], active_context_id: str) -> tuple[str, ...]:
    if not active_tasks:
        return ()
    lowered = text.lower()
    explicit = [
        task.task_id
        for task in active_tasks
        if task.title and any(token in lowered for token in re.split(r"[\s,，。]+", task.title.lower()) if len(token) >= 2)
    ]
    if explicit:
        return tuple(explicit)
    same_ctx = [task.task_id for task in active_tasks if active_context_id and task.origin_context_id == active_context_id]
    if same_ctx:
        return tuple(same_ctx)
    if len(active_tasks) == 1:
        return (active_tasks[0].task_id,)
    return (active_tasks[0].task_id,)


def coerce_tier1_decision(raw: ArbitrationDecision | Mapping[str, Any] | None) -> ArbitrationDecision | None:
    if isinstance(raw, ArbitrationDecision):
        return raw
    if not isinstance(raw, Mapping):
        return None
    raw_name = str(raw.get("decision") or "").strip().upper()
    try:
        decision = SteeringDecision(raw_name)
    except ValueError:
        return None
    raw_targets = raw.get("target_task_ids")
    targets = tuple(str(item).strip() for item in raw_targets if str(item).strip()) if isinstance(raw_targets, (list, tuple)) else ()
    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.85))))
    except (TypeError, ValueError):
        confidence = 0.85
    return ArbitrationDecision(
        decision=decision,
        interrupt_main_turn=bool(raw.get("interrupt_main_turn", decision in {SteeringDecision.PREEMPT_PIVOT, SteeringDecision.PREEMPT_STOP})),
        target_task_ids=targets,
        cancel_target_tasks=bool(raw.get("cancel_target_tasks", decision in {SteeringDecision.PREEMPT_PIVOT, SteeringDecision.PREEMPT_STOP})),
        keep_pending_question=bool(raw.get("keep_pending_question", decision != SteeringDecision.ANSWER_PENDING)),
        confidence=confidence,
        brief_ack=str(raw.get("brief_ack") or "").strip()[:160],
        reason_code=str(raw.get("reason_code") or "tier1_classified"),
        tier="tier1",
    )


_coerce_tier1_decision = coerce_tier1_decision


def apply_safety_guards(
    unit: ArbitrationUnit,
    context: ArbitrationContext,
    result: ArbitrationDecision,
) -> ArbitrationDecision:
    """Enforce hard security and confidence invariants regardless of classifier output."""
    # INV-6: Never allow free-text or voice transcripts to approve R2/R3 permissions.
    if (
        result.decision == SteeringDecision.ANSWER_PENDING
        and _has_pending_permission(context)
        and unit.modality != "ui_action"
    ):
        return ArbitrationDecision(
            decision=SteeringDecision.IGNORE,
            interrupt_main_turn=False,
            keep_pending_question=True,
            confidence=1.0,
            brief_ack=localized(
                "This action requires explicit permission confirmation on the approval card.",
                "该操作涉及权限确认，请在界面审批卡片上点击确认或拒绝。",
            ),
            reason_code="implicit_permission_blocked",
            tier=result.tier,
        )

    # Never strand the user in dead silence after their voice already stopped TTS playback:
    # if the assistant is idle & silent after barge-in, a real spoken utterance (e.g. "继续说")
    # must reach the assistant (and appear in chat history) rather than being silently ignored.
    if (
        result.decision == SteeringDecision.IGNORE
        and result.reason_code not in {"empty_input", "implicit_permission_blocked"}
        and unit.modality == "voice_transcript"
        and context.speech_stopped_on_barge_in
        and context.session_status == "idle"
        and bool(unit.merged_text.strip())
    ):
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_PIVOT,
            interrupt_main_turn=False,
            target_task_ids=(),
            cancel_target_tasks=False,
            keep_pending_question=False,
            confidence=0.9,
            brief_ack="",
            reason_code="resume_after_barge_in",
            tier=result.tier,
        )

    # Low-confidence preemption downgrades to non-destructive boundary follow-up.
    if (
        result.decision in {SteeringDecision.PREEMPT_PIVOT, SteeringDecision.PREEMPT_STOP}
        and result.confidence < PREEMPT_CONFIDENCE_THRESHOLD
        and unit.modality != "ui_action"
    ):
        if unit.modality == "voice_transcript" and (
            context.session_status == "running" or context.assistant_speaking_audio
        ):
            return ArbitrationDecision(
                decision=SteeringDecision.PREEMPT_PIVOT,
                interrupt_main_turn=True,
                target_task_ids=(),
                cancel_target_tasks=False,
                keep_pending_question=False,
                confidence=0.88,
                brief_ack=localized(
                    "Got it, switching right now.",
                    "明白，马上为你处理。",
                ),
                reason_code="voice_barge_in_pivot",
                tier="fallback",
            )

        return ArbitrationDecision(
            decision=SteeringDecision.COALESCED_FOLLOWUP,
            interrupt_main_turn=False,
            target_task_ids=result.target_task_ids,
            cancel_target_tasks=False,
            keep_pending_question=True,
            confidence=result.confidence,
            brief_ack=localized(
                "Noted — I will follow up right after the current step finishes.",
                "收到，等当前这一步完成后立刻按你的补充衔接。",
            ),
            reason_code="low_confidence_downgrade",
            tier="fallback",
        )
    return result


_apply_safety_guards = apply_safety_guards


def _classify_tier0_ui_action(unit: ArbitrationUnit, context: ArbitrationContext) -> ArbitrationDecision | None:
    action = str(unit.action or "").strip().lower()
    if action in {"approve", "deny", "answer"}:
        return ArbitrationDecision(
            decision=SteeringDecision.ANSWER_PENDING,
            interrupt_main_turn=False,
            keep_pending_question=False,
            confidence=1.0,
            reason_code=f"ui_action_{action}",
            tier="tier0",
        )
    if action in {"stop_task", "stop_all"}:
        targets = (
            tuple(task.task_id for task in context.active_tasks)
            if action == "stop_all"
            else ((unit.target_id,) if unit.target_id else tuple(task.task_id for task in context.active_tasks))
        )
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_STOP,
            interrupt_main_turn=action == "stop_all",
            target_task_ids=targets,
            cancel_target_tasks=True,
            keep_pending_question=False,
            confidence=1.0,
            brief_ack=localized("Stopped the selected task.", "已停止对应任务。"),
            reason_code=f"ui_action_{action}",
            tier="tier0",
        )
    return None


def _classify_tier0_offline_rules(
    unit: ArbitrationUnit,
    context: ArbitrationContext,
    normalized: str,
    compact: str,
) -> ArbitrationDecision | None:
    """Rule-based Tier-0 classification used only when no Tier-1 semantic LLM is configured."""
    if normalized in _BACKCHANNEL_PHRASES or compact in _BACKCHANNEL_PHRASES:
        if _has_pending_permission(context):
            return ArbitrationDecision(
                decision=SteeringDecision.IGNORE,
                interrupt_main_turn=False,
                keep_pending_question=True,
                confidence=1.0,
                brief_ack=localized(
                    "Permissions cannot be approved via short replies; please click the approval card.",
                    "权限确认无法通过口头/简短回复自动放行，请点击审批卡片确认。",
                ),
                reason_code="implicit_permission_blocked",
                tier="tier0",
            )
        return ArbitrationDecision(
            decision=SteeringDecision.IGNORE,
            interrupt_main_turn=False,
            keep_pending_question=True,
            confidence=0.99,
            reason_code="backchannel",
            tier="tier0",
        )

    if normalized in _HARD_STOP_PHRASES or compact in _HARD_STOP_PHRASES:
        targets = tuple(task.task_id for task in context.active_tasks) if (
            "全" in compact or "all" in normalized or len(context.active_tasks) == 1
        ) else _match_target_tasks(unit.merged_text, context.active_tasks, context.active_context_id)
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_STOP,
            interrupt_main_turn=True,
            target_task_ids=targets,
            cancel_target_tasks=bool(targets),
            keep_pending_question=False,
            confidence=0.98,
            brief_ack=localized("Understood, stopping the current operation now.", "明白，立刻停止当前操作。"),
            reason_code="explicit_hard_stop",
            tier="tier0",
        )

    pivot_probe = _strip_chat_qualifiers(unit.merged_text.strip().lower())
    if any(cue in pivot_probe for cue in _PIVOT_CUES):
        targets = _match_target_tasks(unit.merged_text, context.active_tasks, context.active_context_id)
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_PIVOT,
            interrupt_main_turn=context.session_status == "running",
            target_task_ids=targets,
            cancel_target_tasks=bool(targets),
            keep_pending_question=False,
            confidence=0.92,
            brief_ack=localized("Understood, pivoting to your new instruction now.", "明白，马上按你的新要求改道。"),
            reason_code="explicit_pivot",
            tier="tier0",
        )
    if any(cue in pivot_probe for cue in _STOP_CUES):
        targets = tuple(task.task_id for task in context.active_tasks) if (
            "全" in compact or "all" in normalized or len(context.active_tasks) == 1
        ) else _match_target_tasks(unit.merged_text, context.active_tasks, context.active_context_id)
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_STOP,
            interrupt_main_turn=True,
            target_task_ids=targets,
            cancel_target_tasks=bool(targets),
            keep_pending_question=False,
            confidence=0.94,
            brief_ack=localized("Understood, stopping the current operation now.", "明白，立刻停止当前操作。"),
            reason_code="explicit_stop_cue",
            tier="tier0",
        )
    return None


class ParallelArbitrator:
    """Two-tier non-blocking arbitrator for optimistic pseudo-full-duplex steering."""

    def __init__(
        self,
        *,
        tier1_classifier: Tier1Classifier | None = None,
        tier1_timeout_s: float = 4.0,
    ) -> None:
        self._tier1 = tier1_classifier
        self._tier1_timeout_s = max(0.05, float(tier1_timeout_s))

    @property
    def has_semantic_classifier(self) -> bool:
        return self._tier1 is not None

    def classify_tier0(
        self,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
        *,
        allow_offline_rules: bool | None = None,
    ) -> ArbitrationDecision | None:
        """Deterministic <5ms fast path for UI actions, acoustic self-echo, and empty inputs."""
        if unit.modality == "ui_action":
            return _classify_tier0_ui_action(unit, context)

        if unit.modality == "voice_transcript" and context.active_utterance_spoken:
            if _is_voice_self_echo(unit.merged_text, context.active_utterance_spoken):
                return ArbitrationDecision(
                    decision=SteeringDecision.IGNORE_ECHO,
                    interrupt_main_turn=False,
                    keep_pending_question=True,
                    confidence=0.98,
                    reason_code="voice_self_echo",
                    tier="tier0",
                )

        normalized = _normalize(unit.merged_text)
        compact = normalized.replace(" ", "")
        if not compact and not unit.attachments:
            return ArbitrationDecision(
                decision=SteeringDecision.IGNORE,
                interrupt_main_turn=False,
                keep_pending_question=True,
                confidence=1.0,
                reason_code="empty_input",
                tier="tier0",
            )

        # Whenever a semantic LLM is configured (Tier-1 or Unified Talk-Arbiter), delegate
        # ALL natural-language intent classification to the LLM with zero keyword matching.
        use_offline = (self._tier1 is None) if allow_offline_rules is None else bool(allow_offline_rules)
        if not use_offline:
            return None

        return _classify_tier0_offline_rules(unit, context, normalized, compact)

    def classify_heuristic(
        self,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
    ) -> ArbitrationDecision:
        """Deterministic rule fallback when Tier-1 LLM is unconfigured or times out."""
        text = unit.merged_text.strip()
        lowered = text.lower()
        normalized = _normalize(text)
        compact = normalized.replace(" ", "")

        if normalized in _BACKCHANNEL_PHRASES or compact in _BACKCHANNEL_PHRASES:
            if _has_pending_permission(context):
                return ArbitrationDecision(
                    decision=SteeringDecision.IGNORE,
                    interrupt_main_turn=False,
                    keep_pending_question=True,
                    confidence=1.0,
                    brief_ack=localized(
                        "Permissions cannot be approved via short replies; please click the approval card.",
                        "权限确认无法通过口头/简短回复自动放行，请点击审批卡片确认。",
                    ),
                    reason_code="implicit_permission_blocked",
                    tier="fallback",
                )
            return ArbitrationDecision(
                decision=SteeringDecision.IGNORE,
                interrupt_main_turn=False,
                keep_pending_question=True,
                confidence=0.95,
                reason_code="heuristic_backchannel",
                tier="fallback",
            )

        pivot_probe = _strip_chat_qualifiers(lowered)
        if any(cue in pivot_probe for cue in _PIVOT_CUES):
            targets = _match_target_tasks(text, context.active_tasks, context.active_context_id)
            return ArbitrationDecision(
                decision=SteeringDecision.PREEMPT_PIVOT,
                interrupt_main_turn=context.session_status == "running",
                target_task_ids=targets,
                cancel_target_tasks=bool(targets),
                keep_pending_question=False,
                confidence=0.9,
                brief_ack=localized(
                    "Understood, pivoting to your new instruction now.",
                    "明白，马上按你的新要求改道。",
                ),
                reason_code="heuristic_pivot",
                tier="fallback",
            )

        if normalized in _HARD_STOP_PHRASES or compact in _HARD_STOP_PHRASES or any(cue in pivot_probe for cue in _STOP_CUES):
            mute_only = any(cue in lowered for cue in ("别说了", "不用说了", "闭嘴", "安静"))
            targets = () if mute_only else (
                tuple(task.task_id for task in context.active_tasks)
                if ("全" in compact or "all" in normalized or len(context.active_tasks) == 1)
                else _match_target_tasks(text, context.active_tasks, context.active_context_id)
            )
            return ArbitrationDecision(
                decision=SteeringDecision.PREEMPT_STOP,
                interrupt_main_turn=not mute_only,
                target_task_ids=targets,
                cancel_target_tasks=bool(targets) and not mute_only,
                keep_pending_question=mute_only,
                confidence=0.92,
                brief_ack="",
                reason_code="mute_speech_keep_working" if mute_only else "heuristic_stop",
                tier="fallback",
            )

        if any(cue in lowered for cue in _AMEND_CUES):
            if context.active_tasks and context.session_status != "running":
                targets = _match_target_tasks(text, context.active_tasks, context.active_context_id)
                return ArbitrationDecision(
                    decision=SteeringDecision.AMEND_TASK,
                    interrupt_main_turn=False,
                    target_task_ids=targets,
                    cancel_target_tasks=False,
                    keep_pending_question=True,
                    confidence=0.86,
                    brief_ack=localized(
                        "Got it, synced this update to the background task.",
                        "好的，已将这条补充要求同步给后台任务。",
                    ),
                    reason_code="heuristic_amend_task",
                    tier="fallback",
                )
            if context.session_status == "running":
                return ArbitrationDecision(
                    decision=SteeringDecision.COALESCED_FOLLOWUP,
                    interrupt_main_turn=False,
                    keep_pending_question=True,
                    confidence=0.85,
                    brief_ack=localized(
                        "Noted, I will include this right after the current step.",
                        "收到，当前这一步完成后立刻把这条补上。",
                    ),
                    reason_code="heuristic_work_amend_followup",
                    tier="fallback",
                )

        # Keep talking and working separated even when the main assistant is doing direct
        # tool work (without task_start) or already chatting on the parallel talk channel.
        wants_parallel_talk = any(cue in lowered for cue in _TALK_WHILE_WORKING_CUES)
        if context.session_status == "running" and (
            context.main_doing_work or context.side_conversation_active or wants_parallel_talk
        ):
            return ArbitrationDecision(
                decision=SteeringDecision.SIDE_REPLY,
                interrupt_main_turn=False,
                cancel_target_tasks=False,
                keep_pending_question=True,
                confidence=0.88,
                brief_ack="",
                reason_code="heuristic_parallel_talk",
                tier="fallback",
            )

        is_question = text.endswith(("?", "？")) or any(cue in lowered for cue in _SIDE_QUERY_CUES)
        if is_question and (
            context.session_status in {"running", "awaiting_user"} or bool(context.active_tasks)
        ):
            return ArbitrationDecision(
                decision=SteeringDecision.SIDE_REPLY,
                interrupt_main_turn=False,
                keep_pending_question=True,
                confidence=0.88,
                brief_ack="",
                reason_code="heuristic_side_query",
                tier="fallback",
            )

        if context.session_status == "awaiting_user" and context.pending_question:
            if _is_permission_question(context.pending_question):
                return ArbitrationDecision(
                    decision=SteeringDecision.IGNORE,
                    interrupt_main_turn=False,
                    keep_pending_question=True,
                    confidence=0.95,
                    brief_ack=localized(
                        "Please click the approval card directly to allow or deny this operation.",
                        "请直接点击界面上的权限确认卡片决定是否允许该操作。",
                    ),
                    reason_code="implicit_permission_blocked",
                    tier="fallback",
                )
            return ArbitrationDecision(
                decision=SteeringDecision.ANSWER_PENDING,
                interrupt_main_turn=False,
                keep_pending_question=False,
                confidence=0.9,
                reason_code="heuristic_clarification_answer",
                tier="fallback",
            )

        if unit.modality == "voice_transcript" and (
            context.session_status == "running" or context.assistant_speaking_audio
        ):
            return ArbitrationDecision(
                decision=SteeringDecision.PREEMPT_PIVOT,
                interrupt_main_turn=True,
                target_task_ids=(),
                cancel_target_tasks=False,
                keep_pending_question=False,
                confidence=0.88,
                brief_ack=localized(
                    "Got it, switching right now.",
                    "明白，马上为你处理。",
                ),
                reason_code="voice_barge_in_pivot",
                tier="fallback",
            )

        return ArbitrationDecision(
            decision=SteeringDecision.COALESCED_FOLLOWUP,
            interrupt_main_turn=False,
            keep_pending_question=True,
            confidence=0.8,
            brief_ack=localized(
                "Noted, I will handle this right after the current step finishes.",
                "收到，当前这一步完成后立刻衔接处理。",
            ),
            reason_code="heuristic_boundary_followup",
            tier="fallback",
        )

    async def arbitrate(
        self,
        unit: ArbitrationUnit,
        context: ArbitrationContext,
    ) -> ArbitrationDecision:
        """Run Tier-0 fast path, falling back to Tier-1 fast LLM then deterministic rules."""
        tier0 = self.classify_tier0(unit, context)
        if tier0 is not None:
            return _apply_safety_guards(unit, context, tier0)

        if self._tier1 is not None:
            try:
                raw = await asyncio.wait_for(
                    self._tier1(unit, context),
                    timeout=self._tier1_timeout_s,
                )
                coerced = _coerce_tier1_decision(raw)
                if coerced is not None:
                    return _apply_safety_guards(unit, context, coerced)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Duplex Tier-1 arbitrator failed or timed out; falling back", exc_info=True)

        heuristic = self.classify_heuristic(unit, context)
        return _apply_safety_guards(unit, context, heuristic)


def build_tier1_arbitration_prompt(unit: ArbitrationUnit, context: ArbitrationContext) -> list[dict[str, str]]:
    """Build a compact (<700 tokens) prompt for a fast low-reasoning Tier-1 arbitrator LLM."""
    tasks_summary = [
        {
            "task_id": t.task_id,
            "title": t.title[:60],
            "status": t.status,
            "milestone": t.last_milestone[:100],
            "origin_context_id": t.origin_context_id,
        }
        for t in context.active_tasks[:8]
    ]
    pending = None
    if isinstance(context.pending_question, Mapping) and context.pending_question:
        pending = {
            "id": str(context.pending_question.get("id") or ""),
            "kind": str(context.pending_question.get("kind") or "clarification"),
            "text": str(context.pending_question.get("text") or "")[:200],
        }
    snapshot = {
        "session_status": context.session_status,
        "main_doing_work": bool(context.main_doing_work),
        "active_tools": list(context.active_tools[:6]),
        "current_work_request": context.current_work_request[:200],
        "side_conversation_active": bool(context.side_conversation_active),
        "assistant_speaking_audio": bool(context.assistant_speaking_audio),
        "speech_stopped_on_barge_in": bool(context.speech_stopped_on_barge_in),
        "active_context_id": context.active_context_id,
        "main_output_tail": (context.active_utterance_tail or context.active_utterance_spoken)[-300:],
        "pending_tool": context.pending_tool_summary[:160],
        "pending_question": pending,
        "active_tasks": tasks_summary,
        "incoming_user_input": {
            "modality": unit.modality,
            "text": unit.merged_text[:600],
            "attachment_count": len(unit.attachments),
        },
    }
    system = (
        "You are a fast real-time semantic steering arbitrator for a full-duplex personal AI assistant. "
        "Decide how to handle an incoming user message while the assistant is generating, executing tools "
        "(main_doing_work=true), speaking audio aloud (assistant_speaking_audio=true), or running background tasks. "
        "Output ONLY one compact valid JSON object with keys: "
        "decision (IGNORE | COALESCED_FOLLOWUP | AMEND_TASK | SIDE_REPLY | ANSWER_PENDING | PREEMPT_PIVOT | PREEMPT_STOP), "
        "interrupt_main_turn (bool), target_task_ids (list[str]), cancel_target_tasks (bool), "
        "keep_pending_question (bool), confidence (0..1 float), brief_ack (str), reason_code (str). "
        "Semantic rules: "
        "1) PREEMPT_STOP: Covers TWO distinct stop intents — distinguish them carefully by semantic meaning: "
        "(a) Stop speaking / be quiet ONLY (the user tells the assistant to shut up, stop talking, be quiet, or stop reading aloud, "
        "WITHOUT asking to cancel the ongoing work/task/tools): set decision='PREEMPT_STOP', interrupt_main_turn=false, "
        "cancel_target_tasks=false, brief_ack='', reason_code='mute_speech_keep_working'. This immediately silences voice output "
        "while letting the assistant keep working silently. "
        "(b) Cancel / abort the work itself (the user tells the assistant to stop doing/searching/executing the task or cancel background work): "
        "set decision='PREEMPT_STOP', interrupt_main_turn=true, cancel_target_tasks=(true if cancelling background tasks else false), "
        "brief_ack='', reason_code='cancel_work'. "
        "2) SIDE_REPLY (Parallel Talk Channel — separates talking from working): "
        "Use whenever session_status='running' and (main_doing_work=true OR active_tasks is non-empty OR side_conversation_active=true) "
        "and the user wants to chat, talk about another topic, ask a question, or keep conversing while the ongoing work continues "
        "WITHOUT cancelling or replacing that ongoing work (e.g. 'while you search let's chat about Australia travel', "
        "'talk to me while you work', follow-up chat turns, or unrelated questions). "
        "Set decision='SIDE_REPLY', interrupt_main_turn=false, cancel_target_tasks=false, keep_pending_question=true. "
        "Never use SIDE_REPLY when the user is telling the assistant to stop speaking or cancelling the work. "
        "3) PREEMPT_PIVOT: Use ONLY when (a) the user explicitly cancels, replaces, or corrects the ongoing work itself "
        "(e.g. 'don't search X, search Y instead'), OR (b) main_doing_work=false and side_conversation_active=false and the user "
        "interrupts ordinary speech with a new request/topic, OR (c) the user asks to continue/resume after speech_stopped_on_barge_in=true "
        "(when speech_stopped_on_barge_in=true and session_status='idle', returning IGNORE would leave the assistant silent). "
        "4) IGNORE: Use ONLY for meaningless noise or passive acknowledgements while session_status='running' and "
        "speech_stopped_on_barge_in=false. NEVER return IGNORE when the user is asking the assistant to continue talking "
        "while speech_stopped_on_barge_in=true or session_status='idle'. "
        "5) COALESCED_FOLLOWUP / AMEND_TASK: Additive refinements to the ongoing work without cancelling it. "
        "6) ANSWER_PENDING: Direct answer to a clarification pending_question; NEVER choose ANSWER_PENDING if pending_question.kind != 'clarification'."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
    ]
