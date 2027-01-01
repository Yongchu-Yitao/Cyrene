"""Application queries for Workbench conversation context and live inboxes."""

from __future__ import annotations

import asyncio
import atexit
from collections import OrderedDict
from contextlib import contextmanager
import copy
import json
import logging
import os
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from cyrene.core.plugin import plugin_public_session_snapshot
from cyrene.core.context.projection import (
    context_is_turn,
)
from cyrene.core.context.token_meter import (
    ContextTokenMeasurement,
    UsageAnchor,
    allocate_tool_call_tokens,
    estimate_context_segments,
    estimate_message_tokens,
    estimate_messages_tokens,
    extract_latest_tool_tokens,
    find_anchor_candidate,
    project_anchored_tokens,
)
from cyrene.localization import localized

logger = logging.getLogger(__name__)

class _SharedRouterEntry:
    __slots__ = ("identity", "router", "active_leases", "last_used", "retired")

    def __init__(self, identity: tuple[int, int], router: Any) -> None:
        self.identity = identity
        self.router = router
        self.active_leases = 0
        self.last_used = time.monotonic()
        self.retired = False


_SHARED_ROUTERS_LOCK = threading.Lock()
_SHARED_ROUTERS: OrderedDict[str, _SharedRouterEntry] = OrderedDict()
_MAX_SHARED_ROUTERS = 8


def _index_identity(directory: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(directory / "index.sqlite3")
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def close_cached_routers() -> None:
    """Close every cached ContextStoreRouter held across the process."""
    to_close: list[Any] = []
    with _SHARED_ROUTERS_LOCK:
        entries = list(_SHARED_ROUTERS.values())
        _SHARED_ROUTERS.clear()
        for entry in entries:
            entry.retired = True
            if entry.active_leases == 0:
                to_close.append(entry.router)
    for router in to_close:
        try:
            router.close()
        except Exception:
            pass


def trim_cached_routers(*, idle_seconds: float = 120.0) -> int:
    """Trim idle tree stores and SQLite caches on shared ContextStoreRouters."""
    with _SHARED_ROUTERS_LOCK:
        routers = [
            entry.router
            for entry in _SHARED_ROUTERS.values()
            if not entry.retired and not getattr(entry.router, "_closed", False)
        ]
    closed_count = 0
    for router in routers:
        trim_fn = getattr(router, "trim_idle_stores", None)
        if callable(trim_fn):
            try:
                closed_count += int(trim_fn(idle_seconds=idle_seconds))
            except Exception:
                pass
    return closed_count


atexit.register(close_cached_routers)


@contextmanager
def _lease_router(context_directory: Path) -> Iterator[Any]:
    from cyrene.core.context import ContextStoreRouter

    resolved = Path(context_directory).expanduser().resolve()
    key = str(resolved)
    identity = _index_identity(resolved)
    if identity is None:
        with ContextStoreRouter(resolved) as router:
            yield router
        return

    entry: _SharedRouterEntry | None = None
    stale_to_close: list[Any] = []
    with _SHARED_ROUTERS_LOCK:
        existing = _SHARED_ROUTERS.get(key)
        if (
            existing is not None
            and not existing.retired
            and existing.identity == identity
            and not getattr(existing.router, "_closed", False)
        ):
            _SHARED_ROUTERS.move_to_end(key)
            existing.active_leases += 1
            existing.last_used = time.monotonic()
            entry = existing
        elif existing is not None:
            _SHARED_ROUTERS.pop(key, None)
            existing.retired = True
            if existing.active_leases == 0:
                stale_to_close.append(existing.router)

    for stale in stale_to_close:
        try:
            stale.close()
        except Exception:
            pass

    if entry is None:
        candidate = ContextStoreRouter(resolved, max_open_trees=20)
        duplicate_to_close: list[Any] = []
        with _SHARED_ROUTERS_LOCK:
            existing = _SHARED_ROUTERS.get(key)
            if (
                existing is not None
                and not existing.retired
                and existing.identity == identity
                and not getattr(existing.router, "_closed", False)
            ):
                _SHARED_ROUTERS.move_to_end(key)
                existing.active_leases += 1
                existing.last_used = time.monotonic()
                entry = existing
                duplicate_to_close.append(candidate)
            else:
                if existing is not None:
                    _SHARED_ROUTERS.pop(key, None)
                    existing.retired = True
                    if existing.active_leases == 0:
                        duplicate_to_close.append(existing.router)
                entry = _SharedRouterEntry(identity, candidate)
                entry.active_leases = 1
                _SHARED_ROUTERS[key] = entry
                while len(_SHARED_ROUTERS) > _MAX_SHARED_ROUTERS:
                    victim_key = next(
                        (
                            k
                            for k, item in _SHARED_ROUTERS.items()
                            if k != key and item.active_leases == 0
                        ),
                        None,
                    )
                    if victim_key is None:
                        break
                    victim = _SHARED_ROUTERS.pop(victim_key)
                    victim.retired = True
                    duplicate_to_close.append(victim.router)
        for extra in duplicate_to_close:
            try:
                extra.close()
            except Exception:
                pass

    healthy = True
    try:
        yield entry.router
    except BaseException:
        healthy = False
        raise
    finally:
        current_identity = _index_identity(resolved) if healthy else None
        should_close = False
        with _SHARED_ROUTERS_LOCK:
            entry.active_leases -= 1
            entry.last_used = time.monotonic()
            if (
                not healthy
                or getattr(entry.router, "_closed", False)
                or current_identity != entry.identity
            ):
                if _SHARED_ROUTERS.get(key) is entry:
                    _SHARED_ROUTERS.pop(key, None)
                entry.retired = True
            if entry.retired and entry.active_leases == 0:
                should_close = True
        if should_close:
            try:
                entry.router.close()
            except Exception:
                pass


lease_context_router = _lease_router
class ConversationNotFoundError(LookupError):
    pass
class ConversationContextUpdateError(ValueError):
    pass


_AGENT_USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)
_AGENT_CONTEXT_SEGMENT_KEYS = (
    "compacted",
    "system",
    "user",
    "assistant",
    "tool",
)
_AGENT_INBOX_EVENT_LIMIT = 100


def _agent_current_run_id(nodes: list[Any]) -> str:
    return next(
        (
            str(node.value.get("run_id") or "")
            for node in reversed(nodes)
            if isinstance(node.value, Mapping)
            and node.value.get("role") == "user"
        ),
        "",
    )


def _agent_active_context_nodes(nodes: list[Any]) -> list[Any]:
    current_run_id = _agent_current_run_id(nodes)
    current_context_by_kind = {
        str(node.value.get("context_kind") or node.id): node.id
        for node in nodes
        if isinstance(node.value, Mapping)
        and node.value.get("role") == "context"
        and str(node.value.get("run_id") or "") == current_run_id
    }
    selected = set(current_context_by_kind.values())
    return [node for node in nodes if node.id in selected]


def _agent_path_messages(
    nodes: list[Any],
    *,
    session_id: str = "",
    context_limit_tokens: int | None = None,
    tool_result_service: Any = None,
) -> list[dict[str, Any]]:
    """Project one ContextTree path into the messages sent to the model."""

    from cyrene.core.context.projection import project_model_messages

    messages = project_model_messages(nodes)
    if tool_result_service is not None and any(
        isinstance(message, Mapping) and message.get("role") == "tool"
        for message in messages
    ):
        from cyrene.core.context.tool_results import project_tool_messages

        messages = project_tool_messages(
            messages,
            service=tool_result_service,
            session_id=str(session_id or "context-preview"),
            context_limit_tokens=context_limit_tokens,
        )
    return messages


