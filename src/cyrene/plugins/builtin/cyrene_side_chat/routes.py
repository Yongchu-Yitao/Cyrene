"""HTTP routes owned by the cyrene_side_chat plugin pack."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from cyrene.workbench.http.errors import localized_error_response

from .service import SideChatService


class SideChatCreateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    quote: str = Field(default="", max_length=12_000)
    title: str | None = Field(default=None, max_length=160)
    sourceMessageId: str = Field(default="", max_length=160)
    anchorCreatedAt: str = Field(default="", max_length=80)
    anchorUserTurns: int | None = Field(default=None, ge=0, le=100_000)


def register_side_chat_routes(router: APIRouter, service: SideChatService) -> None:
    """Register indexed O(1) side-chat routes on the plugin router."""

    @router.get("/api/workbench/chats/{chat_id}/side-chats")
    async def api_workbench_list_side_chats(chat_id: str, window: int | None = None):
        items = await asyncio.to_thread(
            service.list_for_parent,
            chat_id,
            window=window,
        )
        if items is None:
            return localized_error_response(
                "Chat not found.", "未找到对话。", 404, "chat_not_found"
            )
        return {"sideChats": items}

    @router.post("/api/workbench/chats/{chat_id}/side-chats")
    async def api_workbench_create_side_chat(chat_id: str, body: SideChatCreateBody):
        created = await asyncio.to_thread(
            service.create,
            chat_id,
            quote=body.quote,
            title=str(body.title or ""),
            source_message_id=body.sourceMessageId,
            anchor_created_at=body.anchorCreatedAt,
            anchor_user_turns=body.anchorUserTurns,
        )
        if created is None:
            return localized_error_response(
                "Chat not found.", "未找到对话。", 404, "chat_not_found"
            )
        full_chat, light_chat, project_id = created
        await service.publish_side_chat_event(
            "created",
            chat_id,
            str(full_chat.get("id") or ""),
            project_id,
            side_chat=light_chat,
        )
        return {"ok": True, "sideChat": full_chat}


__all__ = ["SideChatCreateBody", "register_side_chat_routes"]
