"""Workbench project notification HTTP adapters."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from cyrene.core.plugin import PluginRegistryError
from cyrene.plugins.application import application_plugin_scope
from cyrene.plugins.notifications import get_notification_hub
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.projects.project_services import ProjectApplicationService
from cyrene.workbench.http import schemas as api_models


def register_project_notification_routes(
    router: APIRouter,
    projects: ProjectApplicationService,
) -> None:
    @router.get("/api/workbench/notifications")
    async def api_workbench_notifications(
        tab: str = "all",
        limit: int = 80,
        visible_chat_id: str = "",
        visible_session_id: str = "",
    ):
        # Listing can also retire notifications for the currently visible
        # conversation, which is a synchronous SQLite write.  Keep its busy
        # wait off the shared ASGI event loop so one contended notification
        # poll cannot freeze chat streams and unrelated requests.
        return await asyncio.to_thread(
            projects.notifications,
            tab=tab,
            limit=limit,
            visible_chat_id=visible_chat_id,
            visible_session_id=visible_session_id,
        )

    @router.post("/api/workbench/notifications/read")
    async def api_workbench_notifications_read(body: api_models.NotificationsReadBody):
        return await asyncio.to_thread(
            projects.mark_notifications_read,
            body.ids,
            mark_all=body.markAll,
        )

    @router.post("/api/workbench/notifications/{notification_id}/actions/{action_id}")
    async def api_workbench_notification_action(
        notification_id: str,
        action_id: str,
        request: Request,
    ):
        project_id = ""
        try:
            raw = await request.body()
            if raw:
                body = await request.json()
                if isinstance(body, dict):
                    project_id = str(body.get("project_id") or "").strip()
        except Exception:
            project_id = ""
        try:
            return await get_notification_hub().invoke_action(
                notification_id,
                action_id,
                project_id=project_id,
            )
        except LookupError:
            return localized_error_response(
                "Notification action not found.",
                "未找到该通知操作。",
                404,
                "notification_action_not_found",
            )
        except (PluginRegistryError, RuntimeError, ValueError):
            return localized_error_response(
                "Could not execute the notification action.",
                "无法执行该通知操作。",
                400,
                "notification_action_failed",
            )

    @router.post("/api/workbench/notifications/{notification_id}/dismiss")
    async def api_workbench_notification_dismiss(notification_id: str):
        return await get_notification_hub().dismiss(notification_id)

    @router.get("/api/workbench/notifications/channels")
    async def api_workbench_notification_channels():
        host = application_plugin_scope()
        contributions = host.workbench_contributions() if host is not None else {}
        return {
            "ok": True,
            "builtin_channels": [
                {"id": "in_app", "title": "In-App", "configured": True},
                {"id": "desktop", "title": "Desktop", "configured": True},
                {"id": "webhook", "title": "Webhook", "configured": True},
                {"id": "telegram", "title": "Telegram", "configured": True},
                {"id": "wechat", "title": "WeChat", "configured": True},
            ],
            "plugin_channels": list(contributions.get("notification_channels") or []),
            "plugin_categories": list(contributions.get("notification_categories") or []),
        }


__all__ = ["register_project_notification_routes"]
