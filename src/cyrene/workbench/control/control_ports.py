"""Direct Workbench application ports shared by Control and Remote APIs."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from cyrene.workbench.chat.chat_events import publish_chat_changed
from cyrene.workbench.chat.chat_guidance_service import (
    ChatGuidanceApplicationService,
    ChatGuidanceDependencies,
)
from cyrene.workbench.chat.chat_run_lifecycle_service import ChatRunDispatchResult
from cyrene.workbench.control.control_services import ControlServiceError
from cyrene.workbench.projects.project_services import ProjectApplicationService

logger = logging.getLogger(__name__)


def _body(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dict(dump(by_alias=True, exclude_none=True))
    raise ControlServiceError("invalid application command", status_code=400)


def _domain_result(value: Any) -> dict[str, Any]:
    if isinstance(value, ChatRunDispatchResult):
        payload = dict(value.payload or {})
        if value.status_code < 400:
            return payload
        raise ControlServiceError(
            str(payload.get("error") or "chat operation failed"),
            code=str(payload.get("code") or ""),
            status_code=value.status_code,
            payload=payload,
        )
    if isinstance(value, dict):
        return value
    raise ControlServiceError("application operation returned no domain payload", status_code=500)


class WorkbenchChatApplicationPort:
    """Chat commands that bypass FastAPI handlers and response objects."""

    def __init__(
        self,
        *,
        context: Any,
        send: Callable[..., Awaitable[Any]],
        answer: Callable[..., Awaitable[Any]],
    ) -> None:
        self.context = context
        self.service = context.service
        self.run_manager = self.service.run_manager
        self._send = send
        self._answer = answer
        self._guidance = ChatGuidanceApplicationService(ChatGuidanceDependencies(
            run_manager=self.run_manager,
            get_chat=self.service.repository.get,
            mutate_chat=self.service.repository.mutate_one,
            public_message=self.service.public_message,
            utc_now_iso=self.service.utc_now_iso,
            short_id=self.service.short_id,
        ))

    async def list(self, project_id: str) -> dict[str, Any]:
        payload = await asyncio.to_thread(self.service.repository.read_summaries)
        chats = [
            self.service.public_chat_light(item)
            for item in payload.get("chats") or []
            if isinstance(item, dict)
            and str(item.get("kind") or "chat") == "chat"
            and (not project_id or str(item.get("projectId") or "") == project_id)
        ]
        chats.sort(key=lambda item: str(item.get("updatedAt") or ""), reverse=True)
        return {"chats": chats}

    async def create(self, command: Any) -> dict[str, Any]:
        values = _body(command)
        project_id = str(values.get("project") or values.get("projectId") or "").strip()
        if not project_id:
            raise ControlServiceError("project is required", status_code=400)
        runtime = self.context.runtime()
        project = await asyncio.to_thread(runtime.find_project_lightweight, project_id)
        if not project:
            raise ControlServiceError("project not found", status_code=404)
        snapshot = await self.context.project_memory_snapshot(project_id)

        def persist() -> dict[str, Any]:
            payload = self.service.repository.read()
            chat = self.service.create_chat(
                project_id,
                str(values.get("title") or ""),
                runtime.get_model(),
                project_memory_snapshot=snapshot,
                soul_active=values.get("soulActive"),
                workspace_active=values.get("workspaceActive"),
                reasoning_effort=str(values.get("reasoningEffort") or ""),
            )
            payload.setdefault("chats", []).insert(0, chat)
            self.service.repository.write(payload)
            return chat

        chat = await asyncio.to_thread(persist)
        await publish_chat_changed(str(chat.get("id") or ""), project_id, "created")
        return {"ok": True, "chat": self.service.public_chat_full(chat)}

    async def get(self, chat_id: str) -> dict[str, Any]:
        chat = await asyncio.to_thread(self.service.repository.get, chat_id)
        if not chat:
            raise ControlServiceError("chat not found", status_code=404)
        return {"chat": self.service.public_chat_full(chat)}

    async def update(self, chat_id: str, command: Any) -> dict[str, Any]:
        values = _body(command)
        chat = await asyncio.to_thread(self.service.repository.get_metadata, chat_id)
        if not chat:
            raise ControlServiceError("chat not found", status_code=404)
        base = copy.deepcopy(chat)
        if "title" in values:
            chat["title"] = str(values.get("title") or "").strip()[:60] or chat.get("title")
            chat["titleLocked"] = True
        chat["updatedAt"] = self.service.utc_now_iso()
        chat = await asyncio.to_thread(self.service.repository.write_metadata, chat, base_metadata=base)
        if chat is None:
            raise ControlServiceError("chat not found", status_code=404)
        await publish_chat_changed(chat_id, str(chat.get("projectId") or ""), "updated")
        return {"ok": True, "chat": self.service.public_chat_light(chat)}

    async def delete(self, chat_id: str) -> dict[str, Any]:
        payload = await asyncio.to_thread(self.service.repository.read)
        chats = payload.get("chats") or []
        root = next((item for item in chats if str(item.get("id") or "") == chat_id), None)
        if root is None:
            raise ControlServiceError("chat not found", status_code=404)
        project_id = str(root.get("projectId") or "")
        removed = {chat_id, *[
            str(item.get("id") or "") for item in chats
            if str(item.get("kind") or "") == "side-chat"
            and str(item.get("parentChatId") or "") == chat_id
        ]}
        try:
            await self.service.terminate_chat_agents(removed)
            from cyrene.workbench.chat import chat_groups
            await chat_groups.remove_chat(chat_id, project_id)
        except Exception as exc:
            raise ControlServiceError("chat agents could not be terminated", status_code=503) from exc
        payload["chats"] = [item for item in chats if str(item.get("id") or "") not in removed]
        await asyncio.to_thread(self.service.repository.write, payload)
        await publish_chat_changed(chat_id, project_id, "deleted")
        for removed_chat_id in removed:
            try:
                await self.context.delete_chat_memory(removed_chat_id)
            except Exception:
                # Chat deletion is authoritative; a user-edited optional
                # Plugin must not resurrect the chat by failing its cleanup.
                logger.exception(
                    "Memory Plugin cleanup failed for deleted chat %s",
                    removed_chat_id,
                )
        return {"ok": True}

    async def send(self, chat_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _domain_result(await self._send(chat_id, body, detached=True))

    async def agent_message_admitted(self, chat_id: str, request_id: str) -> bool:
        return await self._message_admitted(chat_id, request_id, agent_originated=True)

    async def user_message_admitted(self, chat_id: str, request_id: str) -> bool:
        return await self._message_admitted(chat_id, request_id, agent_originated=False)

    async def _message_admitted(self, chat_id: str, request_id: str, *, agent_originated: bool) -> bool:
        """Read durable receiver evidence, never infer it from the transcript."""
        def read() -> bool:
            import sqlite3
            from contextlib import closing
            from cyrene.workbench.application.inbox import inbox_payload
            from cyrene.workbench.persistence.schema import connect as _pooled_connect

            with closing(_pooled_connect(self.service.repository._database())) as db:
                try:
                    rows = db.execute(
                        "SELECT payload_json FROM workbench_agent_inbox "
                        "WHERE session_id=? AND dedupe_key=? AND event_type='guidance'",
                        (chat_id, f"guidance:{request_id}"),
                    ).fetchall()
                except sqlite3.OperationalError as exc:
                    if "no such table" not in str(exc).lower():
                        raise
                    rows = []
            if any(bool(inbox_payload(row[0]).get("agent_originated")) == agent_originated for row in rows):
                return True
            runtime = self.run_manager.conversation_runtime
            if agent_originated:
                return runtime.has_admitted_agent_message(chat_id, request_id)
            return runtime.has_admitted_message(chat_id, request_id, agent_originated=False)
        return await asyncio.to_thread(read)

    async def dispatch_user_message(
        self, chat_id: str, message: str, *, client_request_id: str, expected_version: str,
    ) -> dict[str, Any]:
        """Admit a trusted UI submission as a normal human turn, with stable identity."""
        import json
        from cyrene.workbench.sessions.admission import session_admission

        if not message.strip() or not client_request_id:
            raise ControlServiceError("message and client request ID are required", status_code=422)

        async def wait_for_input():
            async with asyncio.timeout(20):
                while not await self.user_message_admitted(chat_id, client_request_id):
                    if self.run_manager.get(chat_id) is None:
                        raise ControlServiceError("Run ended before input admission.", status_code=503)
                    await asyncio.sleep(0.05)

        async def admit():
            with session_admission(self.service.repository._database(), chat_id):
                chat = await asyncio.to_thread(self.service.repository.get, chat_id)
                version = json.dumps([chat.get("createdAt", ""), chat.get("messageGeneration", 0)]) if chat else None
                if version != expected_version:
                    raise ControlServiceError("Target session was cleared or deleted.", status_code=410)
                if await self.user_message_admitted(chat_id, client_request_id):
                    return {"status": "admitted", "duplicate": True, "session_id": chat_id}
                # A run may finish between get() and guidance admission. Retry
                # against the new run state, keeping the same user request ID.
                for _ in range(3):
                    active = self.run_manager.get(chat_id)
                    if active is not None:
                        if active.events and active.events[0].get("clientRequestId") == client_request_id:
                            await wait_for_input()
                            return {"status": "admitted", "session_id": chat_id}
                        try:
                            result = await self.guide(chat_id, {"message": message, "clientRequestId": client_request_id})
                            return {**result, "status": "guided", "session_id": chat_id}
                        except ControlServiceError as exc:
                            if exc.code != "chat_not_running":
                                raise
                            continue
                    try:
                        result = await self.send(chat_id, {
                            "message": message, "clientRequestId": client_request_id,
                            "conversationSource": "card_submission", "stream": True,
                        })
                    except ControlServiceError as exc:
                        if exc.code == "chat_run_in_progress":
                            continue
                        raise
                    await wait_for_input()
                    return {**result, "status": "started", "session_id": chat_id}
                raise ControlServiceError("Conversation is changing; retry shortly.", status_code=409)

        task = asyncio.create_task(admit())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await task
            finally:
                raise

    async def dispatch_agent_message(
        self, chat_id: str, message: str, *, origin_session_id: str = "",
        client_request_id: str = "", agent_message_kind: str = "", expected_version: str | None = None,
    ) -> dict[str, Any]:
        from cyrene.workbench.sessions.admission import session_admission
        import json

        async def admit():
            with session_admission(self.service.repository._database(), chat_id):
                chat = await asyncio.to_thread(self.service.repository.get, chat_id)
                version = json.dumps([chat.get("createdAt", ""), chat.get("messageGeneration", 0)]) if chat else None
                if chat is None or (expected_version is not None and version != expected_version):
                    raise ControlServiceError("Target session was cleared or deleted.", status_code=410)
                if client_request_id and await self.agent_message_admitted(chat_id, client_request_id):
                    return {"status": "admitted", "session_id": chat_id, "duplicate": True}
                if chat.get("pendingQuestion"):
                    raise ControlServiceError("Target is awaiting user input.", status_code=409)
                return await self._dispatch_agent_message(
                    chat_id, message, origin_session_id=origin_session_id,
                    client_request_id=client_request_id,
                    agent_message_kind=agent_message_kind,
                )

        # Cancellation must not release exclusion while an off-thread write is
        # still capable of persisting an input into a newly cleared conversation.
        task = asyncio.create_task(admit())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await task
            finally:
                raise

    async def _dispatch_agent_message(
        self,
        chat_id: str,
        message: str,
        *,
        origin_session_id: str = "",
        client_request_id: str = "",
        agent_message_kind: str = "",
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Send one cross-session Agent message through the normal Chat kernel."""

        text = str(message or "").strip()
        if not text:
            raise ControlServiceError("message is required", status_code=400)
        request_id = str(client_request_id or "").strip()
        if not request_id:
            from uuid import uuid4

            request_id = f"agent_session_{uuid4().hex}"
        origin = str(origin_session_id or "").strip()

        async def guide_active() -> dict[str, Any]:
            if request_id.startswith("assistant_followup_"):
                raise ControlServiceError("Private check waits for the active turn.", status_code=409)
            result = await self._guidance.submit(
                chat_id=chat_id,
                message=text,
                client_request_id=request_id,
                agent_originated=True,
                origin_session_id=origin,
                agent_message_kind=agent_message_kind,
                attachments=attachments,
            )
            if result.status_code >= 400:
                raise ControlServiceError(
                    str(result.payload.get("error") or "guidance failed"),
                    code=str(result.payload.get("code") or ""),
                    status_code=result.status_code,
                    payload=result.payload,
                )
            return {
                **result.payload,
                "status": "guided",
                "session_id": str(chat_id),
                "run_id": str(result.payload.get("runId") or ""),
            }

        active = self.run_manager.get(chat_id)
        if active is not None:
            # A retry may observe the run created by its own earlier attempt
            # before that run has mounted input. Do not also enqueue guidance.
            if active.events and active.events[0].get("clientRequestId") == request_id:
                await self._wait_agent_message_admission(chat_id, request_id, active.run_id)
                return {"status": "admitted", "session_id": chat_id, "run_id": active.run_id}
            return await guide_active()
        try:
            payload = await self.send(
                chat_id,
                {
                    "message": text,
                    "clientRequestId": request_id,
                    "conversationSource": "agent_session",
                    "agentOriginated": True,
                    "sourceSessionId": origin,
                    "agentMessageKind": agent_message_kind,
                    "attachments": attachments or [],
                    "stream": True,
                },
            )
        except ControlServiceError as exc:
            if exc.status_code == 409 or exc.code == "chat_run_in_progress":
                return await guide_active()
            raise
        run_id = str(payload.get("run_id") or payload.get("runId") or "")
        await self._wait_agent_message_admission(chat_id, request_id, run_id)
        return {
            **payload,
            "status": "started",
            "session_id": str(chat_id),
            "run_id": run_id,
        }

    async def _wait_agent_message_admission(self, chat_id: str, request_id: str, run_id: str = "") -> None:
        # HTTP 202 only means an in-memory runner exists. Wait for its input
        # commit, independently of whether the eventual model call succeeds.
        async with asyncio.timeout(20):
            while not await self.agent_message_admitted(chat_id, request_id):
                active = self.run_manager.get(chat_id)
                if active is None or (run_id and active.run_id != run_id):
                    # Admission may have committed while the last read was in flight.
                    if await self.agent_message_admitted(chat_id, request_id):
                        return
                    run = self.run_manager.get_replayable_by_run_id(run_id) if run_id else None
                    if run and run.chat_id == chat_id and run.done.is_set() and (run.outcome or {}).get("kind") == "error":
                        event = next((e for e in reversed(run.events) if e.get("type") == "error"), {})
                        reason = event.get("code") or event.get("error") or run.termination_reason
                        raise ControlServiceError(
                            f"Task update was not accepted by run {run_id}: {reason}.",
                            code="agent_input_rejected", status_code=422,
                        )
                    raise ControlServiceError("Agent run ended before input admission.", status_code=503)
                await asyncio.sleep(0.05)

    async def guide(self, chat_id: str, command: Any) -> dict[str, Any]:
        values = _body(command)
        raw_watermark = values.get("spokenWatermark") or values.get("spoken_watermark")
        result = await self._guidance.submit(
            chat_id=chat_id,
            message=str(values.get("message") or "").strip(),
            client_request_id=str(values.get("clientRequestId") or "").strip(),
            attachments=values.get("attachments") if isinstance(values.get("attachments"), list) else None,
            delivery_mode=str(values.get("deliveryMode") or values.get("delivery_mode") or "").strip(),
            generation=int(values.get("generation") or 0),
            spoken_watermark=dict(raw_watermark) if isinstance(raw_watermark, Mapping) else None,
        )
        if result.status_code != 200:
            raise ControlServiceError(
                str(result.payload.get("error") or "guidance failed"),
                code=str(result.payload.get("code") or ""),
                status_code=result.status_code,
                payload=result.payload,
            )
        return result.payload

    async def answer(self, chat_id: str, command: Any) -> dict[str, Any]:
        return _domain_result(await self._answer(chat_id, _body(command)))


class WorkbenchProjectApplicationPort:
    def __init__(self, projects: ProjectApplicationService) -> None:
        self.projects = projects

    async def list_projects(self) -> list[dict[str, Any]]:
        payload = await self.projects.list("summary")
        return [item for item in payload.get("projects") or [] if isinstance(item, dict)]

__all__ = [
    "WorkbenchChatApplicationPort", "WorkbenchProjectApplicationPort",
]
