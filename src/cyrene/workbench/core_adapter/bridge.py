"""Workbench adapter for the host-independent Cyrene core."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeAlias
from uuid import uuid4

from cyrene.core.plugin import ApplicationPluginScope, PluginRegistry
from cyrene.core.plugin.permission_grants import is_permission_question_kind
from cyrene.core.plugin.result_codec import question_options
from cyrene.core.session import AgentSession, AgentSessionEvent
from cyrene.model.protocol_trace import create_model_protocol_trace

from .tool_activity_projection import (
    project_tool_activity_messages,
    tool_completed_payload,
)
from .publication import PublicationQueue

WorkbenchPublisher: TypeAlias = Callable[[dict[str, Any]], Any | Awaitable[Any]]

logger = logging.getLogger(__name__)


class AgentSessionRunError(RuntimeError):
    """The Agent reached a durable failed terminal node."""

    def __init__(self, message: str, **metadata: Any) -> None:
        super().__init__(message)
        for key, value in metadata.items():
            setattr(self, key, value)


class AgentSessionCancelledError(RuntimeError):
    """The Agent reached a durable cancelled terminal node."""

    _cyrene_runtime_retry_exhausted = True


@dataclass(frozen=True, slots=True)
class WorkbenchPendingQuestion:
    id: str
    text: str
    options: tuple[str | dict[str, str], ...]
    allow_custom: bool
    kind: str
    round_id: str
    client_request_id: str
    asked_at: str
    tool_name: str
    plan: Any = None
    retry: bool = False
    boost_active: bool = False
    turn_id: str = ""
    original_user_message: str = ""
    meta: Mapping[str, str] | None = None

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> WorkbenchPendingQuestion:
        # Permission decisions travel by ID. Clarification answers remain free text.
        options = tuple(
            option if "decision" in option else option["label"]
            for option in question_options(raw.get("options"))
        )
        kind = str(raw.get("kind") or "clarification")
        raw_meta = raw.get("meta") if isinstance(raw.get("meta"), Mapping) else None
        if raw_meta is None and isinstance(raw.get("permission"), Mapping):
            raw_meta = raw.get("permission")
        meta: dict[str, str] | None = None
        if isinstance(raw_meta, Mapping):
            extracted = {
                key: str(raw_meta.get(key) or "").strip()
                for key in ("kind", "tool_name", "operation", "scope_hint", "path_hint", "reason")
                if str(raw_meta.get(key) or "").strip()
            }
            if extracted:
                if is_permission_question_kind(kind, options) and "kind" not in extracted and kind:
                    extracted["kind"] = kind
                meta = extracted
        return cls(
            id=str(raw.get("id") or raw.get("question_id") or ""),
            text=str(raw.get("text") or ""),
            options=options,
            allow_custom=bool(raw.get("allow_custom", True)),
            kind=kind,
            round_id=str(raw.get("round_id") or ""),
            client_request_id=str(raw.get("client_request_id") or ""),
            asked_at=str(raw.get("asked_at") or ""),
            tool_name=str(raw.get("tool_name") or (meta.get("tool_name", "") if meta else "")),
            plan=raw.get("plan"),
            retry=raw.get("retry") is True,
            boost_active=raw.get("boost_active") is True,
            turn_id=str(raw.get("turn_id") or ""),
            original_user_message=str(raw.get("original_user_message") or ""),
            meta=meta,
        )

    def as_dict(self) -> dict[str, Any]:
        options = [dict(item) if isinstance(item, dict) else item for item in self.options]
        payload: dict[str, Any] = {
            "id": self.id,
            "text": self.text,
            "options": options,
            "allowCustom": self.allow_custom,
            "kind": self.kind,
            "roundId": self.round_id,
            "clientRequestId": self.client_request_id,
            "askedAt": self.asked_at,
            "retry": self.retry,
            "boostActive": self.boost_active,
            "turnId": self.turn_id,
            "originalUserMessage": self.original_user_message,
        }
        if self.meta:
            payload["meta"] = dict(self.meta)
        if is_permission_question_kind(self.kind, options):
            payload["hideAnswerInChat"] = True
        return payload


_UNSET_ACTIVITY_MESSAGES: Any = object()


@dataclass(frozen=True, slots=True)
class WorkbenchChatResult:
    run_id: str
    status: str
    text: str
    node_id: str
    usage: Mapping[str, int]
    latest_request_usage: Mapping[str, int]
    model: str
    model_identity: Mapping[str, Any]
    generation_duration_ms: float | None
    output_tokens_per_second: float | None
    activity_messages: tuple[Mapping[str, Any], ...]
    snapshot: Mapping[str, Any]
    pending_question: WorkbenchPendingQuestion | None = None
    active_plan: Any = None

    def __getattribute__(self, name: str) -> Any:
        value = object.__getattribute__(self, name)
        if name == "activity_messages" and value is _UNSET_ACTIVITY_MESSAGES:
            projected = project_tool_activity_messages(
                object.__getattribute__(self, "snapshot"),
                object.__getattribute__(self, "run_id"),
            )
            object.__setattr__(self, "activity_messages", projected)
            return projected
        return value


_USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)


def _usage_integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _failed_run_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    failure_kind = str(
        data.get("failure_kind") or data.get("code") or "agent_run_failed"
    )
    payload: dict[str, Any] = {
        "failureKind": failure_kind,
        "code": failure_kind,
        "message": str(
            data.get("content") or data.get("error") or "Agent run failed"
        ),
        "detail_key": str(data.get("detail_key") or ""),
        "detail_params": dict(data.get("detail_params") or {}),
        "retryable": bool(data.get("retryable", True)),
        # The core failure precedes child cancellation and bridge teardown.
        # Workbench emits its terminal error after that ownership is released.
        "settled": False,
    }
    retry_scope = str(data.get("retry_scope") or "").strip()
    if retry_scope:
        payload["retry_scope"] = retry_scope
    if data.get("status_code"):
        payload["status_code"] = int(data["status_code"])
    return payload


def _normalized_usage(raw: Any) -> dict[str, int]:
    usage = raw if isinstance(raw, Mapping) else {}
    prompt = _usage_integer(
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("promptTokens")
        or usage.get("inputTokens")
    )
    completion = _usage_integer(
        usage.get("completion_tokens")
        or usage.get("output_tokens")
        or usage.get("completionTokens")
        or usage.get("outputTokens")
    )
    total = _usage_integer(
        usage.get("total_tokens")
        or usage.get("totalTokens")
        or prompt + completion
    )
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
    details = details if isinstance(details, Mapping) else {}
    hit_value = next(
        (
            value
            for value in (
                usage.get("prompt_cache_hit_tokens"),
                usage.get("cache_hit_tokens"),
                usage.get("cached_tokens"),
                usage.get("cached_input_tokens"),
                usage.get("cache_read_input_tokens"),
                details.get("cached_tokens"),
            )
            if value is not None
        ),
        None,
    )
    miss_value = next(
        (
            value
            for value in (
                usage.get("prompt_cache_miss_tokens"),
                usage.get("cache_miss_tokens"),
                usage.get("cache_creation_input_tokens"),
            )
            if value is not None
        ),
        None,
    )
    cache_hit = _usage_integer(hit_value) if hit_value is not None else 0
    cache_miss = (
        _usage_integer(miss_value)
        if miss_value is not None
        else max(0, prompt - cache_hit)
        if hit_value is not None
        else 0
    )
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "prompt_cache_hit_tokens": cache_hit,
        "prompt_cache_miss_tokens": cache_miss,
    }


_TurnMetrics = tuple[
    dict[str, int], dict[str, int], str, dict[str, Any], float | None, float | None
]


def _turn_metrics(
    snapshot: Mapping[str, Any],
    run_id: str,
    final_node_id: str,
) -> _TurnMetrics:
    """Project one Agent run's model usage without counting ContextTree nodes twice."""
    raw_nodes = snapshot.get("nodes")
    nodes = (
        [item for item in raw_nodes if isinstance(item, Mapping)]
        if isinstance(raw_nodes, list)
        else []
    )
    totals = {key: 0 for key in _USAGE_KEYS}
    latest_request_usage = {key: 0 for key in _USAGE_KEYS}
    model = ""
    model_identity: dict[str, Any] = {}
    model_calls: list[tuple[str, float]] = []
    observations: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []

    def add_usage(raw: Any) -> None:
        normalized = _normalized_usage(raw)
        for key in _USAGE_KEYS:
            totals[key] += normalized[key]

    def remember_call(raw: Mapping[str, Any]) -> None:
        try:
            latency_ms = float(raw.get("model_latency_ms") or 0.0)
        except (TypeError, ValueError, OverflowError):
            latency_ms = 0.0
        if math.isfinite(latency_ms) and latency_ms > 0:
            model_calls.append(
                (str(raw.get("model_observation_id") or ""), latency_ms)
            )

    for item in nodes:
        value = item.get("value")
        if not isinstance(value, Mapping):
            continue
        role = value.get("role")
        if role == "model_observation":
            observations.append((item, value))
            continue
        if role != "assistant" or str(value.get("run_id") or "") != run_id:
            continue
        if value.get("cancelled") is True or value.get("error") is True:
            continue
        add_usage(value.get("usage"))
        remember_call(value)
        auxiliary = value.get("auxiliary_usage")
        for entry in auxiliary if isinstance(auxiliary, list) else ():
            if isinstance(entry, Mapping):
                add_usage(entry.get("usage"))
                remember_call(entry)
        if str(item.get("id") or "") == final_node_id:
            latest_request_usage = _normalized_usage(value.get("usage"))
            model = str(value.get("model") or "")
            identity = value.get("model_identity")
            if isinstance(identity, Mapping):
                model_identity = dict(identity)

    generation_duration_ms = 0.0
    observation_ids: set[str] = set()
    if observations:
        by_id: dict[str, Mapping[str, Any]] | None = None

        def ancestor_run_id(item: Mapping[str, Any]) -> str:
            nonlocal by_id
            current: Mapping[str, Any] | None = item
            visited: set[str] = set()
            while current is not None:
                value = current.get("value")
                if isinstance(value, Mapping) and str(value.get("run_id") or ""):
                    return str(value.get("run_id") or "")
                parent_id = str(current.get("parent_id") or "")
                if not parent_id or parent_id in visited:
                    return ""
                visited.add(parent_id)
                if by_id is None:
                    by_id = {
                        str(node.get("id") or ""): node
                        for node in nodes
                        if str(node.get("id") or "")
                    }
                current = by_id.get(parent_id)
            return ""

        for item, value in observations:
            if ancestor_run_id(item) != run_id:
                continue
            call_kind = str(value.get("call_kind") or "model")
            if call_kind not in {"agent", "permission"}:
                continue
            try:
                latency_ms = float(value.get("latency_ms") or 0.0)
            except (TypeError, ValueError, OverflowError):
                latency_ms = 0.0
            if math.isfinite(latency_ms) and latency_ms > 0:
                generation_duration_ms += latency_ms
                observation_ids.add(str(item.get("id") or ""))
    generation_duration_ms += sum(
        latency_ms
        for observation_id, latency_ms in model_calls
        if not observation_id or observation_id not in observation_ids
    )
    duration = generation_duration_ms if generation_duration_ms > 0 else None
    rate = None
    if duration is not None and totals["completion_tokens"] > 0:
        rate = totals["completion_tokens"] * 1000.0 / duration
    return totals, latest_request_usage, model, model_identity, duration, rate


