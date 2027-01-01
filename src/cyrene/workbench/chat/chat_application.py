"""Agent-independent Workbench Chat domain and projection helpers.

This module deliberately owns only persisted chat documents, public DTO
projection and ContextTree transcript reads.
It must stay importable without loading the retired ``cyrene.workbench.chat``
composition module or the legacy Agent runtime.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from cyrene.core.plugin.permission_grants import is_permission_question_kind
from cyrene.localization import app_language, localized
from cyrene.model.constants import NETWORK_RETRY_LIMIT
from cyrene.workbench.chat.chat_usage import (
    USAGE_KEYS as _USAGE_KEYS,
    latest_request_usage,
    normalized_usage,
    runtime_usage_message_fields,
)
from cyrene.workbench.persistence.document_merge import plain as _clone_json
from .workspace_change_service import WorkspaceChangeService, WorkspaceChangesBaseline


logger = logging.getLogger(__name__)


def _composer_context_service():
    from cyrene.core.plugin import application_plugin_service

    service = application_plugin_service("composer_context")
    if service is None:
        raise RuntimeError(
            "Required Plugin application service is unavailable: composer_context"
        )
    return service

_VISIBLE_PLAN_STATUSES = {"proposed", "active", "paused"}
_FORK_METADATA_FIELDS = ("forkedFromChatId", "forkedAtMessageId", "forkMessage")
_TRACE_FIELDS = (
    "kind",
    "toolCallId",
    "text",
    "tool",
    "preview",
    "status",
    "failed",
    "progress",
    "progressCurrent",
    "progressTotal",
    "startedAt",
    "reasoningOffset",
    "detailKey",
    "detailParams",
    "presentation",
    "imageObservation",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def short_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _builtin_agent_fields(model: str = "") -> dict[str, Any]:
    """Return the stable built-in binding without loading legacy Agent code."""

    capabilities = {
        "session": {"load": "supported", "fork": "supported", "close": "supported"},
        "input": {
            "text": "supported",
            "image": "supported",
            "file": "supported",
            "audio": "supported",
        },
        "output": {
            "streaming": "supported",
            "reasoning": "supported",
            "toolLifecycle": "supported",
            "artifacts": "supported",
            "diff": "supported",
        },
        "interaction": {
            "permission": "supported",
            "elicitation": "supported",
            "steer": "supported",
            "cancel": "supported",
        },
        "model": {
            "agentManaged": "unsupported",
            "cyreneManaged": [],
            "switchDuringSession": "supported",
            "reasoningEffort": "supported",
        },
    }
    return {
        "agent": {
            "installationId": "agent_cyrene_builtin",
            "agentId": "cyrene",
            "displayName": "Cyrene",
            "version": "1.0.0",
            "driver": "cyrene_builtin",
            "protocolVersion": 1,
            "externalSessionId": "",
            "bindingLocked": False,
        },
        "modelAccess": {
            "mode": "cyrene_managed",
            "profileId": "",
            "protocol": "",
            "model": str(model or ""),
        },
        "capabilities": capabilities,
        "capabilitiesRevision": 1,
    }


def agent_fields(chat: Mapping[str, Any]) -> dict[str, Any]:
    fields = _builtin_agent_fields(str(chat.get("model") or ""))
    for key in ("agent", "modelAccess", "capabilities"):
        raw = chat.get(key)
        if isinstance(raw, Mapping):
            fields[key] = _clone_json(dict(raw))
    revision = chat.get("capabilitiesRevision")
    if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
        fields["capabilitiesRevision"] = revision
    return fields


def _default_boost_allow_external_agents() -> bool:
    try:
        from cyrene.platform import settings_store

        return bool(settings_store.get("boost_allow_external_agents_default", False))
    except Exception:
        return False


def new_chat(
    project_id: str,
    title: str = "",
    model: str = "",
    *,
    project_memory_snapshot: Mapping[str, Any] | None = None,
    agent: Mapping[str, Any] | None = None,
    model_access: Mapping[str, Any] | None = None,
    capabilities: Mapping[str, Any] | None = None,
    soul_active: bool | None = None,
    workspace_active: bool | None = None,
    short_term_memory_active: bool | None = None,
    project_memory_active: bool | None = None,
    reasoning_effort: str = "",
    boost_active: bool | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    supplied_title = str(title or "").strip()
    if soul_active is None or workspace_active is None:
        defaults = _composer_context_service().default_input_context()

        if soul_active is None:
            soul_active = bool(defaults["soulActive"])
        if workspace_active is None:
            workspace_active = bool(defaults["workspaceActive"])
    chat: dict[str, Any] = {
        "id": short_id("wbchat"),
        "projectId": str(project_id or ""),
        "kind": "chat",
        "title": supplied_title[:60] or localized("New chat", "新对话"),
        "titleLocked": bool(supplied_title),
        "status": "idle",
        "model": str(model or ""),
        "permissionMode": "auto",
        "createdAt": now,
        "updatedAt": now,
        "messages": [],
        "completedTurnCount": 0,
        "soulActive": bool(soul_active),
        "workspaceActive": bool(workspace_active),
        "shortTermMemoryActive": (
            True if short_term_memory_active is None else bool(short_term_memory_active)
        ),
        "projectMemoryActive": (
            True if project_memory_active is None else bool(project_memory_active)
        ),
        "boostActive": bool(boost_active),
        "boostAllowExternalAgents": _default_boost_allow_external_agents(),
    }
    fields = _builtin_agent_fields(model)
    if isinstance(agent, Mapping):
        fields["agent"] = copy.deepcopy(dict(agent))
    if isinstance(model_access, Mapping):
        fields["modelAccess"] = copy.deepcopy(dict(model_access))
    if isinstance(capabilities, Mapping):
        fields["capabilities"] = copy.deepcopy(dict(capabilities))
    chat.update(fields)
    if reasoning_effort:
        chat["reasoningEffort"] = str(reasoning_effort)
    if isinstance(project_memory_snapshot, Mapping):
        frozen_snapshot = {
            "prompt": str(project_memory_snapshot.get("prompt") or ""),
            "modifiedAt": str(project_memory_snapshot.get("modifiedAt") or ""),
            "hash": str(project_memory_snapshot.get("hash") or ""),
        }
        for key in (
            "shortTermContext",
            "structuredContext",
            "memoryContextHash",
        ):
            if key in project_memory_snapshot:
                frozen_snapshot[key] = str(project_memory_snapshot.get(key) or "")
        chat["projectMemorySnapshot"] = frozen_snapshot
    return chat


def chat_soul_active(
    chat: Mapping[str, Any],
    *,
    defaults: Mapping[str, Any] | None = None,
) -> bool:
    if isinstance(chat.get("soulActive"), bool):
        return bool(chat["soulActive"])
    resolved = defaults or _composer_context_service().default_input_context()
    return bool(resolved["soulActive"])


def chat_workspace_active(
    chat: Mapping[str, Any],
    *,
    defaults: Mapping[str, Any] | None = None,
) -> bool:
    if isinstance(chat.get("workspaceActive"), bool):
        return bool(chat["workspaceActive"])
    resolved = defaults or _composer_context_service().default_input_context()
    return bool(resolved["workspaceActive"])


def chat_short_term_memory_active(chat: Mapping[str, Any]) -> bool:
    value = chat.get("shortTermMemoryActive")
    return bool(value) if isinstance(value, bool) else True


def chat_project_memory_active(chat: Mapping[str, Any]) -> bool:
    from cyrene.workbench.projects.assistant import ASSISTANT_SCOPE_ID

    if (chat.get("projectId") == ASSISTANT_SCOPE_ID
            and chat.get("kind") in {"personal-assistant", "assistant-task"}):
        return True
    value = chat.get("projectMemoryActive")
    return bool(value) if isinstance(value, bool) else True


def resolve_composer_input_context(
    chat: Mapping[str, Any],
    workspace_dir: str | Path,
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """Delegate every composer-owned context field to its required Plugin."""

    return _composer_context_service().resolve_input_context(
        project_id=str(chat.get("projectId") or ""),
        soul_active=chat_soul_active(chat),
        workspace_active=chat_workspace_active(chat),
        workspace_dir=str(workspace_dir or ""),
        remote_device_ids=chat.get("remoteDeviceIds") or (),
        context_activations=chat.get("contextActivations"),
        strict=bool(strict),
    )


def normalize_workspace_override(path: Any) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("workspace override must be an absolute path")
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("workspace override does not exist") from exc
    if not resolved.is_dir():
        raise ValueError("workspace override must be a directory")
    return str(resolved)


def normalize_workspace_surface(
    value: Any,
    *,
    chat_id: str,
    project_id: str,
) -> dict[str, Any] | None:
    """Validate the durable descriptor for a conversation workspace surface."""

    if value is None:
        return None
    if not chat_id or not project_id or not isinstance(value, Mapping):
        raise ValueError("invalid_workspace_surface")
    try:
        encoded = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        raise ValueError("invalid_workspace_surface") from None
    if len(encoded) > 50_000 or str(value.get("schemaVersion") or "") != "1":
        raise ValueError("invalid_workspace_surface")

    surface_id = str(value.get("surfaceId") or "").strip()
    pack_id = str(value.get("packId") or "").strip()
    resource_key = str(value.get("resourceKey") or "").strip()
    resource_value = value.get("resource")
    if (
        not surface_id
        or len(surface_id) > 200
        or not pack_id
        or len(pack_id) > 200
        or not resource_key
        or len(resource_key) > 5_000
        or not isinstance(resource_value, Mapping)
    ):
        raise ValueError("invalid_workspace_surface")

    resource = copy.deepcopy(dict(resource_value))
    kind = str(resource.get("kind") or "").strip()
    resource_project_id = str(
        resource.get("projectId") or resource.get("project_id") or ""
    ).strip()
    if (
        not kind
        or len(kind) > 80
        or not resource_project_id
        or resource_project_id != str(project_id or "")
    ):
        raise ValueError("invalid_workspace_surface")
    resource["kind"] = kind
    resource["projectId"] = resource_project_id
    resource.pop("project_id", None)

    if kind in {"file", "directory"}:
        path = str(resource.get("path") or "").strip().replace("\\", "/")
        parts = path.split("/")
        if (
            not path
            or len(path) > 4_096
            or path.startswith("/")
            or re.match(r"^[A-Za-z]:/", path)
            or any(part in {"", ".."} for part in parts)
            or any(part == "." for part in parts if path != ".")
            or (path == "." and kind != "directory")
        ):
            raise ValueError("invalid_workspace_surface")
        resource["path"] = path
        if resource_key != f"{resource_project_id}:{kind}:{path}":
            raise ValueError("invalid_workspace_surface")

    descriptor: dict[str, Any] = {
        "schemaVersion": 1,
        "surfaceId": surface_id,
        "packId": pack_id,
        "resource": resource,
        "resourceKey": resource_key,
        "activity": str(value.get("activity") or "")[:80],
        "attention": "reveal",
        "chatId": str(chat_id or ""),
    }
    for key, limit in (
        ("priority", 80),
        ("lifetime", 80),
        ("preferredSide", 20),
    ):
        text = str(value.get(key) or "").strip()
        if text:
            descriptor[key] = text[:limit]
    return descriptor


def resolve_chat_workspace_dir(
    chat: Mapping[str, Any],
    project: Mapping[str, Any],
    project_workspace_resolver: Callable[[Mapping[str, Any] | None], str],
) -> str:
    override = str(chat.get("workspaceOverride") or "").strip()
    if not override:
        return project_workspace_resolver(project)
    return project_workspace_resolver(
        {"workspacePath": normalize_workspace_override(override)}
    )


def completed_turn_count(chat: Mapping[str, Any]) -> int:
    stored = chat.get("completedTurnCount")
    if isinstance(stored, int) and not isinstance(stored, bool) and stored >= 0:
        return stored
    projection = chat.get("_messageProjection")
    projected = (
        projection.get("completedTurnCount")
        if isinstance(projection, Mapping)
        else None
    )
    if isinstance(projected, int) and not isinstance(projected, bool) and projected >= 0:
        return projected
    return sum(
        1
        for message in chat.get("messages") or ()
        if isinstance(message, Mapping)
        and str(message.get("role") or "") == "assistant"
        and "processingDurationMs" in message
        and not bool(message.get("systemInitiated"))
    )


def next_completed_turn_count(
    chat: Mapping[str, Any],
    *,
    retry: bool = False,
    command: str = "",
    is_side_agent: bool = False,
) -> int:
    count = completed_turn_count(chat)
    if not retry and not command and not is_side_agent:
        count += 1
    return count


def is_hidden_protocol_record(message: Any) -> bool:
    return bool(
        isinstance(message, Mapping)
        and (
            message.get("hidden_from_ui")
            or str(message.get("record_kind") or "")
            in {"execution_handoff", "execution_outcome"}
        )
    )


def message_event_time(message: Mapping[str, Any]) -> datetime | None:
    raw = str(message.get("createdAt") or message.get("created_at") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def messages_in_chronological_order(messages: list[Any]) -> list[Any]:
    if not messages:
        return list(messages)
    times: list[datetime] = []
    for message in messages:
        if not isinstance(message, Mapping):
            return list(messages)
        event_time = message_event_time(message)
        if event_time is None:
            return list(messages)
        times.append(event_time)
    return [
        message
        for index, message in sorted(
            enumerate(messages),
            key=lambda pair: (times[pair[0]], pair[0]),
        )
    ]


def _activity_tool_call_key(message: Mapping[str, Any]) -> tuple[str, ...]:
    if not message.get("activityCard"):
        return ()
    trace = message.get("trace")
    if not isinstance(trace, list):
        return ()
    identities: set[str] = set()
    for entry in trace:
        if not isinstance(entry, Mapping):
            continue
        identity = str(entry.get("toolCallId") or entry.get("tool_call_id") or "")
        if not identity:
            continue
        if entry.get("kind") == "permission":
            # ContextTree stores the review id; RunTimeline namespaces it.
            # Both identify the same review, including in older saved cards.
            identity = "permission:" + identity.removeprefix("permission:")
        identities.add(identity)
    return tuple(sorted(identities))


def _canonical_timeline_rank(message: Mapping[str, Any]) -> int:
    identity = str(message.get("id") or "")
    return int(bool(
        message.get("timelineVersion")
        or (
            message.get("runId")
            and message.get("timelineOrder") is not None
            and identity.startswith("run_")
            and (":activity:" in identity or ":message:" in identity)
        )
    ))


def _bash_trace_id(entry: Any) -> str:
    if isinstance(entry, Mapping) and "Bash" in (entry.get("tool"), entry.get("text")):
        call_id = entry.get("toolCallId") or entry.get("tool_call_id")
        if isinstance(call_id, str):
            return call_id
    return ""


def _bash_trace_entries(message: Mapping[str, Any]) -> dict[str, Mapping[str, Any] | None]:
    trace = message.get("trace")
    entries: dict[str, Mapping[str, Any] | None] = {}
    for entry in trace if isinstance(trace, list) else ():
        if call_id := _bash_trace_id(entry):
            entries[call_id] = None if call_id in entries else entry
    return entries


def _bash_trace_command(entry: Mapping[str, Any] | None) -> str | None:
    if entry is None:
        return None
    args = entry.get("input")
    command = args.get("command") if isinstance(args, Mapping) else None
    if not isinstance(command, str):
        command = entry.get("command")
    return command if isinstance(command, str) else None


def _distinct_bash_activities(current: Mapping[str, Any], candidate: Mapping[str, Any]) -> bool:
    current_entries = _bash_trace_entries(current)
    candidate_entries = _bash_trace_entries(candidate)
    shared_calls = current_entries.keys() & candidate_entries.keys()
    if not shared_calls:
        return False
    # A paused permission call resuming in the answer run shares its toolCallId
    # across two ChatRuns; never treat the completion as a second Bash call.
    if any(
        (str((current_entries[cid] or {}).get("status") or "") == "awaiting_user")
        != (str((candidate_entries[cid] or {}).get("status") or "") == "awaiting_user")
        for cid in shared_calls
    ):
        return False
    current_source, candidate_source = current.get("sourceId"), candidate.get("sourceId")
    if current_source and candidate_source:
        return current_source != candidate_source
    current_run, candidate_run = current.get("runId"), candidate.get("runId")
    if current_run and candidate_run and current_run != candidate_run:
        return True
    for call_id in shared_calls:
        first = _bash_trace_command(current_entries[call_id])
        second = _bash_trace_command(candidate_entries[call_id])
        if first is not None and second is not None and first != second:
            return True
    return False


def restore_bash_trace_details(message: dict[str, Any], fallback: Mapping[str, Any]) -> None:
    """Recover command text and exit code from equivalent Bash activity."""
    trace = message.get("trace")
    if not isinstance(trace, list):
        return
    details = _bash_trace_entries(fallback)
    if not details:
        return
    current = _bash_trace_entries(message)
    merged = list(trace)
    for index, entry in enumerate(trace):
        call_id = _bash_trace_id(entry)
        if not call_id or current.get(call_id) is None or (detail := details.get(call_id)) is None:
            continue
        updated = dict(entry)
        command, fallback_command = _bash_trace_command(entry), _bash_trace_command(detail)
        if command is not None and fallback_command is not None and command != fallback_command:
            continue
        if command is None and fallback_command is not None:
            updated["command"] = fallback_command
        if type(entry.get("exitCode")) is not int and type(exit_code := detail.get("exitCode")) is int:
            updated["exitCode"] = exit_code
        merged[index] = updated
    message["trace"] = merged


def _merge_resumed_trace_entries(
    merged: dict[str, Any],
    secondary: Mapping[str, Any],
) -> None:
    """Upgrade paused ``awaiting_user`` trace entries with their resumed completion."""
    primary_trace = merged.get("trace")
    secondary_trace = secondary.get("trace")
    if not isinstance(primary_trace, list) or not isinstance(secondary_trace, list):
        return
    secondary_by_id: dict[str, Mapping[str, Any]] = {}
    for entry in secondary_trace:
        if not isinstance(entry, Mapping):
            continue
        call_id = str(entry.get("toolCallId") or entry.get("tool_call_id") or "")
        if call_id:
            secondary_by_id[call_id] = entry
    updated_any = False
    next_trace = list(primary_trace)
    for index, entry in enumerate(primary_trace):
        if not isinstance(entry, Mapping) or str(entry.get("status") or "") != "awaiting_user":
            continue
        call_id = str(entry.get("toolCallId") or entry.get("tool_call_id") or "")
        resumed = secondary_by_id.get(call_id)
        if resumed is None or str(resumed.get("status") or "") == "awaiting_user":
            continue
        combined = dict(entry)
        for key, value in resumed.items():
            if key in {"startedAt", "input", "command"} and combined.get(key) not in (None, ""):
                continue
            if value not in (None, "") or key in {"status", "failed", "exitCode"}:
                combined[key] = value
        next_trace[index] = combined
        updated_any = True
    if updated_any:
        merged["trace"] = next_trace
        if secondary.get("endedAt"):
            merged["endedAt"] = secondary["endedAt"]
        if secondary.get("status") and str(secondary.get("status")) != "awaiting_user":
            merged["status"] = secondary["status"]


def _merge_equivalent_projection(
    current: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep the canonical timeline identity while retaining legacy-only metrics."""

    if _canonical_timeline_rank(candidate) > _canonical_timeline_rank(current):
        secondary, primary = current, candidate
    else:
        secondary, primary = candidate, current
    merged = {**secondary, **primary}
    _merge_resumed_trace_entries(merged, secondary)
    restore_bash_trace_details(merged, secondary)
    return merged


