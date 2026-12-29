"""ContextTree pruning and truncation helpers for chat message deletion and in-place edits."""

from __future__ import annotations

from collections.abc import Mapping
import copy
from typing import Any

from cyrene.core.context.errors import TreeNotFoundError
from cyrene.core.context.paths import DIALOGUE_ROLES, select_context_leaf
from cyrene.core.context.router import ContextStoreRouter


def _clone_json(value: Any) -> Any:
    return copy.deepcopy(value)


def _sync_committed_leaf(router: ContextStoreRouter, tree_id: str, leaf_node) -> None:
    """Point committed_leaf_id at leaf_node if it owns a run_id, else clear stale pointers."""
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        value = leaf_node.value if isinstance(leaf_node.value, Mapping) else {}
        run_id = str(value.get("run_id") or "").strip() if leaf_node.parent_id is not None else ""
        if leaf_node.parent_id is not None and run_id:
            store._connection.execute(
                "UPDATE context_tree_metadata "
                "SET committed_leaf_id = ?, committed_run_id = ? "
                "WHERE singleton = 1",
                (str(leaf_node.id), run_id),
            )
        else:
            store._connection.execute(
                "UPDATE context_tree_metadata "
                "SET committed_leaf_id = NULL, committed_run_id = NULL "
                "WHERE singleton = 1"
            )
        store._connection.commit()


def _active_path(router: ContextStoreRouter, chat_id: str):
    tree = router.get_tree(chat_id)
    nodes = router.get_subtree(tree.id, tree.root_id)
    dialogue = [
        node for node in nodes
        if isinstance(node.value, Mapping) and node.value.get("role") in DIALOGUE_ROLES
    ]
    if not dialogue:
        return tree, [router.get_node(tree.id, tree.root_id)]
    committed_leaf_id, _ = router.committed_state(tree.id)
    leaf = select_context_leaf(nodes, committed_leaf_id)
    return tree, router.get_path(tree.id, leaf.id)


def _partition_path_turns(path):
    """Split path[1:] into (pre_user_nodes, [(user_node, reply_nodes), ...])."""
    prefix = []
    turns = []
    current_user = None
    current_replies = []
    for node in path[1:]:
        value = node.value if isinstance(node.value, Mapping) else {}
        if value.get("role") == "user":
            if current_user is not None:
                turns.append((current_user, current_replies))
            current_user = node
            current_replies = []
        elif current_user is None:
            prefix.append(node)
        else:
            current_replies.append(node)
    if current_user is not None:
        turns.append((current_user, current_replies))
    return prefix, turns


def truncate_context_before_user(runtime, chat_id: str, user_ordinal: int) -> dict[str, Any]:
    """Delete the active ContextTree path starting at the 1-indexed user_ordinal turn."""
    target_id = str(chat_id or "").strip()
    ordinal = int(user_ordinal)
    if not target_id or ordinal < 1:
        return {"updated": False, "removed": 0}
    runtime._close_idle_bridge_sync(target_id)
    router = ContextStoreRouter(runtime._state_root() / "context")
    try:
        try:
            tree, path = _active_path(router, target_id)
        except TreeNotFoundError:
            return {"updated": False, "removed": 0}
        seen_users = 0
        cutoff = -1
        for index, node in enumerate(path):
            value = node.value if isinstance(node.value, Mapping) else {}
            if value.get("role") != "user":
                continue
            seen_users += 1
            if seen_users == ordinal:
                cutoff = index
                break
        if cutoff < 1:
            return {"updated": False, "removed": 0}
        removed_count = len(path) - cutoff
        router.delete_node(tree.id, path[cutoff].id, recursive=True)
        _sync_committed_leaf(router, tree.id, path[cutoff - 1])
        return {"updated": True, "removed": removed_count, "leaf_id": path[cutoff - 1].id}
    finally:
        router.close()


def _select_surviving_turn_nodes(user_node, reply_nodes, spec: Mapping[str, Any]):
    keep_user = bool(spec.get("keep_user", True))
    keep_reply = bool(spec.get("keep_reply", True))
    kept = []
    if keep_user:
        kept.append(user_node)
    if keep_reply:
        if keep_user:
            kept.extend(reply_nodes)
        else:
            # When only the user turn was removed but a final assistant text reply remains,
            # avoid leaving dangling tool_calls/tool_results without a user prompt.
            kept.extend(
                node for node in reply_nodes
                if isinstance(node.value, Mapping)
                and node.value.get("role") == "assistant"
                and not node.value.get("tool_calls")
            )
    return kept


def prune_context_for_turns(
    runtime,
    chat_id: str,
    turn_specs: list[dict[str, bool]],
) -> dict[str, Any]:
    """Prune deleted user turns or assistant replies from a chat's ContextTree."""
    target_id = str(chat_id or "").strip()
    if not target_id:
        return {"updated": False, "removed": 0}
    runtime._close_idle_bridge_sync(target_id)
    router = ContextStoreRouter(runtime._state_root() / "context")
    try:
        try:
            tree, path = _active_path(router, target_id)
        except TreeNotFoundError:
            return {"updated": False, "removed": 0}
        if len(path) <= 1:
            return {"updated": False, "removed": 0}
        prefix, turns = _partition_path_turns(path)
        surviving = list(prefix)
        for idx, (user_node, reply_nodes) in enumerate(turns):
            spec = turn_specs[idx] if idx < len(turn_specs) else {"keep_user": True, "keep_reply": True}
            surviving.extend(_select_surviving_turn_nodes(user_node, reply_nodes, spec))
        surviving_ids = {node.id for node in surviving}
        tail = path[1:]
        first_removed = next((i for i, node in enumerate(tail) if node.id not in surviving_ids), -1)
        if first_removed < 0:
            return {"updated": False, "removed": 0}
        remount_nodes = [
            (node.id, _clone_json(node.value))
            for node in tail[first_removed:]
            if node.id in surviving_ids
        ]
        anchor = path[first_removed]
        router.delete_node(tree.id, tail[first_removed].id, recursive=True)
        parent_id = anchor.id
        new_leaf = anchor
        for orig_id, value in remount_nodes:
            new_leaf = router.mount(tree.id, parent_id, value, node_id=orig_id)
            parent_id = new_leaf.id
        _sync_committed_leaf(router, tree.id, new_leaf)
        return {
            "updated": True,
            "removed": len(tail) - len(surviving),
            "leaf_id": new_leaf.id,
        }
    finally:
        router.close()
