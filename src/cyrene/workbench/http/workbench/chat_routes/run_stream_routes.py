from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from cyrene.platform.attachments import resolve_managed_attachment_id, resolve_managed_attachment_path
from cyrene.workbench.chat.chat_guidance_service import (
    ChatGuidanceApplicationService,
    ChatGuidanceDependencies,
)
from cyrene.workbench.http import schemas as api_models
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext


async def _resolve_guidance_workspace(context, service, chat_id: str) -> tuple[str, dict[str, Any] | None]:
    chat = None
    try:
        repo = getattr(service, "repository", None)
        getter = getattr(repo, "get", None)
        if callable(getter):
            chat = await asyncio.to_thread(getter, chat_id)
    except Exception:
        chat = None
    if not isinstance(chat, dict):
        return "", None
    runtime_fn = getattr(context, "runtime", None)
    resolve_ws = getattr(service, "resolve_chat_workspace_dir", None)
    if not callable(runtime_fn) or not callable(resolve_ws):
        return "", chat
    try:
        routes = runtime_fn()
        project_store = await asyncio.to_thread(routes.read_store)
        project = routes.find_project(project_store, str(chat.get("projectId") or ""))
        if not project:
            return "", chat
        workspace_dir = resolve_ws(chat, project, routes.resolve_workspace_dir)
        return str(workspace_dir or ""), chat
    except Exception:
        return "", chat


async def _resolve_guidance_attachment(context, item):
    # Library references are resolved by the store. Never fall back to a
    # client-supplied path when the library lookup fails.
    nested = item.get("file") or {}
    if item.get("sourceKind") == "library" or isinstance(nested, dict) and nested.get("sourceKind") == "library":
        reference = {**item, "path": "", "file": {**nested, "path": ""} if isinstance(nested, dict) else {}}
        resolved = await context.resolve_library_file_payload(reference)
        return resolved if resolved.get("path") else None
    path = resolve_managed_attachment_id(item.get("id")) or resolve_managed_attachment_path(item.get("path"))
    if not path or not path.is_file():
        return None
    return {**item, "id": path.name, "path": str(path), "size": path.stat().st_size}


