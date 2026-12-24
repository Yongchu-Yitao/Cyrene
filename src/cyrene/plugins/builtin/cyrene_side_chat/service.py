"""Application service for plugin-owned branched side conversations."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Mapping
from typing import Any

from cyrene.localization import app_language, localized
from cyrene.observability.debug import publish_event
from cyrene.workbench.http.workbench.chat_routes.detail_routes import (
    finish_chat_window,
    project_chat_window,
)

logger = logging.getLogger(__name__)

SIDE_CHAT_KIND = "side-chat"
_MAX_QUOTE_CHARS = 12_000
_MAX_FALLBACK_CHARS = 24_000
_INHERITED_FLAGS = (
    ("soulActive", "chat_soul_active"),
    ("workspaceActive", "chat_workspace_active"),
    ("shortTermMemoryActive", "chat_short_term_memory_active"),
    ("projectMemoryActive", "chat_project_memory_active"),
)


def _format_transcript_entry(index: int, message: Mapping[str, Any]) -> str:
    if message.get("hidden_from_ui") or message.get("record_kind"):
        return ""
    role = str(message.get("role") or "message").strip() or "message"
    content = str(
        message.get("content")
        or message.get("body")
        or message.get("reasoning")
        or ""
    ).strip()
    attachments = [
        str(item.get("name") or item.get("title") or "").strip()
        for item in (message.get("attachments") or ())
        if isinstance(item, Mapping) and str(item.get("name") or item.get("title") or "").strip()
    ]
    if attachments:
        content = f"{content}\nAttachments: {', '.join(attachments)}".strip()
    if not content:
        return ""
    return f"[{index}. {role}]\n{content}"


def _build_side_chat_record(
    service: Any,
    parent: Mapping[str, Any],
    parent_chat_id: str,
    *,
    quote: str,
    title: str,
    source_message_id: str,
    language: str,
) -> dict[str, Any]:
    compact_quote = re.sub(r"\s+", " ", quote)
    fallback_title = localized("Side chat", "侧边对话", language=language)
    resolved_title = title or compact_quote[:28] or fallback_title
    raw_snapshot = parent.get("projectMemorySnapshot")
    memory_snapshot = dict(raw_snapshot) if isinstance(raw_snapshot, Mapping) else None
    side_chat = service.create_chat(
        str(parent.get("projectId") or ""),
        resolved_title,
        str(parent.get("model") or ""),
        project_memory_snapshot=memory_snapshot,
    )
    side_chat["kind"] = SIDE_CHAT_KIND
    side_chat["parentChatId"] = parent_chat_id
    side_chat["sourceQuote"] = quote
    if source_message_id:
        side_chat["sourceMessageId"] = source_message_id
    for field, helper_name in _INHERITED_FLAGS:
        helper = getattr(service, helper_name, None)
        if callable(helper):
            side_chat[field] = helper(parent)
    for key in ("workspaceOverride", "modelSelectionId", "reasoningEffort", "permissionMode"):
        if parent.get(key):
            side_chat[key] = str(parent[key])
    side_chat["contextActivations"] = dict(parent.get("contextActivations") or {})
    side_chat["remoteDeviceIds"] = list(parent.get("remoteDeviceIds") or ())
    return side_chat


def _parent_exists(repository: Any, parent_chat_id: str) -> bool:
    if hasattr(repository, "get_metadata"):
        return repository.get_metadata(parent_chat_id) is not None
    payload = repository.read_summaries()
    return repository.find(payload, parent_chat_id) is not None


def _side_chat_summaries(service: Any, repository: Any, parent_chat_id: str) -> list[dict[str, Any]]:
    from cyrene.workbench.chat.chat_repository import read_side_chat_summaries

    db_path = str(getattr(service, "db_path", "") or getattr(repository, "_db_path", "") or "")
    if db_path and callable(read_side_chat_summaries):
        return list(read_side_chat_summaries(db_path, parent_chat_id))
    payload = repository.read_summaries()
    return [
        item for item in payload.get("chats", [])
        if item.get("kind") == SIDE_CHAT_KIND and item.get("parentChatId") == parent_chat_id
    ]


def _side_chat_ids(service: Any, repository: Any, parent_chat_id: str) -> list[str]:
    from cyrene.workbench.chat.chat_repository import list_side_chat_ids

    db_path = str(getattr(service, "db_path", "") or getattr(repository, "_db_path", "") or "")
    if db_path and callable(list_side_chat_ids):
        return list(list_side_chat_ids(db_path, parent_chat_id))
    return [str(item.get("id") or "") for item in _side_chat_summaries(service, repository, parent_chat_id) if item.get("id")]


class SideChatService:
    """Own side-chat creation, indexed listing, fallback context, and cleanup."""

    def __init__(self, port_getter: Callable[[], Any]) -> None:
        self._port_getter = port_getter

    def _service(self) -> Any:
        return self._port_getter().service

    def list_for_parent(
        self,
        parent_chat_id: str,
        *,
        window: int | None = None,
    ) -> list[dict[str, Any]] | None:
        service = self._service()
        repository = service.repository
        if not _parent_exists(repository, parent_chat_id):
            return None
        summaries = sorted(
            _side_chat_summaries(service, repository, parent_chat_id),
            key=lambda item: str(item.get("createdAt") or ""),
        )
        if window is None:
            return [service.public_chat_light(item) for item in summaries]
        limit = min(200, max(1, int(window)))
        result: list[dict[str, Any]] = []
        for item in summaries:
            chat_id = str(item.get("id") or "")
            if not chat_id:
                continue
            chat = repository.message_window(chat_id, limit)
            if chat:
                result.append(finish_chat_window(project_chat_window(service, chat), chat))
        return result

    def create(
        self,
        parent_chat_id: str,
        *,
        quote: str = "",
        title: str = "",
        source_message_id: str = "",
        anchor_created_at: str = "",
        anchor_user_turns: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str] | None:
        service = self._service()
        repository = service.repository
        parent = (
            repository.get_metadata(parent_chat_id)
            if hasattr(repository, "get_metadata")
            else repository.get(parent_chat_id)
        )
        if not parent:
            return None
        cleaned_quote = str(quote or "").strip()[:_MAX_QUOTE_CHARS]
        cleaned_title = str(title or "").strip()[:160]
        cleaned_source_id = str(source_message_id or "").strip()[:160]
        cleaned_anchor = str(anchor_created_at or "").strip()[:80]
        side_chat = _build_side_chat_record(
            service,
            parent,
            parent_chat_id,
            quote=cleaned_quote,
            title=cleaned_title,
            source_message_id=cleaned_source_id,
            language=app_language(),
        )
        side_chat_id = str(side_chat.get("id") or "")
        runtime = getattr(getattr(service, "run_manager", None), "conversation_runtime", None)
        branched = False
        if runtime is not None:
            from cyrene.workbench.core_adapter.context_branch import branch_context_tree

            try:
                outcome = branch_context_tree(
                    runtime,
                    parent_chat_id,
                    side_chat_id,
                    anchor_created_at=cleaned_anchor or None,
                    max_user_turns=anchor_user_turns,
                )
                branched = bool(outcome.get("branched"))
                reason = str(outcome.get("reason") or "")
                if not branched and reason not in {"no_source_tree", "no_dialogue"}:
                    logger.warning(
                        "Side chat %s could not branch from %s (reason=%s, anchor_created_at=%s)",
                        side_chat_id,
                        parent_chat_id,
                        reason,
                        cleaned_anchor,
                    )
            except Exception:
                logger.warning(
                    "Failed to branch ContextTree for side chat %s from %s",
                    side_chat_id,
                    parent_chat_id,
                    exc_info=True,
                )
                branched = False
        side_chat["contextBranched"] = branched
        try:
            repository.insert(side_chat, prepend=True)
        except Exception:
            if branched and runtime is not None and hasattr(runtime, "delete_context"):
                try:
                    runtime.delete_context(side_chat_id)
                except Exception:
                    logger.warning("Failed to remove orphan side chat tree %s", side_chat_id, exc_info=True)
            raise
        project_id = str(side_chat.get("projectId") or "")
        return (
            service.public_chat_full(side_chat),
            service.public_chat_light(side_chat),
            project_id,
        )

    def metadata_for_session(self, session_id: str) -> dict[str, Any] | None:
        normalized = str(session_id or "").strip()
        if not normalized:
            return None
        try:
            repository = self._service().repository
            meta = (
                repository.get_metadata(normalized)
                if hasattr(repository, "get_metadata")
                else repository.get(normalized)
            )
        except Exception:
            logger.warning("Could not read metadata for side chat %s", normalized, exc_info=True)
            return None
        if not isinstance(meta, Mapping) or str(meta.get("kind") or "") != SIDE_CHAT_KIND:
            return None
        return dict(meta)

    def fallback_parent_transcript(self, parent_chat_id: str) -> str:
        normalized = str(parent_chat_id or "").strip()
        if not normalized:
            return ""
        try:
            parent = self._service().repository.get(normalized)
        except Exception:
            logger.warning("Could not load fallback transcript for %s", normalized, exc_info=True)
            return ""
        if not isinstance(parent, Mapping):
            return ""
        sections: list[str] = []
        for message in parent.get("messages") or ():
            if not isinstance(message, Mapping):
                continue
            rendered = _format_transcript_entry(len(sections) + 1, message)
            if rendered:
                sections.append(rendered)
        joined = "\n\n".join(sections)
        if len(joined) <= _MAX_FALLBACK_CHARS:
            return joined
        return joined[-_MAX_FALLBACK_CHARS:]

    async def publish_side_chat_event(
        self,
        change: str,
        parent_chat_id: str,
        side_chat_id: str,
        project_id: str,
        side_chat: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "type": "workbench_side_chat_changed",
            "change": str(change or "updated"),
            "parent_chat_id": str(parent_chat_id or "").strip(),
            "side_chat_id": str(side_chat_id or "").strip(),
            "project_id": str(project_id or "").strip(),
        }
        if side_chat is not None:
            payload["sideChat"] = side_chat
        await publish_event(payload, session_id=str(parent_chat_id or side_chat_id or ""))

    async def on_conversation_deleted(self, chat_id: str) -> None:
        service = self._service()
        repository = service.repository
        child_ids = await asyncio.to_thread(_side_chat_ids, service, repository, chat_id)
        if not child_ids:
            return
        try:
            await service.terminate_chat_agents(set(child_ids))
        except Exception:
            logger.warning("Failed stopping side chats for deleted parent %s", chat_id, exc_info=True)
        await asyncio.to_thread(repository.delete_many, child_ids)
        runtime = getattr(getattr(service, "run_manager", None), "conversation_runtime", None)
        from cyrene.agents.model_gateway import revoke_model_gateway_scope
        from cyrene.workbench.workspaces.workspace_changes import delete_chat_change_sets

        for child_id in child_ids:
            revoke_model_gateway_scope(chat_id=child_id)
            try:
                await asyncio.to_thread(delete_chat_change_sets, service.db_path, child_id)
            except Exception:
                logger.warning("Failed deleting side chat change sets %s", child_id, exc_info=True)
            if runtime is not None and hasattr(runtime, "delete_context"):
                try:
                    await asyncio.to_thread(runtime.delete_context, child_id)
                except Exception:
                    logger.warning("Failed deleting side chat tree %s", child_id, exc_info=True)
        await self.publish_side_chat_event("parent_deleted", chat_id, "", "")


__all__ = ["SIDE_CHAT_KIND", "SideChatService"]
