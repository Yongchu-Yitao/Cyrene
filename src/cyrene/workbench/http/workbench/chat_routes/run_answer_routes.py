from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from cyrene.core.plugin.permission_grants import is_permission_question, permission_choice
from cyrene.localization import app_language, localized
from cyrene.workbench.chat.chat_events import publish_chat_changed
from cyrene.workbench.chat.chat_runs import ChatRun
from cyrene.workbench.chat.chat_usage import runtime_model_message_fields, generation_message_fields
from cyrene.workbench.persistence.document_merge import plain as _clone_json
from cyrene.workbench.http import schemas as api_models
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext

logger = logging.getLogger(__name__)


def _select_answer_permission_mode(
    chat: dict[str, Any],
    requested_mode: str,
    allowed_modes,
) -> tuple[str, bool]:
    is_side_agent = str(chat.get("kind") or "") == "side-chat"
    stored_mode = str(chat.get("permissionMode") or "").strip().lower()
    selected = requested_mode or stored_mode
    mode = selected if selected in allowed_modes else "default"
    chat["permissionMode"] = mode
    return mode, is_side_agent


def _answer_message(
    answer_text: str,
    question_id: str,
    now: str,
    short_id,
) -> dict[str, Any]:
    return {
        "id": short_id("msg"),
        "role": "user",
        "content": answer_text,
        "createdAt": now,
        "answerToQuestionId": question_id,
    }


class ChatAnswerController:
    def __init__(self, context: ChatRouteContext):
        self.context = context
        self._workspace_tasks: set[asyncio.Task[Any]] = set()

    def _schedule_workspace_finalize(self, **kwargs: Any) -> None:
        task = asyncio.create_task(self.context.service.finalize_workspace_changes(**kwargs))
        self._workspace_tasks.add(task)
        task.add_done_callback(self._workspace_tasks.discard)

    async def answer(self, chat_id: str, body: dict[str, Any]):
        return await _AnswerOperation(self.context, chat_id, body, controller=self).execute()