def register_run_stream_routes(
    router: APIRouter,
    context: ChatRouteContext,
) -> dict[str, Any]:
    service = context.service
    run_manager = service.run_manager
    guidance_service = ChatGuidanceApplicationService(
        ChatGuidanceDependencies(
            run_manager=run_manager,
            get_chat=service.repository.get,
            mutate_chat=service.repository.mutate_one,
            public_message=service.public_message,
            utc_now_iso=service.utc_now_iso,
            short_id=service.short_id,
        )
    )

    @router.get("/api/workbench/chats/{chat_id}/run-stream")
    async def api_workbench_chat_run_stream(chat_id: str, cursor: int = 0):
        """Reconnect to an existing streamed run without submitting a message."""
        run = run_manager.get(chat_id)
        if run is None and hasattr(run_manager, "get_replayable"):
            run = await asyncio.to_thread(run_manager.get_replayable, chat_id)
        if run is None:
            await asyncio.to_thread(service.settle_chat_running_status, chat_id)
            return localized_error_response(
                "This chat has no running reply.",
                "此对话当前没有正在生成的回复。",
                404,
                "chat_run_not_found",
            )
        return StreamingResponse(
            run_manager.stream(run, cursor=max(0, int(cursor or 0))),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache"},
        )

    @router.post("/api/workbench/chats/{chat_id}/interrupt")
    async def api_workbench_chat_interrupt(chat_id: str):
        """Cancel only this conversation's active Plugin-kernel run."""

        interrupted = run_manager.interrupt(str(chat_id))
        return {
            "ok": True,
            "interrupted": bool(interrupted),
            "chatId": str(chat_id),
        }

    @router.post("/api/workbench/chats/{chat_id}/runs/{run_id}/timing")
    async def api_workbench_chat_timing(
        chat_id: str,
        run_id: str,
        body_model: api_models.ChatTimingBody,
    ):
        """Attach the browser's paint boundary to the durable run timeline."""
        body = api_models.body_dict(body_model)
        run = await asyncio.to_thread(run_manager.get_replayable_by_run_id, str(run_id))
        if run is None or run.chat_id != str(chat_id):
            return localized_error_response(
                "Chat run not found.", "未找到对话运行。", 404, "chat_run_not_found"
            )
        allowed = {
            "click_send", "attach", "ack_received", "first_delta_received", "first_dom_paint",
        }
        raw_stages = body.get("stages") if isinstance(body.get("stages"), dict) else {}
        stages: dict[str, float] = {}
        for name, value in raw_stages.items():
            if str(name) not in allowed:
                continue
            try:
                stages[str(name)] = max(0.0, round(float(value), 3))
            except (TypeError, ValueError, OverflowError):
                continue
        if "click_send" not in stages and "attach" not in stages:
            # Older reconnecting clients report time since page startup.
            return {"ok": True}
        await run.publish(
            {
                "type": "chat_timing",
                "stage": "first_dom_paint" if "click_send" in stages else "attach_first_dom_paint",
                "source": "client",
                "serverElapsedMs": None,
                "clientRequestId": str(body.get("clientRequestId") or "")[:200],
                "clientStagesMs": stages,
            }
        )
        return {"ok": True}

    @router.post("/api/workbench/chats/{chat_id}/guidance")
    async def api_workbench_chat_guidance(
        chat_id: str,
        body_model: api_models.ChatGuidanceBody,
    ):
        body = api_models.body_dict(body_model)
        attachments = []
        for item in body_model.attachments:
            attachment = await _resolve_guidance_attachment(context, item)
            if attachment is None:
                return localized_error_response(
                    "Attachment unavailable. Please attach it again.",
                    "附件不可用，请重新添加。", 422, "attachment_unavailable",
                )
            attachments.append(attachment)
        public_viewer_selections: list[dict[str, Any]] = []
        agent_viewer_selections: list[dict[str, Any]] = []
        visual_attachments: list[dict[str, Any]] = []
        if body_model.viewerSelections:
            from cyrene.workbench.chat.viewer_selections import (
                normalize_and_resolve_viewer_selections,
            )

            workspace_dir, chat_snapshot = await _resolve_guidance_workspace(context, service, chat_id)
            public_viewer_selections, agent_viewer_selections, visual_attachments = (
                normalize_and_resolve_viewer_selections(
                    body_model.viewerSelections,
                    workspace_dir=workspace_dir,
                    chat=chat_snapshot,
                )
            )
        result = await guidance_service.submit(
            chat_id=chat_id,
            message=str(body.get("message") or "").strip(),
            client_request_id=str(body.get("clientRequestId") or "").strip(),
            attachments=attachments,
            viewer_selections=agent_viewer_selections,
            public_viewer_selections=public_viewer_selections,
            visual_attachments=visual_attachments,
        )
        if result.status_code != 200:
            code = str(
                result.payload.get("code")
                or ("chat_not_found" if result.status_code == 404 else "guidance_failed")
            )
            messages = {
                "guidance_empty": (
                    "A guidance message or attachment is required.",
                    "请输入引导消息或添加附件。",
                ),
                "chat_not_running": (
                    "This chat has no running reply to guide.",
                    "此对话当前没有可指导的运行中回复。",
                ),
                "guidance_persistence_failed": (
                    "The guidance could not be saved. Please try again.",
                    "无法保存指导消息，请重试。",
                ),
                "chat_not_found": ("Chat not found.", "未找到对话。"),
            }
            en, zh = messages.get(
                code,
                ("The guidance request failed.", "指导请求失败。"),
            )
            return localized_error_response(
                en,
                zh,
                result.status_code,
                code,
            )
        return result.payload

    return {"guide_chat": api_workbench_chat_guidance}
