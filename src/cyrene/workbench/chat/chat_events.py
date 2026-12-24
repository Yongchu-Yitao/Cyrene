"""Authoritative realtime notifications for durable Workbench chat changes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cyrene.observability.debug import publish_event


async def publish_chat_changed(
    chat_id: str,
    project_id: str,
    change: str,
    **details: Any,
) -> None:
    """Publish one chat mutation after its durable write has completed."""
    normalized_chat_id = str(chat_id or "").strip()
    normalized_project_id = str(project_id or "").strip()
    summary = details.get("chatSummary")
    summary_map = summary if isinstance(summary, Mapping) else None
    chat_kind = str((summary_map.get("kind") if summary_map else "") or details.get("chat_kind") or "")
    if chat_kind == "side-chat":
        parent_chat_id = str(
            (summary_map.get("parentChatId") if summary_map else "")
            or details.get("parent_chat_id")
            or ""
        ).strip()
        payload: dict[str, Any] = {
            "type": "workbench_side_chat_changed",
            "change": str(change or "updated"),
            "parent_chat_id": parent_chat_id,
            "side_chat_id": normalized_chat_id,
            "project_id": normalized_project_id,
        }
        if summary_map is not None:
            payload["sideChat"] = dict(summary_map)
        await publish_event(payload, session_id=parent_chat_id or normalized_chat_id)
        return
    await publish_event(
        {
            "type": "workbench_chat_changed",
            "change": str(change or "updated"),
            "chat_id": normalized_chat_id,
            "project_id": normalized_project_id,
            **details,
        },
        session_id=normalized_chat_id,
    )
