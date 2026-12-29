"""HTTP routes for deleting chat messages and in-place user message editing."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import copy
import logging
from typing import Any

from fastapi import APIRouter

from cyrene.workbench.chat.chat_events import publish_chat_changed
from cyrene.workbench.core_adapter.context_pruning import (
    prune_context_for_turns,
    truncate_context_before_user,
)
from cyrene.workbench.http import schemas as api_models
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext

logger = logging.getLogger(__name__)


def _is_activity_card_message(entry: Mapping[str, Any]) -> bool:
    if not isinstance(entry, Mapping):
        return False
    if entry.get("activityCard"):
        return True
    if str(entry.get("role") or "") != "assistant":
        return False
    if (
        str(entry.get("content") or "").strip()
        or entry.get("attachments")
        or entry.get("referenceAttachments")
        or entry.get("assistantCard")
        or entry.get("notificationCard")
        or entry.get("modelStatusCard")
    ):
        return False
    return bool(entry.get("trace") or str(entry.get("reasoning") or "").strip())


def _preceding_activity_start(messages: list[dict[str, Any]], index: int) -> int:
    start = index
    while start > 0 and _is_activity_card_message(messages[start - 1]):
        start -= 1
    return start


def expand_delete_indices(
    messages: list[dict[str, Any]],
    target_ids: list[str],
    mode: str,
) -> set[int]:
    wanted = {str(item or "").strip() for item in target_ids if str(item or "").strip()}
    if not wanted:
        return set()
    matched = [
        idx for idx, entry in enumerate(messages)
        if str(entry.get("id") or "") in wanted
    ]
    if not matched:
        return set()
    if mode == "from_here":
        anchor = matched[0]
        if str(messages[anchor].get("role") or "") != "user":
            anchor = _preceding_activity_start(messages, anchor)
        return set(range(anchor, len(messages)))

    removed: set[int] = set()
    for idx in matched:
        removed.add(idx)
        entry = messages[idx]
        if str(entry.get("role") or "") != "user" and not _is_activity_card_message(entry):
            start = _preceding_activity_start(messages, idx)
            for act_idx in range(start, idx):
                removed.add(act_idx)

    # Clean up orphaned activity cards whose owning turn no longer has any surviving reply.
    i = 0
    while i < len(messages):
        if i in removed or not _is_activity_card_message(messages[i]):
            i += 1
            continue
        run_end = i
        while run_end < len(messages) and (run_end in removed or _is_activity_card_message(messages[run_end])):
            if run_end not in removed and not _is_activity_card_message(messages[run_end]):
                break
            if not _is_activity_card_message(messages[run_end]):
                break
            run_end += 1
        # If there is no surviving non-activity assistant reply before the next user message,
        # and at least one entry in this turn was deleted, prune the orphaned activity block.
        next_user = run_end
        has_surviving_reply = False
        had_removed_in_turn = any(k in removed for k in range(i, run_end))
        while next_user < len(messages) and str(messages[next_user].get("role") or "") != "user":
            if next_user in removed:
                had_removed_in_turn = True
            elif not _is_activity_card_message(messages[next_user]):
                has_surviving_reply = True
            next_user += 1
        turn_user_removed = i > 0 and (i - 1) in removed and str(messages[i - 1].get("role") or "") == "user"
        if (had_removed_in_turn or turn_user_removed) and not has_surviving_reply:
            for k in range(i, run_end):
                removed.add(k)
        i = run_end
    return removed


def build_turn_survival_specs(
    messages: list[dict[str, Any]],
    removed_indices: set[int],
) -> list[dict[str, bool]]:
    specs: list[dict[str, bool]] = []
    current_idx = -1
    for idx, entry in enumerate(messages):
        role = str(entry.get("role") or "")
        if role == "user":
            specs.append({"keep_user": idx not in removed_indices, "keep_reply": False})
            current_idx = len(specs) - 1
        elif current_idx >= 0 and idx not in removed_indices and not _is_activity_card_message(entry):
            specs[current_idx]["keep_reply"] = True
    return specs


def register_message_routes(router: APIRouter, context: ChatRouteContext) -> None:
    service = context.service

    @router.post("/api/workbench/chats/{chat_id}/messages/delete")
    async def api_workbench_delete_chat_messages(
        chat_id: str,
        body_model: api_models.ChatMessagesDeleteBody,
    ):
        if service.run_manager.get(str(chat_id)) is not None:
            return localized_error_response(
                "Wait for the current run to finish before deleting messages.",
                "请等待当前执行完成或停止后再删除消息。",
                409,
                "chat_running",
            )
        body = api_models.body_dict(body_model)
        raw_ids = body.get("messageIds") if isinstance(body.get("messageIds"), list) else []
        mode = str(body.get("mode") or "single")
        if not raw_ids:
            return localized_error_response(
                "Select at least one message to delete.",
                "请至少选择一条要删除的消息。",
                400,
                "message_ids_required",
            )
        chat = await asyncio.to_thread(service.repository.get, chat_id)
        if not chat:
            return localized_error_response(
                "Chat not found.", "未找到对话。", 404, "chat_not_found"
            )
        base_chat = copy.deepcopy(chat)
        messages = chat.get("messages") if isinstance(chat.get("messages"), list) else []
        removed_indices = expand_delete_indices(messages, raw_ids, mode)
        if not removed_indices:
            return localized_error_response(
                "Message not found.", "未找到消息。", 404, "message_not_found"
            )

        deleted_ids = [
            str(messages[idx].get("id") or "")
            for idx in sorted(removed_indices)
            if str(messages[idx].get("id") or "")
        ]
        turn_specs = build_turn_survival_specs(messages, removed_indices)
        remaining = [
            entry for idx, entry in enumerate(messages) if idx not in removed_indices
        ]
        now = service.utc_now_iso()
        chat["messages"] = remaining
        chat["completedTurnCount"] = service.completed_turn_count({"messages": remaining})
        chat["updatedAt"] = now
        pending = chat.get("pendingQuestion")
        if isinstance(pending, Mapping):
            pending_id = str(pending.get("id") or "")
            still_has_question = any(
                str(entry.get("questionId") or "") == pending_id for entry in remaining
            )
            if pending_id and not still_has_question:
                chat.pop("pendingQuestion", None)

        await asyncio.to_thread(service.repository.write_one, chat, base_chat=base_chat)

        try:
            await asyncio.to_thread(
                prune_context_for_turns,
                service.run_manager.conversation_runtime,
                chat_id,
                turn_specs,
            )
        except Exception:
            logger.exception("Failed to prune ContextTree after deleting messages in %s", chat_id)

        project_id = str(chat.get("projectId") or "")
        await publish_chat_changed(chat_id, project_id, "messages_deleted")
        return {
            "ok": True,
            "deletedIds": deleted_ids,
            "chat": service.public_chat_full(chat),
        }

    @router.post("/api/workbench/chats/{chat_id}/messages/{message_id}/edit")
    async def api_workbench_edit_chat_message_in_place(
        chat_id: str,
        message_id: str,
        body_model: api_models.ChatMessageEditBody,
    ):
        if service.run_manager.get(str(chat_id)) is not None:
            return localized_error_response(
                "Wait for the current run to finish before editing messages.",
                "请等待当前执行完成或停止后再编辑消息。",
                409,
                "chat_running",
            )
        body = api_models.body_dict(body_model)
        new_content = str(body.get("content") or "").strip()
        if not new_content:
            return localized_error_response(
                "Message content is required.",
                "请输入消息内容。",
                400,
                "content_required",
            )
        chat = await asyncio.to_thread(service.repository.get, chat_id)
        if not chat:
            return localized_error_response(
                "Chat not found.", "未找到对话。", 404, "chat_not_found"
            )
        base_chat = copy.deepcopy(chat)
        messages = chat.get("messages") if isinstance(chat.get("messages"), list) else []
        edit_index = next(
            (idx for idx, entry in enumerate(messages) if str(entry.get("id") or "") == message_id),
            -1,
        )
        if edit_index < 0:
            return localized_error_response(
                "Message not found.", "未找到消息。", 404, "message_not_found"
            )
        orig = messages[edit_index]
        if str(orig.get("role") or "") != "user" or orig.get("agentOriginated"):
            return localized_error_response(
                "Only user messages can be edited.",
                "只能编辑用户发送的消息。",
                400,
                "edit_message_role_invalid",
            )

        user_ordinal = sum(
            1 for entry in messages[: edit_index + 1] if str(entry.get("role") or "") == "user"
        )
        now = service.utc_now_iso()
        edited_entry: dict[str, Any] = {
            "id": service.short_id("msg"),
            "role": "user",
            "content": new_content,
            "createdAt": now,
        }
        if isinstance(orig.get("attachments"), list) and orig["attachments"]:
            edited_entry["attachments"] = orig["attachments"]
            if orig.get("agentAttachments"):
                edited_entry["agentAttachments"] = orig["agentAttachments"]

        prefix = messages[:edit_index]
        removed_count = len(messages) - 1 - edit_index
        chat["messages"] = prefix + [edited_entry]
        chat["completedTurnCount"] = service.completed_turn_count({"messages": prefix})
        chat["updatedAt"] = now
        chat.pop("pendingQuestion", None)

        await asyncio.to_thread(service.repository.write_one, chat, base_chat=base_chat)
        try:
            await asyncio.to_thread(
                truncate_context_before_user,
                service.run_manager.conversation_runtime,
                chat_id,
                user_ordinal,
            )
        except Exception:
            logger.exception("Failed to truncate ContextTree for in-place edit in %s", chat_id)

        project_id = str(chat.get("projectId") or "")
        await publish_chat_changed(chat_id, project_id, "message_edited")
        return {
            "ok": True,
            "messageId": edited_entry["id"],
            "removedCount": removed_count,
            "chat": service.public_chat_full(chat),
        }
