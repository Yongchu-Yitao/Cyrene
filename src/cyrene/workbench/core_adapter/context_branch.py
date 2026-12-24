"""ContextTree branching helper for creating independent side conversations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from cyrene.core.context import ContextStoreRouter, TreeNotFoundError
from cyrene.core.plugin.session_state import without_plugin_session_state
from cyrene.workbench.persistence.document_merge import plain as _clone_json


def _monotonic_utc_clock() -> Callable[[], datetime]:
    last: list[datetime | None] = [None]

    def tick() -> datetime:
        now = datetime.now(timezone.utc)
        prev = last[0]
        if prev is not None and now <= prev:
            now = prev + timedelta(microseconds=1)
        last[0] = now
        return now

    return tick


def _parse_anchor_timestamp(raw: str | None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timestamp_turn_cutoff(path: Sequence[Any], anchor_created_at: str | None) -> int:
    anchor_dt = _parse_anchor_timestamp(anchor_created_at)
    if anchor_dt is None:
        return len(path)
    for index in range(1, len(path)):
        node = path[index]
        value = node.value if isinstance(node.value, Mapping) else {}
        if value.get("role") != "user" or value.get("runtime_guidance"):
            continue
        created = getattr(node, "created_at", None)
        if not isinstance(created, datetime):
            continue
        node_dt = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)
        if node_dt > anchor_dt:
            return index
    return len(path)


def _clean_branch_cutoff(
    path: Sequence[Any],
    cutoff: int,
    *,
    committed_leaf_id: str = "",
) -> int:
    """Trim trailing in-flight or incomplete turns so a branch starts cleanly."""
    limit = min(len(path), max(0, int(cutoff)))
    if limit >= len(path) and committed_leaf_id and path and path[-1].id == committed_leaf_id:
        return len(path)
    for index in range(limit - 1, -1, -1):
        if index == 0:
            return 1
        value = path[index].value if isinstance(path[index].value, Mapping) else {}
        role = str(value.get("role") or "")
        if role in {"context_compaction", "context_reflection"}:
            return index + 1
        if role == "assistant":
            tool_calls = value.get("tool_calls")
            has_pending_tools = isinstance(tool_calls, list) and len(tool_calls) > 0
            if (
                not has_pending_tools
                and value.get("cancelled") is not True
                and value.get("error") is not True
            ):
                return index + 1
    return 1


def _link_or_copy(src: str, dst: str) -> str:
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _copy_artifacts_fast(source_dir: Path, target_dir: Path) -> Path | None:
    if not source_dir.exists():
        return None
    staged = target_dir.with_name(target_dir.name + ".copying")
    if staged.exists():
        shutil.rmtree(staged)
    shutil.copytree(source_dir, staged, copy_function=_link_or_copy)
    staged.rename(target_dir)
    return staged


def _user_turn_cutoff(path: Sequence[Any], max_user_turns: int | None) -> int:
    if max_user_turns is None or max_user_turns < 0:
        return len(path)
    seen_users = 0
    for index, node in enumerate(path):
        value = node.value if isinstance(node.value, Mapping) else {}
        if value.get("role") != "user" or value.get("runtime_guidance"):
            continue
        seen_users += 1
        if seen_users > max_user_turns:
            return index
    return len(path)


def _rebase_artifact_paths(value: Any, source_prefix: str, target_prefix: str) -> Any:
    if isinstance(value, str):
        return value.replace(source_prefix, target_prefix)
    if isinstance(value, list):
        return [_rebase_artifact_paths(item, source_prefix, target_prefix) for item in value]
    if isinstance(value, dict):
        return {k: _rebase_artifact_paths(v, source_prefix, target_prefix) for k, v in value.items()}
    return value


def _branch_root_payload(path: Sequence[Any], cutoff: int) -> dict[str, Any]:
    from cyrene.core.context.tasks import STATE_KEY, fork_task_state

    root_value = without_plugin_session_state(path[0].value)
    root_value.pop("permission_session_grants", None)
    prefix_ids = {node.id for node in path[:cutoff]}
    overrides = root_value.get("context_graph_overrides")
    if isinstance(overrides, dict):
        root_value["context_graph_overrides"] = {
            key: value for key, value in overrides.items()
            if isinstance(value, dict) and (not value.get("nodeId") or value["nodeId"] in prefix_ids)
        }
    task_state = fork_task_state(path[:cutoff])
    if task_state is not None:
        root_value[STATE_KEY] = task_state
    return root_value


def _select_branch_leaf(router: ContextStoreRouter, source_id: str, nodes: Sequence[Any], is_active: bool) -> Any:
    from cyrene.core.context.paths import select_context_leaf

    committed_leaf_id = router.committed_state(source_id)[0]
    if is_active and committed_leaf_id and any(node.id == committed_leaf_id for node in nodes):
        return router.get_node(source_id, committed_leaf_id)
    return select_context_leaf(nodes, committed_leaf_id)


def _has_dialogue_nodes(nodes: Sequence[Any]) -> bool:
    roles = {
        "system", "user", "context", "context_compaction",
        "context_reflection", "assistant", "tool_results",
    }
    return any(isinstance(n.value, Mapping) and n.value.get("role") in roles for n in nodes)


def _branch_result(
    router: ContextStoreRouter,
    source_id: str,
    target_id: str,
    path: Sequence[Any],
    cutoff: int,
) -> dict[str, Any]:
    source_artifacts = router.artifact_directory(source_id)
    target_artifacts = router.artifact_directory(target_id)
    src_prefix = str(source_artifacts) + "/"
    dst_prefix = str(target_artifacts) + "/"
    root_value = _rebase_artifact_paths(_branch_root_payload(path, cutoff), src_prefix, dst_prefix)
    target = router.create_tree(root_value, tree_id=target_id, root_id=path[0].id)
    try:
        _copy_artifacts_fast(source_artifacts, target_artifacts)
        parent_id = target.root_id
        copied = 0
        for node in path[1:cutoff]:
            rebased = _rebase_artifact_paths(_clone_json(node.value), src_prefix, dst_prefix)
            router.mount(target.id, parent_id, rebased, node_id=node.id)
            parent_id = node.id
            copied += 1
        leaf_value = path[cutoff - 1].value if cutoff > 0 else {}
        if isinstance(leaf_value, Mapping) and leaf_value.get("run_id"):
            router.commit_state(target.id, parent_id, str(leaf_value["run_id"]))
        return {
            "branched": True,
            "source_tree_id": source_id,
            "target_tree_id": target.id,
            "leaf_id": parent_id,
            "copied_nodes": copied,
        }
    except Exception:
        router.delete_tree(target_id)
        staged = target_artifacts.with_name(target_artifacts.name + ".copying")
        if staged.exists():
            shutil.rmtree(staged)
        raise


def branch_context_tree(
    runtime: Any,
    source_chat_id: str,
    target_chat_id: str,
    *,
    anchor_created_at: str | None = None,
    max_user_turns: int | None = None,
) -> dict[str, Any]:
    """Branch the parent's committed ContextTree path for a new side chat."""
    source_id = str(source_chat_id or "").strip()
    target_id = str(target_chat_id or "").strip()
    if not source_id or not target_id:
        raise ValueError("source and target chat ids are required")
    if source_id == target_id:
        raise ValueError("source and target chat ids must differ")
    lock = getattr(runtime, "_active_lock", None)
    active = getattr(runtime, "_active", {})
    if lock is not None:
        with lock:
            source_active = source_id in active
    else:
        source_active = source_id in active
    close_idle = getattr(runtime, "_close_idle_bridge_sync", None)
    if callable(close_idle):
        close_idle(target_id)
        if not source_active:
            close_idle(source_id)

    router = ContextStoreRouter(runtime._state_root() / "context", clock=_monotonic_utc_clock())
    try:
        try:
            source = router.get_tree(source_id)
        except TreeNotFoundError:
            return {"branched": False, "reason": "no_source_tree"}
        nodes = router.get_subtree(source.id, source.root_id)
        if not _has_dialogue_nodes(nodes):
            return {"branched": False, "reason": "no_dialogue"}
        committed_leaf_id = router.committed_state(source.id)[0]
        leaf = _select_branch_leaf(router, source.id, nodes, source_active)
        path = router.get_path(source.id, leaf.id)
        ts_cutoff = _timestamp_turn_cutoff(path, anchor_created_at) if anchor_created_at else len(path)
        turn_cutoff = _user_turn_cutoff(path, max_user_turns)
        raw_cutoff = min(ts_cutoff, turn_cutoff)
        cutoff = _clean_branch_cutoff(path, raw_cutoff, committed_leaf_id=committed_leaf_id)
        if cutoff <= 1:
            return {"branched": False, "reason": "no_completed_turn"}
        return _branch_result(router, source.id, target_id, path, cutoff)
    finally:
        router.close()


__all__ = ["branch_context_tree"]
