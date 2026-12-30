"""Persistent notification center store for the Workbench UI."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from cyrene.localization import app_language
from cyrene.workbench.projects import project_repository, project_runtime
from cyrene.workbench.persistence.store import read_document, write_document

_STORE_DB_PATH = ""
_MAX_ITEMS = 400
_VALID_TABS = {"all", "mention", "comment", "system"}


def _publish_notification_change(change: str, **details: Any) -> None:
    from cyrene.observability.debug import publish_event_sync

    publish_event_sync({
        "type": "notification_changed",
        "change": change,
        **details,
    })


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _short_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _resolve_project_ref(project_ref: str | None) -> dict[str, str]:
    raw = str(project_ref or "").strip()
    out = {"projectId": "", "projectKey": "", "projectName": "", "workspacePath": ""}
    if not raw:
        return out
    try:
        payload = project_repository._read_workbench_store_lightweight()
        for project in payload.get("projects", []):
            pid = str(project.get("id") or "")
            pkey = str(project_runtime._workbench_project_data_key(project) or "")
            if raw in (pid, pkey):
                out["projectId"] = pid
                out["projectKey"] = pkey
                out["projectName"] = str(project.get("name") or "")
                out["workspacePath"] = str(project.get("workspacePath") or "")
                return out
    except Exception:
        pass
    out["projectId"] = raw
    out["projectKey"] = raw
    return out


def _read_store() -> dict[str, Any]:
    if not _STORE_DB_PATH:
        raise RuntimeError("Workbench notifications are not configured")
    data = read_document(
        _STORE_DB_PATH,
        "notifications",
        lambda: {"items": []},
    )
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data
    return {"items": []}


def _write_store(payload: dict[str, Any]) -> None:
    if not _STORE_DB_PATH:
        raise RuntimeError("Workbench notifications are not configured")
    merged = write_document(
        _STORE_DB_PATH,
        "notifications",
        payload,
        lambda: {"items": []},
    )
    payload.clear()
    payload.update(merged)
    if hasattr(payload, "_workbench_base"):
        payload._workbench_base = getattr(merged, "_workbench_base", dict(merged))


def configure_store(db_path: str) -> None:
    global _STORE_DB_PATH
    normalized = str(db_path or "").strip()
    if not normalized:
        raise ValueError("Workbench notifications require a database path")
    _STORE_DB_PATH = normalized


def _is_expired(item: dict[str, Any], now_iso: str) -> bool:
    expires_at = str(item.get("expiresAt") or "").strip()
    return bool(expires_at and expires_at <= now_iso)


def _prune_expired(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    now_iso = _utc_now_iso()
    kept = [item for item in items if not _is_expired(item, now_iso)]
    return kept, len(items) - len(kept)


def upsert_notification(
    *,
    title: str,
    body: str = "",
    tab: str = "system",
    category: str = "",
    severity: str = "info",
    pack_id: str = "",
    notification_id: str = "",
    dedupe_key: str = "",
    group_key: str = "",
    icon: dict[str, Any] | None = None,
    progress: float | None = None,
    target: dict[str, Any] | None = None,
    actions: list[dict[str, Any]] | None = None,
    delivery: dict[str, Any] | None = None,
    expires_at: str | None = None,
    system_critical: bool = False,
    project_ref: str | None = None,
    source: str = "",
    source_label: str = "",
    link_label: str = "",
    meta: dict[str, Any] | None = None,
    created_at: str | None = None,
    language: str | None = None,
    silent_update: bool = False,
) -> dict[str, Any]:
    title = str(title or "").strip()
    if not title:
        raise ValueError("title is required")
    norm_tab = str(tab or "system").strip().lower()
    if norm_tab not in _VALID_TABS or norm_tab == "all":
        norm_tab = "system"
    norm_category = str(category or norm_tab).strip()[:128] or norm_tab
    norm_dedupe = str(dedupe_key or "").strip()[:128]
    project = _resolve_project_ref(project_ref)
    now_iso = _utc_now_iso()
    payload = _read_store()
    items, _ = _prune_expired(payload.setdefault("items", []))
    payload["items"] = items

    existing_idx = -1
    if notification_id or norm_dedupe:
        field, key = ("id", notification_id) if notification_id else ("dedupeKey", norm_dedupe)
        for idx, candidate in enumerate(items):
            if candidate.get(field) == key and str(candidate.get("packId") or "") == pack_id:
                existing_idx = idx
                break
        if notification_id and existing_idx < 0:
            raise LookupError(f"Notification not found: {notification_id}")

    base = items.pop(existing_idx) if existing_idx >= 0 else None
    item: dict[str, Any] = {
        "id": str(base["id"]) if base is not None else _short_id("notif"),
        "title": title[:120],
        "body": str(body or "").strip()[:400],
        "tab": norm_tab,
        "category": norm_category,
        "severity": str(severity or "info").strip().lower()[:16] or "info",
        "packId": str(pack_id or "").strip()[:128],
        "dedupeKey": norm_dedupe,
        "groupKey": str(group_key or "").strip()[:128],
        "icon": dict(icon) if isinstance(icon, dict) else {},
        "progress": progress,
        "target": dict(target) if isinstance(target, dict) else None,
        "actions": list(actions) if isinstance(actions, list) else [],
        "delivery": dict(delivery) if isinstance(delivery, dict) else {},
        "expiresAt": str(expires_at) if expires_at else None,
        "systemCritical": bool(system_critical),
        "projectId": project["projectId"],
        "projectKey": project["projectKey"],
        "projectName": project["projectName"],
        "workspacePath": project["workspacePath"],
        "source": str(source or "").strip()[:80],
        "sourceLabel": str(source_label or "").strip()[:80],
        "linkLabel": str(link_label or "").strip()[:80],
        "createdAt": str(created_at or (base.get("createdAt") if base is not None else now_iso)),
        "updatedAt": now_iso,
        "language": app_language(language),
        "read": bool(base.get("read")) if (base is not None and silent_update) else False,
        "meta": meta if isinstance(meta, dict) else {},
    }
    items.insert(0, item)
    del items[_MAX_ITEMS:]
    _write_store(payload)
    _publish_notification_change(
        "updated" if base is not None else "created",
        notification_id=item["id"],
        silent_update=bool(silent_update),
        droplet_pulse=bool((item.get("delivery") or {}).get("droplet_pulse", True)) and not silent_update,
    )
    return item


def append_notification(
    *,
    title: str,
    body: str = "",
    tab: str = "system",
    project_ref: str | None = None,
    source: str = "",
    source_label: str = "",
    link_label: str = "",
    meta: dict[str, Any] | None = None,
    created_at: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    return upsert_notification(
        title=title,
        body=body,
        tab=tab,
        category=tab,
        project_ref=project_ref,
        source=source,
        source_label=source_label,
        link_label=link_label,
        meta=meta,
        created_at=created_at,
        language=language,
    )


def get_notification(identifier: str, *, pack_id: str = "") -> dict[str, Any] | None:
    key = str(identifier or "").strip()
    if not key:
        return None
    payload = _read_store()
    now_iso = _utc_now_iso()
    for item in payload.get("items", []):
        if _is_expired(item, now_iso):
            continue
        if pack_id and str(item.get("packId") or "") != pack_id:
            continue
        if str(item.get("id") or "") == key or (
            item.get("dedupeKey") and str(item.get("dedupeKey")) == key
        ):
            return dict(item)
    return None


def dismiss_notification(identifier: str, *, pack_id: str = "") -> bool:
    key = str(identifier or "").strip()
    if not key:
        return False
    payload = _read_store()
    items = payload.get("items", [])
    kept: list[dict[str, Any]] = []
    removed = False
    for item in items:
        matches = str(item.get("id") or "") == key or (
            item.get("dedupeKey") and str(item.get("dedupeKey")) == key
        )
        owner_ok = not pack_id or str(item.get("packId") or "") == pack_id
        if matches and owner_ok:
            removed = True
            continue
        kept.append(item)
    if removed:
        payload["items"] = kept
        _write_store(payload)
        _publish_notification_change("removed", count=1)
    return removed


def _remove_visible_unread(
    payload: dict[str, Any],
    *,
    visible_chat_id: str = "",
    visible_session_id: str = "",
) -> int:
    """Drop unread notifications whose underlying message is already on screen."""
    chat_id = str(visible_chat_id or "").strip()
    session_id = str(visible_session_id or "").strip()
    if not chat_id and not session_id:
        return 0

    items = payload.get("items", [])
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in items:
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        is_visible = (
            (bool(chat_id) and str(meta.get("chatId") or "") == chat_id)
            or (bool(session_id) and str(meta.get("sessionId") or "") == session_id)
        )
        if not item.get("read") and is_visible:
            removed += 1
            continue
        kept.append(item)

    if removed:
        payload["items"] = kept
        _write_store(payload)
        _publish_notification_change("removed", count=removed)
    return removed


def list_notifications(
    *,
    tab: str = "all",
    limit: int = 80,
    visible_chat_id: str = "",
    visible_session_id: str = "",
) -> dict[str, Any]:
    requested_tab = str(tab or "all").strip()
    lowered = requested_tab.lower()
    if lowered in _VALID_TABS:
        requested_tab = lowered
    limit = max(1, min(int(limit or 80), 200))
    payload = _read_store()
    kept, expired_count = _prune_expired(payload.get("items", []))
    if expired_count:
        payload["items"] = kept
        _write_store(payload)
    _remove_visible_unread(
        payload,
        visible_chat_id=visible_chat_id,
        visible_session_id=visible_session_id,
    )
    items = payload.get("items", [])
    if requested_tab == "all":
        filtered = list(items)
    elif requested_tab in _VALID_TABS:
        filtered = [
            item for item in items
            if str(item.get("tab") or "") == requested_tab
            or str(item.get("category") or "") == requested_tab
        ]
    else:
        filtered = [
            item for item in items
            if str(item.get("category") or "") == requested_tab
        ]
    unread_total = 0
    unread_by_tab: dict[str, int] = {"mention": 0, "comment": 0, "system": 0}
    counts_by_category: dict[str, int] = {"all": len(items), "mention": 0, "comment": 0, "system": 0}
    unread_by_category: dict[str, int] = {"all": 0, "mention": 0, "comment": 0, "system": 0}
    for item in items:
        item_tab = str(item.get("tab") or "system")
        item_cat = str(item.get("category") or item_tab)
        counts_by_category[item_cat] = counts_by_category.get(item_cat, 0) + 1
        if item_tab != item_cat and item_tab in counts_by_category:
            counts_by_category[item_tab] += 1
        if item.get("read"):
            continue
        unread_total += 1
        unread_by_category[item_cat] = unread_by_category.get(item_cat, 0) + 1
        if item_tab in unread_by_tab:
            unread_by_tab[item_tab] += 1
    unread_by_category["all"] = unread_total
    return {
        "items": filtered[:limit],
        "unreadCount": unread_total,
        "counts": {
            "all": len(items),
            "mention": sum(1 for item in items if str(item.get("tab") or "") == "mention"),
            "comment": sum(1 for item in items if str(item.get("tab") or "") == "comment"),
            "system": sum(1 for item in items if str(item.get("tab") or "") == "system"),
        },
        "unreadByTab": {"all": unread_total, **unread_by_tab},
        "countsByCategory": counts_by_category,
        "unreadByCategory": unread_by_category,
    }


def mark_notifications_read(ids: list[str] | None = None, *, mark_all: bool = False) -> dict[str, Any]:
    payload = _read_store()
    items = payload.get("items", [])
    wanted = {str(item).strip() for item in (ids or []) if str(item).strip()}
    changed = 0
    for item in items:
        if item.get("read"):
            continue
        if mark_all or str(item.get("id") or "") in wanted:
            item["read"] = True
            changed += 1
    if changed:
        _write_store(payload)
        _publish_notification_change("read", count=changed)
    return {"ok": True, "changed": changed}