def _agent_path_usage(nodes: list[Any]) -> dict[str, int]:
    totals = {key: 0 for key in _AGENT_USAGE_KEYS}

    def integer(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    def add_usage(usage: Any) -> None:
        if not isinstance(usage, Mapping):
            return
        prompt_tokens = integer(usage.get("prompt_tokens"))
        completion_tokens = integer(usage.get("completion_tokens"))
        details = usage.get("prompt_tokens_details")
        details = details if isinstance(details, Mapping) else {}
        cache_hit_value = next(
            (
                value
                for value in (
                    usage.get("prompt_cache_hit_tokens"),
                    usage.get("cache_hit_tokens"),
                    usage.get("cached_prompt_tokens"),
                    usage.get("cached_tokens"),
                    usage.get("cached_input_tokens"),
                    usage.get("cache_read_input_tokens"),
                    details.get("cached_tokens"),
                )
                if value is not None
            ),
            None,
        )
        cache_miss_value = next(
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
        cache_hit_tokens = (
            integer(cache_hit_value) if cache_hit_value is not None else 0
        )
        cache_miss_tokens = (
            integer(cache_miss_value)
            if cache_miss_value is not None
            else max(0, prompt_tokens - cache_hit_tokens)
            if cache_hit_value is not None
            else 0
        )
        totals["prompt_tokens"] += prompt_tokens
        totals["completion_tokens"] += completion_tokens
        totals["total_tokens"] += (
            integer(usage.get("total_tokens"))
            or prompt_tokens + completion_tokens
        )
        totals["prompt_cache_hit_tokens"] += cache_hit_tokens
        totals["prompt_cache_miss_tokens"] += cache_miss_tokens

    for node in nodes:
        value = node.value if isinstance(node.value, Mapping) else {}
        add_usage(value.get("usage"))
        auxiliary = value.get("auxiliary_usage")
        for record in auxiliary if isinstance(auxiliary, list) else ():
            if isinstance(record, Mapping):
                add_usage(record.get("usage"))
    return totals


def _agent_path_task_contexts(path: list[Any]) -> list[dict[str, Any]]:
    """Extract durable dynamic task contexts and their projected messages."""

    if not path:
        return []
    try:
        from cyrene.core.context.tasks import state_from, task_messages
    except Exception:
        return []
    task_state = state_from(path)
    if not isinstance(task_state, Mapping):
        return []
    docs = task_state.get("documents")
    if not isinstance(docs, Mapping) or not docs:
        return []
    active_id = str(task_state.get("active") or "").strip() or None
    entries: list[dict[str, Any]] = []
    for index, (raw_id, doc) in enumerate(docs.items()):
        if not isinstance(doc, Mapping):
            continue
        ctx_id = str(raw_id or "").strip()
        if not ctx_id:
            continue
        try:
            projected = list(task_messages(path, task_state, ctx_id))
        except Exception:
            projected = []
        status = (
            "active"
            if ctx_id == active_id
            else ("archived" if doc.get("archived") else "switched")
        )
        title = str(doc.get("title") or "").strip()
        entries.append({
            "id": ctx_id,
            "title": title,
            "summary": str(doc.get("summary") or "").strip(),
            "isDefault": index == 0 and not title,
            "status": status,
            "lastActiveAt": str(doc.get("last_active_at") or ""),
            "messages": projected,
        })
    return entries


def _agent_context_segments(
    messages: list[dict[str, Any]],
    approx_token_count: Callable[[str], int],
    *,
    tool_tokens: int = 0,
) -> dict[str, int]:
    """Estimate the next model input directly from the Agent message path."""

    return estimate_context_segments(
        messages,
        tool_tokens=tool_tokens,
        token_counter=approx_token_count,
    )


def _agent_ephemeral_tokens(
    messages: list[dict[str, Any]],
    ephemeral_context: str,
    approx_token_count: Callable[[str], int],
) -> int:
    """Measure the exact delta added by ``_model_messages`` for this turn."""

    extra = str(ephemeral_context or "").strip()
    if not extra:
        return 0
    user = next(
        (
            message
            for message in reversed(messages)
            if str(message.get("role") or "") == "user"
        ),
        None,
    )
    if user is None:
        return sum(
            _agent_context_segments(
                [{"role": "user", "content": extra}],
                approx_token_count,
            ).values()
        )
    current = str(user.get("content") or "").strip()
    merged = "\n\n".join(part for part in (current, extra) if part)
    return max(
        0,
        int(approx_token_count(merged) or 0)
        - int(approx_token_count(current) or 0),
    )


def _agent_ephemeral_is_mounted(
    state: Mapping[str, Any],
    ephemeral_context: str,
) -> bool:
    """Return whether the durable Hook mount already contains this turn tail."""

    extra = str(ephemeral_context or "").strip()
    if not extra:
        return False
    mounts = state.get("contextMounts")
    return any(
        extra in str(mount.get("content") or "")
        for mount in (mounts if isinstance(mounts, list) else ())
        if isinstance(mount, Mapping)
    )


def _agent_turn_context_layer(
    state: Mapping[str, Any],
    messages: list[dict[str, Any]],
    approx_token_count: Callable[[str], int],
) -> tuple[dict[str, Any] | None, int]:
    mounts = [
        dict(mount)
        for mount in state.get("contextMounts") or ()
        if isinstance(mount, Mapping)
        and context_is_turn({
            "context_lifecycle": mount.get("lifecycle"),
            "context_kind": mount.get("kind"),
            "context_source": mount.get("source"),
        })
        and str(mount.get("content") or "").strip()
    ]
    if not mounts:
        return None, 0
    tail = "\n\n".join(str(mount["content"]).strip() for mount in mounts)
    user = next(
        (
            message
            for message in reversed(messages)
            if str(message.get("role") or "") == "user"
        ),
        None,
    )
    merged = str(user.get("content") or "").strip() if user is not None else tail
    base = merged
    if merged == tail:
        base = ""
    elif merged.endswith("\n\n" + tail):
        base = merged[: -(len(tail) + 2)].rstrip()
    tokens = max(
        0,
        int(approx_token_count(merged) or 0)
        - int(approx_token_count(base) or 0),
    )
    if tokens <= 0:
        return None, 0
    weights = [
        max(1, int(approx_token_count(str(mount["content"])) or 0))
        for mount in mounts
    ]
    total_weight = sum(weights)
    allocations = [tokens * weight // total_weight for weight in weights]
    for index in range(tokens - sum(allocations)):
        allocations[index % len(allocations)] += 1
    blocks = [
        {
            "id": f"context.{mount.get('kind') or 'turn'}",
            "nodeId": str(mount.get("id") or ""),
            "type": "ephemeral",
            "tokens_est": allocation,
            "chars": len(str(mount.get("content") or "")),
            "contextKind": str(mount.get("kind") or "turn_context"),
            "source": str(mount.get("source") or "TurnStart"),
            "reason": str(mount.get("kind") or "turn_context"),
            "lifecycle": str(mount.get("lifecycle") or ""),
            "createdAt": str(mount.get("createdAt") or ""),
            "updatedAt": str(mount.get("updatedAt") or ""),
            "metadata": (
                copy.deepcopy(dict(mount.get("metadata") or {}))
                if isinstance(mount.get("metadata"), Mapping)
                else {}
            ),
        }
        for mount, allocation in zip(mounts, allocations, strict=True)
        if allocation > 0
    ]
    return ({
        "id": "turn_context",
        "label": localized("Turn Context", "每轮上下文"),
        "sublabel": None,
        "blocks": blocks,
        "totalTokens": tokens,
    }, tokens)


def _agent_latest_ephemeral_context(path: list[Any]) -> str:
    latest_user = next(
        (
            node
            for node in reversed(path)
            if isinstance(node.value, Mapping)
            and node.value.get("role") == "user"
        ),
        None,
    )
    if latest_user is None:
        return ""
    current_run_id = str(latest_user.value.get("run_id") or "")
    turn_user = next(
        (
            node
            for node in reversed(path)
            if isinstance(node.value, Mapping)
            and node.value.get("role") == "user"
            and str(node.value.get("run_id") or "") == current_run_id
            and isinstance(node.value.get("metadata"), Mapping)
            and "ephemeral_context" in node.value["metadata"]
        ),
        None,
    )
    return (
        str(turn_user.value["metadata"].get("ephemeral_context") or "")
        if turn_user is not None
        else ""
    )


def _active_plugin_owner(name: str) -> tuple[str | None, str] | None:
    """Resolve one executed direct tool to its live Plugin owner."""

    normalized = str(name or "").strip()
    if not normalized:
        return None
    try:
        from cyrene.core.plugin import application_plugin_scope

        host = application_plugin_scope()
        if host is None:
            return None
        registered = host.registry.registered(normalized)
    except Exception:
        return None
    pack_id = str(registered.pack_id or "").strip() or None
    return pack_id, str(registered.plugin.name or normalized).strip() or normalized


def _agent_path_plugin_usage(
    nodes: list[Any],
    plugin_owner: Callable[[str], tuple[str | None, str] | None] | None = None,
) -> tuple[list[str], list[str]]:
    packs: list[str] = []
    standalone: list[str] = []
    seen_packs: set[str] = set()
    seen_standalone: set[str] = set()
    seen_calls: set[tuple[str, str]] = set()

    def record_result(result: Any, *, owner_id: str) -> None:
        if not isinstance(result, Mapping) or result.get("success") is not True:
            return
        call_id = str(result.get("call_id") or "").strip()
        call_key = (str(owner_id or ""), call_id)
        if call_id and call_key in seen_calls:
            return
        if call_id:
            seen_calls.add(call_key)
        result_name = str(result.get("name") or "").strip()
        toolbox_value = result.get("value")
        if (
            result_name == "toolbox"
            and isinstance(toolbox_value, Mapping)
            and toolbox_value.get("operation") == "invoke"
        ):
            pack_id = str(toolbox_value.get("pack") or "").strip()
            plugin_name = str(toolbox_value.get("name") or "").strip()
        else:
            owner = plugin_owner(result_name) if plugin_owner is not None else None
            if owner is None:
                return
            raw_pack_id, raw_plugin_name = owner
            pack_id = str(raw_pack_id or "").strip()
            plugin_name = str(raw_plugin_name or result_name).strip()
        if not pack_id and not plugin_name:
            return
        if pack_id:
            if pack_id not in seen_packs:
                seen_packs.add(pack_id)
                packs.append(pack_id)
            return
        if plugin_name and plugin_name not in seen_standalone:
            seen_standalone.add(plugin_name)
            standalone.append(plugin_name)

    for node in nodes:
        value = node.value if isinstance(node.value, Mapping) else {}
        effect_results = value.get("effect_results")
        for result in (
            effect_results.values()
            if isinstance(effect_results, Mapping)
            else ()
        ):
            record_result(result, owner_id=node.id)
        if value.get("role") == "tool_results":
            results = value.get("results")
            for result in results if isinstance(results, list) else ():
                record_result(
                    result,
                    owner_id=str(getattr(node, "parent_id", "") or node.id),
                )
    return packs, standalone


def _timeline_tool_result(
    result: Mapping[str, Any],
    plugin_owner: Callable[[str], tuple[str | None, str] | None] | None = None,
) -> dict[str, Any]:
    value = result.get("value")
    invocation = value if isinstance(value, Mapping) else {}
    result_name = str(result.get("name") or "").strip()
    operation = str(invocation.get("operation") or "").strip()
    pack_id = ""
    plugin_name = ""
    if result_name == "toolbox":
        if operation == "invoke":
            pack_id = str(invocation.get("pack") or "").strip()
            plugin_name = str(invocation.get("name") or "").strip()
        else:
            plugin_name = "toolbox"
    else:
        owner = plugin_owner(result_name) if plugin_owner is not None else None
        if owner is not None:
            raw_pack_id, raw_plugin_name = owner
            pack_id = str(raw_pack_id or "").strip()
            plugin_name = str(raw_plugin_name or result_name).strip()
        else:
            plugin_name = result_name
    return {
        "call_id": str(result.get("call_id") or ""),
        "name": result_name,
        "success": bool(result.get("success")),
        "error": str(result.get("error") or ""),
        "operation": operation,
        "plugin_pack": pack_id,
        "plugin_name": plugin_name,
    }


def _timeline_content(role: str, value: Mapping[str, Any]) -> str:
    content = value.get("content")
    if isinstance(content, str):
        return content
    if role == "tool_results":
        source = value.get("results") or []
    elif role in {"context_compaction", "context_reflection"}:
        source = value.get("messages") or []
    else:
        return ""
    return json.dumps(source, ensure_ascii=False, default=str)


def _timeline_technical_details(
    value: Mapping[str, Any],
    plugin_owner: Callable[[str], tuple[str | None, str] | None] | None,
) -> dict[str, Any]:
    technical: dict[str, Any] = {}
    for key in (
        "metadata",
        "run_id",
        "model",
        "model_identity",
        "usage",
        "finish_reason",
        "before_tokens",
        "after_tokens",
        "context_limit",
        "distilled",
    ):
        if key in value:
            technical[key] = copy.deepcopy(value[key])
    calls = value.get("tool_calls")
    if isinstance(calls, list):
        technical["tool_calls"] = [
            {
                "id": str(call.get("id") or ""),
                "name": str(call.get("name") or ""),
                "arguments": copy.deepcopy(call.get("arguments") or {}),
            }
            for call in calls
            if isinstance(call, Mapping)
        ]
    results = value.get("results")
    if isinstance(results, list):
        technical["tool_results"] = [
            _timeline_tool_result(result, plugin_owner)
            for result in results
            if isinstance(result, Mapping)
        ]
    effect_results = value.get("effect_results")
    if isinstance(effect_results, Mapping):
        technical["effect_results"] = [
            _timeline_tool_result(result, plugin_owner)
            for result in effect_results.values()
            if isinstance(result, Mapping)
        ]
    technical["raw_value"] = {
        str(key): copy.deepcopy(item)
        for key, item in value.items()
        if key != "content"
    }
    return technical


def _agent_path_timeline(
    nodes: list[Any],
    plugin_owner: Callable[[str], tuple[str | None, str] | None] | None = None,
) -> list[dict[str, Any]]:
    """Project the active path into chronological, content-safe audit records."""

    records: list[dict[str, Any]] = []
    for order, node in enumerate(nodes):
        value = node.value if isinstance(node.value, Mapping) else {}
        role = str(value.get("role") or "").strip()
        if not role:
            continue
        records.append({
            "id": str(node.id),
            "parentId": str(node.parent_id or ""),
            "role": role,
            "contextKind": str(value.get("context_kind") or ""),
            "source": str(value.get("context_source") or "context_tree"),
            "lifecycle": str(value.get("context_lifecycle") or ""),
            "createdAt": node.created_at.isoformat(),
            "updatedAt": node.updated_at.isoformat(),
            "order": order,
            "technical": _timeline_technical_details(value, plugin_owner),
            "_content": _timeline_content(role, value),
            "_contentFormat": (
                "json"
                if role in {
                    "tool_results",
                    "context_compaction",
                    "context_reflection",
                }
                else "text"
            ),
        })
    return records


def _agent_effective_timeline(
    timeline: Sequence[Mapping[str, Any]],
    context_mounts: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Present context nodes in the same structural order as model messages.

    Session-scoped mounts are durable snapshots under every user turn, but the
    model projection selects only the current turn's stable snapshot and merges
    it into the leading system message.  Keep that current snapshot in mount
    order immediately after the system marker, while leaving turn-scoped mounts
    beside their original user messages.  This changes presentation only; the
    model projection remains owned by ``_agent_path_messages``.
    """

    records = [copy.deepcopy(dict(item)) for item in timeline]
    stable_mount_ids = [
        str(mount.get("id") or "")
        for mount in context_mounts
        if str(mount.get("id") or "")
        and not context_is_turn({
            "context_lifecycle": mount.get("lifecycle"),
            "context_kind": mount.get("kind"),
            "context_source": mount.get("source"),
        })
    ]
    stable_id_set = set(stable_mount_ids)
    stable_by_id = {
        str(item.get("id") or ""): item
        for item in records
        if str(item.get("id") or "") in stable_id_set
    }
    stable_records = [
        stable_by_id[item_id]
        for item_id in stable_mount_ids
        if item_id in stable_by_id
    ]
    remaining = [
        item
        for item in records
        if not (
            str(item.get("role") or "") == "context"
            and not context_is_turn({
                "context_lifecycle": item.get("lifecycle"),
                "context_kind": item.get("contextKind"),
                "context_source": item.get("source"),
            })
        )
    ]
    system_index = next(
        (
            index
            for index, item in enumerate(remaining)
            if str(item.get("role") or "") == "system"
        ),
        -1,
    )
    insertion_index = system_index + 1 if system_index >= 0 else 0
    return [
        *remaining[:insertion_index],
        *stable_records,
        *remaining[insertion_index:],
    ]


def _agent_context_limit_key(state: Mapping[str, Any], fallback: str) -> str:
    identity = state.get("modelIdentity")
    identity = identity if isinstance(identity, Mapping) else {}
    return str(
        identity.get("candidateId")
        or identity.get("model")
        or state.get("model")
        or fallback
        or ""
    ).strip()


def _agent_context_mounts(path: Sequence[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": node.id,
            "parentId": str(node.parent_id or ""),
            "kind": str(node.value.get("context_kind") or "context"),
            "content": str(node.value.get("content") or ""),
            "source": str(node.value.get("context_source") or "context_tree"),
            "lifecycle": str(node.value.get("context_lifecycle") or ""),
            "metadata": (
                copy.deepcopy(dict(node.value.get("metadata") or {}))
                if isinstance(node.value.get("metadata"), Mapping)
                else {}
            ),
            "createdAt": node.created_at.isoformat(),
            "updatedAt": node.updated_at.isoformat(),
        }
        for node in _agent_active_context_nodes(path)
        if isinstance(node.value, Mapping)
    ]


class AgentContextRepository:
    """Read the new Agent kernel's durable ContextTree without opening a session."""

    def __init__(
        self,
        context_directory: str | Path,
        *,
        plugin_owner: Callable[
            [str], tuple[str | None, str] | None
        ] | None = None,
    ) -> None:
        self.context_directory = Path(context_directory).expanduser().resolve()
        self.plugin_owner = plugin_owner or _active_plugin_owner

    def read_activity(self, tree_id: str):
        from cyrene.core.context import TreeNotFoundError
        from cyrene.core.context.paths import select_context_leaf
        from cyrene.core.context.turn_reads import checkpoint_inputs, has_tool_activity, read_view
        from cyrene.workbench.chat.context_read_cache import CONTEXT_READ_CACHE
        from cyrene.workbench.core_adapter.tool_activity_projection import project_tool_activity_messages

        if not (self.context_directory / "index.sqlite3").is_file():
            return []
        with _lease_router(self.context_directory) as router:
            def load(_owner):
                with read_view(router, tree_id) as (store, db):
                    if not has_tool_activity(db):
                        return []
                    candidates, committed = checkpoint_inputs(router, tree_id)
                    if not candidates:
                        return []
                    leaf = select_context_leaf(candidates, committed)
                    rows = db.execute("""
                        WITH RECURSIVE path(id,depth) AS (
                            VALUES (?,0) UNION ALL
                            SELECT n.parent_id,path.depth+1 FROM path
                            JOIN context_checkpoint_nodes n ON n.node_id=path.id
                            WHERE n.parent_id IS NOT NULL
                        )
                        SELECT n.* FROM path JOIN context_checkpoint_nodes p ON p.node_id=path.id
                        JOIN context_nodes n ON n.node_id=path.id
                        WHERE json_extract(p.value_json,'$.role') IN ('assistant','tool_results')
                        ORDER BY path.depth DESC""", (leaf.id,))
                    nodes = (store._node_from_row(row) for row in rows)
                    return list(project_tool_activity_messages({"nodes": [
                        {"id": n.id, "parent_id": n.parent_id, "created_at": n.created_at.isoformat(), "value": n.value}
                        for n in nodes]}))
            try:
                return CONTEXT_READ_CACHE.read(router.tree_database_path(tree_id), load,
                                               self.plugin_owner, variant="activity")
            except TreeNotFoundError:
                return []

    def read(self, tree_id: str) -> dict[str, Any]:
        target = str(tree_id or "").strip()
        return self.read_many((target,)).get(target, {})

    def read_many(self, tree_ids: Sequence[str], *, summary_only: bool = False) -> dict[str, dict[str, Any]]:
        """Read existing trees with one index pass and one shared router."""

        if not (self.context_directory / "index.sqlite3").is_file():
            return {}
        from cyrene.core.context import TreeNotFoundError

        targets = tuple(
            dict.fromkeys(
                target
                for tree_id in tree_ids
                if (target := str(tree_id or "").strip())
            )
        )
        if not targets:
            return {}
        states: dict[str, dict[str, Any]] = {}
        with _lease_router(self.context_directory) as router:
            existing = router.existing_tree_ids(targets)
            for tree_id in targets:
                if tree_id not in existing:
                    continue
                try:
                    from cyrene.workbench.chat.context_read_cache import CONTEXT_READ_CACHE

                    states[tree_id] = CONTEXT_READ_CACHE.read(
                        router.tree_database_path(tree_id),
                        lambda owner: AgentContextRepository(
                            self.context_directory, plugin_owner=owner,
                        )._read_tree(router, tree_id, summary_only=summary_only),
                        self.plugin_owner,
                        variant="summary" if summary_only else "full",
                    )
                except TreeNotFoundError:
                    # The index and tree database can change between the batch
                    # lookup and projection; a concurrent deletion is benign.
                    continue
                except Exception:
                    logger.debug(
                        "Could not project ContextTree %s",
                        tree_id,
                        exc_info=True,
                    )
        return states

    def write_plugin_session_state(
        self,
        tree_id: str,
        pack_id: str,
        patch: Mapping[str, Any],
    ) -> bool:
        """Merge trusted application state into one ContextTree root Plugin slot."""

        target = str(tree_id or "").strip()
        owner = str(pack_id or "").strip()
        if not target or not owner or not (self.context_directory / "index.sqlite3").is_file():
            return False
        from cyrene.core.context import TreeNotFoundError
        from cyrene.core.plugin import plugin_session_state, with_plugin_session_state

        try:
            with _lease_router(self.context_directory) as router:
                tree = router.get_tree(target)
                root = router.get_node(tree.id, tree.root_id)
                if not isinstance(root.value, Mapping):
                    return False
                previous = plugin_session_state(root.value, owner)
                incoming = copy.deepcopy(dict(patch))
                previous_public = previous.get("public_snapshot")
                incoming_public = incoming.get("public_snapshot")
                if isinstance(incoming_public, Mapping):
                    incoming["public_snapshot"] = {
                        **(
                            dict(previous_public)
                            if isinstance(previous_public, Mapping)
                            else {}
                        ),
                        **dict(incoming_public),
                    }
                router.update_node(
                    tree.id,
                    root.id,
                    with_plugin_session_state(
                        root.value,
                        owner,
                        {**previous, **incoming},
                    ),
                )
            return True
        except TreeNotFoundError:
            return False

    def update_node_content(
        self,
        tree_id: str,
        node_id: str,
        content: str,
        expected_updated_at: str = "",
    ) -> dict[str, Any]:
        """Replace one persisted timeline node's content without changing identity."""

        target_tree = str(tree_id or "").strip()
        target_node = str(node_id or "").strip()
        replacement = str(content or "")
        if not target_tree or not target_node:
            raise ConversationContextUpdateError("context node is required")
        if len(replacement) > 1_000_000:
            raise ConversationContextUpdateError("context node content is too large")
        from cyrene.core.context import (
            NodeNotFoundError,
            TreeNotFoundError,
        )

        try:
            with _lease_router(self.context_directory) as router:
                node = router.get_node(target_tree, target_node)
                expected = str(expected_updated_at or "").strip()
                if expected and node.updated_at.isoformat() != expected:
                    raise ConversationContextUpdateError(
                        "context node changed before this update"
                    )
                value = node.value if isinstance(node.value, Mapping) else {}
                role = str(value.get("role") or "")
                if not role:
                    raise ConversationContextUpdateError(
                        "context node does not expose editable content"
                    )
                updated_value = copy.deepcopy(dict(value))
                if role == "tool_results":
                    try:
                        results = json.loads(replacement)
                    except json.JSONDecodeError as exc:
                        raise ConversationContextUpdateError(
                            "tool results must be valid JSON"
                        ) from exc
                    if not isinstance(results, list):
                        raise ConversationContextUpdateError(
                            "tool results must be a JSON array"
                        )
                    updated_value["results"] = results
                elif role in {"context_compaction", "context_reflection"}:
                    try:
                        messages = json.loads(replacement)
                    except json.JSONDecodeError as exc:
                        raise ConversationContextUpdateError(
                            "compacted messages must be valid JSON"
                        ) from exc
                    if not isinstance(messages, list):
                        raise ConversationContextUpdateError(
                            "compacted messages must be a JSON array"
                        )
                    updated_value["messages"] = messages
                else:
                    updated_value["content"] = replacement
                updated = router.update_node(
                    target_tree,
                    target_node,
                    updated_value,
                    expected_updated_at=expected,
                )
        except (NodeNotFoundError, TreeNotFoundError) as exc:
            raise ConversationContextUpdateError(
                "context node was not found"
            ) from exc
        return {
            "nodeId": str(updated.id),
            "updatedAt": updated.updated_at.isoformat(),
            "chars": len(replacement),
        }

    def update_system_prompt(
        self,
        tree_id: str,
        node_id: str,
        content: str,
        expected_updated_at: str = "",
    ) -> dict[str, Any]:
        """Backward-compatible system prompt update entrypoint."""

        target_tree = str(tree_id or "").strip()
        target_node = str(node_id or "").strip()
        prompt = str(content or "")
        if not prompt.strip():
            raise ConversationContextUpdateError("system prompt cannot be empty")
        from cyrene.core.context import (
            NodeNotFoundError,
            TreeNotFoundError,
        )

        try:
            with _lease_router(self.context_directory) as router:
                node = router.get_node(target_tree, target_node)
                value = node.value if isinstance(node.value, Mapping) else {}
                role = str(value.get("role") or "")
                kind = str(value.get("context_kind") or "")
                if role != "system" and not (
                    role == "context" and kind == "system_prompt"
                ):
                    raise ConversationContextUpdateError(
                        "context node is not an editable system prompt"
                    )
        except (NodeNotFoundError, TreeNotFoundError) as exc:
            raise ConversationContextUpdateError(
                "context node was not found"
            ) from exc
        return self.update_node_content(
            target_tree,
            target_node,
            prompt,
            expected_updated_at,
        )

    def _read_tree(self, router: Any, tree_id: str, *, summary_only: bool = False) -> dict[str, Any]:
        tree = router.get_tree(tree_id)
        nodes = list(router.get_subtree(tree.id, tree.root_id))
        dialogue = [
            node
            for node in nodes
            if isinstance(node.value, Mapping)
            and node.value.get("role")
            in {
                "system",
                "user",
                "context",
                "assistant",
                "tool_results",
                "context_compaction",
                "context_reflection",
            }
        ]
        if not dialogue:
            return {}
        from cyrene.core.context.paths import select_context_leaf
        committed, _ = router.committed_state(tree.id)
        leaf = select_context_leaf(nodes, committed)
        by_id = {node.id: node for node in nodes}
        path = []
        current = leaf
        while current is not None:
            path.append(current)
            current = by_id.get(str(current.parent_id or ""))
        path.reverse()

        latest_model_node = next(
            (
                node
                for node in reversed(path)
                if isinstance(node.value, Mapping)
                and node.value.get("role") == "assistant"
                and str(node.value.get("model") or "").strip()
            ),
            None,
        )
        model = (
            str(latest_model_node.value.get("model") or "").strip()
            if latest_model_node is not None
            else ""
        )
        used_packs, used_standalone = _agent_path_plugin_usage(
            path,
            self.plugin_owner,
        )
        root_value = path[0].value if path and isinstance(path[0].value, Mapping) else {}
        plugin_snapshot = plugin_public_session_snapshot(root_value)
        raw_subagents = plugin_snapshot.get("subagents")
        subagents = {
            str(agent_id): dict(record)
            for agent_id, record in raw_subagents.items()
            if isinstance(record, Mapping)
        } if isinstance(raw_subagents, Mapping) else {}
        from cyrene.workbench.core_adapter.bridge import project_tool_activity_messages

        activity_messages = project_tool_activity_messages({
            "nodes": [
                {
                    "id": node.id,
                    "parent_id": node.parent_id,
                    "created_at": node.created_at.isoformat(),
                    "value": node.value,
                }
                for node in path
            ]
        })
        if summary_only:
            from cyrene.workbench.core_adapter.conversation_runtime import context_checkpoint_from_nodes

            # The list needs counts and status, never duplicated transcripts,
            # timeline HTML inputs, system prompts or compaction detail.
            return {
                "treeId": tree.id, "leafId": leaf.id,
                "usage": _agent_path_usage(path), "model": model,
                "usedPluginPacks": used_packs,
                "usedStandalonePlugins": used_standalone,
                "subagents": subagents,
                "activityMessages": [{"trace": [None] * sum(
                    len(message.get("trace") or []) for message in activity_messages
                    if isinstance(message, Mapping)
                )}],
                "checkpoint": context_checkpoint_from_nodes(nodes, committed),
                "updatedAt": max((node.updated_at for node in nodes), default=leaf.updated_at).isoformat(),
            }
        model_identity = (
            dict(latest_model_node.value.get("model_identity") or {})
            if latest_model_node is not None
            and isinstance(latest_model_node.value.get("model_identity"), Mapping)
            else {}
        )
        ephemeral_context = _agent_latest_ephemeral_context(path)
        context_mounts = _agent_context_mounts(path)
        mounted_system_prompt = next(
            (
                str(mount.get("content") or "")
                for mount in context_mounts
                if str(mount.get("kind") or "") == "system_prompt"
            ),
            "",
        )
        compaction_nodes = [
            node
            for node in path
            if isinstance(node.value, Mapping)
            and node.value.get("role") in {"context_compaction", "context_reflection"}
        ]
        latest_compaction = compaction_nodes[-1] if compaction_nodes else None
        latest_compaction_value = (
            latest_compaction.value
            if latest_compaction is not None
            and isinstance(latest_compaction.value, Mapping)
            else {}
        )
        projected_messages = _agent_path_messages(path)
        raw_task_state = root_value.get("_task_contexts")
        active_task_context_id = (
            str(raw_task_state.get("active") or "").strip()
            if isinstance(raw_task_state, Mapping)
            else ""
        )
        tool_definitions_tokens = extract_latest_tool_tokens(path)
        anchor_found = find_anchor_candidate(
            path,
            active_task_context_id=active_task_context_id,
        )
        token_meter_anchor: dict[str, Any] | None = None
        if anchor_found is not None:
            anchor_index, anchor_info = anchor_found
            token_meter_anchor = dict(anchor_info)
            if anchor_info.get("kind") == "legacy":
                token_meter_anchor["pre_anchor_messages"] = _agent_path_messages(
                    path[:anchor_index]
                )
        state = {
            "treeId": tree.id,
            "rootId": tree.root_id,
            "leafId": leaf.id,
            "messages": projected_messages,
            "activeTaskContextId": active_task_context_id,
            "toolDefinitionsTokens": tool_definitions_tokens,
            "tokenMeterAnchor": token_meter_anchor,
            "systemPrompt": (
                mounted_system_prompt
                or str(root_value.get("content") or "")
            ),
            "rootSystemPrompt": str(root_value.get("content") or ""),
            "usage": _agent_path_usage(path),
            "model": model,
            "modelIdentity": model_identity,
            "ephemeralContext": ephemeral_context,
            "contextMounts": context_mounts,
            "timeline": _agent_path_timeline(path, self.plugin_owner),
            "usedPluginPacks": used_packs,
            "usedStandalonePlugins": used_standalone,
            "activityMessages": [dict(message) for message in activity_messages],
            "compaction": {
                "active": bool(compaction_nodes),
                "count": sum(
                    1
                    for node in compaction_nodes
                    if node.value.get("role") == "context_compaction"
                ),
                "blocks": sum(
                    1
                    for message in projected_messages
                    if message.get("compacted_block")
                ),
                "beforeTokens": int(
                    latest_compaction_value.get("before_tokens") or 0
                ),
                "afterTokens": int(
                    latest_compaction_value.get("after_tokens") or 0
                ),
                "contextLimit": int(
                    latest_compaction_value.get("context_limit") or 0
                ),
                "distilled": bool(latest_compaction_value.get("distilled")),
                "updatedAt": (
                    latest_compaction.updated_at.isoformat()
                    if latest_compaction is not None
                    else ""
                ),
            },
            "subagents": subagents,
            "subagentHistory": [
                dict(item) for item in plugin_snapshot.get("subagent_history", ())
                if isinstance(item, Mapping)
            ],
            "subagentDiscussions": {
                str(key): dict(item)
                for key, item in (
                    plugin_snapshot.get("subagent_discussions", {}).items()
                    if isinstance(plugin_snapshot.get("subagent_discussions"), Mapping)
                    else ()
                )
                if isinstance(item, Mapping)
            },
            "createdAt": tree.created_at.isoformat(),
            "updatedAt": max(
                (node.updated_at for node in nodes),
                default=leaf.updated_at,
            ).isoformat(),
            "taskContexts": _agent_path_task_contexts(path),
        }
        from cyrene.workbench.core_adapter.conversation_runtime import context_checkpoint_from_nodes

        checkpoint = context_checkpoint_from_nodes(nodes, committed)
        if isinstance(checkpoint, Mapping):
            state["checkpoint"] = dict(checkpoint)
        active_plan = plugin_snapshot.get("activePlan")
        if isinstance(active_plan, Mapping):
            state["activePlan"] = copy.deepcopy(dict(active_plan))
        active_goal = plugin_snapshot.get("activeGoal")
        if isinstance(active_goal, Mapping):
            state["activeGoal"] = copy.deepcopy(dict(active_goal))
        return state


_TOOL_LAYER_TOP_LIMIT = 5


def _message_content_tokens(
    content: Any,
    approx_token_count: Callable[[str], int],
) -> int:
    def tokens(value: Any) -> int:
        return max(0, int(approx_token_count(str(value or "")) or 0))

    if isinstance(content, list):
        return sum(
            tokens(block.get("text"))
            for block in content
            if isinstance(block, Mapping) and block.get("type") == "text"
        )
    return tokens(content)


def _resolve_tool_call_name(name: Any, arguments: Any) -> str:
    raw = str(name or "").strip()
    if not raw:
        return "tool"
    lowered = raw.lower()
    if lowered == "toolbox" or lowered.endswith("_tools"):
        parsed = arguments
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except Exception:
                parsed = None
        if isinstance(parsed, Mapping):
            op = str(parsed.get("operation") or "").strip().lower()
            inner = str(parsed.get("name") or "").strip()
            if op == "invoke" and inner:
                return inner
            if lowered == "toolbox" and op in {"list", "describe"}:
                return f"toolbox.{op}"
    return raw


def _tool_calls_layer(
    messages: list[dict[str, Any]],
    approx_token_count: Callable[[str], int],
    *,
    tool_definitions_tokens: int = 0,
) -> dict[str, Any] | None:
    call_id_to_tool: dict[str, str] = {}
    stats: dict[str, dict[str, int]] = {}

    def bucket(name: str) -> dict[str, int]:
        return stats.setdefault(
            name,
            {"tokens": 0, "calls": 0, "arg_tokens": 0, "result_tokens": 0},
        )

    for message in messages:
        if message.get("compacted_block"):
            continue
        role = str(message.get("role") or "")
        if role == "assistant":
            raw_calls = message.get("tool_calls") or ()
            allocated = allocate_tool_call_tokens(
                message,
                token_counter=approx_token_count,
            )
            for call, call_tokens in zip(raw_calls, allocated):
                if not isinstance(call, Mapping):
                    continue
                function = call.get("function")
                function = function if isinstance(function, Mapping) else {}
                raw_name = function.get("name")
                raw_args = function.get("arguments")
                tool_name = _resolve_tool_call_name(raw_name, raw_args)
                call_id = str(call.get("id") or "").strip()
                if call_id:
                    call_id_to_tool[call_id] = tool_name
                entry = bucket(tool_name)
                entry["tokens"] += call_tokens
                entry["arg_tokens"] += call_tokens
                entry["calls"] += 1
        elif role == "tool":
            result_tokens = estimate_message_tokens(
                message,
                token_counter=approx_token_count,
            )
            call_id = str(message.get("tool_call_id") or "").strip()
            mapped = call_id_to_tool.get(call_id) if call_id else None
            tool_name = mapped or str(message.get("name") or "").strip() or "tool"
            entry = bucket(tool_name)
            entry["tokens"] += result_tokens
            entry["result_tokens"] += result_tokens
            if mapped is None:
                entry["calls"] += 1

    ordered = sorted(
        ((name, entry) for name, entry in stats.items() if entry["tokens"] > 0),
        key=lambda item: (-item[1]["tokens"], -item[1]["calls"], item[0].lower()),
    )
    defs_tokens = max(0, int(tool_definitions_tokens or 0))
    if not ordered and defs_tokens <= 0:
        return None

    if len(ordered) > _TOOL_LAYER_TOP_LIMIT + 1:
        visible = ordered[:_TOOL_LAYER_TOP_LIMIT]
        overflow = ordered[_TOOL_LAYER_TOP_LIMIT:]
    else:
        visible = ordered
        overflow = []

    blocks: list[dict[str, Any]] = []
    if defs_tokens > 0:
        blocks.append({
            "id": "tool.definitions",
            "type": "tool_schema",
            "toolName": "definitions",
            "tokens_est": defs_tokens,
            "callCount": 0,
            "argTokens": 0,
            "resultTokens": 0,
            "source": "tool_definitions",
            "reason": "tool_definitions",
        })
    blocks.extend(
        {
            "id": f"tool.{name}",
            "type": "tool",
            "toolName": name,
            "tokens_est": entry["tokens"],
            "callCount": entry["calls"],
            "argTokens": entry["arg_tokens"],
            "resultTokens": entry["result_tokens"],
            "source": "tool_calls",
            "reason": name,
        }
        for name, entry in visible
    )
    if overflow:
        blocks.append({
            "id": "tool.other",
            "type": "tool_other",
            "toolName": "other",
            "tokens_est": sum(entry["tokens"] for _, entry in overflow),
            "callCount": sum(entry["calls"] for _, entry in overflow),
            "argTokens": sum(entry["arg_tokens"] for _, entry in overflow),
            "resultTokens": sum(entry["result_tokens"] for _, entry in overflow),
            "otherToolCount": len(overflow),
            "source": "tool_calls",
            "reason": "other",
        })

    total_tokens = defs_tokens + sum(entry["tokens"] for _, entry in ordered)
    return {
        "id": "tools",
        "label": localized("Tool Calls", "工具调用"),
        "sublabel": None,
        "blocks": blocks,
        "totalTokens": total_tokens,
        "callCount": sum(entry["calls"] for _, entry in ordered),
        "argTokens": sum(entry["arg_tokens"] for _, entry in ordered),
        "resultTokens": sum(entry["result_tokens"] for _, entry in ordered),
    }


def _message_layer(
    segments: dict[str, int],
    total: int,
) -> dict[str, Any] | None:
    blocks = []
    for key in ("compacted", "system", "user", "assistant"):
        tokens = int(segments.get(key, 0) or 0)
        if tokens > 0:
            blocks.append({
                "id": "segment." + key,
                "type": key,
                "tokens_est": tokens,
                "source": "",
                "reason": "",
            })
    if not blocks:
        return None
    return {
        "id": "messages",
        "label": localized("Conversation Messages", "对话消息"),
        "sublabel": None,
        "blocks": blocks,
        "totalTokens": total,
    }


def _system_prompt_blocks(
    content: str,
    total_tokens: int,
    approx_token_count: Callable[[str], int],
) -> list[dict[str, Any]]:
    """Split the durable system prompt into stable, user-facing categories."""

    sections: dict[str, list[str]] = {
        "identity": [],
        "behavior": [],
        "tools": [],
        "workspace": [],
    }
    mode = "behavior"
    for index, line in enumerate(str(content or "").splitlines(keepends=True)):
        stripped = line.strip()
        lowered = stripped.lower()
        if index == 0 and lowered.startswith(("you are ", "you’re ", "you're ")):
            section = "identity"
        elif lowered.startswith(("the workspace is ", "workspace: ")):
            section = "workspace"
        elif (
            "toolbox." in lowered
            or lowered.startswith("bash, read, write")
            or "tools exposed directly" in lowered
        ):
            mode = "tools"
            section = "tools"
        else:
            section = mode
        sections[section].append(line)
        # Tool instructions can span lines, but must not claim every subsequent
        # paragraph (file hygiene, completion rules, plan execution, etc.).
        if not stripped:
            mode = "behavior"

    populated = [
        (key, "".join(lines))
        for key, lines in sections.items()
        if "".join(lines).strip()
    ]
    if not populated or total_tokens <= 0:
        return []

    weights = [max(1, int(approx_token_count(text) or 0)) for _, text in populated]
    weight_total = sum(weights)
    allocations = [total_tokens * weight // weight_total for weight in weights]
    for index in range(total_tokens - sum(allocations)):
        allocations[index % len(allocations)] += 1

    type_by_key = {
        "identity": "identity",
        "behavior": "instructions",
        "tools": "tools",
        "workspace": "workspace",
    }
    return [
        {
            "id": f"system.{key}",
            "type": type_by_key[key],
            "tokens_est": tokens,
            "chars": len(text),
            "source": "context_tree",
            "reason": key,
            "content": text,
        }
        for (key, text), tokens in zip(populated, allocations, strict=True)
        if tokens > 0
    ]


def _persistent_context_blocks(
    state: Mapping[str, Any],
    approx_token_count: Callable[[str], int],
) -> tuple[list[dict[str, Any]], int]:
    blocks: list[dict[str, Any]] = []
    total_tokens = 0
    raw_mounts = state.get("contextMounts")
    for mount in raw_mounts if isinstance(raw_mounts, list) else ():
        if not isinstance(mount, Mapping) or context_is_turn({
            "context_lifecycle": mount.get("lifecycle"),
            "context_kind": mount.get("kind"),
            "context_source": mount.get("source"),
        }):
            continue
        content = str(mount.get("content") or "")
        tokens = max(0, int(approx_token_count(content) or 0))
        if tokens <= 0:
            continue
        kind = str(mount.get("kind") or "context")
        total_tokens += tokens
        common = {
            "nodeId": str(mount.get("id") or ""),
            "contextKind": kind,
            "source": str(mount.get("source") or "context_tree"),
            "lifecycle": str(mount.get("lifecycle") or ""),
            "createdAt": str(mount.get("createdAt") or ""),
            "updatedAt": str(mount.get("updatedAt") or ""),
            "metadata": (
                copy.deepcopy(dict(mount.get("metadata") or {}))
                if isinstance(mount.get("metadata"), Mapping)
                else {}
            ),
        }
        if kind == "system_prompt":
            mounted = _system_prompt_blocks(content, tokens, approx_token_count)
            for block in mounted:
                block.update({
                    **common,
                    "nodeContent": content,
                    "editable": bool(mount.get("id")),
                })
            blocks.extend(mounted)
            continue
        blocks.append({
            "id": f"context.{kind}" if kind != "context" else "context",
            "type": (
                "memory" if "memory" in kind
                else "runtime" if kind == "plugin_session"
                else "system"
            ),
            "tokens_est": tokens,
            "chars": len(content),
            "reason": kind,
            **common,
        })
    return blocks, total_tokens


def _agent_system_prefix_layer(
    state: Mapping[str, Any],
    messages: list[dict[str, Any]],
    approx_token_count: Callable[[str], int],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if not messages or messages[0].get("role") != "system":
        return None, messages
    system_message = messages[0]
    system_tokens = sum(
        _agent_context_segments([system_message], approx_token_count).values()
    )
    if system_tokens <= 0:
        return None, messages[1:]
    context_blocks, context_tokens = _persistent_context_blocks(
        state,
        approx_token_count,
    )
    root_content = str(
        state.get("rootSystemPrompt")
        if "rootSystemPrompt" in state
        else state.get("systemPrompt") or ""
    )
    root_content_tokens = min(
        max(0, system_tokens - context_tokens),
        max(0, int(approx_token_count(root_content) or 0)),
    )
    overhead_tokens = max(
        0,
        system_tokens - context_tokens - root_content_tokens,
    )
    system_blocks = _system_prompt_blocks(
        root_content,
        root_content_tokens,
        approx_token_count,
    )
    raw_timeline = state.get("timeline")
    timeline = raw_timeline if isinstance(raw_timeline, list) else []
    root_id = str(state.get("rootId") or "")
    root_record = next(
        (
            item
            for item in timeline
            if isinstance(item, Mapping) and str(item.get("id") or "") == root_id
        ),
        {},
    )
    root_technical = root_record.get("technical")
    root_technical = root_technical if isinstance(root_technical, Mapping) else {}
    root_metadata = root_technical.get("metadata")
    root_metadata = root_metadata if isinstance(root_metadata, Mapping) else {}
    for block in system_blocks:
        block.update({
            "nodeId": root_id,
            "contextKind": "system_prompt",
            "source": str(root_record.get("source") or "context_tree"),
            "lifecycle": str(root_record.get("lifecycle") or "persistent"),
            "createdAt": str(
                root_record.get("createdAt") or state.get("createdAt") or ""
            ),
            "updatedAt": str(
                root_record.get("updatedAt") or state.get("updatedAt") or ""
            ),
            "nodeContent": root_content,
            "editable": bool(root_id),
            "metadata": copy.deepcopy(dict(root_metadata)),
        })
    system_blocks.extend(context_blocks)
    # Task projection appends these instructions after the persisted mounts.
    # They are real prompt content, not message framing. Only recognize the
    # exact suffix emitted by project_tasks; ordinary/legacy prompts stay intact.
    from cyrene.core.context.tasks import PROMPT as task_context_prompt

    system_content = str(system_message.get("content") or "")
    if system_content == task_context_prompt or system_content.endswith(
        "\n\n" + task_context_prompt
    ):
        framing_tokens = estimate_message_tokens(
            {"role": "system", "content": ""},
            token_counter=approx_token_count,
        )
        task_tokens = min(
            max(0, overhead_tokens - framing_tokens),
            max(0, int(approx_token_count(task_context_prompt) or 0)),
        )
        if task_tokens > 0:
            system_blocks.append({
                "id": "system.task_context",
                "type": "instructions",
                "tokens_est": task_tokens,
                "chars": len(task_context_prompt),
                "source": "task_context_projection",
                "reason": "task_context",
                "content": task_context_prompt,
            })
            overhead_tokens -= task_tokens
    if overhead_tokens > 0:
        system_blocks.append({
            "id": "system.message_overhead",
            "type": "overhead",
            "tokens_est": overhead_tokens,
            "chars": 0,
            "source": "message_envelope",
            "reason": "message_overhead",
        })
    return ({
        "id": "system_prefix",
        "label": localized("System Prefix", "系统前缀"),
        "sublabel": None,
        "blocks": system_blocks,
        "totalTokens": system_tokens,
    }, messages[1:])


class ConversationContextQueryService:
    """Project the new Agent ContextTree into the Workbench conversation panel."""

    def __init__(
        self,
        *,
        chats: Any,
        agent_states: AgentContextRepository,
        default_model: Callable[[], str],
        context_limit: Callable[[str], int],
        approx_token_count: Callable[[str], int],
        compact_agent: Callable[[str, int], Awaitable[Mapping[str, Any]]] | None = None,
    ) -> None:
        self.chats = chats
        self.agent_states = agent_states
        self.default_model = default_model
        self.context_limit = context_limit
        self.approx_token_count = approx_token_count
        self.compact_agent = compact_agent

    async def _chat(self, chat_id: str) -> dict[str, Any]:
        chat = await asyncio.to_thread(self.chats.get_metadata, chat_id)
        if not isinstance(chat, dict):
            raise ConversationNotFoundError("chat not found")
        return chat

    def page_activity(self, chat_id, lower, upper):
        return [m for m in self.agent_states.read_activity(chat_id) if lower <= m["createdAt"] < upper]

    async def activity_messages(self, chat_id: str) -> list[dict[str, Any]]:
        """Rebuild cards from the same selected branch as the inspector."""
        exists = getattr(self.chats, "exists", self.chats.get)
        if not await asyncio.to_thread(exists, chat_id):
            raise ConversationNotFoundError("chat not found")
        return await asyncio.to_thread(self.agent_states.read_activity, chat_id)

    async def subagents(self, chat_id: str, round_id: str) -> dict[str, Any]:
        await self._chat(chat_id)
        state = await self._agent_state(chat_id)
        records = state.get("subagents") if isinstance(state, Mapping) else {}
        records = records if isinstance(records, Mapping) else {}
        history = state.get("subagentHistory") if isinstance(state, Mapping) else []
        history = history if isinstance(history, list) else []
        requested_round = str(round_id or "").strip()

        def _project_agent(agent_id: str, raw: Mapping[str, Any], default_status: str) -> dict[str, Any]:
            raw_metrics = raw.get("metrics") if isinstance(raw.get("metrics"), Mapping) else {}
            role = str(raw.get("role") or "").strip().lower()
            raw_mode = str(raw.get("mode") or "").strip().lower()
            if raw_mode == "discussion" or role in {"moderator", "participant"} or str(raw.get("discussion_id") or "").strip():
                mode = "discussion"
            else:
                mode = "execution"
            return {
                "id": str(agent_id),
                "name": str(agent_id),
                "task": str(raw.get("task") or ""),
                "status": str(raw.get("status") or default_status),
                "outcome": str(raw.get("outcome") or ""),
                "mode": mode,
                "role": role,
                "discussionId": str(raw.get("discussion_id") or ""),
                "result": str(raw.get("result") or ""),
                "error": str(raw.get("error") or ""),
                "roundId": str(raw.get("round_id") or "").strip(),
                "createdAt": str(raw.get("created_at") or ""),
                "updatedAt": str(raw.get("updated_at") or ""),
                "metrics": {
                    "turns": int(raw_metrics.get("model_turns") or raw_metrics.get("turns") or 0),
                    "toolCalls": int(raw_metrics.get("tool_calls") or raw_metrics.get("toolCalls") or 0),
                    "messages": int(raw_metrics.get("messages") or 0),
                },
            }

        grouped: dict[str, list[dict[str, Any]]] = {}
        seen_keys: set[tuple[str, str]] = set()
        for agent_id, raw in records.items():
            if not isinstance(raw, Mapping):
                continue
            item = _project_agent(str(agent_id), raw, "running")
            key = (item["roundId"], item["id"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            grouped.setdefault(item["roundId"], []).append(item)
        for raw in history:
            if not isinstance(raw, Mapping):
                continue
            agent_id = str(raw.get("agent_id") or raw.get("id") or "")
            if not agent_id:
                continue
            item = _project_agent(agent_id, raw, "done")
            key = (item["roundId"], item["id"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            grouped.setdefault(item["roundId"], []).append(item)

        terminal_statuses = {"done", "failed", "cancelled", "timeout", "incomplete"}
        rounds = [
            {
                "id": item_round,
                "title": item_round or "Subagents",
                "status": "running" if any(
                    agent["status"] not in terminal_statuses
                    for agent in agents
                ) else "done",
                "mode": "discussion" if any(
                    agent["mode"] == "discussion" for agent in agents
                ) else "execution",
                "discussionId": next(
                    (agent["discussionId"] for agent in agents if agent["discussionId"]),
                    "",
                ),
                "agentCount": len(agents),
                "activeCount": sum(
                    agent["status"] not in terminal_statuses
                    for agent in agents
                ),
            }
            for item_round, agents in grouped.items()
        ]
        active_round = (
            requested_round
            if requested_round in grouped
            else next(
                (item["id"] for item in rounds if item["status"] == "running"),
                rounds[-1]["id"] if rounds else "",
            )
        )
        active_agents = grouped.get(active_round, [])
        discussions = (
            state.get("subagentDiscussions")
            if isinstance(state, Mapping) else {}
        )
        discussions = discussions if isinstance(discussions, Mapping) else {}

        active_discussion_id = next(
            (agent["discussionId"] for agent in active_agents if agent.get("discussionId")),
            "",
        )
        if not active_discussion_id and discussions:
            matched_disc = next(
                (
                    str(disc.get("discussion_id") or key)
                    for key, disc in discussions.items()
                    if isinstance(disc, Mapping)
                    and (not active_round or str(disc.get("round_id") or "") == active_round)
                ),
                "",
            )
            active_discussion_id = matched_disc

        is_discussion = bool(
            any(agent.get("mode") == "discussion" for agent in active_agents)
            or bool(active_discussion_id)
        )

        # Discussions are continuous and round-free: if a discussion spans
        # multiple rounds under the same discussion_id, merge its participants
        # and transcript seamlessly.
        if is_discussion and active_discussion_id and not requested_round:
            merged_agents: list[dict[str, Any]] = []
            merged_ids: set[str] = set()
            for agent in active_agents:
                if agent["id"] not in merged_ids:
                    merged_ids.add(agent["id"])
                    merged_agents.append(agent)
            for round_agents in grouped.values():
                for agent in round_agents:
                    if (
                        agent.get("discussionId") == active_discussion_id
                        and agent["id"] not in merged_ids
                    ):
                        merged_ids.add(agent["id"])
                        merged_agents.append(agent)
            active_agents = merged_agents

        raw_messages: list[dict[str, Any]] = []
        for key, discussion in discussions.items():
            if not isinstance(discussion, Mapping):
                continue
            disc_id = str(discussion.get("discussion_id") or key or "")
            disc_round = str(discussion.get("round_id") or "")
            if active_discussion_id:
                if disc_id != active_discussion_id:
                    continue
            elif active_round and disc_round and disc_round != active_round:
                continue
            for message in discussion.get("transcript", ()):
                if not isinstance(message, Mapping):
                    continue
                created_at = str(message.get("created_at") or "")
                raw_messages.append({
                    "id": str(message.get("id") or ""),
                    "from": str(message.get("from") or ""),
                    "to": str(message.get("to") or ""),
                    "content": str(message.get("content") or ""),
                    "type": str(message.get("type") or "message"),
                    "createdAt": created_at,
                    "timestamp": created_at,
                    "roundId": str(message.get("round_id") or disc_round),
                    "discussionId": str(message.get("discussion_id") or disc_id),
                    "_effectKey": str(message.get("effect_key") or ""),
                })
        raw_messages.sort(key=lambda item: (item["createdAt"], item["id"]))

        # Collapse fan-out broadcast copies (same sender + content emitted to
        # multiple peers in one broadcast call) into a single broadcast bubble.
        messages: list[dict[str, Any]] = []
        for item in raw_messages:
            if (
                messages
                and item["type"] == "message"
                and messages[-1]["from"] == item["from"]
                and messages[-1]["content"] == item["content"]
                and messages[-1]["discussionId"] == item["discussionId"]
                and messages[-1]["type"] in {"message", "broadcast"}
                and messages[-1]["to"] != item["to"]
            ):
                prev_base = messages[-1].get("_effectKey", "").rsplit(":", 1)[0]
                curr_base = item.get("_effectKey", "").rsplit(":", 1)[0]
                same_broadcast = bool(prev_base and prev_base == curr_base)
                if not same_broadcast:
                    same_broadcast = (
                        messages[-1]["createdAt"][:19] == item["createdAt"][:19]
                    )
                if same_broadcast:
                    messages[-1]["to"] = "all"
                    messages[-1]["type"] = "broadcast"
                    continue
            messages.append(item)
        for item in messages:
            item.pop("_effectKey", None)

        from cyrene.platform.subagent_registry import active_subagent_manager

        live_manager = active_subagent_manager(chat_id)
        can_send_message = bool(
            is_discussion
            and live_manager is not None
            and live_manager.has_live_discussion(active_discussion_id)
        )

        return {
            "rounds": rounds,
            "activeRoundId": active_round,
            "mode": "discussion" if is_discussion else "execution",
            "discussionId": active_discussion_id,
            "canSendMessage": can_send_message,
            "agents": active_agents,
            "messages": messages,
        }

    async def send_subagent_message(
        self,
        chat_id: str,
        *,
        content: str,
        to: str = "all",
        discussion_id: str = "",
    ) -> dict[str, Any]:
        await self._chat(chat_id)
        from cyrene.platform.subagent_registry import active_subagent_manager

        manager = active_subagent_manager(chat_id)
        if manager is None:
            raise ConversationContextUpdateError("discussion is not active")
        try:
            result = await manager.send_user_discussion_message(
                content,
                to=to,
                discussion_id=discussion_id,
            )
        except RuntimeError as exc:
            raise ConversationContextUpdateError(str(exc)) from exc
        subagents_payload = await self.subagents(chat_id, "")
        return {
            "message": result["message"],
            "delivered": result["delivered"],
            "discussionId": result["discussionId"],
            "subagents": subagents_payload,
        }

    async def summary(
        self,
        chat_id: str,
    ) -> dict[str, Any]:
        chat = await self._chat(chat_id)
        configured = str(chat.get("model") or self.default_model() or "")
        model_name = str(chat.get("lastModel") or configured)
        selection = str(chat.get("modelSelectionId") or configured).strip()
        expected_candidate_id = str(chat.get("modelSelectionId") or "").strip()
        agent_state = await self._agent_state(chat_id)
        return await asyncio.to_thread(
            self._agent_summary,
            agent_state,
            model_name=model_name,
            ctx_limit=self.context_limit(_agent_context_limit_key(agent_state, selection)),
            expected_candidate_id=expected_candidate_id,
        )

    async def compact(self, chat_id: str) -> dict[str, Any]:
        chat = await self._chat(chat_id)
        configured = str(chat.get("model") or self.default_model() or "")
        model_name = str(chat.get("lastModel") or configured)
        selection = str(chat.get("modelSelectionId") or configured).strip()
        expected_candidate_id = str(chat.get("modelSelectionId") or "").strip()
        state = await self._agent_state(chat_id)
        ctx_limit = self.context_limit(_agent_context_limit_key(state, selection))
        before_tokens = (await asyncio.to_thread(
            self._agent_summary,
            state,
            model_name=model_name,
            ctx_limit=ctx_limit,
            expected_candidate_id=expected_candidate_id,
        ))["ctxUsed"]
        if self.compact_agent is None:
            return {
                "ok": False,
                "compacted": False,
                "reason": "unavailable",
                "beforeTokens": before_tokens,
                "afterTokens": before_tokens,
                "ctxLimit": ctx_limit,
                "triggerRatio": 0.6,
            }
        result = dict(await self.compact_agent(str(chat_id), int(ctx_limit)))
        after_state = await self._agent_state(chat_id)
        after_tokens = (await asyncio.to_thread(
            self._agent_summary,
            after_state,
            model_name=model_name,
            ctx_limit=ctx_limit,
            expected_candidate_id=expected_candidate_id,
        ))["ctxUsed"]
        return {
            "ok": bool(result.get("ok", True)),
            "compacted": bool(result.get("compacted")),
            "reason": str(result.get("reason") or "compacted"),
            "beforeTokens": int(
                result.get("beforeTokens")
                or result.get("before_tokens")
                or before_tokens
            ),
            "afterTokens": int(
                result.get("afterTokens")
                or result.get("after_tokens")
                or after_tokens
            ),
            "ctxLimit": int(
                result.get("ctxLimit")
                or result.get("context_limit")
                or ctx_limit
            ),
            "triggerRatio": float(result.get("triggerRatio") or 0.6),
            "distilled": bool(result.get("distilled")),
        }

    async def blocks(
        self,
        chat_id: str,
    ) -> dict[str, Any]:
        chat = await self._chat(chat_id)
        state = await self._agent_state(chat_id)
        return await asyncio.to_thread(self._agent_blocks, chat, state)

    async def update_system_prompt(
        self,
        chat_id: str,
        node_id: str,
        content: str,
        expected_updated_at: str = "",
    ) -> dict[str, Any]:
        await self._chat(chat_id)
        updated = await asyncio.to_thread(
            self.agent_states.update_system_prompt,
            chat_id,
            node_id,
            content,
            expected_updated_at,
        )
        return {"ok": True, **updated}

    async def update_node_content(
        self,
        chat_id: str,
        node_id: str,
        content: str,
        expected_updated_at: str = "",
    ) -> dict[str, Any]:
        await self._chat(chat_id)
        updated = await asyncio.to_thread(
            self.agent_states.update_node_content,
            chat_id,
            node_id,
            content,
            expected_updated_at,
        )
        return {"ok": True, **updated}

    async def _agent_state(self, chat_id: str) -> dict[str, Any]:
        return await asyncio.to_thread(self.agent_states.read, chat_id)

    def _project_tool_messages(
        self,
        raw_messages: Any,
        *,
        session_id: str,
        ctx_limit: int = 0,
    ) -> list[dict[str, Any]]:
        messages = [
            dict(message)
            for message in raw_messages if isinstance(message, Mapping)
        ] if isinstance(raw_messages, list) else []
        if not messages or not any(message.get("role") == "tool" for message in messages):
            return messages
        try:
            from cyrene.core.context.tool_results import project_tool_messages
            from cyrene.plugins.builtin.cyrene_content.tool_result_store import (
                get_tool_result_store,
            )

            return project_tool_messages(
                messages,
                service=get_tool_result_store(),
                session_id=session_id,
                context_limit_tokens=max(0, int(ctx_limit or 0)) or None,
            )
        except Exception:
            return messages

    def _projected_agent_messages(
        self,
        state: Mapping[str, Any],
        *,
        ctx_limit: int = 0,
    ) -> list[dict[str, Any]]:
        return self._project_tool_messages(
            state.get("messages"),
            session_id=str(state.get("treeId") or "context-preview"),
            ctx_limit=ctx_limit,
        )

    def _resolve_usage_anchor(
        self,
        state: Mapping[str, Any],
        *,
        ctx_limit: int = 0,
    ) -> UsageAnchor | None:
        raw = state.get("tokenMeterAnchor")
        if not isinstance(raw, Mapping):
            return None
        prompt_tokens = max(0, int(raw.get("prompt_tokens") or 0))
        if prompt_tokens <= 0:
            return None
        kind = str(raw.get("kind") or "")
        if kind == "sample":
            return UsageAnchor(
                prompt_tokens=prompt_tokens,
                surface_tokens=max(0, int(raw.get("surface_tokens") or 0)),
                message_tokens=max(0, int(raw.get("message_tokens") or 0)),
                tool_tokens=max(0, int(raw.get("tool_tokens") or 0)),
                model=str(raw.get("model") or "").strip(),
                candidate_id=str(raw.get("candidate_id") or "").strip(),
                task_context_id=str(raw.get("task_context_id") or "").strip(),
                node_id=str(raw.get("node_id") or "").strip(),
                legacy=False,
            )
        if kind == "legacy":
            pre_messages = self._project_tool_messages(
                raw.get("pre_anchor_messages"),
                session_id=str(state.get("treeId") or "context-preview"),
                ctx_limit=ctx_limit,
            )
            pre_tokens = estimate_messages_tokens(
                pre_messages,
                token_counter=self.approx_token_count,
            )
            return UsageAnchor(
                prompt_tokens=prompt_tokens,
                surface_tokens=pre_tokens,
                message_tokens=pre_tokens,
                tool_tokens=0,
                model=str(raw.get("model") or "").strip(),
                candidate_id=str(raw.get("candidate_id") or "").strip(),
                task_context_id=str(raw.get("task_context_id") or "").strip(),
                node_id=str(raw.get("node_id") or "").strip(),
                legacy=True,
            )
        return None

    def _agent_segments(
        self,
        state: Mapping[str, Any],
        *,
        ctx_limit: int = 0,
        tool_tokens: int = 0,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        messages = self._projected_agent_messages(state, ctx_limit=ctx_limit)
        segments = _agent_context_segments(
            messages,
            self.approx_token_count,
            tool_tokens=tool_tokens,
        )
        ephemeral = str(state.get("ephemeralContext") or "").strip()
        if ephemeral and not _agent_ephemeral_is_mounted(state, ephemeral):
            segments["user"] = int(segments.get("user") or 0) + (
                _agent_ephemeral_tokens(
                    messages,
                    ephemeral,
                    self.approx_token_count,
                )
            )
        return messages, segments

    def _measure_agent_context(
        self,
        state: Mapping[str, Any],
        *,
        ctx_limit: int = 0,
        expected_candidate_id: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, int], ContextTokenMeasurement]:
        anchor = self._resolve_usage_anchor(state, ctx_limit=ctx_limit)
        # The latest turn can change the catalog without reporting provider usage.
        fallback_tokens = anchor.tool_tokens if anchor is not None else 0
        tool_tokens = max(0, int(state.get("toolDefinitionsTokens", fallback_tokens) or 0))
        messages, segments = self._agent_segments(
            state,
            ctx_limit=ctx_limit,
            tool_tokens=tool_tokens,
        )
        surface_total = sum(max(0, int(value or 0)) for value in segments.values())
        message_tokens = max(0, surface_total - tool_tokens)
        measurement = project_anchored_tokens(
            message_tokens=message_tokens,
            tool_tokens=tool_tokens,
            anchor=anchor,
            expected_model=str(state.get("model") or "").strip(),
            expected_candidate_id=expected_candidate_id,
            active_task_context_id=str(state.get("activeTaskContextId") or "").strip(),
        )
        return messages, segments, measurement

    def _dynamic_contexts_payload(
        self,
        state: Mapping[str, Any],
        *,
        ctx_used: int,
        ctx_limit: int,
    ) -> dict[str, Any]:
        limit = max(0, int(ctx_limit or 0))
        used = max(0, int(ctx_used or 0))
        raw_contexts = state.get("taskContexts")
        entries = (
            [entry for entry in raw_contexts if isinstance(entry, Mapping)]
            if isinstance(raw_contexts, list)
            else []
        )

        def ratio_of(token_count: int) -> float | None:
            return (token_count / limit) if limit > 0 else None

        def estimate_entry_tokens(entry: Mapping[str, Any]) -> int:
            if entry.get("tokens") is not None and not isinstance(entry.get("messages"), list):
                return max(0, int(entry.get("tokens") or 0))
            raw_msgs = entry.get("messages")
            msgs = [
                dict(msg) for msg in raw_msgs if isinstance(msg, Mapping)
            ] if isinstance(raw_msgs, list) else []
            if not msgs:
                return 0
            projected = self._projected_agent_messages(
                {"treeId": state.get("treeId"), "messages": msgs},
                ctx_limit=limit,
            )
            return sum(
                max(0, int(val or 0))
                for val in _agent_context_segments(
                    projected,
                    self.approx_token_count,
                ).values()
            )

        active_item: dict[str, Any] | None = None
        switched_items: list[dict[str, Any]] = []
        archived_items: list[dict[str, Any]] = []
        for entry in entries:
            status = str(entry.get("status") or "switched")
            tokens = estimate_entry_tokens(entry)
            title = str(entry.get("title") or "").strip()
            record = {
                "id": str(entry.get("id") or ""),
                "title": title,
                "summary": str(entry.get("summary") or "").strip(),
                "isDefault": bool(entry.get("isDefault")) and not title,
                "status": status,
                "tokens": tokens,
                "ratio": ratio_of(tokens),
                "lastActiveAt": str(entry.get("lastActiveAt") or ""),
            }
            if status == "active" and active_item is None:
                active_item = record
            elif status == "archived":
                archived_items.append(record)
            else:
                record["status"] = "switched"
                switched_items.append(record)

        switched_items.sort(key=lambda item: (item["lastActiveAt"], item["tokens"]), reverse=True)
        archived_items.sort(key=lambda item: (item["lastActiveAt"], item["tokens"]), reverse=True)

        if active_item is None and (used > 0 or bool(entries)):
            active_item = {
                "id": "shared",
                "title": "",
                "summary": "",
                "isDefault": True,
                "status": "active",
                "tokens": used,
                "ratio": ratio_of(used),
                "lastActiveAt": str(state.get("updatedAt") or ""),
            }

        switched_tokens = sum(item["tokens"] for item in switched_items)
        archived_tokens = sum(item["tokens"] for item in archived_items)
        current_tokens = active_item["tokens"] if active_item is not None else 0
        total_count = len(switched_items) + len(archived_items) + int(active_item is not None)
        return {
            "totalCount": total_count,
            "current": active_item,
            "switchedCount": len(switched_items),
            "switchedTokens": switched_tokens,
            "switchedRatio": ratio_of(switched_tokens),
            "archivedCount": len(archived_items),
            "archivedTokens": archived_tokens,
            "archivedRatio": ratio_of(archived_tokens),
            "switched": switched_items,
            "archived": archived_items,
            "totalTokens": current_tokens + switched_tokens + archived_tokens,
        }

    def _agent_summary(
        self,
        state: Mapping[str, Any],
        *,
        model_name: str,
        ctx_limit: int,
        expected_candidate_id: str = "",
    ) -> dict[str, Any]:
        limit = max(0, int(ctx_limit or 0))
        messages, segments, measurement = self._measure_agent_context(
            state,
            ctx_limit=limit,
            expected_candidate_id=expected_candidate_id,
        )
        used = measurement.tokens
        actual_model = str(state.get("model") or "").strip()
        selected_model = str(model_name or "").strip()
        raw_identity = state.get("modelIdentity")
        model_identity = (
            dict(raw_identity) if isinstance(raw_identity, Mapping) else {}
        )
        raw_compaction = state.get("compaction")
        compaction = (
            dict(raw_compaction)
            if isinstance(raw_compaction, Mapping)
            else {}
        )
        return {
            "model": actual_model or selected_model,
            "selectedModel": selected_model,
            "actualModel": actual_model,
            "modelIdentity": model_identity,
            "usage": dict(state.get("usage") or {}),
            "ctxLimit": limit,
            "ctxUsed": used,
            "surfaceTokens": measurement.surface_tokens,
            "toolDefinitionsTokens": measurement.tool_tokens,
            "tokenBaseline": measurement.baseline,
            "providerPromptTokens": measurement.anchor_prompt_tokens,
            "ratio": (used / limit) if limit > 0 else None,
            "compactTriggerRatio": 0.6,
            "messageCount": len(messages),
            "segments": [
                {"key": key, "tokens": int(segments.get(key) or 0)}
                for key in _AGENT_CONTEXT_SEGMENT_KEYS
            ],
            "compaction": {
                "active": bool(compaction.get("active")),
                "count": max(0, int(compaction.get("count") or 0)),
                "blocks": max(0, int(compaction.get("blocks") or 0)),
                "tokens": int(segments.get("compacted") or 0),
                "distilled": bool(compaction.get("distilled")),
            },
            "dynamicContexts": self._dynamic_contexts_payload(
                state,
                ctx_used=used,
                ctx_limit=limit,
            ),
            "usedPluginPacks": list(state.get("usedPluginPacks") or []),
            "usedStandalonePlugins": list(state.get("usedStandalonePlugins") or []),
            "compositionSource": "agent_tree",
        }

    def _agent_blocks(
        self,
        chat: Mapping[str, Any],
        state: Mapping[str, Any],
    ) -> dict[str, Any]:
        configured = str(chat.get("model") or self.default_model() or "")
        selection = str(chat.get("modelSelectionId") or configured).strip()
        expected_candidate_id = str(chat.get("modelSelectionId") or "").strip()
        ctx_limit = self.context_limit(
            _agent_context_limit_key(state, selection)
        )
        messages, _segments, measurement = self._measure_agent_context(
            state,
            ctx_limit=ctx_limit,
            expected_candidate_id=expected_candidate_id,
        )
        system_layer, conversation_messages = _agent_system_prefix_layer(
            state,
            messages,
            self.approx_token_count,
        )
        layers: list[dict[str, Any]] = []
        if system_layer is not None:
            layers.append(system_layer)
        turn_layer, turn_tokens = _agent_turn_context_layer(
            state,
            messages,
            self.approx_token_count,
        )
        if turn_layer is not None:
            layers.append(turn_layer)
        ephemeral = str(state.get("ephemeralContext") or "").strip()
        if ephemeral and not _agent_ephemeral_is_mounted(state, ephemeral):
            tokens = _agent_ephemeral_tokens(
                messages,
                ephemeral,
                self.approx_token_count,
            )
            layers.append({
                "id": "ephemeral",
                "label": localized("Ephemeral Tail", "临时上下文尾部"),
                "sublabel": None,
                "blocks": [{
                    "id": "ephemeral.run",
                    "type": "ephemeral",
                    "tokens_est": tokens,
                    "chars": len(ephemeral),
                    "source": "turn_metadata",
                    "reason": "ephemeral_context",
                    "lifecycle": "turn",
                    "createdAt": str(state.get("updatedAt") or ""),
                }],
                "totalTokens": tokens,
            })
        segments = _agent_context_segments(
            conversation_messages,
            self.approx_token_count,
        )
        segments["user"] = max(0, int(segments.get("user") or 0) - turn_tokens)
        message_total = sum(
            int(segments.get(key) or 0)
            for key in ("compacted", "system", "user", "assistant")
        )
        message_layer = _message_layer(segments, message_total)
        if message_layer is not None:
            layers.append(message_layer)
        tools_layer = _tool_calls_layer(
            conversation_messages,
            self.approx_token_count,
            tool_definitions_tokens=measurement.tool_tokens,
        )
        if tools_layer is not None:
            layers.append(tools_layer)
        payload = self._blocks_payload(
            layers,
            message_total,
            context_used=measurement.tokens,
            context_limit=ctx_limit,
            used_plugin_packs=list(state.get("usedPluginPacks") or []),
            used_standalone_plugins=list(state.get("usedStandalonePlugins") or []),
            message_count=len(messages),
            updated_at=str(state.get("updatedAt") or ""),
        )
        raw_identity = state.get("modelIdentity")
        raw_compaction = state.get("compaction")
        payload.update({
            "treeId": str(state.get("treeId") or ""),
            "rootId": str(state.get("rootId") or ""),
            "leafId": str(state.get("leafId") or ""),
            "createdAt": str(state.get("createdAt") or ""),
            "selectedModel": selection,
            "actualModel": str(state.get("model") or ""),
            "modelIdentity": (
                dict(raw_identity) if isinstance(raw_identity, Mapping) else {}
            ),
            "compaction": (
                dict(raw_compaction) if isinstance(raw_compaction, Mapping) else {}
            ),
            "tokenBaseline": measurement.baseline,
            "toolDefinitionsTokens": measurement.tool_tokens,
            "providerPromptTokens": measurement.anchor_prompt_tokens,
            "dynamicContexts": self._dynamic_contexts_payload(
                state,
                ctx_used=measurement.tokens,
                ctx_limit=ctx_limit,
            ),
            "contextMounts": self._context_mounts_payload(state),
            "timeline": self._timeline_payload(state),
            "chronology": "model_input",
        })
        return payload

    def _context_mounts_payload(
        self,
        state: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        raw_mounts = state.get("contextMounts")
        mounts = raw_mounts if isinstance(raw_mounts, list) else []
        records = []
        for order, mount in enumerate(mounts):
            if not isinstance(mount, Mapping):
                continue
            content = str(mount.get("content") or "")
            records.append({
                "id": str(mount.get("id") or ""),
                "parentId": str(mount.get("parentId") or ""),
                "kind": str(mount.get("kind") or "context"),
                "source": str(mount.get("source") or "context_tree"),
                "lifecycle": str(mount.get("lifecycle") or ""),
                "tokensEst": max(0, int(self.approx_token_count(content) or 0)),
                "chars": len(content),
                "createdAt": str(mount.get("createdAt") or ""),
                "updatedAt": str(mount.get("updatedAt") or ""),
                "metadata": (
                    copy.deepcopy(dict(mount.get("metadata") or {}))
                    if isinstance(mount.get("metadata"), Mapping)
                    else {}
                ),
                "order": order,
            })
        return sorted(records, key=lambda item: (item["createdAt"], item["order"]))

    def _timeline_payload(
        self,
        state: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        raw_timeline = state.get("timeline")
        timeline = raw_timeline if isinstance(raw_timeline, list) else []
        raw_mounts = state.get("contextMounts")
        mounts = raw_mounts if isinstance(raw_mounts, list) else []
        mounted_ids = {
            str(mount.get("id") or "")
            for mount in mounts
            if isinstance(mount, Mapping) and str(mount.get("id") or "")
        }
        records = []
        for fallback_order, item in enumerate(timeline):
            if not isinstance(item, Mapping):
                continue
            item_id = str(item.get("id") or "")
            content = str(item.get("_content") or "")
            record = {
                key: copy.deepcopy(value)
                for key, value in item.items()
                if key not in {"_content", "_contentFormat"}
            }
            record["order"] = max(0, int(item.get("order") or fallback_order))
            record["tokensEst"] = max(
                0,
                int(self.approx_token_count(content) or 0),
            )
            record["chars"] = len(content)
            record["type"] = str(record.get("role") or "")
            record["nodeId"] = str(record.get("id") or "")
            record["tokens_est"] = record["tokensEst"]
            record["reason"] = str(
                record.get("contextKind") or record.get("role") or ""
            )
            technical = record.get("technical")
            technical = technical if isinstance(technical, Mapping) else {}
            metadata = technical.get("metadata")
            record["metadata"] = (
                copy.deepcopy(dict(metadata))
                if isinstance(metadata, Mapping)
                else {}
            )
            record["content"] = content
            record["nodeContent"] = content
            record["contentFormat"] = str(item.get("_contentFormat") or "text")
            record["editable"] = bool(record.get("id"))
            record["activeMount"] = item_id in mounted_ids
            raw_tool_results = technical.get("tool_results")
            record["toolAttributions"] = [
                {
                    "pluginPack": str(result.get("plugin_pack") or ""),
                    "pluginName": str(result.get("plugin_name") or ""),
                    "operation": str(result.get("operation") or ""),
                }
                for result in (
                    raw_tool_results
                    if isinstance(raw_tool_results, list)
                    else []
                )
                if isinstance(result, Mapping)
            ]
            records.append(record)
        ordered = _agent_effective_timeline(records, mounts)
        for order, record in enumerate(ordered):
            record["order"] = order
        return ordered

    @staticmethod
    def _blocks_payload(
        layers: list[dict[str, Any]],
        message_total: int,
        *,
        context_used: int,
        context_limit: int,
        used_plugin_packs: list[str] | None = None,
        used_standalone_plugins: list[str] | None = None,
        message_count: int = 0,
        updated_at: str = "",
    ) -> dict[str, Any]:
        return {
            "layers": layers,
            "totalTokensEst": sum(layer["totalTokens"] for layer in layers),
            "messageTokens": message_total,
            "compositionSource": "agent_tree",
            "contextUsed": int(context_used),
            "contextLimit": int(context_limit),
            "usedPluginPacks": list(used_plugin_packs or []),
            "usedStandalonePlugins": list(used_standalone_plugins or []),
            "messageCount": max(0, int(message_count or 0)),
            "updatedAt": str(updated_at or ""),
        }


class ConversationInboxQueryService:
    """Project the durable Agent inbox for the active or latest round."""

    def __init__(
        self,
        *,
        chats: Any,
        run_manager: Any,
        utc_now: Callable[[], str],
        agent_messages: Callable[
            [str, str, int],
            Awaitable[Mapping[str, Any]],
        ] | None = None,
    ) -> None:
        self.chats = chats
        self.run_manager = run_manager
        self.utc_now = utc_now
        self.agent_messages = agent_messages

    async def _agent_events(
        self,
        chat_id: str,
        round_id: str = "",
    ) -> tuple[list[dict[str, Any]], str, bool, bool]:
        if self.agent_messages is None:
            return [], str(round_id or "").strip(), False, False
        try:
            snapshot = await self.agent_messages(
                chat_id,
                str(round_id or "").strip(),
                _AGENT_INBOX_EVENT_LIMIT,
            )
        except Exception:
            logger.exception("Failed to read Agent inbox for %s", chat_id)
            return [], str(round_id or "").strip(), False, False
        snapshot = snapshot if isinstance(snapshot, Mapping) else {}
        raw_messages = snapshot.get("messages")
        messages = list(raw_messages) if isinstance(raw_messages, list) else []
        target_round = str(
            snapshot.get("roundId") or round_id or ""
        ).strip()
        if not target_round:
            return (
                [],
                "",
                bool(snapshot.get("eventsTruncated")),
                bool(snapshot.get("historyWindowTruncated")),
            )
        messages = [
            message
            for message in messages
            if isinstance(message, Mapping)
            and str(message.get("round_id") or "").strip() == target_round
        ][-_AGENT_INBOX_EVENT_LIMIT:]
        events: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, Mapping):
                continue
            message_id = str(message.get("message_id") or "").strip()
            if not message_id:
                continue
            sender = str(message.get("from") or "unknown")
            content = str(message.get("summary") or message.get("content") or "")
            preview = f"{sender}: {content}" if sender else content
            events.append({
                "eventId": f"agent-inbox:{message_id}",
                "type": "agent_message",
                "messageType": str(message.get("type") or "message"),
                "status": "consumed" if message.get("read") is True else "ready",
                "createdAt": str(message.get("timestamp") or ""),
                "preview": preview[:600],
                "fromAgent": sender,
                "toAgent": str(message.get("to") or "main"),
                "roundId": str(message.get("round_id") or ""),
            })
        return (
            events,
            target_round,
            bool(snapshot.get("eventsTruncated")),
            bool(snapshot.get("historyWindowTruncated")),
        )

    async def snapshot(self, chat_id: str) -> dict[str, Any]:
        started = time.monotonic()
        run = self.run_manager.get(chat_id)
        if run is None:
            exists = getattr(self.chats, "exists", None) or self.chats.get
            if not await asyncio.to_thread(exists, chat_id):
                raise ConversationNotFoundError("chat not found")
            run = self.run_manager.get(chat_id)
        (
            agent_events,
            agent_round_id,
            events_truncated,
            history_window_truncated,
        ) = await self._agent_events(
            chat_id,
            str(run.run_id if run is not None else ""),
        )
        queue_depth = sum(
            item.get("status") == "ready" for item in agent_events
        )
        snapshot = self._snapshot_payload(
            chat_id,
            run,
            agent_events,
            queue_depth=queue_depth,
            agent_round_id=agent_round_id,
            events_truncated=events_truncated,
            history_window_truncated=history_window_truncated,
        )
        elapsed_ms = (time.monotonic() - started) * 1000
        if elapsed_ms >= 1000:
            logger.warning(
                "Slow Workbench inbox snapshot [chat_id=%s active=%s duration_ms=%.1f]",
                chat_id,
                run is not None,
                elapsed_ms,
            )
        return snapshot

    def _snapshot_payload(
        self,
        chat_id: str,
        run: Any,
        events: list[dict[str, Any]],
        *,
        queue_depth: int,
        agent_round_id: str,
        events_truncated: bool,
        history_window_truncated: bool,
    ) -> dict[str, Any]:
        timestamps = [str(item.get("createdAt") or "") for item in events]
        return {
            "sessionId": chat_id,
            "runId": str(run.run_id if run is not None else agent_round_id),
            "agentRoundId": agent_round_id,
            "active": bool(run is not None and run.status in {"running", "finishing"}),
            "runStatus": str(run.status if run is not None else "idle"),
            "countsScope": "visible_events",
            "eventLimit": _AGENT_INBOX_EVENT_LIMIT,
            "eventsTruncated": bool(events_truncated),
            "historyWindowTruncated": bool(history_window_truncated),
            "counts": {
                "ready": sum(1 for item in events if item.get("status") == "ready"),
                "consumed": sum(
                    1 for item in events if item.get("status") == "consumed"
                ),
                "total": len(events),
            },
            "events": events,
            "queueDepth": max(0, int(queue_depth or 0)),
            "updatedAt": max((stamp for stamp in timestamps if stamp), default=""),
            "observedAt": self.utc_now(),
        }


__all__ = [
    "AgentContextRepository",
    "ConversationContextQueryService",
    "ConversationInboxQueryService",
    "ConversationNotFoundError",
]
