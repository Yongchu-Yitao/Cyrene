"""Soft file-ownership guard for Boost worker sessions (PRE_TOOL_USE)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

WRITE_TOOL_NAMES = frozenset({
    "Write",
    "Edit",
    "MultiEdit",
    "Trash",
    "write_file",
    "edit_file",
    "NotebookEdit",
})


def _extract_target_paths(arguments: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    raw_list = arguments.get("paths")
    if isinstance(raw_list, list):
        found.extend(str(item).strip() for item in raw_list if isinstance(item, str) and item.strip())
    for key in ("file_path", "path", "target_file", "Path", "TargetFile"):
        val = arguments.get(key)
        if isinstance(val, str) and val.strip():
            found.append(val.strip())
    return found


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


def _matches_scope(
    rel_path: str, declared: list[str], workspace: str | Path, *, recursive: bool = False,
) -> bool:
    for pattern in declared:
        norm = str(pattern or "").strip()
        if not norm:
            continue
        cleaned = _normalize_rel(norm.rstrip("/"), workspace).rstrip("/")
        if not cleaned or cleaned == ".":
            continue
        if rel_path == cleaned or rel_path.startswith(cleaned + "/"):
            return True
        if recursive and cleaned.startswith(rel_path + "/"):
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
    raw_paths = _extract_target_paths(arguments)
    if not raw_paths:
        return {"decision": "allow"}

    own_files = list(task.get("files") or [])
    for raw_path in raw_paths:
        rel_path = _normalize_rel(raw_path, workspace)
        if rel_path == ".cyrene/scratch" or rel_path.startswith(".cyrene/scratch/"):
            continue
        own_match = bool(own_files and _matches_scope(rel_path, own_files, workspace))
        for sibling in group.get("tasks", []):
            if sibling["task_key"] == task["task_key"]:
                continue
            sibling_files = list(sibling.get("files") or [])
            if not _matches_scope(rel_path, sibling_files, workspace, recursive=tool_name == "Trash"):
                continue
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
