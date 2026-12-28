"""Read-only SideResponder for answering parallel SIDE_REPLY queries without disrupting main turns."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
import json
import logging
from typing import Any

from cyrene.localization import localized

from .models import TaskLedgerEntry

logger = logging.getLogger(__name__)

SideModelCallable = Callable[[list[dict[str, str]]], Awaitable[str]]


class SideResponder:
    """Answer side questions using strictly read-only context and ledger snapshots.

    Never mutates TaskContexts, never writes files, and never rejects pending
    permission or clarification prompts.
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
            )
            try:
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
        )

    @staticmethod
    def _build_prompt(
        *,
        question: str,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None,
        schedules: list[dict[str, Any]],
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
        payload = {
            "recent_conversation": recent,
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
            "side_question": question,
        }
        system = (
            "You are Cyrene's fast read-only side responder. The user asked a quick side question "
            "while the main assistant or background tasks remain active. Answer concisely in the user's "
            "language using ONLY the supplied read-only snapshot. Never claim to execute tools, never "
            "approve permissions, and never expose internal IDs."
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]

    @staticmethod
    def _deterministic_fallback(
        *,
        question: str,
        context_snapshot: Mapping[str, Any],
        active_tasks: list[TaskLedgerEntry],
        pending_question: Mapping[str, Any] | None,
        schedules: list[dict[str, Any]],
    ) -> str:
        if schedules:
            default_label = localized("Schedule", "日程")
            items = [
                f"{item.get('title') or item.get('name') or default_label} ({item.get('time') or item.get('next_run') or ''})"
                for item in schedules[:4]
            ]
            return localized(
                "Upcoming schedules: {items}. (Your background task is still running.)",
                "当前查到的日程有：{items}。（后台任务仍在继续运行）",
                items="; ".join(items),
            )
        if isinstance(pending_question, Mapping) and pending_question:
            prompt_text = str(pending_question.get("text") or "").strip()
            return localized(
                "Pending confirmation details: {prompt}. This side reply keeps the approval card open; please click the card to confirm or deny.",
                "当前待确认操作说明：{prompt}。此旁路回答不会关闭审批卡片，确认后请直接点击卡片操作。",
                prompt=prompt_text[:240],
            )
        if active_tasks:
            summary = ", ".join(f"{t.title or t.task_id} ({t.status})" for t in active_tasks[:4])
            return localized(
                "Side question noted: \"{question}\". Background tasks still running: {summary}.",
                "已收到你的旁路提问「{question}」。当前后台任务仍在继续：{summary}。",
                question=question[:60],
                summary=summary,
            )
        recent = context_snapshot.get("recent_messages") or ()
        if recent:
            return localized(
                "Side question noted: \"{question}\". The main conversation context remains unchanged.",
                "已收到你的旁路提问「{question}」，原对话上下文保持不变。",
                question=question[:60],
            )
        return localized(
            "Side question noted: \"{question}\".",
            "已收到你的旁路提问「{question}」。",
            question=question[:60],
        )
