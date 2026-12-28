"""Parallel conversational Talk Channel (SideResponder) for speaking while main work runs."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
import json
import logging
from typing import Any

from cyrene.localization import localized

from .models import TaskLedgerEntry

logger = logging.getLogger(__name__)

SideModelCallable = Callable[..., Awaitable[str]]
SideDeltaCallback = Callable[[str], Awaitable[None] | None]


class SideResponder:
    """Parallel conversational channel that keeps talking while work runs uninterrupted.

    Works both when the main assistant delegates to background tasks AND when the
    main assistant is executing direct tools (e.g. WebSearch, Read, card.create)
    without creating a background task. Never mutates TaskContexts, never writes
    files, and never rejects pending permission or clarification prompts.
    """

    def __init__(
        self,
        *,
        model_call: SideModelCallable | None = None,
        schedule_reader: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
    ) -> None:
        self._model_call = model_call
        self._schedule_reader = schedule_reader

    async def respond(
        self,
        *,
        question: str,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None = None,
        side_history: Sequence[Mapping[str, Any]] = (),
        ongoing_work: Mapping[str, Any] | None = None,
        on_delta: SideDeltaCallback | None = None,
        on_reset: Callable[[], Awaitable[None] | None] | None = None,
        voice_mode: bool = False,
    ) -> str:
        text = str(question or "").strip()
        if not text:
            return ""
        schedules: list[dict[str, Any]] = []
        if self._schedule_reader is not None and any(
            cue in text.lower() for cue in ("日程", "安排", "会议", "几点", "开会", "schedule", "meeting", "calendar")
        ):
            try:
                schedules = list(await self._schedule_reader())[:8]
            except Exception:
                logger.debug("SideResponder schedule read failed", exc_info=True)

        if self._model_call is not None:
            messages = self._build_prompt(
                question=text,
                context_snapshot=context_snapshot,
                active_tasks=active_tasks,
                pending_question=pending_question,
                schedules=schedules,
                side_history=side_history,
                ongoing_work=ongoing_work,
                voice_mode=voice_mode,
            )
            try:
                if callable(on_delta) or callable(on_reset):
                    try:
                        answer = str(
                            await self._model_call(messages, on_delta=on_delta, on_reset=on_reset) or ""
                        ).strip()
                    except TypeError:
                        try:
                            answer = str(await self._model_call(messages, on_delta=on_delta) or "").strip()
                        except TypeError:
                            answer = str(await self._model_call(messages) or "").strip()
                else:
                    answer = str(await self._model_call(messages) or "").strip()
                if answer:
                    return answer
            except Exception:
                logger.warning("SideResponder model call failed; using deterministic summary", exc_info=True)

        return self._deterministic_fallback(
            question=text,
            context_snapshot=context_snapshot,
            active_tasks=active_tasks,
            pending_question=pending_question,
            schedules=schedules,
            ongoing_work=ongoing_work,
        )

    @staticmethod
    def _build_prompt(
        *,
        question: str,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None,
        schedules: list[dict[str, Any]],
        side_history: Sequence[Mapping[str, Any]] = (),
        ongoing_work: Mapping[str, Any] | None = None,
        voice_mode: bool = False,
    ) -> list[dict[str, str]]:
        recent = [
            {
                "role": item.get("role"),
                "content": str(item.get("content") or "")[:500],
            }
            for item in (context_snapshot.get("recent_messages") or ())[-6:]
            if isinstance(item, Mapping)
        ]
        tasks = [
            {
                "title": t.title,
                "status": t.status,
                "milestone": t.last_milestone,
            }
            for t in active_tasks[:6]
        ]
        work_summary = None
        if isinstance(ongoing_work, Mapping) and ongoing_work:
            work_summary = {
                "request": str(ongoing_work.get("request") or "")[:240],
                "active_tools": list(ongoing_work.get("active_tools") or ())[:6],
                "used_tools": bool(ongoing_work.get("used_tools")),
                "progress_tail": str(ongoing_work.get("output_tail") or "")[-260:],
            }
        context_payload = {
            "recent_conversation": recent,
            "ongoing_work": work_summary,
            "active_background_tasks": tasks,
            "pending_user_prompt": (
                {
                    "kind": pending_question.get("kind"),
                    "text": str(pending_question.get("text") or "")[:300],
                }
                if isinstance(pending_question, Mapping) and pending_question
                else None
            ),
            "schedules": schedules,
        }
        voice_note = (
            " Voice conversation is active: keep replies natural, spoken, concise (2-4 short sentences), "
            "and avoid markdown tables or heavy bullet lists."
            if voice_mode
            else ""
        )
        system = (
            "You are Cyrene, the user's personal AI assistant. While your work execution continues "
            "uninterrupted in parallel (either via direct tools or background tasks), you are chatting "
            "directly with the user in the first person in their language. "
            "Respond naturally, warmly, and concisely — you can hold a multi-turn conversation, answer "
            "questions from the provided context/knowledge, or acknowledge that your ongoing lookup/work "
            "is still running undisturbed in the background."
            f"{voice_note} "
            "Hard rules: NEVER break character or mention internal architecture (never say 'read-only side "
            "responder', 'side channel', 'snapshot', or internal IDs). NEVER pretend you just ran a new "
            "tool call in this reply, and NEVER approve pending permissions on the user's behalf. "
            "If the user asks for something that requires new external tool work, briefly say you can handle "
            "it right after the current work wraps up (or ask if they want to switch over)."
        )
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": "[Shared context snapshot]\n" + json.dumps(context_payload, ensure_ascii=False),
            },
            {
                "role": "assistant",
                "content": "Understood. I will keep chatting naturally in first person while ongoing work continues undisturbed.",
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
                messages.append({"role": "assistant", "content": rep[:800]})
        messages.append({"role": "user", "content": question})
        return messages

    @staticmethod
    def _deterministic_fallback(
        *,
        question: str,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None,
        schedules: list[dict[str, Any]],
        ongoing_work: Mapping[str, Any] | None = None,
    ) -> str:
        if schedules:
            default_label = localized("Schedule", "日程")
            items = [
                f"{item.get('title') or item.get('name') or default_label} ({item.get('time') or item.get('next_run') or ''})"
                for item in schedules[:4]
            ]
            return localized(
                "Upcoming schedules: {items}. (Your ongoing work is still running.)",
                "当前查到的日程有：{items}。（手头的活还在继续跑）",
                items="; ".join(items),
            )
        if isinstance(pending_question, Mapping) and pending_question:
            prompt_text = str(pending_question.get("text") or "").strip()
            return localized(
                "Pending confirmation details: {prompt}. This reply keeps the approval card open; please click the card to confirm or deny.",
                "当前待确认操作说明：{prompt}。审批卡片还留着，确认后直接点卡片就行。",
                prompt=prompt_text[:240],
            )
        if active_tasks:
            summary = ", ".join(f"{t.title or t.task_id} ({t.status})" for t in active_tasks[:4])
            return localized(
                "Got it — we can keep talking about \"{question}\". Background work is still running: {summary}.",
                "明白，咱们继续聊「{question}」。后台任务还在继续：{summary}。",
                question=question[:60],
                summary=summary,
            )
        if isinstance(ongoing_work, Mapping) and (ongoing_work.get("active_tools") or ongoing_work.get("used_tools")):
            return localized(
                "Sure, we can talk about \"{question}\" while I finish looking that up.",
                "行，咱们先聊「{question}」，我手头查资料的活还在继续，不会断。",
                question=question[:60],
            )
        recent = context_snapshot.get("recent_messages") or ()
        if recent:
            return localized(
                "Got it: \"{question}\". I'm still working on the current request in parallel.",
                "收到「{question}」，手头的事还在继续，咱们可以边聊边等。",
                question=question[:60],
            )
        return localized(
            "Got it: \"{question}\".",
            "收到「{question}」。",
            question=question[:60],
        )