def _turn_plan(snapshot: Mapping[str, Any], run_id: str) -> Any:
    candidates: list[tuple[str, Any]] = []
    raw_nodes = snapshot.get("nodes")
    for item in raw_nodes if isinstance(raw_nodes, list) else ():
        if not isinstance(item, Mapping):
            continue
        value = item.get("value")
        if (
            not isinstance(value, Mapping)
            or value.get("role") != "tool_results"
            or str(value.get("run_id") or "") != str(run_id)
        ):
            continue
        pending = value.get("pending_question")
        if not isinstance(pending, Mapping) or not isinstance(pending.get("plan"), Mapping):
            continue
        plan = dict(pending["plan"])
        if str(pending.get("status") or "") == "answered":
            answer = str(pending.get("answer") or "").strip().lower()
            rejected = answer in {"拒绝", "不同意", "reject", "deny", "no", "cancel", "取消"}
            plan["status"] = "rejected" if rejected else "active"
        candidates.append((str(item.get("updated_at") or item.get("created_at") or ""), plan))
    return max(candidates, key=lambda item: item[0])[1] if candidates else None



_STREAM_EVENT_MAP: dict[str, tuple[str, str, str, str | None]] = {
    "assistant.stream.started": ("reply_start", "stream", "started", None),
    "assistant.stream.delta": ("reply_delta", "stream", "delta", "delta"),
    "assistant.stream.done": ("reply_done", "stream", "done", "response"),
    "assistant.reasoning.started": ("reasoning_start", "reasoning", "started", None),
    "assistant.reasoning.delta": ("reasoning_delta", "reasoning", "delta", "delta"),
    "assistant.reasoning.done": ("reasoning_done", "reasoning", "done", "response"),
}


