from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, BackgroundTasks

from cyrene.workbench.chat import chat_groups
from cyrene.workbench.chat.chat_events import publish_chat_changed
from cyrene.workbench.chat.chat_repository import ChatRepository
from cyrene.workbench.workspaces.workspace_changes import delete_chat_change_sets
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext

logger = logging.getLogger(__name__)


async def _cleanup_deleted_chat(
    service,
    removed_chat_id: str,
    memory_service=None,
) -> None:
    try:
        await asyncio.to_thread(delete_chat_change_sets, service.db_path, removed_chat_id)
    except Exception:
        logger.exception("Failed to delete workspace change history for chat %s", removed_chat_id)
    try:
        from cyrene.core.plugin import application_plugin_service

        browser_service = application_plugin_service("browser")
        if browser_service is not None:
            await browser_service.close_session(removed_chat_id)
    except Exception:
        logger.exception("Failed to close Electron browser for chat %s", removed_chat_id)
    from cyrene.core.plugin import application_plugin_scope

    scope = application_plugin_scope()
    for extension_service in (
        dict(scope.active_services).values() if scope is not None else ()
    ):
        try:
            handler = getattr(extension_service, "on_conversation_deleted", None)
            if not callable(handler):
                continue
            result = handler(removed_chat_id)
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            logger.exception(
                "Conversation lifecycle extension cleanup failed for chat %s",
                removed_chat_id,
            )
    if memory_service is not None:
        try:
            await memory_service.delete_chat(removed_chat_id)
        except Exception:
            logger.exception(
                "Failed to delete project-memory context for chat %s",
                removed_chat_id,
            )


async def _cleanup_deleted_chats(
    service,
    removed_chat_ids: set[str],
    memory_service=None,
) -> None:
    started = time.perf_counter()
    for removed_chat_id in removed_chat_ids:
        await _cleanup_deleted_chat(service, removed_chat_id, memory_service)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if elapsed_ms >= 500.0:
        logger.warning(
            "Slow Workbench deleted-chat background cleanup [chats=%d duration_ms=%.1f]",
            len(removed_chat_ids),
            elapsed_ms,
        )


def _removed_chat_identity(removed_root: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(removed_root.get("projectId") or ""),
        str(removed_root.get("kind") or "chat"),
        str(removed_root.get("parentChatId") or ""),
    )


def register_delete_routes(router: APIRouter, context: ChatRouteContext) -> dict[str, Any] | None:
    service = context.service
    _clear_fork_metadata = service.clear_fork_metadata
    _read_chats_store = service.repository.read
    _write_chats_store = service.repository.write
    terminate_chat_agents = service.terminate_chat_agents

    @router.delete("/api/workbench/chats/{chat_id}")
    async def api_workbench_delete_chat(chat_id: str, background_tasks: BackgroundTasks):
        t0 = time.perf_counter()
        use_fast_delete = isinstance(service.repository, ChatRepository)
        if use_fast_delete:
            payload = await asyncio.to_thread(service.repository.read_summaries)
        else:
            payload = await asyncio.to_thread(_read_chats_store)
        t_read = time.perf_counter()
        chats = payload.get("chats", [])
        removed_root = next(
            (chat for chat in chats if str(chat.get("id") or "") == chat_id),
            None,
        )
        if removed_root is None:
            return localized_error_response(
                "Chat not found.", "未找到对话。", 404, "chat_not_found"
            )
        removed_project_id, removed_kind, removed_parent_id = _removed_chat_identity(removed_root)
        removed_chat_ids = {
            chat_id,
            *[str(chat.get("id") or "") for chat in chats if str(chat.get("kind") or "") == "side-chat" and str(chat.get("parentChatId") or "") == chat_id],
        }
        try:
            await terminate_chat_agents(removed_chat_ids)
        except Exception:
            logger.exception("Failed to terminate agents for deleted chat %s", chat_id)
            return localized_error_response(
                "The chat's agents could not be stopped. Please try again.",
                "无法停止该对话的 Agent，请重试。",
                503,
                "chat_agents_termination_failed",
            )
        t_term = time.perf_counter()
        try:
            # Revoke group authority before deleting the chat record. If this
            # fails, leave the chat intact rather than persisting a stale group.
            await chat_groups.remove_chat(chat_id, removed_project_id)
        except Exception:
            logger.exception("Failed to remove deleted chat %s from chat groups", chat_id)
            return localized_error_response(
                "The chat could not be removed from its group. Please try again.",
                "无法将该对话从群组中移除，请重试。",
                503,
                "chat_group_membership_revoke_failed",
            )
        t_groups = time.perf_counter()
        if use_fast_delete:
            await asyncio.to_thread(
                service.repository.delete_many,
                removed_chat_ids,
                clear_fork_parent_id=chat_id,
            )
        else:
            next_chats = [chat for chat in chats if str(chat.get("id") or "") not in removed_chat_ids]
            for chat in next_chats:
                if str(chat.get("forkedFromChatId") or "") == chat_id:
                    _clear_fork_metadata(chat)
            payload["chats"] = next_chats
            await asyncio.to_thread(_write_chats_store, payload)
        t_delete = time.perf_counter()
        await publish_chat_changed(
            chat_id,
            removed_project_id,
            "deleted",
            chat_kind=removed_kind,
            parent_chat_id=removed_parent_id,
        )
        t_pub = time.perf_counter()
        background_tasks.add_task(
            _cleanup_deleted_chats,
            service,
            set(removed_chat_ids),
            context.memory,
        )
        total_ms = (t_pub - t0) * 1000.0
        if total_ms >= 300.0:
            logger.warning(
                "Slow Workbench chat delete [chat_id=%s total_ms=%.1f read_ms=%.1f terminate_ms=%.1f groups_ms=%.1f delete_ms=%.1f publish_ms=%.1f]",
                chat_id,
                total_ms,
                (t_read - t0) * 1000.0,
                (t_term - t_read) * 1000.0,
                (t_groups - t_term) * 1000.0,
                (t_delete - t_groups) * 1000.0,
                (t_pub - t_delete) * 1000.0,
            )
        return {"ok": True}

    return {"delete_chat": api_workbench_delete_chat}