def _drop_covered_legacy_activity_cards(messages: list[Any]) -> list[Any]:
    """Drop legacy ContextTree activity cards fully covered by canonical cards in the same turn."""
    # Partition into turns bounded by user messages so repeated tool calls in
    # separate turns remain independent.
    turns: list[list[Any]] = []
    current_turn: list[Any] = []
    for item in messages:
        if isinstance(item, Mapping) and str(item.get("role") or "") == "user":
            if current_turn:
                turns.append(current_turn)
                current_turn = []
            turns.append([item])
            continue
        current_turn.append(item)
    if current_turn:
        turns.append(current_turn)

    filtered: list[Any] = []
    for turn in turns:
        if len(turn) == 1 and isinstance(turn[0], Mapping) and str(turn[0].get("role") or "") == "user":
            filtered.append(turn[0])
            continue
        canonical_cards: list[tuple[dict[str, Any], set[str]]] = []
        for item in turn:
            if isinstance(item, dict) and _canonical_timeline_rank(item) > 0:
                key = _activity_tool_call_key(item)
                if key:
                    canonical_cards.append((item, set(key)))
        if not canonical_cards:
            filtered.extend(turn)
            continue
        for item in turn:
            if isinstance(item, Mapping) and _canonical_timeline_rank(item) == 0:
                key = _activity_tool_call_key(item)
                if key:
                    compatible = [
                        (canonical, ids)
                        for canonical, ids in canonical_cards
                        if not _distinct_bash_activities(canonical, item)
                    ]
                    covered_ids: set[str] = set()
                    for _canonical, ids in compatible:
                        covered_ids.update(ids)
                    if set(key).issubset(covered_ids):
                        for canonical, _ids in compatible:
                            restore_bash_trace_details(canonical, item)
                        continue
            filtered.append(item)
    return filtered


