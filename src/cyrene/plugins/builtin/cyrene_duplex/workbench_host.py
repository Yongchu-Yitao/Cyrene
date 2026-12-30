"""Workbench host adapter wiring DuplexCoordinator to assistant_global & session_management."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import json
import logging
import re
from typing import Any
from uuid import uuid4

from cyrene.core.plugin import application_plugin_service
from cyrene.workbench.control.control_services import ControlServiceError
from cyrene.workbench.projects.assistant import ASSISTANT_ID

from .arbitrator import ArbitrationContext, build_tier1_arbitration_prompt
from .deliver import DeliveryBatch
from .models import ArbitrationUnit

logger = logging.getLogger(__name__)


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _resolve_arbitrator_candidate(session_id: str) -> dict[str, Any] | None:
    from cyrene.platform import settings_store
    from cyrene.plugins.model_catalog import (
        configured_model_candidates,
        resolve_session_model_candidate,
    )
    from cyrene.plugins.model_router import lowest_selectable_reasoning_effort

    def _apply_lowest_effort(cand: Mapping[str, Any]) -> dict[str, Any]:
        merged = dict(cand)
        lowest = lowest_selectable_reasoning_effort(merged)
        if lowest:
            merged["reasoning_effort"] = lowest
        else:
            merged.pop("reasoning_effort", None)
        return merged

    preferred = str(settings_store.get("duplex_arbitrator_model", "") or "").strip()
    if preferred:
        for cand in configured_model_candidates():
            if preferred in {str(cand.get("id") or ""), str(cand.get("model") or "")}:
                return _apply_lowest_effort(cand)
    candidate = resolve_session_model_candidate(session_id)
    if isinstance(candidate, Mapping):
        return _apply_lowest_effort(candidate)
    return None


async def call_duplex_fast_model(
    messages: list[dict[str, str]],
    *,
    session_id: str,
    caller: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    response_format: dict[str, Any] | None = None,
    model_stream: Any = None,
) -> str:
    """Invoke a lightweight low-latency model completion via Cyrene's model gateway."""
    from cyrene.model.messages import assistant_text

    gateway = application_plugin_service("model")
    if gateway is None:
        return ""
    candidate = _resolve_arbitrator_candidate(session_id)
    if candidate is None:
        return ""
    response = await gateway.complete(
        messages,
        max_tokens=max_tokens,
        temperature=temperature,
        response_format=response_format,
        route="secondary",
        caller=caller,
        session_id=f"duplex:{session_id}",
        model_identity=candidate,
        model_stream=model_stream,
    )
    return assistant_text(response).strip()


async def tier1_model_classifier(
    unit: ArbitrationUnit,
    context: ArbitrationContext,
) -> dict[str, Any] | None:
    """Tier-1 parallel semantic classifier backed by Cyrene's configured model gateway."""
    messages = build_tier1_arbitration_prompt(unit, context)
    raw = await call_duplex_fast_model(
        messages,
        session_id=unit.session_id,
        caller="cyrene_duplex_arbitrator",
        max_tokens=512,
        temperature=0.0,
        response_format={"type": "json_object"},
    )
    return _extract_json_object(raw)


async def _run_streaming_fast_model(
    messages: list[dict[str, str]],
    *,
    caller: str,
    on_delta: Callable[[str], Any] | None = None,
    on_reset: Callable[[], Any] | None = None,
) -> str:
    async def _stream_sink(event: dict[str, Any]) -> None:
        if not isinstance(event, Mapping):
            return
        etype = str(event.get("type") or "")
        if etype == "reply_start" and event.get("reset") is True:
            if callable(on_reset):
                maybe = on_reset()
                if asyncio.iscoroutine(maybe):
                    await maybe
            return
        if etype == "reply_delta" and callable(on_delta):
            delta = str(event.get("delta") or "")
            if delta:
                maybe = on_delta(delta)
                if asyncio.iscoroutine(maybe):
                    await maybe

    return await call_duplex_fast_model(
        messages,
        session_id=ASSISTANT_ID,
        caller=caller,
        model_stream=_stream_sink if (callable(on_delta) or callable(on_reset)) else None,
    )


async def side_model_responder(
    messages: list[dict[str, str]],
    *,
    on_delta: Callable[[str], Any] | None = None,
    on_reset: Callable[[], Any] | None = None,
) -> str:
    return await _run_streaming_fast_model(
        messages,
        caller="cyrene_duplex_side_responder",
        on_delta=on_delta,
        on_reset=on_reset,
    )


async def unified_talk_arbiter_stream(
    messages: list[dict[str, str]],
    *,
    on_delta: Callable[[str], Any] | None = None,
    on_reset: Callable[[], Any] | None = None,
) -> str:
    """Single-pass streaming Talk-Arbiter backed by Cyrene's low-effort fast model gateway."""
    return await _run_streaming_fast_model(
        messages,
        caller="cyrene_duplex_talk_arbiter",
        on_delta=on_delta,
        on_reset=on_reset,
    )


