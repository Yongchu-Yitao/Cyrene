"""Conversation-native Workbench project repository."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from cyrene.config import DB_PATH, WORKSPACE_DIR
from cyrene.platform.paths import cleanup_workspace_ephemeral, ensure_git_excludes_cyrene
from cyrene.workbench.persistence.document_merge import (
    plain as _clone_json,
    tracked as _tracked,
)
from cyrene.workbench.persistence.schema import connect as _pooled_connect
from cyrene.workbench.persistence.store import patch_document_fields, read_document, write_document
from cyrene.workbench.projects import project_runtime

logger = logging.getLogger(__name__)
_WORKBENCH_STORE_LOCK = threading.RLock()
_db_path = str(DB_PATH)
_DEFAULT_READ_DOCUMENT = read_document
_STORE_CACHE_KEY: tuple[str, str, str, int] | None = None
_STORE_CACHE_VALUE: dict[str, Any] | None = None
_GIT_EXCLUDED_WORKSPACES: set[str] = set()


def _invalidate_store_cache() -> None:
    global _STORE_CACHE_KEY, _STORE_CACHE_VALUE
    _STORE_CACHE_KEY = None
    _STORE_CACHE_VALUE = None


def _projects_stamp(db_path: str) -> tuple[str, int] | None:
    try:
        conn = _pooled_connect(db_path)
    except Exception:
        return None
    try:
        row = conn.execute(
            "SELECT updated_at, length(payload_json) FROM workbench_state WHERE key = 'projects'"
        ).fetchone()
    except Exception:
        return None
    finally:
        conn.close()
    if row is None or not row[0]:
        return None
    return (str(row[0]), int(row[1] or 0))


def _configure_workbench_store(db_path: str) -> None:
    global _db_path
    with _WORKBENCH_STORE_LOCK:
        _db_path = str(db_path or DB_PATH)
        _invalidate_store_cache()


def _read_workbench_store() -> dict[str, Any]:
    global _STORE_CACHE_KEY, _STORE_CACHE_VALUE
    with _WORKBENCH_STORE_LOCK:
        cacheable = read_document is _DEFAULT_READ_DOCUMENT and bool(_db_path)
        stamp = _projects_stamp(_db_path) if cacheable else None
        cache_key = (_db_path, str(WORKSPACE_DIR), stamp[0], stamp[1]) if stamp else None
        if (
            cache_key is not None
            and _STORE_CACHE_KEY == cache_key
            and _STORE_CACHE_VALUE is not None
        ):
            return _tracked(_STORE_CACHE_VALUE, "projects")
        raw = read_document(_db_path, "projects", project_runtime._workbench_default_project)
        if not isinstance(raw, dict) or not isinstance(raw.get("projects"), list):
            raw = project_runtime._workbench_default_project()
        if not raw["projects"]:
            raw = project_runtime._workbench_default_project()
        _workbench_ensure_invariants(raw)
        if cacheable:
            fresh_stamp = _projects_stamp(_db_path)
            if fresh_stamp:
                _STORE_CACHE_KEY = (_db_path, str(WORKSPACE_DIR), fresh_stamp[0], fresh_stamp[1])
                _STORE_CACHE_VALUE = _clone_json(raw)
        return raw


def _read_workbench_store_lightweight() -> dict[str, Any]:
    return _read_workbench_store()


def find_workbench_project_lightweight(project_id: str) -> dict[str, Any] | None:
    target_id = str(project_id or "").strip()
    if not target_id:
        return None
    from cyrene.workbench.projects.assistant import ASSISTANT_SCOPE_ID, assistant_scope

    if target_id == ASSISTANT_SCOPE_ID:
        return assistant_scope()
    project = _workbench_find_project(_read_workbench_store(), target_id)
    if not isinstance(project, dict):
        return None
    result = dict(project)
    relocated_root = project_runtime._workbench_workspace_root(result)
    if relocated_root is not None:
        result["workspacePath"] = str(relocated_root)
    return result


def resolve_project_workspace_dir(project: dict[str, Any] | None) -> str:
    """Resolve and create the workspace owned by one Workbench project."""
    root = project_runtime._workbench_workspace_root(project)
    if root is None:
        return ""
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning(
            "Workbench workspace unavailable, using global: %s",
            str((project or {}).get("workspacePath") or ""),
        )
        return ""
    root_key = str(root)
    if root_key not in _GIT_EXCLUDED_WORKSPACES:
        ensure_git_excludes_cyrene(root)
        _GIT_EXCLUDED_WORKSPACES.add(root_key)
    return root_key


def cleanup_registered_project_workspaces() -> list[str]:
    """Reclaim expired scratch/trash entries and ensure git excludes across all registered projects."""
    cleaned: list[str] = []
    seen: set[str] = set()
    candidates = [WORKSPACE_DIR]
    try:
        store = _read_workbench_store_lightweight()
        for project in store.get("projects") or ():
            if not isinstance(project, dict):
                continue
            root = project_runtime._workbench_workspace_root(project)
            if root is not None:
                candidates.append(root)
    except Exception:
        logger.debug("Unable to enumerate project workspaces for scratch cleanup", exc_info=True)
    for root in candidates:
        try:
            key = str(root.expanduser().resolve())
        except OSError:
            continue
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        ensure_git_excludes_cyrene(root)
        _GIT_EXCLUDED_WORKSPACES.add(key)
        for path in cleanup_workspace_ephemeral(root):
            cleaned.append(str(path))
    return cleaned


async def resolve_project_workspace_dir_async(project: dict[str, Any] | None) -> str:
    return await asyncio.to_thread(resolve_project_workspace_dir, project)


def _write_workbench_store(
    payload: dict[str, Any], *, base_value: dict[str, Any] | None = None
) -> None:
    _workbench_ensure_invariants(payload)
    with _WORKBENCH_STORE_LOCK:
        merged = write_document(
            _db_path,
            "projects",
            payload,
            project_runtime._workbench_default_project,
            base_value=base_value,
        )
        payload.clear()
        payload.update(merged)
        if hasattr(payload, "_workbench_base"):
            payload._workbench_base = getattr(merged, "_workbench_base", dict(merged))
        _invalidate_store_cache()
    from cyrene.observability.debug import publish_event_sync

    publish_event_sync({"type": "project_board_changed"})


def _persist_workbench_selection(project_id: str | None) -> dict[str, Any]:
    if project_id is None:
        return {}
    with _WORKBENCH_STORE_LOCK:
        result = patch_document_fields(
            _db_path,
            "projects",
            {"activeProjectId": str(project_id).strip()},
            project_runtime._workbench_default_project,
        )
        _invalidate_store_cache()
        return result


def _workbench_ensure_invariants(payload: dict[str, Any]) -> bool:
    changed = False
    projects = payload.setdefault("projects", [])
    now = project_runtime._utc_now_iso()
    for project in projects:
        if project_runtime._workbench_normalize_default_project_name(project):
            changed = True
        project.setdefault("id", project_runtime._short_id("project"))
        project.setdefault("name", "Workspace")
        project.setdefault("description", "")
        project.setdefault("icon", "spark")
        project.setdefault("color", "")
        project.setdefault("workspacePath", str(WORKSPACE_DIR))
        project.setdefault("workspacePathSource", "user")
        project.setdefault("status", "active")
        project.setdefault("executionActions", [])
        project.setdefault("executionScope", ".")
        project.setdefault("model", project_runtime._get_model())
        project.setdefault("accountTier", "Pro")
        project.setdefault(
            "context",
            {"summary": "", "stack": [], "decisions": [], "knowledgeDocumentIds": []},
        )
        project.setdefault("createdAt", now)
        project.setdefault("updatedAt", now)
        relocated_root = project_runtime._workbench_workspace_root(project)
        if relocated_root is not None and str(project.get("workspacePath") or "") != str(relocated_root):
            project["workspacePath"] = str(relocated_root)
            changed = True
        project.setdefault(
            "dataKey", project_runtime._safe_workbench_data_key(project.get("id"))
        )
    if projects and not payload.get("activeProjectId"):
        payload["activeProjectId"] = projects[0].get("id")
        changed = True
    return changed


def _workbench_find_project(
    payload: dict[str, Any], project_id: str
) -> dict[str, Any] | None:
    from cyrene.workbench.projects.assistant import ASSISTANT_SCOPE_ID, assistant_scope

    if project_id == ASSISTANT_SCOPE_ID:
        return assistant_scope()
    for project in payload.get("projects", []):
        if str(project.get("id") or "") == project_id:
            return project
    return None


def _workbench_lightweight_store(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        **{key: value for key, value in payload.items() if key != "projects"},
        "projects": [
            dict(project)
            for project in payload.get("projects", [])
            if isinstance(project, dict)
        ],
    }


configure_workbench_store = _configure_workbench_store
read_workbench_store = _read_workbench_store
find_workbench_project = _workbench_find_project

__all__ = [
    "configure_workbench_store",
    "find_workbench_project",
    "find_workbench_project_lightweight",
    "read_workbench_store",
    "cleanup_registered_project_workspaces",
    "resolve_project_workspace_dir",
    "resolve_project_workspace_dir_async",
]