def deduplicate_projected_messages(messages: list[Any]) -> list[Any]:
    """Collapse legacy and canonical copies of the same projected Agent record.

    During the timeline migration, permission-resume and fallback finalization
    could persist both a ``run_*:activity:*`` record and an
    ``activity_assistant_*`` projection for the same tool call.  Some resumed
    replies were likewise saved once by the run timeline and once by the legacy
    result projection.  Tool-call identity and an adjacent canonical/legacy
    reply pair are strong enough to repair those records without merging real
    repeated calls or separate user turns.
    """

    result: list[Any] = []
    seen_ids: dict[str, int] = {}
    seen_user_requests: dict[str, int] = {}
    activity_indices: dict[tuple[str, ...], list[int]] = {}
    reply_indices: dict[str, int] = {}
    for raw in messages_in_chronological_order(messages):
        if not isinstance(raw, Mapping):
            result.append(raw)
            continue
        message = dict(raw)
        msg_id = str(message.get("id") or "").strip()
        if msg_id and msg_id in seen_ids:
            idx = seen_ids[msg_id]
            result[idx] = {**result[idx], **message}
            continue
        if str(message.get("role") or "") == "user":
            req_id = str(message.get("clientRequestId") or "").strip()
            if req_id and req_id in seen_user_requests:
                idx = seen_user_requests[req_id]
                result[idx] = {**result[idx], **message}
                if msg_id:
                    seen_ids[msg_id] = idx
                continue
            activity_indices.clear()
            reply_indices.clear()
            if msg_id:
                seen_ids[msg_id] = len(result)
            if req_id:
                seen_user_requests[req_id] = len(result)
            result.append(message)
            continue
        activity_key = _activity_tool_call_key(message)
        if activity_key:
            matching_indices = activity_indices.setdefault(activity_key, [])
            existing_index = next(
                (index for index in matching_indices if not _distinct_bash_activities(result[index], message)),
                None,
            )
            if existing_index is not None:
                result[existing_index] = _merge_equivalent_projection(
                    result[existing_index],
                    message,
                )
                continue
            matching_indices.append(len(result))
            result.append(message)
            continue
        content = str(message.get("content") or "")
        if (
            str(message.get("role") or "") == "assistant"
            and content
            and not message.get("intermediate")
            and not message.get("notificationCard")
        ):
            existing_index = reply_indices.get(content)
            if existing_index is not None:
                existing = result[existing_index]
                ranks = {
                    _canonical_timeline_rank(existing),
                    _canonical_timeline_rank(message),
                }
                existing_time = message_event_time(existing)
                candidate_time = message_event_time(message)
                close_in_time = bool(
                    existing_time is not None
                    and candidate_time is not None
                    and abs((candidate_time - existing_time).total_seconds()) <= 30
                )
                if ranks == {0, 1} and close_in_time:
                    result[existing_index] = _merge_equivalent_projection(
                        existing,
                        message,
                    )
                    continue
            reply_indices[content] = len(result)
        result.append(message)
    return _drop_covered_legacy_activity_cards(result)


