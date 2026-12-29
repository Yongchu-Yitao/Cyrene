"""Strictly read-only, bounded-timeout recall micro-tools for the duplex Talk Channel.

Reuses Cyrene's existing search_context, cyrene_knowledge, cyrene_schedule, and
DuplexStore / session_management read paths without mutating TaskContexts or
triggering permission prompts.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import logging
from typing import Any

from .store import DuplexStore

logger = logging.getLogger(__name__)

DEFAULT_RECALL_TIMEOUT_S = 1.5

ContextSearcher = Callable[[str, str, int], Awaitable[dict[str, Any]] | dict[str, Any]]
KnowledgeSearcher = Callable[[str, int], Awaitable[list[dict[str, Any]]] | list[dict[str, Any]]]
ScheduleReader = Callable[[], Awaitable[list[dict[str, Any]]] | list[dict[str, Any]]]
TaskInspector = Callable[[str, str], Awaitable[dict[str, Any]] | dict[str, Any]]

_ALLOWED_RECALL_TOOLS = frozenset({
    "recall_context",
    "quick_knowledge",
    "inspect_ongoing_work",
    "list_schedules",
})


@dataclass(frozen=True, slots=True)
class RecallToolResult:
    """Bounded read-only recall result returned to the Talk Channel."""

    tool: str
    query: str
    ok: bool
    data: Any
    timed_out: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "tool": self.tool,
            "query": self.query,
            "ok": self.ok,
            "data": self.data,
        }
        if self.timed_out:
            out["timed_out"] = True
        if self.error:
            out["error"] = self.error
        return out


async def _maybe_await(value: Any) -> Any:
    if asyncio.iscoroutine(value) or isinstance(value, Awaitable):
        return await value
    return value


def _truncate_item(item: Any, *, max_str: int = 240) -> Any:
    if isinstance(item, str):
        return item[:max_str]
    if isinstance(item, Mapping):
        return {str(k): _truncate_item(v, max_str=max_str) for k, v in list(item.items())[:8]}
    if isinstance(item, list):
        return [_truncate_item(x, max_str=max_str) for x in item[:6]]
    return item


class TalkRecallRegistry:
    """Whitelist of strictly read-only micro-tools with hard 1.5s latency caps."""

    def __init__(
        self,
        *,
        store: DuplexStore | None = None,
        context_searcher: ContextSearcher | None = None,
        knowledge_searcher: KnowledgeSearcher | None = None,
        schedule_reader: ScheduleReader | None = None,
        task_inspector: TaskInspector | None = None,
        timeout_s: float = DEFAULT_RECALL_TIMEOUT_S,
    ) -> None:
        self._store = store
        self._context_searcher = context_searcher
        self._knowledge_searcher = knowledge_searcher
        self._schedule_reader = schedule_reader
        self._task_inspector = task_inspector
        self.timeout_s = max(0.05, float(timeout_s))

    @property
    def has_schedule_reader(self) -> bool:
        return self._schedule_reader is not None

    def available_tools(self) -> tuple[str, ...]:
        tools: list[str] = []
        if self._context_searcher is not None:
            tools.append("recall_context")
        if self._knowledge_searcher is not None:
            tools.append("quick_knowledge")
        if self._store is not None or self._task_inspector is not None:
            tools.append("inspect_ongoing_work")
        if self._schedule_reader is not None:
            tools.append("list_schedules")
        return tuple(tools)

    async def execute(
        self,
        tool_name: str,
        query: str = "",
        *,
        session_id: str,
        limit: int = 5,
        timeout_s: float | None = None,
    ) -> RecallToolResult:
        """Execute one whitelisted read-only micro-tool under a hard timeout."""
        name = str(tool_name or "").strip()
        cleaned_query = str(query or "").strip()[:200]
        if name not in _ALLOWED_RECALL_TOOLS:
            return RecallToolResult(
                tool=name,
                query=cleaned_query,
                ok=False,
                data=None,
                error="tool_not_allowed",
            )
        budget = self.timeout_s if timeout_s is None else max(0.05, float(timeout_s))
        try:
            data = await asyncio.wait_for(
                self._dispatch(name, cleaned_query, session_id=session_id, limit=max(1, min(int(limit), 8))),
                timeout=budget,
            )
            return RecallToolResult(tool=name, query=cleaned_query, ok=True, data=_truncate_item(data))
        except TimeoutError:
            logger.debug("Talk recall micro-tool %s timed out after %.2fs", name, budget)
            return RecallToolResult(
                tool=name,
                query=cleaned_query,
                ok=False,
                data=None,
                timed_out=True,
                error="timeout",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Talk recall micro-tool %s failed", name, exc_info=True)
            return RecallToolResult(
                tool=name,
                query=cleaned_query,
                ok=False,
                data=None,
                error=str(exc)[:120] or "failed",
            )

    async def _dispatch(self, name: str, query: str, *, session_id: str, limit: int) -> Any:
        if name == "recall_context":
            if self._context_searcher is None or not query:
                return {"contexts": []}
            return await _maybe_await(self._context_searcher(session_id, query, limit))
        if name == "quick_knowledge":
            if self._knowledge_searcher is None or not query:
                return []
            return await _maybe_await(self._knowledge_searcher(query, limit))
        if name == "list_schedules":
            if self._schedule_reader is None:
                return []
            items = await _maybe_await(self._schedule_reader())
            return list(items)[:limit] if isinstance(items, list) else []
        if name == "inspect_ongoing_work":
            return await self._inspect_work(session_id, query, limit)
        return None

    async def _inspect_work(self, session_id: str, task_query: str, limit: int) -> dict[str, Any]:
        tasks: list[dict[str, Any]] = []
        if self._store is not None:
            entries = self._store.list_tasks(session_id, active_only=False)[:limit]
            tasks = [
                {
                    "task_id": entry.task_id,
                    "title": entry.title,
                    "status": entry.status,
                    "milestone": entry.last_milestone,
                }
                for entry in entries
            ]
        detail: Any = None
        if self._task_inspector is not None:
            detail = await _maybe_await(self._task_inspector(session_id, task_query))
        return {"tasks": tasks, "detail": detail}


__all__ = [
    "ContextSearcher",
    "DEFAULT_RECALL_TIMEOUT_S",
    "KnowledgeSearcher",
    "RecallToolResult",
    "ScheduleReader",
    "TalkRecallRegistry",
    "TaskInspector",
]
