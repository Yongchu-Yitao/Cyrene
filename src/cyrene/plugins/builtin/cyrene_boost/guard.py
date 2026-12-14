"""Soft file-ownership guard for Boost worker sessions (PRE_TOOL_USE)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

WRITE_TOOL_NAMES = frozenset({
    "Write",
    "Edit",
    "MultiEdit",
    "write_file",
    "edit_file",
    "NotebookEdit",
})


def _extract_target_path(arguments: Mapping[str, Any]) -> str:
    for key in ("file_path", "path", "target_file", "Path", "TargetFile"):
        val = arguments.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _normalize_rel(raw_path: str, workspace: str | Path) -> str:
    ws = Path(workspace).expanduser().resolve()
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = (ws / p).resolve()
    else:
        p = p.resolve()
    try:
        return p.relative_to(ws).as_posix()
    except ValueError:
        return p.as_posix()


def _matches_scope(rel_path: str, declared: list[str], workspace: str | Path) -> bool:
    for pattern in declared:
        norm = str(pattern or "").strip()
        if not norm:
            continue
        cleaned = _normalize_rel(norm.rstrip("/"), workspace).rstrip("/")
        if not cleaned or cleaned == ".":
            continue
        if rel_path == cleaned or rel_path.startswith(cleaned + "/"):
            return True
    return False


def review_worker_tool(
    group: dict[str, Any],
    task: dict[str, Any],
    tool_name: str,
    arguments: Mapping[str, Any],
    workspace: str | Path,
) -> dict[str, Any]:
    """Allow writes inside own files or .cyrene/scratch; block writes colliding with sibling-owned files."""
    if tool_name not in WRITE_TOOL_NAMES:
        return {"decision": "allow"}
    raw_path = _extract_target_path(arguments)
    if not raw_path:
        return {"decision": "allow"}

    rel_path = _normalize_rel(raw_path, workspace)
    if rel_path == ".cyrene/scratch" or rel_path.startswith(".cyrene/scratch/"):
        return {"decision": "allow"}

    own_files = list(task.get("files") or [])
    own_match = bool(own_files and _matches_scope(rel_path, own_files, workspace))

    # Check if another sibling task explicitly owns this path
    for sibling in group.get("tasks", []):
        if sibling["task_key"] == task["task_key"]:
            continue
        sibling_files = list(sibling.get("files") or [])
        if not (sibling_files and _matches_scope(rel_path, sibling_files, workspace)):
            continue
        # If both tasks declared the same file, block while the sibling is still active (unless sequential handoff completed)
        if own_match and sibling.get("status") in {"completed", "cancelled"}:
            continue
        return {
            "decision": "block",
            "reason": (
                f"File '{rel_path}' is owned by sibling task '{sibling['name']}' "
                f"(`{sibling['task_key']}`). Do not edit sibling-owned files directly; "
                f"call boost_ask(target='{sibling['task_key']}', question=...) to coordinate."
            ),
        }

    return {"decision": "allow"}