class _AnswerOperation:
    def __init__(
        self,
        context: ChatRouteContext,
        chat_id: str,
        body: dict[str, Any],
        *,
        controller: ChatAnswerController | None = None,
    ):
        self.context = context
        self.controller = controller
        self.service = context.service
        self.chat_id = chat_id
        self.body = body
        self.question_id = str(body.get("question_id") or "").strip()
        self.answer_text = str(body.get("answer") or body.get("selected_option") or "").strip()
        self.ui_instance_id = str(body.get("uiInstanceId") or "").strip()
        self.wants_stream = bool(body.get("stream"))
        self.processing_started_at = time.monotonic()
        self.language = app_language()
        self.is_permission_question = False
        self.answer_entry: dict[str, Any] | None = None
        self._answer_persisted = False
        self._answer_persisted_event = asyncio.Event()

    @property
    def answer_persisted(self) -> bool:
        return bool(getattr(self, "_answer_persisted", False))

    @answer_persisted.setter
    def answer_persisted(self, value: bool) -> None:
        flag = bool(value)
        self._answer_persisted = flag
        event = getattr(self, "_answer_persisted_event", None)
        if event is not None:
            if flag:
                event.set()
            else:
                event.clear()

    async def execute(self):
        from cyrene.core.permission import PERMISSION_MODES

        self.requested_mode = str(self.body.get("mode") or "").strip().lower()
        error = await self._prepare(PERMISSION_MODES)
        if error is not None:
            return error

        async def runner(run: ChatRun) -> None:
            await self._run(run)

        ack: dict[str, Any] = {"type": "ack", "chatId": self.chat_id}
        if self.is_permission_question and self.turn_id:
            ack["turnUserMessageId"] = self.turn_id
        run, is_new = self.service.run_manager.start_or_get(
            self.chat_id,
            ack,
            runner,
            stream=self.wants_stream,
            settler=self._publish_settled,
        )
        if not is_new:
            return localized_error_response(
                "This chat already has a reply in progress.",
                "此对话已有回复正在生成。",
                409,
                "chat_run_in_progress",
                language=self.language,
            )
        self.run = run
        if self.body.get("agentOriginated") and self.body.get("background"):
            # Do not acknowledge a purely in-memory runner to the durable caller.
            async with asyncio.timeout(20):
                if not self.answer_persisted:
                    if run.done.is_set():
                        return self._response(run)
                    persisted_wait = asyncio.create_task(self._answer_persisted_event.wait())
                    done_wait = asyncio.create_task(run.done.wait())
                    try:
                        _done, pending = await asyncio.wait(
                            (persisted_wait, done_wait),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for waiter in pending:
                            waiter.cancel()
                        if pending:
                            await asyncio.gather(*pending, return_exceptions=True)
                    except BaseException:
                        persisted_wait.cancel()
                        done_wait.cancel()
                        await asyncio.gather(
                            persisted_wait,
                            done_wait,
                            return_exceptions=True,
                        )
                        raise
                    if not self.answer_persisted:
                        return self._response(run)
            return {"session_id": self.chat_id, "question_id": self.question_id, "status": "answer_submitted"}
        if self.wants_stream:
            return StreamingResponse(
                self.service.run_manager.stream(run),
                media_type="application/x-ndjson",
                headers={"Cache-Control": "no-cache"},
            )
        await run.done.wait()
        return self._response(run)

    def _apply_pending_context(
        self,
        pending: dict[str, Any],
        checkpoint: Mapping[str, Any],
    ) -> None:
        self.pending = pending
        self.retry = bool(pending.get("retry"))
        self.boost_active = bool(pending.get("boostActive"))
        self.turn_id = str(pending.get("turnId") or "")
        self.original_request = str(pending.get("originalUserMessage") or "")
        if not self.turn_id:
            raise RuntimeError("pending ContextTree question has no turn identity")
        self.agent_run_id = str(checkpoint.get("run_id") or "")

    async def _prepare(self, permission_modes):
        if not self.question_id or not self.answer_text:
            return localized_error_response(
                "A question ID and answer are required.",
                "缺少问题 ID 或回答。",
                400,
                "answer_required",
                language=self.language,
            )
        self.chat = await asyncio.to_thread(
            self.service.repository.get,
            self.chat_id,
        )
        if not self.chat:
            return localized_error_response(
                "Chat not found.",
                "未找到对话。",
                404,
                "chat_not_found",
                language=self.language,
            )
        self.base_chat = _clone_json(self.chat)
        self.mode, self.is_side_agent = _select_answer_permission_mode(
            self.chat,
            self.requested_mode,
            permission_modes,
        )
        checkpoint = await asyncio.to_thread(
            self.service.run_manager.conversation_runtime.context_checkpoint,
            self.chat_id,
        )
        pending_value = (
            checkpoint.get("pending_question")
            if isinstance(checkpoint, dict)
            and checkpoint.get("status") == "awaiting_user"
            else None
        )
        pending = (
            pending_value.as_dict()
            if hasattr(pending_value, "as_dict")
            else None
        )
        if not pending or str(pending.get("id") or "") != self.question_id:
            return localized_error_response(
                "No matching pending question was found.",
                "未找到匹配的待回答问题。",
                409,
                "pending_question_not_found",
                language=self.language,
            )
        if self.body.get("agentOriginated"):
            if pending.get("kind", "clarification") != "clarification":
                return localized_error_response("Human authorization required.", "需要用户授权。", 403, "human_authorization_required")
            self.answer_text = "[Answer from assistant session " + str(self.body.get("sourceSessionId") or "") + "; not new human authorization]\n" + self.answer_text
        self.answer_label = self.answer_text
        self.is_permission_question = is_permission_question(pending)
        options = pending.get("options") or ()
        if any(isinstance(option, dict) and "decision" in option for option in options):
            selected = permission_choice(options, self.answer_text)
            if selected is None:
                return localized_error_response(
                    "Choose an option from the current permission request.",
                    "请从当前权限请求中选择一个选项。",
                    400, "invalid_permission_option", language=self.language,
                )
            self.answer_label = selected["label"]
            self.is_permission_question = True
        self._apply_pending_context(pending, checkpoint)
        self.routes = self.context.runtime()
        self.project_id = str(self.chat.get("projectId") or "")
        store = await asyncio.to_thread(self.routes.read_store)
        self.project = self.routes.find_project(store, self.project_id)
        if not self.project:
            return localized_error_response(
                "Project not found.",
                "未找到项目。",
                404,
                "project_not_found",
                language=self.language,
            )
        try:
            self.workspace_dir = self.service.resolve_chat_workspace_dir(
                self.chat,
                self.project,
                self.routes.resolve_workspace_dir,
            )
        except ValueError:
            logger.warning(
                "Invalid workspace configuration for chat %s",
                self.chat_id,
                exc_info=True,
            )
            return localized_error_response(
                "The workspace configuration is invalid.",
                "工作区配置无效。",
                400,
                "invalid_workspace",
                language=self.language,
            )
        return None

    async def _persist_answer(self, run: ChatRun) -> None:
        self.now = self.service.utc_now_iso()
        is_permission = bool(getattr(self, "is_permission_question", False))
        if is_permission:
            self.answer_entry = None
        else:
            self.answer_entry = _answer_message(
                self.answer_label,
                self.question_id,
                self.now,
                self.service.short_id,
            )
            if self.body.get("agentOriginated"):
                self.answer_entry.update(agentOriginated=True, sourceSessionId=self.body.get("sourceSessionId"), clientRequestId=self.body.get("clientRequestId"))
            self.service.merge_chat_messages_chronologically(
                self.chat,
                [self.answer_entry],
            )
        self.chat["status"] = "running"
        self.chat.pop("pendingQuestion", None)
        self.service.mark_user_activity(self.chat, self.now)
        await asyncio.to_thread(
            self.service.repository.write_one,
            self.chat,
            base_chat=self.base_chat,
        )
        # From this point on cancellation must consume the answered question.
        # Set the marker before any more await points so cleanup reflects the
        # durable write rather than how far the preparation happened to get.
        self.answer_persisted = True
        running_summary = self.service.public_chat_light(self.chat)
        # The answer is durable; list/detail refreshes must not revive its card.
        running_summary["pendingQuestion"] = None
        changed_kwargs: dict[str, Any] = {
            "run_status": "running",
            "chatSummary": running_summary,
        }
        if self.answer_entry is not None:
            changed_kwargs["userMessage"] = self.service.public_message(self.answer_entry)
        await publish_chat_changed(
            self.chat_id,
            self.project_id,
            "answer_submitted",
            **changed_kwargs,
        )
        if self.wants_stream:
            ack_event: dict[str, Any] = {"type": "ack", "chatId": self.chat_id}
            if self.answer_entry is not None:
                ack_event["userMessage"] = self.service.public_message(self.answer_entry)
            elif getattr(self, "turn_id", ""):
                ack_event["turnUserMessageId"] = self.turn_id
            await run.publish(ack_event)
        self.changes_before = await self.service.capture_workspace_changes_baseline(
            self.workspace_dir,
            self.agent_run_id or run.run_id,
        )
        from cyrene.platform.host_bridge import resolve_conversation_source

        self.conversation_source = await resolve_conversation_source(self.ui_instance_id)

    async def _run(self, run: ChatRun) -> None:
        self.changes_before = None
        self.answer_persisted = False
        try:
            await self._persist_answer(run)
            result = await self._resume_agent(run)
            run.status = "finishing"
            status = str(result.status or "completed")
            if status == "awaiting_user" or self.controller is None:
                await self.service.finalize_workspace_changes(
                    chat_id=self.chat_id,
                    run_id=result.run_id,
                    workspace_dir=self.workspace_dir,
                    before=self.changes_before,
                    status=status,
                    run=run,
                )
            else:
                self.controller._schedule_workspace_finalize(
                    chat_id=self.chat_id,
                    run_id=result.run_id,
                    workspace_dir=self.workspace_dir,
                    before=self.changes_before,
                    status=status,
                )
            flush_live = getattr(run, "flush_live_checkpoints", None)
            if callable(flush_live):
                await flush_live()
            if status == "awaiting_user":
                payload = await self._handle_awaiting_user(result)
                run.outcome = {
                    "kind": "awaiting",
                    "pending": payload.get("pendingQuestion"),
                    "assistantMessages": payload.get("assistantMessages") or [],
                    "payload": payload,
                }
                if self.wants_stream:
                    await run.publish(
                        {
                            "type": "awaiting_user",
                            "pending_question": payload.get("pendingQuestion"),
                            "assistantMessages": payload.get("assistantMessages") or [],
                        }
                    )
                return

            payload = await self._handle_reply(result)
            run.outcome = {"kind": "reply", "payload": payload}
            if self.wants_stream:
                if hasattr(run, "saw_reply_start"):
                    saw_start = bool(run.saw_reply_start)
                    saw_done = bool(run.saw_reply_done)
                else:
                    event_types = {str(event.get("type") or "") for event in run.events}
                    saw_start = "reply_start" in event_types
                    saw_done = "reply_done" in event_types
                if not saw_start:
                    await run.publish({"type": "reply_start"})
                if not saw_done:
                    text = str((payload.get("assistantMessage") or {}).get("content") or "")
                    if text:
                        await run.publish({"type": "reply_delta", "delta": text})
                    await run.publish({"type": "reply_done", "response": text})
                await run.publish(
                    {
                        "type": "saved",
                        "assistantMessage": payload.get("assistantMessage") or {},
                        "assistantMessages": payload.get("assistantMessages") or [],
                        "chatSummary": payload.get("chatSummary") or {},
                    }
                )
        except asyncio.CancelledError:
            if not run.outcome:
                run.outcome = {"kind": "interrupted"}
            if not run.termination_reason:
                run.termination_reason = "user_interrupted"
            await self._handle_cancelled(run)
            raise
        except Exception as exc:
            await self._handle_error(run, exc)

    def _attachment_path_map(self) -> dict[str, str]:
        from pathlib import Path

        paths: dict[str, str] = {}
        for message in self.chat.get("messages") or ():
            if not isinstance(message, dict):
                continue
            attachments = message.get("agentAttachments")
            for item in attachments if isinstance(attachments, list) else ():
                if not isinstance(item, dict):
                    continue
                full_path = str(item.get("path") or "").strip()
                if not full_path:
                    continue
                name = Path(full_path).name
                paths[name] = full_path
                parts = name.split("_", 1)
                if len(parts) == 2:
                    paths[parts[1]] = full_path
                attachment_id = str(item.get("id") or "").strip()
                if attachment_id:
                    paths[attachment_id] = full_path
        return paths

    async def _resume_agent(self, run: ChatRun):
        from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig

        memory_snapshot = await asyncio.to_thread(
            self.service.ensure_chat_memory_snapshot,
            self.chat,
        )
        input_context = await asyncio.to_thread(
            self.service.resolve_composer_input_context,
            self.chat,
            self.workspace_dir,
            strict=True,
        )
        config = ConversationConfig(
            session_id=self.chat_id,
            workspace_dir=self.workspace_dir,
            db_path=self.context.db_path,
            bot=self.context.bot,
            host_chat_id=self.routes.chat_id,
            client_request_id=str(self.pending.get("clientRequestId") or ""),
            permission_mode=self.mode,
            public_user_message=self.original_request,
            attachment_paths=self._attachment_path_map(),
            remote_device_ids=tuple(input_context["remoteDeviceIds"]),
            soul_enabled=bool(input_context["soulActive"]),
            workspace_enabled=bool(input_context["workspaceActive"]),
            context_activations=dict(input_context["contextActivations"]),
            resolved_context_activations=dict(
                input_context["resolvedContextActivations"]
            ),
            project_id=self.project_id,
            project_memory_snapshot=memory_snapshot,
            session_title=str(self.chat.get("title") or ""),
            memory_write_enabled=not self.is_side_agent,
            memory_trigger_enabled=not self.is_side_agent,
            memory_archive_enabled=True,
            memory_short_term_enabled=self.service.chat_short_term_memory_active(
                self.chat
            ),
            memory_project_enabled=self.service.chat_project_memory_active(
                self.chat
            ),
            retry=self.retry,
            completed_turn_count=self.service.next_completed_turn_count(
                {
                    "completedTurnCount": int(
                        self.chat.get("completedTurnCount") or 0
                    )
                },
                retry=self.retry,
                is_side_agent=self.is_side_agent,
            ),
            response_capabilities=("interactive_blocks",),
            ui_instance_id=self.ui_instance_id,
            conversation_source=self.conversation_source,
            guidance_channel=run.guidance_channel,
            chat_metadata=self.chat,
            boost_active=bool(
                not self.is_side_agent
                and (getattr(self, "boost_active", False) or bool(self.chat.get("boostActive")))
            ),
            keep_warm_for_commit=True,
        )
        result = await self.service.run_manager.conversation_runtime.answer(
            config,
            self.question_id,
            self.answer_text,
            publish=run.publish,
        )
        self._project_plan(run, result)
        return result

    def _project_plan(self, run: ChatRun, result: Any) -> None:
        plan = result.active_plan
        if hasattr(run, "latest_plan"):
            if isinstance(run.latest_plan, dict):
                plan = run.latest_plan
        else:
            for event in run.events:
                if str(event.get("type") or "") not in {"plan", "plan_progress"}:
                    continue
                payload = event.get("payload") if isinstance(event.get("payload"), dict) else event
                candidate = payload.get("plan") if isinstance(payload, dict) else None
                if isinstance(candidate, dict):
                    plan = candidate
        self.active_plan = _clone_json(plan) if isinstance(plan, dict) else None

    async def _handle_cancelled(self, run: ChatRun) -> None:
        release_idle = getattr(
            self.service.run_manager.conversation_runtime,
            "release_idle_bridge",
            None,
        )
        if callable(release_idle):
            await release_idle(self.chat_id)
        await self.service.finalize_workspace_changes(
            chat_id=self.chat_id,
            run_id=run.run_id,
            workspace_dir=self.workspace_dir,
            before=self.changes_before,
            status="cancelled",
            run=run,
        )
        if self.answer_persisted:
            await asyncio.to_thread(self._clear_answered_pending)

    def _clear_answered_pending(self) -> None:
        def clear(chat: dict[str, Any]) -> None:
            chat.pop("pendingQuestion", None)
            chat["status"] = "idle"
            chat["updatedAt"] = self.service.utc_now_iso()

        mutate = getattr(self.service.repository, "mutate_metadata", self.service.repository.mutate_one)
        mutate(self.chat_id, clear)

    async def _handle_error(self, run: ChatRun, exc: Exception) -> None:
        release_idle = getattr(
            self.service.run_manager.conversation_runtime,
            "release_idle_bridge",
            None,
        )
        if callable(release_idle):
            await release_idle(self.chat_id)
        await self.service.finalize_workspace_changes(
            chat_id=self.chat_id,
            run_id=run.run_id,
            workspace_dir=self.workspace_dir,
            before=self.changes_before,
            status="error",
            run=run,
        )
        logger.exception(
            "Workbench chat answer-resume failed for %s",
            self.chat_id,
        )
        run.outcome = {"kind": "error", "exc": exc}
        if self.answer_persisted:
            await asyncio.to_thread(self._clear_answered_pending)
        if self.wants_stream:
            await run.publish(
                {
                    "type": "error",
                    "error": "answer_resume_failed",
                    "message": localized(
                        "The Agent could not continue this answer.",
                        "Agent 无法继续处理此回答。",
                        language=self.language,
                    ),
                    **self.service.chat_error_metadata(exc),
                }
            )

    def _load_chat_summary(self) -> dict[str, Any]:
        getter = getattr(self.service.repository, "get_metadata", self.service.repository.get)
        chat = getter(self.chat_id)
        return self.service.public_chat_light(chat) if chat else {}

    def _runtime_timeline(self, result: Any, model: str) -> list[dict[str, Any]]:
        now = self.service.utc_now_iso()
        active_run = getattr(self, "run", None)
        timeline = getattr(active_run, "timeline", None)
        records = timeline.messages() if timeline is not None else []
        if not records:
            records = result.activity_messages or ()
        messages = [
            _clone_json(dict(item))
            for item in records
            if isinstance(item, dict)
        ]
        for item in messages:
            item.setdefault("model", model)
            item.setdefault("createdAt", now)
        return messages

    def _runtime_message_fields(self, result: Any) -> dict[str, Any]:
        fields = runtime_model_message_fields(result.usage, result.latest_request_usage, dict(result.model_identity or {}))
        fields.update(generation_message_fields(
            float(result.generation_duration_ms) if result.generation_duration_ms is not None and result.generation_duration_ms > 0 else None,
            float(result.output_tokens_per_second) if result.output_tokens_per_second is not None and result.output_tokens_per_second > 0 else None,
        ))
        return fields

    async def _handle_awaiting_user(self, result: Any) -> dict[str, Any]:
        pending_value = result.pending_question
        if pending_value is None:
            raise RuntimeError("Agent paused without a pending question")
        pending = pending_value.as_dict()
        if str(pending.get("turnId") or "") != self.turn_id:
            raise RuntimeError("pending ContextTree question changed turn identity")
        model = str(result.model or self.chat.get("model") or "")
        additions = self._runtime_timeline(result, model)
        if not is_permission_question(pending):
            question = self.service.pending_question_message(
                pending,
                usage=dict(result.usage or {}),
                latest_request_usage=dict(result.latest_request_usage or {}),
                model=model,
            )
            question.update(
                {
                    "runId": str(getattr(result, "run_id", "") or ""),
                    "contextNodeId": str(getattr(result, "node_id", "") or ""),
                }
            )
            additions.append(question)
        fresh_chat = await asyncio.to_thread(self.service.repository.get, self.chat_id)
        if not fresh_chat:
            raise RuntimeError("chat disappeared while saving pending question")
        base_chat = _clone_json(fresh_chat)
        self.service.merge_chat_messages_chronologically(fresh_chat, additions)
        fresh_chat["pendingQuestion"] = pending
        fresh_chat["status"] = "idle"
        fresh_chat["lastModel"] = model
        if isinstance(self.active_plan, dict):
            fresh_chat["activePlan"] = _clone_json(self.active_plan)
        fresh_chat["updatedAt"] = self.service.utc_now_iso()
        commit_event = self._conversation_commit_event(
            result,
            status="awaiting_user",
            assistant_text="",
            completed_turn_count=int(fresh_chat.get("completedTurnCount") or 0),
        )
        await asyncio.to_thread(
            self.service.repository.write_one,
            fresh_chat,
            base_chat=base_chat,
            commit_event=commit_event,
        )
        self._kick_commit_outbox()
        public_additions = [self.service.public_message(item) for item in additions]
        response: dict[str, Any] = {
            "ok": True,
            "awaitingUser": True,
            "runId": result.run_id,
            "pendingQuestion": pending,
            "assistantMessages": public_additions,
            "chatSummary": self.service.public_chat_light(fresh_chat),
        }
        if self.answer_entry is not None:
            response["userMessage"] = self.service.public_message(self.answer_entry)
        return response

    async def _handle_reply(self, result: Any) -> dict[str, Any]:
        fresh_chat = await asyncio.to_thread(
            self.service.repository.get,
            self.chat_id,
        )
        if not fresh_chat:
            raise RuntimeError("chat disappeared while resuming its answer")
        model = str(result.model or fresh_chat.get("model") or "")
        timeline = self._runtime_timeline(result, model)
        assistant = self._assistant_message(result, model)
        final = next(
            (
                item
                for item in reversed(timeline)
                if item.get("role") == "assistant"
                and not item.get("activityCard")
                and not item.get("intermediate")
                and not item.get("notificationCard")
            ),
            None,
        )
        if final is not None:
            assistant = {**assistant, **final, "status": "completed"}
            timeline = [item for item in timeline if item.get("id") != final.get("id")]
        saved_messages = [*timeline, assistant]
        await self._persist_completed_reply(
            fresh_chat,
            saved_messages,
            assistant,
            result,
        )
        self._kick_commit_outbox()
        summary = await asyncio.to_thread(self._load_chat_summary)
        # ChatRunManager records lastRun immediately after the runner returns.
        # Keep the terminal stream projection accurate during that tiny gap.
        summary["runStatus"] = "completed"
        response: dict[str, Any] = {
            "ok": True,
            "awaitingUser": False,
            "runId": result.run_id,
            "assistantMessage": self.service.public_message(assistant),
            "assistantMessages": [self.service.public_message(item) for item in saved_messages],
            "chatSummary": summary,
        }
        if self.answer_entry is not None:
            response["userMessage"] = self.service.public_message(self.answer_entry)
        return response

    def _assistant_message(
        self,
        result: Any,
        model: str,
    ) -> dict[str, Any]:
        message: dict[str, Any] = {
            "id": self.service.short_id("msg"),
            "role": "assistant",
            "content": str(result.text or ""),
            "createdAt": self.service.utc_now_iso(),
            "model": model,
            "runId": str(getattr(result, "run_id", "") or ""),
            "contextNodeId": str(getattr(result, "node_id", "") or ""),
            "processingDurationMs": max(
                0,
                int(round((time.monotonic() - self.processing_started_at) * 1000)),
            ),
        }
        message.update(self._runtime_message_fields(result))
        return message

    def _conversation_commit_event(
        self,
        result: Any,
        *,
        status: str,
        assistant_text: str,
        completed_turn_count: int,
    ) -> dict[str, Any]:
        run_id = str(getattr(result, "run_id", "") or "")
        node_id = str(getattr(result, "node_id", "") or "")
        from cyrene.workbench.chat.conversation_commit import (
            ConversationTurnCommit,
        )

        return ConversationTurnCommit(
            chat_id=self.chat_id,
            turn_id=self.turn_id,
            run_id=run_id,
            node_id=node_id,
            status=status,
            retry=self.retry,
            user_text=self.original_request,
            assistant_text=assistant_text,
            completed_turn_count=completed_turn_count,
        ).as_event()

    def _kick_commit_outbox(self) -> None:
        self.service.run_manager.conversation_runtime.kick_commit_outbox(
            self.chat_id
        )

    async def _persist_completed_reply(
        self,
        chat: dict[str, Any],
        saved_messages: list[dict[str, Any]],
        assistant: dict[str, Any],
        result: Any,
    ) -> int:
        base_chat = _clone_json(chat)
        self.service.merge_chat_messages_chronologically(chat, saved_messages)
        completed = self.service.next_completed_turn_count(
            chat,
            retry=self.retry,
            is_side_agent=self.is_side_agent,
        )
        chat["completedTurnCount"] = completed
        chat["lastModel"] = assistant["model"]
        chat["status"] = "idle"
        chat.pop("pendingQuestion", None)
        if isinstance(self.active_plan, dict):
            chat["activePlan"] = _clone_json(self.active_plan)
        chat["updatedAt"] = assistant["createdAt"]
        commit_event = self._conversation_commit_event(
            result,
            status="completed",
            assistant_text=str(assistant.get("content") or ""),
            completed_turn_count=completed,
        )
        await asyncio.to_thread(
            self.service.repository.write_one,
            chat,
            base_chat=base_chat,
            commit_event=commit_event,
        )
        from cyrene.platform.host_actions import finalize_origin

        asyncio.create_task(finalize_origin(self.chat_id, ""))
        return completed

    def _response(self, run: ChatRun):
        outcome = run.outcome or {}
        kind = str(outcome.get("kind") or "")
        if kind == "error":
            exc = outcome.get("exc")
            if not isinstance(exc, Exception):
                exc = RuntimeError("answer resume failed")
            metadata = dict(self.service.chat_error_metadata(exc))
            code = str(metadata.pop("code", "") or "answer_resume_failed")
            metadata.pop("detail", None)
            metadata.pop("message", None)
            metadata.pop("error", None)
            return localized_error_response(
                "The Agent could not continue this answer.",
                "Agent 无法继续处理此回答。",
                502,
                code,
                language=self.language,
                **metadata,
            )
        if kind == "interrupted" or run.status == "cancelled":
            payload: dict[str, Any] = {
                "ok": True,
                "interrupted": True,
                "awaitingUser": False,
                "runId": run.run_id,
            }
            if self.answer_persisted and self.answer_entry is not None:
                payload["userMessage"] = self.service.public_message(self.answer_entry)
            return payload
        payload = outcome.get("payload")
        if isinstance(payload, dict):
            return payload
        return localized_error_response(
            "The answer ended without a result.",
            "回答流程结束，但未产生结果。",
            500,
            "answer_outcome_missing",
            language=self.language,
        )

    async def _publish_settled(self, run: ChatRun) -> None:
        outcome = run.outcome or {}
        kind = str(outcome.get("kind") or "")
        run_status = {
            "reply": "completed",
            "awaiting": "awaiting_user",
            "error": "failed",
            "interrupted": "cancelled",
        }.get(kind, "cancelled" if run.status == "cancelled" else run.status)
        payload = outcome.get("payload")
        summary = payload.get("chatSummary") if isinstance(payload, dict) else None
        if not isinstance(summary, dict) or not summary:
            summary = await asyncio.to_thread(self._load_chat_summary)
        details: dict[str, Any] = {
            "run_id": (
                str(payload.get("runId") or run.run_id)
                if isinstance(payload, dict)
                else run.run_id
            ),
            "run_status": run_status,
            "chatSummary": summary,
        }
        if isinstance(payload, dict):
            details["assistantMessages"] = payload.get("assistantMessages") or []
        await publish_chat_changed(
            self.chat_id,
            self.project_id,
            "settled",
            **details,
        )
        # Conversation lifecycle extensions may resume durable workflows after
        # an interactive answer. The route knows no workflow-specific service.
        from cyrene.core.plugin import application_plugin_scope

        scope = application_plugin_scope()
        for service in dict(scope.active_services).values() if scope is not None else ():
            handler = getattr(service, "on_conversation_settled", None)
            if not callable(handler):
                continue
            try:
                result = handler(self.chat_id)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception(
                    "Conversation lifecycle extension failed after answer for %s",
                    self.chat_id,
                )

def register_run_answer_routes(
    router: APIRouter,
    context: ChatRouteContext,
) -> dict[str, Any]:
    controller = ChatAnswerController(context)

    @router.post("/api/workbench/chats/{chat_id}/answer")
    async def api_workbench_chat_answer(
        chat_id: str,
        body_model: api_models.AnswerBody,
    ):
        return await controller.answer(chat_id, api_models.body_dict(body_model))

    return {"answer_chat": api_workbench_chat_answer}