def merge_chat_messages_chronologically(
    chat: dict[str, Any],
    additions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    messages = chat.setdefault("messages", [])
    if not additions:
        messages[:] = deduplicate_projected_messages(messages)
        return messages
    by_id: dict[str, int] = {}
    times: list[datetime | None] = []
    for index, existing in enumerate(messages):
        if isinstance(existing, Mapping):
            identity = str(existing.get("id") or "")
            if identity and identity not in by_id:
                by_id[identity] = index
            times.append(message_event_time(existing))
        else:
            times.append(None)
    causal_floor = 0
    for item in additions:
        if not isinstance(item, dict):
            continue
        identity = str(item.get("id") or "")
        existing_index = by_id.get(identity, -1) if identity else -1
        if existing_index >= 0:
            merged = {**messages[existing_index], **item}
            restore_bash_trace_details(merged, messages[existing_index])
            messages[existing_index] = merged
            times[existing_index] = message_event_time(merged)
            causal_floor = max(causal_floor, existing_index + 1)
            continue
        item_time = message_event_time(item)
        insert_at = len(messages)
        if item_time is not None:
            for index in range(causal_floor, len(messages)):
                current_time = times[index]
                if current_time is not None and current_time > item_time:
                    insert_at = index
                    break
        insert_at = max(causal_floor, insert_at)
        messages.insert(insert_at, item)
        times.insert(insert_at, item_time)
        if insert_at < len(messages) - 1:
            by_id = {
                str(m.get("id") or ""): idx
                for idx, m in enumerate(messages)
                if isinstance(m, Mapping) and str(m.get("id") or "")
            }
        elif identity:
            by_id[identity] = insert_at
        causal_floor = insert_at + 1
    messages[:] = deduplicate_projected_messages(messages)
    return messages


def _permission_transcript_question_ids(messages: Any) -> set[str]:
    ids: set[str] = set()
    for item in messages or ():
        if not isinstance(item, Mapping):
            continue
        if item.get("questionPrompt") and is_permission_question_kind(item.get("questionKind")):
            qid = str(item.get("questionId") or "").strip()
            if qid:
                ids.add(qid)
    return ids


def _is_hidden_permission_transcript_record(
    message: Mapping[str, Any],
    permission_question_ids: set[str],
) -> bool:
    if message.get("questionPrompt") and is_permission_question_kind(message.get("questionKind")):
        return True
    if str(message.get("role") or "") == "user":
        answer_qid = str(message.get("answerToQuestionId") or "").strip()
        if answer_qid and (
            answer_qid in permission_question_ids
            or answer_qid.startswith("permission_")
        ):
            return True
    return False


def chat_preview(chat: Mapping[str, Any]) -> str:
    projection = chat.get("_messageProjection")
    if isinstance(projection, Mapping) and "preview" in projection:
        return str(projection.get("preview") or "")
    messages = list(chat.get("messages") or ())
    perm_ids = _permission_transcript_question_ids(messages)
    for message in reversed(messages):
        if (
            not isinstance(message, Mapping)
            or is_hidden_protocol_record(message)
            or _is_hidden_permission_transcript_record(message, perm_ids)
        ):
            continue
        text = str(message.get("content") or "").strip()
        if text:
            return text.replace("\n", " ")[:80]
    return ""


def chat_first_message(chat: Mapping[str, Any]) -> str:
    projection = chat.get("_messageProjection")
    if isinstance(projection, Mapping) and "firstMessage" in projection:
        return str(projection.get("firstMessage") or "")
    messages = list(chat.get("messages") or ())
    perm_ids = _permission_transcript_question_ids(messages)
    visible = [
        item
        for item in messages
        if isinstance(item, Mapping)
        and not is_hidden_protocol_record(item)
        and not _is_hidden_permission_transcript_record(item, perm_ids)
    ]
    for preferred_role in ("user", ""):
        for message in visible:
            if preferred_role and str(message.get("role") or "") != preferred_role:
                continue
            text = str(message.get("content") or "").strip()
            if text:
                return text.replace("\n", " ")[:80]
    return ""


def aggregate_usage(messages: list[Any]) -> dict[str, int]:
    totals = {key: 0 for key in _USAGE_KEYS}
    for message in messages:
        usage = message.get("usage") if isinstance(message, Mapping) else None
        if not isinstance(usage, Mapping):
            continue
        for key in _USAGE_KEYS:
            try:
                totals[key] += max(0, int(usage.get(key) or 0))
            except (TypeError, ValueError, OverflowError):
                pass
    if not totals["total_tokens"]:
        totals["total_tokens"] = (
            totals["prompt_tokens"] + totals["completion_tokens"]
        )
    return totals


def _public_usage(
    chat: Mapping[str, Any],
    projected_usage: Any,
    projected_latest_usage: Any,
) -> tuple[dict[str, int], dict[str, int]]:
    messages = list(chat.get("messages") or ())
    totals = (
        {key: int(projected_usage.get(key) or 0) for key in _USAGE_KEYS}
        if isinstance(projected_usage, Mapping)
        else aggregate_usage(messages)
    )
    latest = (
        normalized_usage(projected_latest_usage)
        if isinstance(projected_latest_usage, Mapping)
        else latest_request_usage(messages)
    )
    return totals, latest


def _projected_public_usage(
    chat: Mapping[str, Any],
    projection: Any,
) -> tuple[dict[str, int], dict[str, int]]:
    if not isinstance(projection, Mapping):
        return _public_usage(chat, None, None)
    return _public_usage(
        chat,
        projection.get("usage"),
        projection.get("latestUsage"),
    )


def public_message(message: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(message, dict):
        return message
    payload = {
        key: value
        for key, value in message.items()
        if key not in {"agentAttachments", "agentViewerSelections"}
    }
    if (
        str(payload.get("role") or "") == "assistant"
        and not str(payload.get("content") or "").strip()
        and (str(payload.get("reasoning") or "").strip() or payload.get("trace"))
    ):
        payload.setdefault("activityCard", True)
    return payload


def _copy_lineage_fields(chat: Mapping[str, Any], payload: dict[str, Any]) -> None:
    for key in (
        "parentChatId",
        "sourceQuote",
        "sourceMessageId",
        "forkedFromChatId",
        "forkedAtMessageId",
        "forkMessage",
        "contextGraphReplay",
    ):
        if chat.get(key):
            payload[key] = chat.get(key)
    if "contextBranched" in chat:
        payload["contextBranched"] = bool(chat.get("contextBranched"))


def public_chat_light(
    chat: Mapping[str, Any],
    *,
    active_run: Any = None,
    composer_context: Any = None,
    default_input_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    composer = composer_context or _composer_context_service()
    defaults = default_input_context
    if defaults is None and (
        not isinstance(chat.get("soulActive"), bool)
        or not isinstance(chat.get("workspaceActive"), bool)
    ):
        defaults = composer.default_input_context()
    projection = chat.get("_messageProjection")
    usage, latest_usage = _projected_public_usage(chat, projection)
    persisted_status = str(chat.get("status") or "idle")
    last_run = chat.get("lastRun") if isinstance(chat.get("lastRun"), Mapping) else {}
    if active_run is not None:
        run_status = str(getattr(active_run, "status", "") or "running")
    else:
        last_status = str(last_run.get("status") or "").lower()
        last_outcome = str(last_run.get("outcome") or "").lower()
        reason = str(last_run.get("terminationReason") or "").lower()
        if last_status == "error" or last_outcome == "error":
            run_status = "failed"
        elif last_status in {"cancelled", "interrupted"} or reason in {
            "cancelled",
            "user_interrupted",
            "shutdown_timeout",
        }:
            run_status = "cancelled"
        elif (
            last_outcome == "awaiting" or reason == "awaiting_user"
        ) and isinstance(chat.get("pendingQuestion"), Mapping):
            run_status = "awaiting_user"
        elif last_status in {"done", "completed", "success"} or last_outcome == "reply":
            run_status = "completed"
        else:
            run_status = "idle" if persisted_status == "running" else persisted_status
    payload: dict[str, Any] = {
        "id": chat.get("id"),
        "projectId": chat.get("projectId"),
        "kind": str(chat.get("kind") or "chat"),
        "title": chat.get("title"),
        "status": persisted_status,
        "runStatus": run_status,
        "lastRun": dict(last_run) if last_run else None,
        "model": chat.get("model") or "",
        "lastModel": chat.get("lastModel") or "",
        "modelSelectionId": chat.get("modelSelectionId") or "",
        "reasoningEffort": chat.get("reasoningEffort") or "",
        "boostActive": bool(chat.get("boostActive")),
        "boostAllowExternalAgents": bool(chat.get("boostAllowExternalAgents")),
        "completedTurnCount": completed_turn_count(chat),
        "projectMemoryEnabled": isinstance(chat.get("projectMemorySnapshot"), Mapping),
        "projectMemoryModifiedAt": str(
            (chat.get("projectMemorySnapshot") or {}).get("modifiedAt") or ""
        ),
        "projectMemoryHash": str(
            (chat.get("projectMemorySnapshot") or {}).get("hash") or ""
        ),
        "permissionMode": chat.get("permissionMode") or "default",
        "workspaceOverride": str(chat.get("workspaceOverride") or ""),
        "soulActive": chat_soul_active(chat, defaults=defaults),
        "workspaceActive": chat_workspace_active(chat, defaults=defaults),
        "shortTermMemoryActive": chat_short_term_memory_active(chat),
        "projectMemoryActive": chat_project_memory_active(chat),
        "contextActivations": composer.normalize(
            chat.get("contextActivations")
        ),
        "workDevice": chat.get("workDevice"),
        "workDeviceError": chat.get("workDeviceError", ""),
        "remoteDeviceIds": [
            str(item)
            for item in chat.get("remoteDeviceIds") or ()
            if str(item or "").strip()
        ],
        "createdAt": chat.get("createdAt"),
        "updatedAt": chat.get("updatedAt"),
        "preview": chat_preview(chat),
        "messageCount": (
            int(projection.get("messageCount") or 0)
            if isinstance(projection, Mapping) and "messageCount" in projection
            else len(chat.get("messages") or ())
        ),
        "usage": usage,
        "latestUsage": latest_usage,
        "pendingQuestion": chat.get("pendingQuestion") or None,
        "firstMessage": chat_first_message(chat),
    }
    _copy_lineage_fields(chat, payload)
    plan = chat.get("activePlan")
    if isinstance(plan, Mapping) and str(plan.get("status") or "") in _VISIBLE_PLAN_STATUSES:
        payload["activePlan"] = _clone_json(dict(plan))
    goal = chat.get("activeGoal")
    if isinstance(goal, Mapping):
        payload["activeGoal"] = _clone_json(dict(goal))
    workspace_surface = chat.get("workspaceSurface")
    if isinstance(workspace_surface, Mapping):
        payload["workspaceSurface"] = _clone_json(dict(workspace_surface))
    fields = agent_fields(chat)
    payload.update(fields)
    payload["agentConfigOptions"] = chat.get("agentConfigOptions") or []
    payload["agentConfigValues"] = chat.get("agentConfigValues") or {}
    payload["agentCommands"] = chat.get("agentCommands") or []
    if chat.get("agentMode") is not None:
        payload["agentMode"] = chat.get("agentMode")
    return payload


def public_chats_light(
    chats: list[Mapping[str, Any]],
    *,
    active_runs: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Project a chat collection with one Composer catalog resolution.

    Historical rows may predate the explicit Composer booleans. Their fallback
    is request-scoped: the catalog is resolved once and the resulting defaults
    are shared by every row in this projection.
    """

    composer = _composer_context_service()
    defaults: Mapping[str, Any] = {}
    if any(
        not isinstance(chat.get("soulActive"), bool)
        or not isinstance(chat.get("workspaceActive"), bool)
        for chat in chats
    ):
        defaults = composer.default_input_context()
    runs = active_runs or {}
    return [
        public_chat_light(
            chat,
            active_run=runs.get(str(chat.get("id") or "")),
            composer_context=composer,
            default_input_context=defaults,
        )
        for chat in chats
    ]


def public_chat_full(
    chat: Mapping[str, Any],
    *,
    active_run: Any = None,
) -> dict[str, Any]:
    payload = public_chat_light(chat, active_run=active_run)
    payload["messages"] = deduplicate_projected_messages([
        public_message(dict(item))
        for item in (chat.get("messages") or ())
        if isinstance(item, Mapping) and not is_hidden_protocol_record(item)
    ])
    payload["messageCount"] = len(payload["messages"])
    payload["files"] = [
        dict(item)
        for item in chat.get("generatedFiles") or ()
        if isinstance(item, Mapping) and str(item.get("path") or "").strip()
    ]
    return payload


def clear_fork_metadata(chat: dict[str, Any]) -> bool:
    changed = False
    for key in _FORK_METADATA_FIELDS:
        if key in chat:
            chat.pop(key, None)
            changed = True
    return changed


def prune_orphaned_fork_metadata(payload: dict[str, Any]) -> bool:
    chats = payload.get("chats") if isinstance(payload.get("chats"), list) else []
    ids = {
        str(chat.get("id") or "")
        for chat in chats
        if isinstance(chat, Mapping) and str(chat.get("id") or "")
    }
    changed = False
    for chat in chats:
        if not isinstance(chat, dict):
            continue
        parent_id = str(chat.get("forkedFromChatId") or "").strip()
        if parent_id and parent_id not in ids:
            changed = clear_fork_metadata(chat) or changed
    return changed


def sanitize_durable_traces(traces: list[Any]) -> list[list[dict[str, Any]]]:
    sanitized: list[list[dict[str, Any]]] = []
    if not isinstance(traces, list):
        return sanitized
    for raw_trace in traces[:100]:
        entries: list[dict[str, Any]] = []
        for raw_entry in raw_trace[:40] if isinstance(raw_trace, list) else ():
            if not isinstance(raw_entry, Mapping):
                continue
            entry: dict[str, Any] = {}
            for key in _TRACE_FIELDS:
                value = raw_entry.get(key)
                if value is None:
                    continue
                if isinstance(value, bool):
                    entry[key] = value
                elif isinstance(value, str):
                    entry[key] = value[:400]
                elif isinstance(value, (int, float)):
                    entry[key] = value
                elif isinstance(value, (dict, list)):
                    try:
                        entry[key] = json.dumps(value, ensure_ascii=False)[:2000]
                    except (TypeError, ValueError):
                        continue
            if entry:
                entries.append(entry)
        sanitized.append(entries)
    return sanitized


def pending_question_message(
    pending: Mapping[str, Any],
    *,
    trace: list[dict[str, Any]] | None = None,
    usage: Mapping[str, int] | None = None,
    latest_request_usage: Mapping[str, int] | None = None,
    files: list[dict[str, Any]] | None = None,
    model: str = "",
) -> dict[str, Any]:
    question_id = str(pending.get("id") or "")
    entry: dict[str, Any] = {
        "id": f"msg_question_{question_id}" if question_id else short_id("msg"),
        "role": "assistant",
        "content": str(pending.get("text") or ""),
        "createdAt": utc_now_iso(),
        "model": model,
        "questionPrompt": True,
        "questionId": question_id,
        "questionKind": str(pending.get("kind") or ""),
    }
    if trace:
        entry["trace"] = trace
    entry.update(runtime_usage_message_fields(usage, latest_request_usage))
    if files:
        entry["attachments"] = files
    return entry


def remove_retry_replaced_messages(
    chat: dict[str, Any],
    after_id: str,
    replaced_ids: set[str],
) -> None:
    messages = chat.setdefault("messages", [])
    cut = next(
        (
            index
            for index, item in enumerate(messages)
            if isinstance(item, Mapping)
            and str(item.get("id") or "") == str(after_id or "")
        ),
        -1,
    )
    if cut >= 0:
        messages[cut + 1 :] = [
            item
            for item in messages[cut + 1 :]
            if not isinstance(item, Mapping)
            or str(item.get("id") or "") not in replaced_ids
        ]


def mark_user_activity(chat: dict[str, Any], timestamp: str) -> None:
    chat["lastUserMessageAt"] = timestamp
    chat["updatedAt"] = timestamp


def parse_json_object(raw: Any) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match is None:
            return None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return dict(value) if isinstance(value, Mapping) else None


def _structured_model_error(exc: Exception) -> dict[str, Any]:
    from cyrene.model.error_details import ModelCallError, details_from_mapping

    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        exporter = getattr(current, "as_error_details", None)
        raw = exporter() if callable(exporter) else None
        details = details_from_mapping(raw)
        if details is not None:
            return ModelCallError(
                details, diagnostics=raw.get("stream_diagnostics"),
            ).as_error_details()
        current = current.__cause__ or current.__context__
    return {}


def chat_run_error_message(exc: Exception, lang: str = "") -> str:
    language = app_language(lang)
    details = _structured_model_error(exc)
    if details:
        return str(details["message_zh" if language == "zh" else "message_en"])
    http_error = _http_status_error(exc)
    if http_error is not None and int(http_error.response.status_code) in (401, 403):
        return localized(
            "The model service could not be authenticated. Check its API key or sign-in, then try again.",
            "无法访问模型服务：鉴权失败。请检查 API Key 或登录状态后重试。",
            language=language,
        )
    if isinstance(exc, httpx.TransportError):
        return localized(
            "The network connection still failed after {count} automatic retries. Please send this message again.",
            "网络连接异常，已自动重试 {count} 次仍未成功。请重新发送这条消息。",
            language=language,
            count=NETWORK_RETRY_LIMIT,
        )
    return localized(
        "The Agent run failed. Please try again.",
        "Agent 运行失败，请重试。",
        language=language,
    )


def _http_status_error(exc: Exception) -> httpx.HTTPStatusError | None:
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, httpx.HTTPStatusError):
            return current
        current = current.__cause__ or current.__context__
    return None


_ERROR_KEYS = {
    "quota_exhausted": "workbenchChat.error.quotaExhausted",
    "authentication_expired": "workbenchChat.error.authenticationExpired",
    "model_unavailable": "workbenchChat.error.modelUnavailable",
    "model_not_configured": "workbenchChat.error.modelNotConfigured",
    "model_authentication_failed": "workbenchChat.error.modelAuthenticationFailed",
    "model_quota_exhausted": "workbenchChat.error.modelQuotaExhausted",
    "model_rate_limited": "workbenchChat.error.modelRateLimited",
    "model_request_too_large": "workbenchChat.error.modelRequestTooLarge",
    "model_request_invalid": "workbenchChat.error.modelRequestInvalid",
    "model_timeout": "workbenchChat.error.modelTimeout",
    "model_tls_failed": "workbenchChat.error.modelTlsFailed",
    "model_connection_failed": "workbenchChat.error.modelConnectionFailed",
    "model_service_unavailable": "workbenchChat.error.modelServiceUnavailable",
    "model_response_invalid": "workbenchChat.error.modelResponseInvalid",
    "model_output_truncated": "workbenchChat.error.modelOutputTruncated",
    "model_response_incomplete": "workbenchChat.error.modelResponseIncomplete",
    "model_call_failed": "workbenchChat.error.modelCallFailed",
}


def chat_error_metadata(exc: Exception) -> dict[str, Any]:
    details = _structured_model_error(exc)
    incident = str(getattr(exc, "incident_id", "") or "")
    if details:
        return {**details, **({"incidentId": incident} if incident else {})}
    kind = str(getattr(exc, "kind", "") or getattr(exc, "code", "") or "").strip()
    if kind:
        key = str(getattr(exc, "detail_key", "") or _ERROR_KEYS.get(kind) or "")
        metadata = {
            "code": kind,
            **({"incidentId": incident} if incident else {}),
            **({"detail_key": key} if key else {"failureKind": kind}),
        }
        detail_params = getattr(exc, "detail_params", None)
        if isinstance(detail_params, Mapping):
            metadata["detail_params"] = dict(detail_params)
        return metadata
    http_error = _http_status_error(exc)
    if http_error is not None and int(http_error.response.status_code) in (401, 403):
        return {
            "code": "model_authentication_failed",
            "detail_key": _ERROR_KEYS["model_authentication_failed"],
        }
    return {"incidentId": incident} if incident else {}


class ContextTreeTranscript:
    """Read the active durable conversation branch without opening an Agent."""

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path or "")

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        from cyrene.core.context import ContextStoreRouter, TreeNotFoundError
        from cyrene.workbench.core_adapter.chat_runtime import workbench_agent_data_directory

        router = ContextStoreRouter(
            workbench_agent_data_directory(self.db_path) / "context"
        )
        try:
            try:
                tree = router.get_tree(str(session_id or ""))
            except TreeNotFoundError:
                return []
            nodes = router.get_subtree(tree.id, tree.root_id)
            dialogue = [
                node
                for node in nodes
                if isinstance(node.value, Mapping)
                and node.value.get("role")
                in {"system", "user", "context", "context_compaction", "context_reflection", "assistant", "tool_results"}
            ]
            if not dialogue:
                return []
            leaf = max(dialogue, key=lambda item: (item.created_at, item.id))
            path = router.get_path(tree.id, leaf.id)
            result: list[dict[str, Any]] = []
            for node in path:
                value = node.value if isinstance(node.value, Mapping) else {}
                if value.get("role") == "context_reflection":
                    public_nodes = value.get("public_nodes")
                    for raw in public_nodes if isinstance(public_nodes, list) else ():
                        if not isinstance(raw, Mapping):
                            continue
                        public_value = raw.get("value")
                        if not isinstance(public_value, Mapping) or public_value.get(
                            "role"
                        ) not in {"user", "assistant", "tool_results"}:
                            continue
                        public_id = str(raw.get("id") or "")
                        result.append(
                            {
                                "message_id": public_id,
                                "id": public_id,
                                "created_at": str(raw.get("created_at") or ""),
                                **copy.deepcopy(dict(public_value)),
                            }
                        )
                    continue
                if value.get("role") not in {"user", "assistant", "tool_results"}:
                    continue
                result.append(
                    {
                        "message_id": node.id,
                        "id": node.id,
                        "created_at": node.created_at.isoformat(),
                        **copy.deepcopy(dict(value)),
                    }
                )
            return result
        finally:
            router.close()


def _usage_from_message(message: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = message.get("usage")
    return raw if isinstance(raw, Mapping) else {}


def _collect_attachments(value: Any, output: list[dict[str, Any]]) -> None:
    if isinstance(value, Mapping):
        for key in ("attachments", "files", "artifacts"):
            nested = value.get(key)
            for item in nested if isinstance(nested, list) else ():
                if isinstance(item, Mapping):
                    output.append(dict(item))
        nested_value = value.get("value")
        if isinstance(nested_value, (Mapping, list)):
            _collect_attachments(nested_value, output)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (Mapping, list)):
                _collect_attachments(item, output)


def extract_exchange_timeline(
    state_messages: list[dict[str, Any]],
    state_ids_before: set[str],
) -> tuple[list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
    fresh = [
        message
        for message in state_messages
        if str(message.get("message_id") or message.get("id") or "")
        not in state_ids_before
    ]
    usage = aggregate_usage(fresh)
    timeline: list[dict[str, Any]] = []
    attachments: list[dict[str, Any]] = []
    for index, message in enumerate(fresh):
        if is_hidden_protocol_record(message):
            continue
        role = str(message.get("role") or "")
        if role == "tool_results":
            _collect_attachments(message.get("results"), attachments)
            continue
        if role != "assistant" or not bool(
            message.get("intermediate_reply") or message.get("intermediate")
        ):
            continue
        entry = {
            "id": str(message.get("message_id") or message.get("id") or short_id("msg")),
            "role": "assistant",
            "content": str(message.get("content") or ""),
            "createdAt": str(message.get("created_at") or message.get("createdAt") or utc_now_iso()),
            "intermediate": True,
        }
        model = str(message.get("model") or _usage_from_message(message).get("model") or "")
        if model:
            entry["model"] = model
        timeline.append(entry)
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in attachments:
        key = str(item.get("id") or item.get("url") or item.get("path") or "")
        if key and key not in seen:
            seen.add(key)
            deduped.append(item)
    return timeline, usage, deduped[:20]


def last_exchange_model(
    state_messages: list[dict[str, Any]],
    state_ids_before: set[str],
) -> str:
    for message in reversed(state_messages):
        if str(message.get("role") or "") != "assistant":
            continue
        identity = str(message.get("message_id") or message.get("id") or "")
        if identity and identity in state_ids_before:
            continue
        usage = _usage_from_message(message)
        model = str(usage.get("model") or message.get("model") or "").strip()
        if model:
            return model
    return ""


_BUTTON_BLOCK_RE = re.compile(
    r"^ {0,3}:::button[ \t]*\n(?P<body>.*?)\n {0,3}:::[ \t]*$",
    re.M | re.S,
)
_BUTTON_ACTION_ID_RE = re.compile(
    r"^ {0,3}action_id:[ \t]*([a-z0-9_]+)[ \t]*$",
    re.M,
)
_BUTTON_DISABLED_RE = re.compile(
    r"^ {0,3}disabled:[ \t]*(true|false)[ \t]*$",
    re.M,
)


def _button_blocks(content: str) -> list[tuple[str, str, str]]:
    blocks: list[tuple[str, str, str]] = []
    for match in _BUTTON_BLOCK_RE.finditer(str(content or "")):
        body = match.group("body")
        action = _BUTTON_ACTION_ID_RE.search(body)
        if action is None:
            continue
        label = re.search(r"^ {0,3}label:[ \t]*(.+?)[ \t]*$", body, re.M)
        blocks.append((match.group(0), action.group(1), label.group(1) if label else ""))
    return blocks


def disable_button_block(content: str, action_id: str) -> tuple[str | None, str]:
    for raw, action, label in _button_blocks(content):
        if action != action_id:
            continue
        disabled = _BUTTON_DISABLED_RE.search(raw)
        if disabled and disabled.group(1) == "true":
            return None, label
        if disabled:
            updated = _BUTTON_DISABLED_RE.sub("disabled: true", raw, count=1)
        else:
            updated = re.sub(
                r"^ {0,3}action_id:[^\n]*$",
                lambda match: match.group(0) + "\ndisabled: true",
                raw,
                count=1,
                flags=re.M,
            )
            if updated == raw:
                updated = raw + "\ndisabled: true"
        return str(content).replace(raw, updated, 1), label
    return None, ""


def has_button_block(content: str, action_id: str) -> bool:
    return any(action == action_id for _raw, action, _label in _button_blocks(content))


__all__ = [
    "ContextTreeTranscript",
    "WorkspaceChangeService",
    "WorkspaceChangesBaseline",
    "agent_fields",
    "chat_error_metadata",
    "chat_project_memory_active",
    "chat_preview",
    "chat_run_error_message",
    "chat_short_term_memory_active",
    "chat_soul_active",
    "chat_workspace_active",
    "clear_fork_metadata",
    "completed_turn_count",
    "disable_button_block",
    "extract_exchange_timeline",
    "has_button_block",
    "last_exchange_model",
    "mark_user_activity",
    "merge_chat_messages_chronologically",
    "new_chat",
    "next_completed_turn_count",
    "normalize_workspace_override",
    "normalize_workspace_surface",
    "parse_json_object",
    "pending_question_message",
    "prune_orphaned_fork_metadata",
    "public_chat_full",
    "public_chat_light",
    "public_chats_light",
    "public_message",
    "remove_retry_replaced_messages",
    "resolve_chat_workspace_dir",
    "resolve_composer_input_context",
    "sanitize_durable_traces",
    "short_id",
    "utc_now_iso",
]