def _envelope(
    event: AgentSessionEvent,
    event_type: str,
    event_id: str,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    data = event.data
    return {
        "schemaVersion": 1,
        "eventId": event_id,
        "runId": event.run_id,
        "type": event_type,
        "timestamp": event.time.isoformat(),
        "sourceId": str(data.get("sourceId") or data.get("stream_source_id") or event.node_id or ""),
        "payload": dict(payload) if payload else {},
    }


def _stream_events(
    event: AgentSessionEvent,
    data: Mapping[str, Any],
) -> tuple[dict[str, Any], ...] | None:
    projection = _STREAM_EVENT_MAP.get(event.type)
    if projection is None:
        return None
    event_type, channel, phase, content_key = projection
    payload: dict[str, Any] = {
        "schemaVersion": 1,
        "eventId": f"agent:{event.tree_id}:{event.run_id}:{channel}:{event.sequence}:{phase}",
        "runId": event.run_id,
        "type": event_type,
        "timestamp": event.time.isoformat(),
        "sourceId": str(data.get("sourceId") or data.get("stream_source_id") or event.node_id or ""),
        "payload": {},
    }
    if content_key is not None:
        payload[content_key] = str(data.get(content_key) or "")
    if event_type == "reply_done" and data.get("intermediate") is True:
        payload["intermediate"] = True
    if data.get("reset") is True:
        payload["reset"] = True
    return (payload,)


def _assistant_completed_events(
    event: AgentSessionEvent,
    data: Mapping[str, Any],
    event_id: str,
) -> tuple[dict[str, Any], ...]:
    content = str(data.get("content") or "")
    completed = _envelope(event, "reply_done", event_id + ":completed")
    completed["response"] = content
    if event.type in {"assistant.pre_tool_reply", "assistant.tool_calls"} or data.get("intermediate") is True:
        completed["intermediate"] = True
    if data.get("streamed") is True:
        return (completed,)
    started = _envelope(event, "reply_start", event_id + ":started")
    delta = _envelope(event, "reply_delta", event_id + ":delta")
    delta["delta"] = content
    return (started, delta, completed)


def workbench_events(
    event: AgentSessionEvent,
    *,
    seen_event_ids: AbstractSet[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Project one Agent observation into the versioned Workbench Chat protocol."""

    data = event.data
    stream_projection = _stream_events(event, data)
    if stream_projection is not None:
        return stream_projection
    event_id = f"agent:{event.tree_id}:{event.node_id or event.sequence}:{event.type}"
    if event.type == "assistant.stream.cancelled":
        return (_envelope(event, "message.cancelled", f"{event_id}:{event.sequence}",
                          {"reason": str(data.get("reason") or "cancelled")}),)
    if event.type == "input.accepted":
        return (_envelope(event, "run.started", event_id, {"status": "running"}),)
    if event.type == "model.requested":
        timing = _envelope(event, "chat_timing", event_id)
        timing["stage"] = "provider_request_sent"
        return (timing,)
    if event.type == "hook.message":
        return (_envelope(event, "notification.created", event_id, {
            "id": event.node_id, "category": "hook", "severity": "info", "source": "hook",
            "message": data["message"], "hook": data.get("hook", ""),
        }),)
    if event.type == "guidance.applied":
        return (
            _envelope(
                event,
                "guidance_applied",
                event_id,
                {
                    "status": "applied",
                    "count": int(data.get("guidance_count") or 0),
                    "guidanceEventIds": list(data.get("guidance_event_ids") or ()),
                },
            ),
        )
    if event.type == "input.answered":
        return (
            _envelope(
                event,
                "answer.accepted",
                event_id,
                {"questionId": str(data.get("question_id") or "")},
            ),
        )
    if event.type == "session.state":
        return (
            _envelope(
                event,
                "session.updated",
                event_id,
                {
                    "sessionId": event.tree_id,
                    "updateKind": "run_state",
                    "update": {
                        "status": str(data.get("status") or ""),
                        "detail": str(data.get("detail") or ""),
                        "leafId": str(data.get("leaf_id") or ""),
                    },
                },
            ),
        )
    if event.type == "assistant.tool_calls":
        projected = list(_assistant_completed_events(event, data, event_id)) if str(data.get("content") or "").strip() else []
        for call in data.get("tool_calls") or ():
            if not isinstance(call, Mapping):
                continue
            call_id = str(call.get("id") or "")
            name = str(call.get("name") or "")
            projected.append(
                _envelope(
                    event,
                    "tool.started",
                    f"agent:{event.tree_id}:{event.run_id}:tool:{call_id}:started",
                    {
                        "toolCallId": call_id,
                        "name": name,
                        "status": "running",
                        "args": dict(call.get("arguments") or {}),
                        **({"assistantNodeId": str(event.node_id)} if name == "Bash" and event.node_id else {}),
                        "presentation": (
                            dict(call.get("presentation") or {})
                            if isinstance(call.get("presentation"), Mapping)
                            else {}
                        ),
                    },
                )
            )
        return tuple(projected)
    if event.type == "permission.reviewed":
        return (
            _envelope(
                event,
                "permission.reviewed",
                f"agent:{event.tree_id}:{event.run_id}:permission:{str(data.get('id') or event.sequence)}",
                dict(data),
            ),
        )
    if event.type == "tool.completed":
        tool_call_id = str(data.get("call_id") or "")
        completed_id = f"agent:{event.tree_id}:{event.run_id}:tool:{tool_call_id}:completed"
        if seen_event_ids is not None and completed_id in seen_event_ids:
            return ()
        success = bool(data.get("success"))
        decoded_value = data.get("value")
        if isinstance(decoded_value, str):
            try:
                decoded_value = json.loads(decoded_value)
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        awaiting = (
            success
            and isinstance(decoded_value, Mapping)
            and str(decoded_value.get("status") or "") == "awaiting_user"
        )
        status = "awaiting_user" if awaiting else "completed" if success else "failed"
        payload = tool_completed_payload(data, decoded_value, status)
        if payload.get("name") == "Bash" and event.node_id:
            payload["assistantNodeId"] = str(event.node_id)
        return (_envelope(event, "tool.completed", completed_id, payload),)
    if event.type == "tools.completed":
        projected = []
        for result in data.get("results") or ():
            if not isinstance(result, Mapping):
                continue
            tool_call_id = str(result.get("call_id") or "")
            completed_id = f"agent:{event.tree_id}:{event.run_id}:tool:{tool_call_id}:completed"
            if seen_event_ids is not None and completed_id in seen_event_ids:
                continue
            status = "completed" if result.get("success") else "failed"
            payload = tool_completed_payload(result, result.get("value"), status)
            projected.append(_envelope(event, "tool.completed", completed_id, payload))
        pending = data.get("pending_question")
        if isinstance(pending, Mapping):
            question = WorkbenchPendingQuestion.from_mapping(pending)
            projected.append(
                _envelope(
                    event,
                    "awaiting_user",
                    f"agent:{event.tree_id}:{event.run_id}:question:{question.id}",
                    {
                        "pendingQuestion": question.as_dict(),
                        "plan": question.plan,
                    },
                )
            )
        return tuple(projected)
    if event.type in {"assistant.completed", "assistant.pre_tool_reply"}:
        return _assistant_completed_events(event, data, event_id)
    if event.type == "run.failed":
        return (
            _envelope(
                event,
                "run.failed",
                event_id,
                _failed_run_payload(data),
            ),
        )
    if event.type == "run.cancelled":
        return (
            _envelope(
                event,
                "run.cancelled",
                event_id,
                {"reason": str(data.get("cancel_reason") or "user_cancelled")},
            ),
        )
    return ()


class _SessionEventStream:
    """Capture a dedicated session's output before recovery starts executing.

    One bridge operation exclusively owns this stream. Internal execution IDs
    may change during drain; child trees and earlier replay are separate scopes.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pending: list[AgentSessionEvent] = []
        self._listener: Callable[[AgentSessionEvent], None] | None = None
        self._closed = False

    def receive(self, event: AgentSessionEvent) -> None:
        with self._lock:
            if self._closed:
                return
            if self._listener is None:
                self._pending.append(event)
            else:
                self._listener(event)

    def bind(self, listener: Callable[[AgentSessionEvent], None], run_id: str) -> Callable[[], None]:
        with self._lock:
            if self._listener is not None or self._closed:
                raise RuntimeError("Session event stream already owned or closed")
            # Recovery observations precede the operation. Replay only its
            # execution, never the run being superseded by a new user request.
            pending, self._pending = self._pending, []
            for event in pending:
                if event.run_id == run_id:
                    listener(event)
            self._listener = listener

        def unbind() -> None:
            with self._lock:
                self._listener = None

        return unbind

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._listener = None
            self._pending.clear()


class _PublisherBinding:
    def __init__(
        self,
        session: AgentSession,
        publish: WorkbenchPublisher,
        *,
        run_id: str,
        replay: bool,
        event_stream: _SessionEventStream,
    ) -> None:
        self._session = session
        self._tree_id = session.tree.id
        self._run_id = str(run_id)
        self._lock = threading.RLock()
        self._accepts_event_type = getattr(publish, "accepts_event_type", None)
        self._publications = PublicationQueue(publish, preserve_stream=True)
        self._event_ids: set[str] = set()
        self._unsubscribe = event_stream.bind(self._receive, self._run_id)
        if replay:
            for event in session.events(run_id=self._run_id):
                self._receive(event)

    def _receive(self, event: AgentSessionEvent) -> None:
        if event.tree_id != self._tree_id:
            return
        event_type = event.type
        if event_type == "assistant.completed" or (
            event_type == "session.state"
            and str(event.data.get("status") or "") == "idle"
        ):
            driver = self._session.session_driver
            if driver is not None and driver.has_pending_work:
                return
        for payload in workbench_events(event, seen_event_ids=self._event_ids):
            if self._accepts_event_type is not None and not self._accepts_event_type(payload["type"]):
                continue
            payload["runId"] = self._run_id
            payload["executionRunId"] = event.run_id
            event_id = str(payload.get("eventId") or "")
            with self._lock:
                if event_id and event_id in self._event_ids:
                    continue
                if event_id:
                    self._event_ids.add(event_id)
                self._publications.submit(payload)

    async def close(self) -> None:
        self._unsubscribe()
        await self._publications.close()


async def _commit_input(method, *args, **kwargs):
    # Wait for admission to finish before cancellation can close this session.
    task = asyncio.create_task(asyncio.to_thread(method, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.shield(task)
        raise


class WorkbenchSessionBridge:
    """Drive one durable Agent tree from the ordinary Workbench Chat lifecycle."""

    def __init__(self, session: AgentSession, *, event_stream: _SessionEventStream | None = None) -> None:
        self.session = session
        self._event_stream = event_stream or _SessionEventStream()
        self._unsubscribe_events = (
            session.subscribe(self._event_stream.receive) if event_stream is None else None
        )

    @classmethod
    def open(
        cls,
        data_directory: str | Path,
        workspace: str | Path,
        plugin_directory: str | Path,
        *,
        registry: PluginRegistry,
        load_plugins: bool = True,
        model_plugin: str,
        chat_id: str,
        host_context: Mapping[str, Any] | None = None,
        plugin_context_data: Mapping[str, Any] | None = None,
        plugin_services: Mapping[str, Any] | None = None,
        application_scope: ApplicationPluginScope | None = None,
        max_model_calls: int | None = None,
        extra_direct_tool_names: Sequence[str] = (),
        resume_on_restore: bool = True,
        store: Any = None,
    ) -> WorkbenchSessionBridge:
        resolved_services = dict(plugin_services or {})
        if "model_protocol_trace" not in resolved_services:
            protocol_trace = create_model_protocol_trace(data_directory, session_id=str(chat_id))
            if protocol_trace is not None:
                resolved_services["model_protocol_trace"] = protocol_trace
                logger.warning("Raw model protocol tracing is enabled; the dedicated owner-only trace may contain private conversation content.")
        event_stream = _SessionEventStream()
        return cls(
            AgentSession(
                data_directory, workspace, plugin_directory,
                registry=registry, load_plugins=load_plugins, model_plugin=model_plugin,
                tree_id=str(chat_id), host_context=host_context,
                plugin_context_data=plugin_context_data, plugin_services=resolved_services,
                application_scope=application_scope, max_model_calls=max_model_calls,
                extra_direct_tool_names=extra_direct_tool_names,
                event_listener=event_stream.receive, resume_on_restore=resume_on_restore,
                store=store,
            ),
            event_stream=event_stream,
        )

    def snapshot(self, *, include_history: bool = True) -> dict[str, Any]:
        return self.session.snapshot(include_history=include_history)

    def has_graph_draft(self) -> bool:
        """A saved graph draft is durable input, but has never been executed."""
        from cyrene.core.context.turn_reads import request_path
        snapshot = self.session.snapshot(include_history=False)
        path = request_path(self.session.store, self.session.tree.id, snapshot["leaf_id"])
        user = next((n for n in reversed(path) if n.value.get("role") == "user"), None)
        return bool(user and user.value.get("metadata", {}).get("graph_draft"))

    def prepare_retry(self) -> dict[str, str]:
        """Select the durable parent used by the next retried submission."""

        return self.session.prepare_retry()

    async def commit_public_turn(
        self,
        run_id: str,
        node_id: str,
        details: Mapping[str, Any],
    ) -> str:
        """Commit branch selection and post-public-write lifecycle effects."""

        self.session.commit_result(node_id, run_id)
        return await self._deliver_commit_hooks(node_id, details)

    async def deliver_historical_turn(self, run_id, node, details):
        owner = node.value.get("run_id") if isinstance(node.value, Mapping) else None
        if owner and str(owner) != run_id:
            raise ValueError(f"Run {run_id} does not own node {node.id}")
        return await self._deliver_commit_hooks(node.id, details)

    async def _deliver_commit_hooks(self, node_id, details):
        # Share the ContextTree effect ledger used by tools and SessionEnd.
        tree_id = self.session.tree.id
        store = self.session.store
        receipts = store.effect_results(tree_id, node_id)
        uncertain = []

        def checkpoint(hook_id, phase):
            key = f"public_commit:{details['event_id']}:{hook_id}"
            if phase == "started":
                previous = receipts.get(key, {}).get("phase")
                if previous == "completed":
                    return False
                if previous == "failed":
                    store.save_effect_result(tree_id, node_id, key, {"phase": phase})
                    return True
                if not store.claim_effect(tree_id, node_id, key, {"phase": phase}):
                    uncertain.append(hook_id)
                    return False
            else:
                store.save_effect_result(tree_id, node_id, key, {"phase": phase})
            return True

        await self.session.hooks.conversation_turn_committed(details, checkpoint=checkpoint)
        return ("Unconfirmed hook delivery: " + ", ".join(uncertain)) if uncertain else ""

    async def compact(
        self,
        *,
        context_limit: int,
    ) -> dict[str, Any]:
        """Force an idle conversation tree through its native compactor."""

        return await self.session.compact_context(
            context_limit=context_limit,
        )

    def completed_result(self, run_id: str) -> WorkbenchChatResult:
        """Read the authoritative terminal node and its per-turn model metrics."""

        output = self.session.final_output(run_id)
        if output is None:
            raise AgentSessionRunError("Agent run finished without a terminal response")
        if output.get("cancelled") is True:
            raise AgentSessionCancelledError(
                str(output.get("cancel_reason") or "Agent run was cancelled")
            )
        if output.get("error") is True:
            raise AgentSessionRunError(
                str(output.get("content") or "Agent run failed"),
                _cyrene_runtime_retry_exhausted=True,
                code=str(output.get("failure_kind") or output.get("code") or "agent_run_failed"),
                detail_key=str(output.get("detail_key") or ""),
                detail_params=dict(output.get("detail_params") or {}),
                retryable=bool(output.get("retryable", True)),
                status_code=int(output.get("status_code") or 0),
            )
        node_id = str(output.get("node_id") or "")
        snapshot = self.session.snapshot(include_history=False, run_id_filter=run_id)
        usage, latest_usage, model, identity, generation_duration_ms, rate = _turn_metrics(
            snapshot,
            str(run_id),
            node_id,
        )
        return WorkbenchChatResult(
            run_id=str(run_id),
            status="completed",
            text=str(output.get("content") or ""),
            node_id=node_id,
            usage=usage,
            latest_request_usage=latest_usage,
            model=model,
            model_identity=identity,
            generation_duration_ms=generation_duration_ms,
            output_tokens_per_second=rate,
            activity_messages=_UNSET_ACTIVITY_MESSAGES,
            snapshot=snapshot,
            active_plan=_turn_plan(snapshot, str(run_id)),
        )

    def pending_result(self, run_id: str) -> WorkbenchChatResult:
        """Read the authoritative paused Plugin result for one Agent run."""

        output = self.session.pending_output()
        if output is None:
            raise AgentSessionRunError("Agent session is awaiting input without a pending question")
        pending = WorkbenchPendingQuestion.from_mapping(output)
        if not pending.id:
            raise AgentSessionRunError("Agent pending question has no id")
        node_id = str(output.get("node_id") or "")
        snapshot = self.session.snapshot(include_history=False, run_id_filter=run_id)
        parent_id = ""
        for item in snapshot.get("nodes") if isinstance(snapshot.get("nodes"), list) else ():
            if isinstance(item, Mapping) and str(item.get("id") or "") == node_id:
                parent_id = str(item.get("parent_id") or "")
                break
        usage, latest_usage, model, identity, generation_duration_ms, rate = _turn_metrics(
            snapshot,
            str(run_id),
            parent_id,
        )
        return WorkbenchChatResult(
            run_id=str(run_id),
            status="awaiting_user",
            text=pending.text,
            node_id=node_id,
            usage=usage,
            latest_request_usage=latest_usage,
            model=model,
            model_identity=identity,
            generation_duration_ms=generation_duration_ms,
            output_tokens_per_second=rate,
            activity_messages=_UNSET_ACTIVITY_MESSAGES,
            snapshot=snapshot,
            pending_question=pending,
            active_plan=pending.plan,
        )

    def current_result(self, run_id: str) -> WorkbenchChatResult:
        if self.session.is_awaiting_user:
            return self.pending_result(run_id)
        return self.completed_result(run_id)

    async def _result(
        self,
        run_id: str,
        *,
        publish: WorkbenchPublisher | None,
        replay: bool,
        cancel_on_caller_cancel: bool,
    ) -> WorkbenchChatResult:
        binding = (
            _PublisherBinding(self.session, publish, run_id=run_id, replay=replay,
                              event_stream=self._event_stream)
            if publish is not None
            else None
        )
        try:
            await self.session.drain()
        except asyncio.CancelledError:
            if cancel_on_caller_cancel:
                try:
                    await asyncio.shield(
                        self.session.cancel("workbench_run_cancelled", timeout=5.0)
                    )
                except (TimeoutError, asyncio.CancelledError):
                    self.session.request_cancel("workbench_run_cancelled")
            raise
        finally:
            if binding is not None:
                await asyncio.shield(binding.close())

        return await asyncio.to_thread(self.current_result, run_id)

    async def submit_result(
        self,
        text: str,
        *,
        run_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> WorkbenchChatResult:
        normalized_run_id = str(run_id or f"run_{uuid4().hex}")
        binding = (
            _PublisherBinding(
                self.session,
                publish,
                run_id=normalized_run_id,
                replay=False,
                event_stream=self._event_stream,
            )
            if publish is not None
            else None
        )
        try:
            await _commit_input(
                self.session.submit, text,
                run_id=normalized_run_id,
                metadata=metadata,
            )
            await self.session.drain()
        except asyncio.CancelledError:
            if cancel_on_caller_cancel:
                try:
                    await asyncio.shield(
                        self.session.cancel("workbench_run_cancelled", timeout=5.0)
                    )
                except (TimeoutError, asyncio.CancelledError):
                    self.session.request_cancel("workbench_run_cancelled")
            raise
        finally:
            if binding is not None:
                await asyncio.shield(binding.close())

        return await asyncio.to_thread(self.current_result, normalized_run_id)

    async def submit(
        self,
        text: str,
        *,
        run_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> str:
        result = await self.submit_result(
            text,
            run_id=run_id,
            metadata=metadata,
            publish=publish,
            cancel_on_caller_cancel=cancel_on_caller_cancel,
        )
        return result.text

    async def resume_result(
        self,
        *,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> WorkbenchChatResult:
        run_id = self.session.current_run_id
        if not run_id:
            raise AgentSessionRunError("Agent session has no run to resume")
        return await self._result(
            run_id,
            publish=publish,
            replay=True,
            cancel_on_caller_cancel=cancel_on_caller_cancel,
        )

    async def resume(
        self,
        *,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> str:
        return (
            await self.resume_result(
                publish=publish,
                cancel_on_caller_cancel=cancel_on_caller_cancel,
            )
        ).text

    async def answer_result(
        self,
        question_id: str,
        answer: str,
        *,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> WorkbenchChatResult:
        run_id = self.session.current_run_id
        if not run_id:
            raise AgentSessionRunError("Agent session has no run to answer")
        binding = (
            _PublisherBinding(
                self.session,
                publish,
                run_id=run_id,
                replay=False,
                event_stream=self._event_stream,
            )
            if publish is not None
            else None
        )
        try:
            await _commit_input(self.session.answer, question_id, answer)
            await self.session.drain()
        except asyncio.CancelledError:
            if cancel_on_caller_cancel:
                try:
                    await asyncio.shield(
                        self.session.cancel("workbench_run_cancelled", timeout=5.0)
                    )
                except (TimeoutError, asyncio.CancelledError):
                    self.session.request_cancel("workbench_run_cancelled")
            raise
        finally:
            if binding is not None:
                await asyncio.shield(binding.close())
        return await asyncio.to_thread(self.current_result, run_id)

    async def answer(
        self,
        question_id: str,
        answer: str,
        *,
        publish: WorkbenchPublisher | None = None,
        cancel_on_caller_cancel: bool = True,
    ) -> str:
        return (
            await self.answer_result(
                question_id,
                answer,
                publish=publish,
                cancel_on_caller_cancel=cancel_on_caller_cancel,
            )
        ).text

    async def cancel(self, reason: str = "user_cancelled") -> bool:
        return await self.session.cancel(reason)

    async def reject_pending_for_new_message(self) -> None:
        """Deny the pending operation, then settle it before a fresh turn."""

        pending = self.session.pending_output()
        if pending is None:
            raise AgentSessionRunError("Agent session is awaiting input without a pending question")
        self.session.reject_pending_answer(str(pending.get("id") or ""))
        await self.session.cancel("pending_confirmation_denied_by_new_message")

    def close(self) -> None:
        self.session.close()
        if self._unsubscribe_events is not None:
            self._unsubscribe_events()
        self._event_stream.close()


__all__ = [
    "AgentSessionCancelledError",
    "AgentSessionRunError",
    "WorkbenchChatResult",
    "WorkbenchPendingQuestion",
    "WorkbenchPublisher",
    "WorkbenchSessionBridge",
    "project_tool_activity_messages",
    "workbench_events",
]
