"""Internal fast-path helpers for AgentSession hot paths (inline ModelStart, cooldowns, borrowed stores)."""

from __future__ import annotations

from collections.abc import Mapping
import weakref
from dataclasses import replace
from typing import Any

from .context.compaction import message_token_estimate
from .context.projection import APPEND_ONLY_REFERENCE_KINDS, context_is_turn
from .context.router import ContextStoreRouter, release_tree
from .context.task_storage import working_node
from .context.tree import ContextNode

_SESSION_FAST_STATE: weakref.WeakKeyDictionary[Any, dict[str, Any]] = weakref.WeakKeyDictionary()


def fast_state(session: Any) -> dict[str, Any]:
    state = _SESSION_FAST_STATE.get(session)
    if state is None:
        state = {"borrowed_store": False, "inline_model_starts": set(), "failed_distill": None}
        _SESSION_FAST_STATE[session] = state
    return state


def can_inline_model_start(mounts: list[dict[str, str]]) -> bool:
    return bool(mounts) and all(
        str(m.get("lifecycle") or "") in {"model", "reference"}
        and str(m.get("position") or "") != "system"
        for m in mounts
    )


def _can_append_inline_messages(
    session: Any,
    trigger: ContextNode,
    run_id: str,
    mounts: list[dict[str, str]],
) -> bool:
    non_append_ref_kinds: set[str] = set()
    model_kinds: set[str] = set()
    seen_replaceable: set[tuple[str, str]] = set()
    for m in mounts:
        lc = str(m.get("lifecycle") or "")
        kind = str(m.get("kind") or "")
        if lc == "reference":
            if kind not in APPEND_ONLY_REFERENCE_KINDS:
                if ("reference", kind) in seen_replaceable:
                    return False
                seen_replaceable.add(("reference", kind))
                non_append_ref_kinds.add(kind)
        else:
            if ("model", kind) in seen_replaceable:
                return False
            seen_replaceable.add(("model", kind))
            model_kinds.add(kind)
    root = working_node(session.store, session.tree.id, session.tree.root_id, readonly=True)
    root_val = root.value if isinstance(root.value, Mapping) else {}
    if root_val.get("context_projection") or root_val.get("context_graph_overrides"):
        return False
    latest_trigger = working_node(session.store, session.tree.id, trigger.id, readonly=True)
    for candidate_val in (trigger.value, latest_trigger.value):
        if isinstance(candidate_val, Mapping) and candidate_val.get("_model_response_retry"):
            return False
    if not non_append_ref_kinds and not model_kinds:
        return True
    meta = getattr(getattr(session, "_last_messages_meta", None), "value", None)
    nodes = (
        meta[1]
        if meta is not None and meta[0] == trigger.id
        else _iter_branch_reverse(session.store, session.tree.id, trigger.id)
    )
    target_run_id = str(run_id or "")
    for node in nodes:
        val = getattr(node, "value", None)
        if not isinstance(val, Mapping) or val.get("role") != "context":
            continue
        kind = str(val.get("context_kind") or getattr(node, "id", "") or "")
        if non_append_ref_kinds and val.get("context_lifecycle") == "reference" and kind in non_append_ref_kinds:
            return False
        if model_kinds and kind in model_kinds and context_is_turn(val) and str(val.get("run_id") or "") == target_run_id:
            return False
    return True


def apply_inline_model_start(
    session: Any,
    trigger: ContextNode,
    run_id: str,
    prepared: Any,
    mounts: list[dict[str, str]],
) -> tuple[ContextNode, Any]:
    """Mount ModelStart nodes durably and incrementally append them (or re-project when filtered)."""
    can_append = _can_append_inline_messages(session, trigger, run_id, mounts)
    last_index = len(mounts) - 1
    expected_leaf_id = session._stable_id("context", f"{trigger.id}:{last_index}:{mounts[-1]['kind']}")
    fast_state(session)["inline_model_starts"].add(expected_leaf_id)
    session._mount_context_nodes(trigger, run_id, mounts)
    mounted_leaf = working_node(session.store, session.tree.id, session._leaf_id)
    if not can_append:
        return mounted_leaf, session._prepare_model_input(mounted_leaf)
    new_messages = list(prepared.messages)
    added_tokens = 0
    for mount in mounts:
        content = str(mount.get("content") or "").strip()
        if content:
            msg = {"role": "user", "content": content}
            new_messages.append(msg)
            added_tokens += message_token_estimate(msg)
    base_surface = prepared.surface_tokens or (prepared.message_tokens + prepared.tool_tokens)
    return mounted_leaf, replace(
        prepared,
        trigger_id=mounted_leaf.id,
        messages=new_messages,
        message_tokens=prepared.message_tokens + added_tokens,
        surface_tokens=base_surface + added_tokens,
        compaction_tokens=prepared.compaction_tokens + added_tokens,
        routing_tokens=prepared.routing_tokens + added_tokens,
    )


def should_distill_compaction(
    session: Any,
    *,
    needs_distillation: bool,
    active_id: Any,
    before: int,
    message_count: int,
    limit: int,
    force: bool,
) -> bool:
    if not needs_distillation:
        return False
    if force:
        return True
    key = str(active_id or "")
    guard = fast_state(session).get("failed_distill")
    if guard is None or guard[0] != key:
        return True
    min_growth = max(4096, int(limit * 0.08))
    return before >= guard[1] + min_growth or message_count > guard[2] + 4


def record_distillation_outcome(
    session: Any, *, succeeded: bool, active_id: Any, before: int, message_count: int, force: bool,
) -> None:
    if succeeded:
        fast_state(session)["failed_distill"] = None
    elif not force:
        fast_state(session)["failed_distill"] = (str(active_id or ""), before, message_count)


def _iter_branch_reverse(store: Any, tree_id: str, node_id: str):
    if not isinstance(store, ContextStoreRouter):
        yield from reversed(store.get_path(tree_id, node_id))
        return
    cursor_id: str | None = node_id
    visited: set[str] = set()
    while cursor_id and cursor_id not in visited:
        visited.add(cursor_id)
        try:
            node = working_node(store, tree_id, cursor_id, readonly=True)
        except Exception:
            break
        cursor_id = node.parent_id
        yield node


def permission_conversation_context(store: Any, tree_id: str, node_id: str | None) -> list[dict[str, str]]:
    """Walk backward from node_id to find the proposal preceding the latest user reply."""
    if not node_id:
        return []
    reply: dict[str, str] | None = None
    for node in _iter_branch_reverse(store, tree_id, node_id):
        value = node.value if isinstance(node.value, Mapping) else {}
        role, content = value.get("role"), value.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        if reply is None:
            metadata = value.get("metadata")
            metadata = metadata if isinstance(metadata, Mapping) else {}
            if metadata.get("contains_agent_messages"):
                content = str(metadata.get("authorization_text") or "")
            if role == "user" and not metadata.get("agent_originated") and content.strip():
                reply = {"role": "user", "content": content}
        elif role == "assistant":
            return [{"role": "assistant", "content": content}, reply]
        elif role == "user":
            break
    return [reply] if reply is not None else []


def close_session_store(session: Any) -> None:
    if fast_state(session).get("borrowed_store"):
        release_tree(session.store, session.tree.id)
    else:
        session.store.close()