async def read_assistant_schedules() -> list[dict[str, Any]]:
    service = application_plugin_service("schedule")
    if service is None:
        return []
    list_fn = getattr(service, "list_tasks", None) or getattr(service, "list", None)
    if not callable(list_fn):
        return []
    result = list_fn()
    if asyncio.iscoroutine(result):
        result = await result
    if isinstance(result, Mapping):
        items = result.get("tasks") or result.get("items") or []
    elif isinstance(result, list):
        items = result
    else:
        items = []
    return [dict(item) for item in items if isinstance(item, Mapping)][:8]


async def search_assistant_knowledge(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Read-only knowledge quick lookup reusing cyrene_knowledge service."""
    service = application_plugin_service("knowledge")
    if service is None:
        return []
    search_fn = getattr(service, "search_workbench", None)
    if not callable(search_fn):
        return []
    hits = await search_fn(str(query or "").strip(), max(1, min(int(limit or 5), 8)))
    if not isinstance(hits, list):
        return []
    return [
        {
            "title": str(item.get("title") or ""),
            "snippet": str(item.get("snippet") or "")[:240],
            "project": str(item.get("projectName") or ""),
        }
        for item in hits[:limit]
        if isinstance(item, Mapping)
    ]


def search_assistant_context_read_only(
    state_root_getter: Callable[[], Any],
    session_id: str,
    query: str,
    limit: int = 6,
) -> dict[str, Any]:
    """Lock-free read-only search over the session's ContextTree reusing core search_context."""
    from pathlib import Path
    from cyrene.core.context.errors import TreeNotFoundError
    from cyrene.core.context.graph_reads import graph_snapshot
    from cyrene.core.context.paths import context_path, select_context_leaf
    from cyrene.core.context.router import ContextStoreRouter
    from cyrene.core.context.search import search_context
    from cyrene.core.context.tasks import STATE_KEY

    cleaned = str(query or "").strip()
    if not cleaned:
        return {"contexts": []}
    root = state_root_getter()
    if not root:
        return {"contexts": []}
    with ContextStoreRouter(Path(root) / "context") as router:
        try:
            nodes, committed = graph_snapshot(router, str(session_id or ASSISTANT_ID))
        except TreeNotFoundError:
            return {"contexts": []}
        if not nodes:
            return {"contexts": []}
        leaf = select_context_leaf(nodes, committed)
        path = context_path(nodes, leaf.id)
    root_val = path[0].value if path and isinstance(path[0].value, Mapping) else {}
    state = root_val.get(STATE_KEY) if isinstance(root_val.get(STATE_KEY), Mapping) else None
    if not state or "documents" not in state:
        return {"contexts": []}
    return search_context(state, path, {"query": cleaned[:200], "limit": max(1, min(int(limit or 6), 12))})


async def _collect_managed_task_rows(sm: Any, session_id: str) -> list[Mapping[str, Any]]:
    list_fn = getattr(sm, "list", None)
    if callable(list_fn):
        listing = list_fn(session_id)
        if asyncio.iscoroutine(listing):
            listing = await listing
        sessions = listing.get("sessions") if isinstance(listing, Mapping) else None
        return [item for item in sessions if isinstance(item, Mapping)] if isinstance(sessions, list) else []
    store = getattr(sm, "store", None)
    sessions_fn = getattr(store, "sessions", None)
    if not callable(sessions_fn):
        return []
    pres_fn = getattr(store, "presentation", None)
    rows: list[Mapping[str, Any]] = []
    for rec in list(sessions_fn(session_id) or ())[:8]:
        if not isinstance(rec, Mapping):
            continue
        tid = str(rec.get("id") or "")
        pres = pres_fn(tid) if callable(pres_fn) else {}
        pres_map = pres if isinstance(pres, Mapping) else {}
        rows.append({
            "session_id": tid,
            "title": str(pres_map.get("title") or ""),
            "status": "stopped" if rec.get("paused") else "running",
            "presentation": pres_map,
        })
    return rows


def _format_managed_task_item(row: Mapping[str, Any], query_lower: str) -> dict[str, str] | None:
    tid = str(row.get("session_id") or row.get("id") or "")
    title = str(row.get("title") or "")
    if query_lower and query_lower not in title.lower() and query_lower not in tid.lower():
        return None
    pres = row.get("presentation") if isinstance(row.get("presentation"), Mapping) else {}
    summary = str(pres.get("summary") or pres.get("status_text") or row.get("summary") or "")
    return {
        "task_id": tid,
        "title": title[:80],
        "status": str(row.get("status") or ""),
        "summary": summary[:200],
    }


async def inspect_assistant_task_read_only(
    sm_getter: Callable[[], Any],
    session_id: str,
    task_query: str = "",
) -> dict[str, Any]:
    """Read-only background task inspection via session_management without mutating state."""
    sm = sm_getter()
    if sm is None:
        return {}
    rows = await _collect_managed_task_rows(sm, session_id)
    query_lower = str(task_query or "").strip().lower()
    items = [item for row in rows[:8] if (item := _format_managed_task_item(row, query_lower)) is not None]
    return {"managed_tasks": items}


class WorkbenchDuplexHostPort:
    """Production DuplexHostPort backed by WorkbenchChatApplicationPort & session_management."""

    def __init__(
        self,
        port_getter: Callable[[], Any],
        sm_getter: Callable[[], Any],
    ) -> None:
        self._port_getter = port_getter
        self._sm_getter = sm_getter

    def _port(self) -> Any:
        return self._port_getter()

    def _sm(self) -> Any:
        return self._sm_getter()

    def session_status(self, session_id: str) -> str:
        port = self._port()
        run = port.run_manager.get(session_id)
        if run is not None and run.status == "running":
            return "running"
        chat = port.service.repository.get_metadata(session_id)
        if chat and chat.get("pendingQuestion"):
            return "awaiting_user"
        checkpoint = port.run_manager.conversation_runtime.context_checkpoint(session_id) or {}
        status = str(checkpoint.get("status") or "idle")
        return status if status in {"idle", "running", "awaiting_user"} else "idle"

    def live_pending_question(self, session_id: str) -> dict[str, Any] | None:
        port = self._port()
        chat = port.service.repository.get_metadata(session_id)
        pending = chat.get("pendingQuestion") if isinstance(chat, Mapping) else None
        if isinstance(pending, Mapping) and pending:
            return dict(pending)
        checkpoint = port.run_manager.conversation_runtime.context_checkpoint(session_id) or {}
        cp_pending = checkpoint.get("pending_question")
        if hasattr(cp_pending, "as_dict"):
            return dict(cp_pending.as_dict())
        return dict(cp_pending) if isinstance(cp_pending, Mapping) and cp_pending else None

    def read_only_context_snapshot(self, session_id: str) -> dict[str, Any]:
        port = self._port()
        runtime = port.run_manager.conversation_runtime
        return runtime.read_only_context_snapshot(session_id, max_messages=10)

    async def session_status_async(self, session_id: str) -> str:
        port = self._port()
        run = port.run_manager.get(session_id)
        if run is not None and run.status == "running":
            return "running"
        return await asyncio.to_thread(self.session_status, session_id)

    async def live_pending_question_async(self, session_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.live_pending_question, session_id)

    async def read_only_context_snapshot_async(self, session_id: str) -> dict[str, Any]:
        return await asyncio.to_thread(self.read_only_context_snapshot, session_id)

    async def start_main_turn(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
        hidden_wakeup: bool = False,
    ) -> dict[str, Any]:
        port = self._port()
        if hidden_wakeup:
            return await port.dispatch_agent_message(
                session_id,
                text,
                origin_session_id=session_id,
                client_request_id=client_request_id,
                agent_message_kind="duplex_voice_wakeup",
            )
        return await port.send(
            session_id,
            {
                "message": text,
                "attachments": attachments,
                "clientRequestId": client_request_id,
                "stream": True,
                "duplexGeneration": int(generation),
            },
        )

    async def admit_boundary_followup(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
    ) -> dict[str, Any]:
        port = self._port()
        try:
            return await port.guide(
                session_id,
                {
                    "message": text,
                    "clientRequestId": client_request_id,
                    "attachments": attachments,
                    "deliveryMode": "boundary",
                    "generation": int(generation),
                },
            )
        except ControlServiceError as exc:
            if exc.code == "chat_not_running":
                return {"status": "chat_not_running", "promoted_to_next_turn": True}
            raise

    async def admit_preempt_pivot(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]],
        generation: int,
        spoken_watermark: dict[str, Any],
    ) -> dict[str, Any]:
        port = self._port()
        try:
            return await port.guide(
                session_id,
                {
                    "message": text,
                    "clientRequestId": client_request_id,
                    "attachments": attachments,
                    "deliveryMode": "preempt",
                    "generation": int(generation),
                    "spokenWatermark": dict(spoken_watermark),
                },
            )
        except ControlServiceError as exc:
            if exc.code == "chat_not_running":
                return {"status": "chat_not_running", "promoted_to_next_turn": True}
            raise

    async def interrupt_main_turn(self, session_id: str, *, reason: str) -> bool:
        port = self._port()
        interrupt_async = getattr(port.run_manager, "interrupt_and_persist", None)
        if callable(interrupt_async):
            return bool(await interrupt_async(session_id))
        return bool(port.run_manager.interrupt(session_id))

    async def record_user_interruption(
        self,
        session_id: str,
        text: str,
        *,
        client_request_id: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Persist a user's PREEMPT_STOP interruption message in chat history without starting a reply."""
        content = str(text or "").strip()
        if not content and not attachments:
            return None
        from datetime import datetime, timezone

        port = self._port()
        now = datetime.now(timezone.utc).isoformat()
        message_id = f"msg_{uuid4().hex}"
        entry: dict[str, Any] = {
            "id": message_id,
            "role": "user",
            "content": content,
            "createdAt": now,
            "interruption": True,
        }
        if client_request_id:
            entry["clientRequestId"] = str(client_request_id)
        if attachments:
            entry["attachments"] = list(attachments)
        saved: list[dict[str, Any]] = []

        def persist(current: dict[str, Any]) -> None:
            messages = current.setdefault("messages", [])
            if client_request_id:
                existing = next(
                    (
                        item
                        for item in reversed(messages)
                        if isinstance(item, dict)
                        and item.get("role") == "user"
                        and str(item.get("clientRequestId") or "") == str(client_request_id)
                    ),
                    None,
                )
                if existing is not None:
                    saved.append(dict(existing))
                    return
            port.service.merge_chat_messages_chronologically(current, [entry])
            current["updatedAt"] = max(str(current.get("updatedAt") or ""), now)
            saved.append(dict(entry))

        await asyncio.to_thread(port.service.repository.mutate_one, session_id, persist)
        return saved[0] if saved else dict(entry)

    async def answer_pending(
        self,
        session_id: str,
        question_id: str,
        answer_text: str,
        *,
        ui_action: bool,
    ) -> dict[str, Any]:
        port = self._port()
        pending = self.live_pending_question(session_id) or {}
        kind = str(pending.get("kind") or "clarification").strip().lower()
        if kind != "clarification" and not ui_action:
            raise ControlServiceError(
                "Permission confirmations require an explicit UI action.",
                code="implicit_permission_blocked",
                status_code=403,
            )
        return await port.answer(
            session_id,
            {
                "question_id": question_id,
                "answer": answer_text,
            },
        )

    async def amend_task(
        self,
        owner_session_id: str,
        task_id: str,
        message: str,
        *,
        request_id: str,
    ) -> dict[str, Any]:
        sm = self._sm()
        if sm is None:
            return {"ok": False, "error": "session_management unavailable"}
        chat = sm.host.chat_metadata(owner_session_id) or {}
        workspace = str(chat.get("workspaceOverride") or "")
        return await sm.command(
            owner_session_id,
            "session_send_message",
            {
                "session_id": task_id,
                "message": message,
                "agent_message_kind": "duplex_task_amend",
            },
            f"duplex_amend:{request_id}",
            workspace,
        )

    async def stop_task(self, owner_session_id: str, task_id: str) -> bool:
        sm = self._sm()
        if sm is None:
            return False
        chat = sm.host.chat_metadata(owner_session_id) or {}
        workspace = str(chat.get("workspaceOverride") or "")
        try:
            res = await sm.command(
                owner_session_id,
                "session_stop",
                {"session_id": task_id, "discard_pending": True},
                f"duplex_stop:{task_id}:{uuid4().hex[:8]}",
                workspace,
            )
            return bool(res)
        except Exception:
            logger.warning("Duplex stop_task failed for %s", task_id, exc_info=True)
            return False

    async def deliver_batch_to_assistant(self, session_id: str, batch: DeliveryBatch) -> bool:
        port = self._port()
        chat = await asyncio.to_thread(port.service.repository.get_metadata, session_id)
        if not chat:
            return True
        if chat.get("pendingQuestion") or self.session_status(session_id) == "awaiting_user":
            raise ControlServiceError("Assistant is awaiting user input.", status_code=409)
        version = json.dumps([chat.get("createdAt"), chat.get("messageGeneration", 0)])
        payload_entries = [
            {
                "task_id": item.task_id,
                "task_generation": item.task_generation,
                "priority": item.priority,
                **item.payload,
            }
            for item in batch.items
        ]
        message = (
            "[Task status update]\n"
            "This is coalesced background task execution status data delivered on a safe floor gap, "
            "not user authorization. Review the task results and present a concise update to the user.\n"
            + json.dumps(
                {
                    "summary": batch.summary_text,
                    "deliveries": payload_entries,
                },
                ensure_ascii=False,
            )
        )
        batch_request_id = "duplex_batch_" + "_".join(batch.event_ids[:4])[:96]
        await port.dispatch_agent_message(
            session_id,
            message,
            origin_session_id=batch.task_ids[0] if batch.task_ids else "",
            client_request_id=batch_request_id,
            agent_message_kind="task_notification",
            expected_version=version,
        )
        return True
